"""The kept TOML cases can be reproduced."""

import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts/verification/contracts-evidence-foundation/toml_cases.py"


@unittest.skipIf(sys.version_info >= (3, 15), "tomllib reads TOML 1.1 from Python 3.15")
class TomlCasesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        spec = importlib.util.spec_from_file_location("toml_cases", SCRIPT)
        cls.tool = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.tool)

    def test_the_committed_cases_are_what_the_script_writes(self):
        written = [*self.tool.cases(self.tool.COUNT, self.tool.SEED)]
        self.assertEqual(self.tool.COMMITTED.read_text(encoding="utf-8").splitlines(), written)
        self.assertEqual(len(written), self.tool.COUNT)

    def test_a_directory_gives_a_case_for_each_toml_file_that_json_can_hold(self):
        files = {
            "b/new.toml": b"a = {b = 1,}\n",
            "a.toml": b"a = '\xc3\xa9'\r\n[b]\r\n [[ c ]]\r\n[b.d] # [\r\n",
            "bytes.toml": b"a = '\xff'\n",
            # Only the last line is a table.
            "rows.toml": b"a = [\n[1, 2],\n  [3]\n]\nb = '\'\'\n[c]\n'\'\'\n[d]\n",
            "a.json": b"{}",
        }
        with tempfile.TemporaryDirectory() as folder:
            for name, content in files.items():
                Path(folder, name).parent.mkdir(exist_ok=True)
                Path(folder, name).write_bytes(content)
            written = [json.loads(line) for line in self.tool.documents(Path(folder))]
        # The tables move below the one that a manifest has for such text.
        moved = "a = 'é'\r\n[x.probe.b]\r\n [[x.probe. c ]]\r\n[x.probe.b.d] # [\r\n"
        self.assertEqual(written, [
            {"text": moved, "toml_1_0": True},
            {"text": "a = {b = 1,}\n", "toml_1_0": False},
            {"text": "a = [\n[1, 2],\n  [3]\n]\nb = '\'\'\n[c]\n'\'\'\n[x.probe.d]\n", "toml_1_0": True},
        ])


if __name__ == "__main__":
    unittest.main()
