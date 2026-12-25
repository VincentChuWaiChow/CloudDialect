"""The kept TOML cases can be reproduced."""

import importlib.util
import json
from pathlib import Path
import sys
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


if __name__ == "__main__":
    unittest.main()
