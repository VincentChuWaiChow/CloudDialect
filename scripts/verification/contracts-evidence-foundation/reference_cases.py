#!/usr/bin/env python3
"""Write random JSON Schemas with the answer that Req 1.3 wants for each.

    reference_cases.py [FILE COUNT SEED]

Without arguments it rewrites the committed cases. Each line holds a `fragment` for a
contract's `inputs` or `outputs`, and JSON Pointers into it: `faults` gives every value at
which the fragment fails with the rule it breaks, and `targets` says where each reference of
a sound fragment leads.

The answers come from Python's `referencing` (an already-installed developer tool), which
knows none of our rules, and from the rules that docs/compatibility-policy.md adds, written
here a second time. This script reads the catalog, but neither the Rust code nor its output.
crates/clouddialect-contracts/tests/reference_cases.rs compares the answers with the validator
and with Boon.

Left out, because `referencing` and Python's URL functions cannot express them or differ from
the standard: repeated members, boolean schemas, an empty `$id`, an `$id` with an anchor, an empty
query, empty path segments, dot segments after `//host`, and what only older drafts know. The Rust
tests cover them by hand.
"""

from collections import defaultdict
import json
from pathlib import Path
import random
import re
import sys
from urllib.parse import unquote_to_bytes, urljoin

import jsonschema_specifications
from referencing import Registry
from referencing.exceptions import Unresolvable
from referencing.jsonschema import DRAFT202012


ROOT = Path(__file__).resolve().parents[3]
COMMITTED = ROOT / "crates/clouddialect-contracts/tests/support/reference_cases.jsonl"
COUNT, SEED = 400, 1
LONGEST = 400  # A longer case is hard to read when it fails.
SHARES = {
    "sound": 34, "relative": 6, "respelled": 6, "taken": 6, "repeated": 6, "other spelling": 6,
    "repeated anchor": 6, "unknown dialect": 5, "leads nowhere": 9, "respelled reference": 5,
    "no schema": 6, "several": 5,
}

# A fragment has no address of its own. Read with two, it must mean the same.
BASES = "https://one.invalid/a/b/c", "urn:two"
ABSOLUTE = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*:")
REFERENCES = "$ref", "$dynamicRef", "$recursiveRef"
ANCHORS = "$anchor", "$dynamicAnchor"
SCHEMAS = "https://schemas.clouddialect.io"
EVIDENCE = f"{SCHEMAS}/evidence-record/1.0.0/schema.json"
DIALECT = "https://json-schema.org/draft/2020-12/schema"

FULL = [
    "https://example.com/a", "https://example.com/b", "https://example.com/dir/a", "https://example.com/dir/",
    "https://example.org/a?q", "https://json-schema.org/draft/2020-12/own", "urn:example:a",
]
RELATIVE = ["a", "b", "../a", "./b", "dir/", "dir/../b", "?q", "/a", "//example.com/b"]
# Such addresses in another spelling that the URL standard leaves alone.
TWINS = ["https://example.com/%61", "https://example.com/A", "https://example.com/dir/%61", "urn:EXAMPLE:a", "%61", "A"]
# Such addresses in a form that the URL standard changes.
RESPELLED = [
    "HTTPS://example.com/a", "https://EXAMPLE.com/b", "https://example.com:443/a", "https://example.com/dir/../a",
    "https://example.com", "https:example.com/b", "a b",
]
NEWEST = "http://json-schema.org/schema", "https://json-schema.org/schema"  # reserved, but no schema has them
TAKEN = [EVIDENCE, DIALECT, "http://json-schema.org/draft-07/schema", "https://json-schema.org/draft-07/schema"]
TAKEN_TWINS = [EVIDENCE.replace("schema.json", "Schema%2Ejson"), DIALECT.replace("2020-12", "2020%2D12"), *NEWEST]
UNKNOWN = [EVIDENCE.replace("1.0.0", "9.0.0"), "https://json-schema.org/draft/next/schema", "https://example.net/", "c", "../../b"]
OUTSIDE = [
    EVIDENCE, f"{EVIDENCE}#/properties/claim", f"{EVIDENCE}#/properties", f"{EVIDENCE}#/properties/none", f"{EVIDENCE}#none",
    f"{SCHEMAS}/behavioral-contract/1.0.0/schema.json#/properties/obligations/items", DIALECT, f"{DIALECT}#meta",
    f"{DIALECT}#/$vocabulary", f"{DIALECT}#/$defs", "https://json-schema.org/draft/2020-12/meta/core#/$defs/anchorString",
    "http://json-schema.org/draft-07/schema#/definitions/nonNegativeInteger", "https://json-schema.org/draft-07/schema#",
]
PLACES = ["", "#", "#x", "#y", "#/$defs/p", "#/$defs", "#/x-note", "#/allOf/1", "#/default", "#/properties/p/not"]

# Every keyword that holds schemas, except "anyOf", which the Rust test uses, and two that hold data.
NAMED = "$defs", "definitions", "dependentSchemas", "patternProperties", "properties"
LISTED = "allOf", "oneOf", "prefixItems"
SINGLE = (
    "additionalProperties", "contains", "contentSchema", "else", "if", "items", "not", "propertyNames", "then",
    "unevaluatedItems", "unevaluatedProperties",
)
DATA = "default", "x-note"


def read(resource, base):
    """Every schema in a resource with the address that counts for it, outermost first."""
    base = urljoin(base, resource.id() or "")
    yield resource.contents, base
    for inner in resource.subresources():
        yield from read(inner, base)


def known():
    """The catalog and the dialects that the engine has built in, each under http and https."""
    registry = Registry()
    for uri, resource in jsonschema_specifications.REGISTRY.items():
        if "draft-03" not in uri:
            for scheme in ("http", "https"):
                registry = registry.with_resource(re.sub("^https?", scheme, uri), resource)
    for path in (ROOT / "catalog/schemas").glob("*/1.0/schema.json"):
        schema = json.loads(path.read_bytes())
        registry = registry.with_resource(schema["$id"], DRAFT202012.create_resource(schema))
    return registry.crawl()


def identity(address):
    """What all spellings of an address have in common."""
    return unquote_to_bytes(address).lower()


KNOWN = known()
KNOWN_SCHEMAS = {id(schema) for uri in KNOWN for schema, _ in read(KNOWN[uri], uri)}
KNOWN_IDENTITIES = {identity(uri) for uri in [*KNOWN, *NEWEST]}


def objects(node, path=""):
    """Every object in a JSON value with the JSON Pointer to it."""
    if isinstance(node, dict):
        yield node, path
        inner = node.items()
    else:
        inner = enumerate(node) if isinstance(node, list) else ()
    for name, value in inner:
        yield from objects(value, f"{path}/{name}")


def lookup(registry, base, reference):
    """The object that a reference leads to, or None."""
    address = base + reference if reference.startswith("#") else urljoin(base, reference)
    try:
        # From a base, `referencing` would let that schema's `$dynamicAnchor` win even for a `$ref`.
        found = registry.resolver().lookup(address).contents
    except (Unresolvable, ValueError):  # a list has no member "p"
        return None
    return found if isinstance(found, dict) else None


def answer(fragment):
    """Return (faults, targets) for a fragment."""
    paths = {id(node): path for node, path in objects(fragment)}
    top = DRAFT202012.create_resource(fragment)
    readings = [[*read(top, base)] for base in BASES]
    schemas = {id(schema) for schema, _ in readings[0]}

    users, faults = defaultdict(set), {}
    for schema, base in readings[0]:
        for name in [None] * ("$id" in schema) + [schema[keyword] for keyword in ANCHORS if keyword in schema]:
            users[base, name].add(id(schema))
            users[identity(base), name].add(id(schema))
    for (schema, base), (_, other) in zip(*readings):
        path = paths[id(schema)]
        if "$id" in schema:
            broken = (
                "respelled" if schema["$id"] in RESPELLED else
                "relative" if base != other or not ABSOLUTE.match(base) else
                "taken" if base in KNOWN else
                "repeated" if len(users[base, None]) > 1 else
                "other spelling" if identity(base) in KNOWN_IDENTITIES or len(users[identity(base), None]) > 1 else None
            )
            if broken:
                faults[f"{path}/$id"] = broken
        for keyword in ANCHORS:
            if keyword in schema and len(users[base, schema[keyword]]) > 1:
                faults[f"{path}/{keyword}"] = "repeated anchor"
    if faults:  # Which schema a name means is open, so no reference is followed.
        return faults, {}

    registries = [KNOWN.with_resource(base, top).crawl() for base in BASES]
    addresses, targets = {base for schema, base in readings[0] if "$id" in schema}, {}
    for (schema, base), (_, other) in zip(*readings):
        if "$schema" in schema and schema["$schema"].partition("#")[0] not in KNOWN:
            faults[f"{paths[id(schema)]}/$schema"] = "unknown dialect"
        for keyword in REFERENCES:
            if keyword not in schema:
                continue
            reference, place = schema[keyword], f"{paths[id(schema)]}/{keyword}"
            found, again = (lookup(registry, at, reference) for registry, at in zip(registries, (base, other)))
            address = reference.partition("#")[0]
            if found is None or found is not again:
                faults[place] = "leads nowhere"
            elif ABSOLUTE.match(address) and address not in addresses and address not in KNOWN:
                faults[place] = "respelled reference"
            elif id(found) not in schemas | KNOWN_SCHEMAS:
                faults[place] = "no schema"
            else:
                targets[place] = f"#{paths[id(found)]}" if id(found) in schemas else urljoin(base, reference)
    return (faults, {}) if faults else ({}, targets)


def draw(roll):
    """One random fragment. `roll()` gives a number from 0 up to 1, the only source of chance."""
    pick = lambda options: options[int(roll() * len(options))]
    chance = lambda share: roll() < share

    def schema(depth):
        node = {}
        if chance(.12):
            node["$id"] = pick(pick([FULL, RELATIVE] * 6 + [TWINS] * 2 + [RESPELLED, TAKEN, TAKEN_TWINS]))
        elif depth == 3 and chance(.75):
            node["$id"] = pick(FULL)
        if chance(.17):
            node[pick(ANCHORS)] = pick("uvwxyz")
        for keywords in (NAMED, NAMED, LISTED, SINGLE, DATA) if depth else ():
            if chance(.25):
                inner = [schema(depth - 1) for _ in range(1 + chance(.4))]
                shapes = {NAMED: dict(zip("pq", inner)), LISTED: inner}
                node[pick(keywords)] = shapes.get(keywords, inner[0])
        return node

    fragment = schema(3)
    paths = {id(node): path for node, path in objects(fragment)}
    # Sorted, because `referencing` finds them in another order on every run.
    schemas = sorted(read(DRAFT202012.create_resource(fragment), ""), key=lambda found: paths[id(found[0])])
    # Most references use what the fragment offers, so that enough of them lead somewhere.
    offers = [base + "#" + schema[keyword] for schema, base in schemas for keyword in ANCHORS if keyword in schema]
    offers += [base + pick(["", "#"]) for schema, base in schemas if "$id" in schema]
    offers += ["#" + paths[id(schema)] for schema, _ in schemas]
    places = ["#" + path for path in paths.values()]
    for schema, base in schemas:
        if chance(.03):
            schema["$schema"] = pick([DIALECT, f"{DIALECT}#", UNKNOWN[1], pick(offers)])
        if chance(.3):
            reference = pick(pick([offers] * 12 + [OUTSIDE] * 4 + [places, [pick(FULL + RELATIVE + UNKNOWN + [""]) + pick(PLACES)]]))
            if chance(.1):
                reference = reference.replace(*pick([("https:", "HTTPS:"), ("/a", "/%61")]))
            elif chance(.5):  # The short form, which counts from the base.
                directory = base[:base.rfind("/") + 1]
                reference = reference.removeprefix(base if reference.startswith(f"{base}#") else directory)
            schema[pick(["$ref"] * 6 + [*REFERENCES])] = reference
    return fragment


def cases(count, seed):
    """`count` different cases: SHARES says how many break no rule, one rule or several."""
    roll, seen = random.Random(seed).random, set()
    wanted = {kind: count * share // 100 for kind, share in SHARES.items()}
    while any(wanted.values()):
        fragment = draw(roll)
        faults, targets = answer(fragment)
        kind, *others = {*faults.values()} or ["sound"]
        kind = "several" if others else kind
        case = {"fragment": fragment, "faults": faults, "targets": targets}
        line = json.dumps(case, separators=(",", ":"), sort_keys=True)
        if wanted[kind] and (faults or targets) and line not in seen and len(line) <= LONGEST:
            seen.add(line)
            wanted[kind] -= 1
            yield line


def main():
    file, count, seed = sys.argv[1:] or (COMMITTED, COUNT, SEED)
    Path(file).write_text("".join(f"{case}\n" for case in cases(int(count), int(seed))), encoding="utf-8")


if __name__ == "__main__":
    main()
