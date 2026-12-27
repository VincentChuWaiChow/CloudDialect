"""The survey of real schemas reports what the validator says about each."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts/verification/contracts-evidence-foundation/survey_schemas.py"


@unittest.skipUnless(shutil.which("cargo"), "cargo is not installed")
class SurveySchemasTests(unittest.TestCase):
    def test_each_refused_schema_is_named_with_its_reason(self):
        schemas = {
            "sound.json": {"$ref": "#/$defs/a", "$defs": {"a": {}}},
            "large.json": {"title": "a" * 3_000_000},  # as large as the largest published ones
            "relative.json": {"not": {"$ref": "address.json"}},
            "absolute.json": {"$ref": "https://example.com/a.json#/b"},
            "group.json": {"$ref": "#/definitions/group/a", "definitions": {"group": {"a": {}}}},
            "taken.json": {"$id": "https://json-schema.org/draft/2020-12/schema"},
            "very_long.json": {"$ref": "https://example.com/" + "a" * 5000},  # The runner cuts its message.
        }
        with tempfile.TemporaryDirectory() as folder:
            for name, schema in schemas.items():
                # Some published files start with a byte order mark.
                Path(folder, name).write_text(json.dumps(schema), encoding="utf-8-sig")
            Path(folder, "bytes.json").write_bytes(b'{"title": "\xff"}')  # No UTF-8, so no JSON.
            # What a parsed copy would lose.
            Path(folder, "twice.json").write_text('{"$ref": "none.json", "$ref": "#"}', encoding="utf-8")
            colours = {**os.environ, "CARGO_TERM_COLOR": "always"}
            done = subprocess.run([sys.executable, SCRIPT, folder], text=True, capture_output=True, env=colours)
        self.assertEqual(done.returncode, 0, done.stderr)
        refused, totals = done.stdout.split("\n\n")
        self.assertEqual([line.split()[:2] for line in refused.splitlines()], [
            ["absolute.json", "inputs.$ref"], ["bytes.json", "$"], ["group.json", "inputs.$ref"],
            ["relative.json", "inputs.not.$ref"], ["taken.json", "inputs.$id"], ["twice.json", "inputs.$ref"],
            ["very_long.json", "unknown"],
        ])
        self.assertIn('"address.json" leads to no single schema', refused)
        self.assertEqual([line.strip() for line in totals.splitlines()], [
            "7 of 9 schemas are refused:",
            "2  a reference to another document by a relative address",
            "1  a reference to another document by its full address",
            "1  Document JSON could not parse unambiguously",
            "1  a reference to a place in the same document",
            '1  "…" belongs to the bundled catalog or a built-in JSON Schema dialect, in this or in another spelling',
            "1  no readable answer from the runner",
        ])


if __name__ == "__main__":
    unittest.main()
