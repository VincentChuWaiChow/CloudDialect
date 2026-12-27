#!/usr/bin/env python3
"""Compare fixture verdicts with a second validator (Req 1.1, NFR-1).

The Rust runner uses Boon and the `toml` crate. This check gives the same bytes
to Python `jsonschema` (an already-installed developer tool) and `tomllib`, and
compares their verdicts with the recorded oracles. It never reads Rust output.

For JSON the question is schema validity. For TOML it is only whether the bytes
are TOML 1.0; `tomllib` knows no manifest rules. From Python 3.15 `tomllib` also
parses TOML 1.1, so this check fails there rather than overstate its result.

Where CloudDialect decides differently, the divergence must be named below with
its reason; an unlisted or no-longer-occurring divergence fails.

This proves agreement on the fixture corpus, nothing more. Many schema rules have
no fixture that would expose their removal, so it is not a schema regression
suite. `date-time` verdicts come from `_date_time` below, because `jsonschema`
has no such check without an optional package.
"""

from datetime import date
import json
from pathlib import Path
import re
import sys
import tomllib

from jsonschema import Draft202012Validator, FormatChecker


ROOT = Path(__file__).resolve().parents[3]
CATALOG = ROOT / "catalog"
FIXTURES = ROOT / "crates/clouddialect-contracts/fixtures"

TYPED_DECODE = "valid TOML; the typed manifest decoder reports a wrong core shape as unparseable"

DIVERGENCES = {
    # Schema-valid, rejected by a CloudDialect rule outside the schema.
    "integration/offline-resolution/unresolvable-ref":
        "instance $schema must equal the admitted URI; a schema sees only a string",
    "integration/offline-resolution/unresolvable-ref-in-inputs":
        "Req 1.3 resolves references inside `inputs`; the schema accepts any object there",
    "integration/version-profile/core-overflow": "version admission (valid SemVer syntax)",
    "integration/version-profile/prerelease": "version admission (valid SemVer syntax)",
    "integration/version-profile/unindexed-patch": "version admission (valid SemVer syntax)",
    "negative/version/unsupported-major": "version admission (valid SemVer syntax)",
    # Schema-invalid, accepted with warnings by root-only newer-MINOR projection.
    "integration/version-profile/root-only-newer-minor": "Req 7.3 base-schema projection",
    # Parsed as TOML 1.0, recorded as `unparseable` (Req 11.1 means invalid syntax).
    "negative/pack-manifest/capability-unknown-field": TYPED_DECODE,
    "negative/pack-manifest/inline-contract-body": TYPED_DECODE,
    "negative/pack-manifest/invalid-behavioral-fidelity": TYPED_DECODE,
    "negative/pack-manifest/missing-capabilities": TYPED_DECODE,
}

TOML_1_1 = "this Python's tomllib accepts TOML 1.1; use Python 3.11 to 3.14"

FORMATS = FormatChecker()
RFC3339 = re.compile(
    r"(\d{4}-\d\d-\d\d)T([01]\d|2[0-3]):([0-5]\d):([0-5]\d|60)(?:\.\d+)?(?:Z|([+-])([01]\d|2[0-3]):([0-5]\d))",
    re.ASCII | re.IGNORECASE,
)


@FORMATS.checks("date-time", raises=ValueError)
def _date_time(value):
    if not isinstance(value, str):
        return True
    parts = RFC3339.fullmatch(value)
    if not parts:
        return False
    day, hour, minute, second, sign, *offset = parts.groups()
    # Raises ValueError if there is no such day. Python has no year 0, which is a leap year like 2000.
    date.fromisoformat(re.sub("^0000", "2000", day))
    if second != "60":
        return True
    # A leap second ends a day in UTC. Whether that day had one is not checked.
    ahead = sum(int(number) * unit for number, unit in zip(offset, (60, 1))) if sign else 0
    return (int(hour) * 60 + int(minute) - (-ahead if sign == "-" else ahead)) % 1440 == 1439


def schemas():
    index = json.loads((CATALOG / "index.json").read_bytes())
    found = {}
    for entry in index["schemas"]:
        schema = json.loads((CATALOG / entry["catalog_path"]).read_bytes())
        Draft202012Validator.check_schema(schema)
        assert schema["$id"] == entry["schema_id"]
        assert schema["$schema"] == Draft202012Validator.META_SCHEMA["$id"]
        found[entry["document_type"]] = Draft202012Validator(schema, format_checker=FORMATS)
    return found


def expected_valid(oracle):
    """The oracle's verdict on the part a schema or a TOML parser can judge."""
    categories = {error["category"] for error in oracle.get("errors", [])}
    if oracle["document_kind"] == "manifest":
        return "unparseable" not in categories
    if oracle["phase"] == "structural":
        return oracle["outcome"] != "fail"
    return "structural" not in categories


def parses_toml_1_1():
    try:
        tomllib.loads("a = {b = 1,}")
    except tomllib.TOMLDecodeError:
        return False
    return True


def accepts(validators, kind, directory):
    """This tool's own verdict on the raw fixture bytes."""
    try:
        if kind == "manifest":
            tomllib.loads((directory / "input.toml").read_bytes().decode("utf-8"))
            return True
        document = json.loads((directory / "input.json").read_bytes())
    except ValueError:
        return False
    return validators[kind].is_valid(document)


def check(validators):
    counts = {"json": 0, "toml": 0, "divergent": 0}
    failures = [TOML_1_1] if parses_toml_1_1() else []
    divergent = set()
    for path in sorted(FIXTURES.rglob("expected.json")):
        name = path.parent.relative_to(FIXTURES).as_posix()
        oracle = json.loads(path.read_bytes())
        kind = oracle["document_kind"]
        counts["toml" if kind == "manifest" else "json"] += 1
        actual = accepts(validators, kind, path.parent)
        if actual != expected_valid(oracle):
            divergent.add(name)
            if name not in DIVERGENCES:
                failures.append(f"{name}: accepted={actual}, oracle={oracle.get('outcome')}")
    for name in sorted(DIVERGENCES.keys() - divergent):
        failures.append(f"{name}: listed divergence no longer occurs")
    counts["divergent"] = len(divergent)
    return counts, failures


def main():
    validators = schemas()
    for name in ("index.json", "extension-registry.json"):
        kind = "catalog-index" if name == "index.json" else "extension-registry"
        validators[kind].validate(json.loads((CATALOG / name).read_bytes()))
    counts, failures = check(validators)
    if not counts["json"] or not counts["toml"]:
        failures.append("no fixtures compared")
    for failure in failures:
        print("FAIL", failure)
    print(json.dumps({"meta_schema_checked": len(validators), **counts, "failures": len(failures)}))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
