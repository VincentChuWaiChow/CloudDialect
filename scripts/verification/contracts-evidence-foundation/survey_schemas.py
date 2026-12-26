#!/usr/bin/env python3
"""Show which JSON Schemas the validator refuses as the `inputs` of a contract (Req 1.3).

    survey_schemas.py DIRECTORY

Each .json file below DIRECTORY becomes the `inputs` of an otherwise valid contract, and the
conformance runner judges it. Every refused file is printed with the place and the validator's
reason, then the totals. Nothing is fetched. https://www.schemastore.org/api/json/catalog.json
lists many public schemas.
"""

from codecs import BOM_UTF8
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[3]
CRATE = ROOT / "crates/clouddialect-contracts"
CONTRACT = CRATE / "fixtures/integration/offline-resolution/unresolvable-ref-in-inputs/input.json"
ACCEPTED = {"phase": "structural", "document_kind": "behavioral-contract", "outcome": "pass"}


def build():
    """Return the path of the conformance runner."""
    command = "cargo test --locked --offline --color never --no-run --test conformance".split()
    built = subprocess.run(command, cwd=CRATE, check=True, text=True, stderr=subprocess.PIPE)
    return CRATE / re.search(r"Executable .+ \((.+?)\)", built.stderr)[1]


def problem(runner, schema):
    """The validator's error for a contract with these bytes as the schema, or None."""
    contract = json.loads(CONTRACT.read_bytes())
    del contract["inputs"]
    document = b'{"inputs": ' + schema.removeprefix(BOM_UTF8) + b", " + json.dumps(contract)[1:].encode()
    with tempfile.TemporaryDirectory() as fixture:
        Path(fixture, "input.json").write_bytes(document)
        Path(fixture, "expected.json").write_text(json.dumps(ACCEPTED), encoding="utf-8")
        done = subprocess.run([runner, "--fixture", fixture], text=True, capture_output=True)
    if done.returncode == 0:
        return None
    _, _, result = done.stderr.partition(", actual ")
    try:
        return json.loads(result)["errors"][0]
    except json.JSONDecodeError:  # The runner cuts a long message, and a crash leaves none.
        return {"field_path": "unknown", "description": "no readable answer from the runner"}


def kind(error):
    """What sort of problem it is, without the names in it."""
    reference = re.match(r'"(.*?)" leads to', error["description"])
    if not reference:
        return re.sub(r'"(?:[^"\\]|\\.)*"', '"…"', error["description"])
    if reference[1].startswith("#"):
        return "a reference to a place in the same document"
    address = "its full address" if re.match(r"[A-Za-z][A-Za-z0-9+.-]*:", reference[1]) else "a relative address"
    return f"a reference to another document by {address}"


def main():
    directory = Path(sys.argv[1])
    files, runner = sorted(directory.rglob("*.json")), build()
    judge = lambda file: problem(runner, file.read_bytes())
    with ThreadPoolExecutor(os.cpu_count()) as pool:
        errors = {file: error for file, error in zip(files, pool.map(judge, files)) if error}
    for file, error in errors.items():
        print(file.relative_to(directory), error["field_path"], error["description"], sep="  ")
    print(f"\n{len(errors)} of {len(files)} schemas are refused:")
    for name, count in Counter(map(kind, errors.values())).most_common():
        print(f"{count:5}  {name}")


if __name__ == "__main__":
    main()
