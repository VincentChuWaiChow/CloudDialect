"""The reference cases can be reproduced, and their answers fit the standard and the policy."""

import importlib.util
from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts/verification/contracts-evidence-foundation/reference_cases.py"

# Draft 2020-12, appendix A: a schema, and every address that it lists for each part.
EXAMPLE = {
    "$id": "https://example.com/root.json",
    "$defs": {
        "A": {"$anchor": "foo"},
        "B": {
            "$id": "other.json",
            "$defs": {"X": {"$anchor": "bar"}, "Y": {"$id": "t/inner.json", "$anchor": "bar"}},
        },
        "C": {"$id": "urn:uuid:ee564b8a-7a87-4125-8c96-e9f123d6766f"},
    },
}
ADDRESSES = {
    "https://example.com/root.json": "#",
    "https://example.com/root.json#": "#",
    "https://example.com/root.json#foo": "#/$defs/A",
    "https://example.com/root.json#/$defs/A": "#/$defs/A",
    "https://example.com/other.json": "#/$defs/B",
    "https://example.com/other.json#": "#/$defs/B",
    "https://example.com/root.json#/$defs/B": "#/$defs/B",
    "https://example.com/other.json#bar": "#/$defs/B/$defs/X",
    "https://example.com/other.json#/$defs/X": "#/$defs/B/$defs/X",
    "https://example.com/root.json#/$defs/B/$defs/X": "#/$defs/B/$defs/X",
    "https://example.com/t/inner.json": "#/$defs/B/$defs/Y",
    "https://example.com/t/inner.json#bar": "#/$defs/B/$defs/Y",
    "https://example.com/t/inner.json#": "#/$defs/B/$defs/Y",
    "https://example.com/other.json#/$defs/Y": "#/$defs/B/$defs/Y",
    "https://example.com/root.json#/$defs/B/$defs/Y": "#/$defs/B/$defs/Y",
    "urn:uuid:ee564b8a-7a87-4125-8c96-e9f123d6766f": "#/$defs/C",
    "urn:uuid:ee564b8a-7a87-4125-8c96-e9f123d6766f#": "#/$defs/C",
    "https://example.com/root.json#/$defs/C": "#/$defs/C",
}


@unittest.skipUnless(importlib.util.find_spec("referencing"), "referencing is not installed")
class ReferenceCasesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        spec = importlib.util.spec_from_file_location("reference_cases", SCRIPT)
        cls.tool = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.tool)

    def test_the_committed_cases_are_what_the_script_writes(self):
        written = [*self.tool.cases(self.tool.COUNT, self.tool.SEED)]
        self.assertEqual(self.tool.COMMITTED.read_text(encoding="utf-8").splitlines(), written)
        self.assertEqual(len(written), self.tool.COUNT)

    def test_references_lead_where_the_standard_says(self):
        fragment = {**EXAMPLE, "allOf": [{"$ref": address} for address in ADDRESSES]}
        targets = {f"/allOf/{index}/$ref": target for index, target in enumerate(ADDRESSES.values())}
        self.assertEqual(self.tool.answer(fragment), ({}, targets))

    def test_every_rule_of_the_policy_is_applied(self):
        a, b = "https://example.com/a", "https://example.com/b"
        evidence = self.tool.EVIDENCE
        for fragment, faults in (
            ({"$id": "a"}, {"/$id": "relative"}),
            ({"$id": "urn:example:a", "not": {"$id": "b"}}, {"/not/$id": "relative"}),
            ({"$id": "HTTPS://example.com/a"}, {"/$id": "respelled"}),
            ({"$id": a, "not": {"$id": evidence}}, {"/not/$id": "taken"}),
            ({"$id": "http://json-schema.org/draft/2020-12/schema"}, {"/$id": "taken"}),
            ({"$id": a, "not": {"$id": "b", "not": {"$id": "a"}}}, {"/$id": "repeated", "/not/not/$id": "repeated"}),
            (
                {"$anchor": "x", "not": {"$dynamicAnchor": "x"}},
                {"/$anchor": "repeated anchor", "/not/$dynamicAnchor": "repeated anchor"},
            ),
            ({"$id": a, "$anchor": "x", "not": {"$id": b, "$anchor": "x"}}, {}),
            ({"$anchor": "x", "$dynamicAnchor": "x"}, {}),
            ({"$schema": a, "$id": a}, {"/$schema": "unknown dialect"}),
            ({"$schema": evidence}, {}),
            ({"$ref": "a"}, {"/$ref": "leads nowhere"}),
            ({"$ref": f"{evidence}#none"}, {"/$ref": "leads nowhere"}),
            ({"$id": a, "$ref": "HTTPS://example.com/a"}, {"/$ref": "respelled reference"}),
            ({"$ref": "#/default", "default": {}}, {"/$ref": "no schema"}),
            ({"$ref": f"{evidence}#/properties"}, {"/$ref": "no schema"}),
            # Plain data holds no names and no references.
            ({"$id": a, "default": {"$id": a, "$anchor": "x", "$ref": "none"}, "$anchor": "x"}, {}),
        ):
            with self.subTest(fragment=fragment):
                self.assertEqual(self.tool.answer(fragment)[0], faults)


if __name__ == "__main__":
    unittest.main()
