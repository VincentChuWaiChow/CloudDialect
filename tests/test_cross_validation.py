"""The second-validator comparison agrees, and notices when it should not."""

import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts/verification/contracts-evidence-foundation/cross_validate.py"


@unittest.skipUnless(importlib.util.find_spec("jsonschema"), "jsonschema is not installed")
class CrossValidationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        spec = importlib.util.spec_from_file_location("cross_validate", SCRIPT)
        cls.tool = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.tool)

    def test_independent_verdicts_match_recorded_oracles(self):
        counts, failures = self.tool.check(self.tool.schemas())
        self.assertEqual(failures, [])
        self.assertGreater(counts["json"], 0)
        self.assertGreater(counts["toml"], 0)
        self.assertEqual(counts["divergent"], len(self.tool.DIVERGENCES))

    def test_a_weakened_schema_is_detected(self):
        for kind in ("behavioral-contract", "evidence-record", "verification-result"):
            with self.subTest(kind=kind):
                validators = self.tool.schemas()
                validators[kind] = self.tool.Draft202012Validator({})
                self.assertTrue(self.tool.check(validators)[1])

    def test_toml_syntax_is_compared_with_the_oracle(self):
        unparseable = {"phase": "structural", "document_kind": "manifest", "outcome": "fail",
                       "errors": [{"category": "unparseable"}]}
        passing = {**unparseable, "outcome": "pass", "errors": []}
        cases = {
            "malformed-recorded": (b"a = = 1\n", unparseable, True),
            "valid-recorded": (b"a = 1\n", passing, True),
            "malformed-recorded-as-pass": (b"a = = 1\n", passing, False),
            "valid-recorded-as-unparseable": (b"a = 1\n", unparseable, False),
            # Universal-newline text reading would hide this invalid byte.
            "bare-carriage-return": (b"a = 1\rb = 2\n", passing, False),
        }
        with tempfile.TemporaryDirectory() as root:
            for name, (text, oracle, _) in cases.items():
                directory = Path(root, name)
                directory.mkdir()
                (directory / "input.toml").write_bytes(text)
                (directory / "expected.json").write_text(json.dumps(oracle))
            with mock.patch.object(self.tool, "FIXTURES", Path(root)):
                _, failures = self.tool.check({})
        for name, (_, _, agrees) in cases.items():
            with self.subTest(name=name):
                self.assertEqual(any(f.startswith(f"{name}:") for f in failures), not agrees)

    def test_a_toml_1_1_parser_cannot_stand_in_for_toml_1_0(self):
        # Python 3.15 and later parse TOML 1.1, so agreement there proves less.
        with mock.patch.object(self.tool.tomllib, "loads", lambda text: {}):
            _, failures = self.tool.check(self.tool.schemas())
        self.assertTrue(any("TOML 1.1" in failure for failure in failures), failures)

    def test_formats_follow_rfc_3339(self):
        day = "2026-01-01T00:00:00"
        for name, value in (("date", "20260101"), ("date", "2026-W01-1"),
                            ("date-time", "2026-01-01"), ("date-time", "2026-02-30T00:00:00Z"),
                            ("date-time", "2026-01-01T24:00:00Z"), ("date-time", day),
                            # The offset is an hour up to 23 and a minute up to 59.
                            *(("date-time", day + offset) for offset in (
                                "+01:99", "+01:60", "-01:60", "+24:00", "-24:00", "+99:00", "+1:00", "+0100", "+01"))):
            with self.subTest(value=value):
                self.assertFalse(self.tool.FORMATS.conforms(value, name))
        for end in ("Z", ".123456789Z", "+00:00", "-00:00", "+23:59", "-23:59", "+05:30", "+20:00", "z"):
            with self.subTest(end=end):
                self.assertTrue(self.tool.FORMATS.conforms(day + end, "date-time"))
        self.assertTrue(self.tool.FORMATS.conforms(day.replace("T", "t") + "Z", "date-time"))
        # A leap second ends a day in UTC, wherever the clock stands.
        for value, holds in (("2016-12-31T23:59:60Z", True), ("2016-12-31T23:59:60.5z", True),
                             ("2016-12-31T15:59:60-08:00", True), ("2017-01-01T05:29:60+05:30", True),
                             ("0001-01-01T00:00:60+00:01", True), ("9999-12-31T23:58:60-00:01", True),
                             ("2016-12-31T23:59:61Z", False), ("2016-12-31T23:58:60Z", False),
                             ("2016-12-31T22:59:60Z", False), ("2016-12-31T23:59:60+01:00", False),
                             ("2016-02-30T23:59:60Z", False),
                             # RFC 3339 has a year 0, and it is a leap year. Python has none.
                             ("0000-01-01T00:00:00Z", True), ("0000-02-29T00:00:00Z", True),
                             ("0000-02-30T00:00:00Z", False), ("0000-13-01T00:00:00Z", False)):
            with self.subTest(value=value):
                self.assertEqual(self.tool.FORMATS.conforms(value, "date-time"), holds)


if __name__ == "__main__":
    unittest.main()
