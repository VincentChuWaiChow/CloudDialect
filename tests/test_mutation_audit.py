"""The mutation audit can judge every schema rule and keeps its copies apart and clean."""

import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts/verification/contracts-evidence-foundation/mutation_audit.py"


def load():
    spec = importlib.util.spec_from_file_location("mutation_audit", SCRIPT)
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)
    return tool


class MutationAuditTests(unittest.TestCase):
    def setUp(self):
        self.tool = load()

    def test_a_missed_deletion_of_a_required_field_is_a_gap(self):
        for file in self.tool.SCHEMA_TESTS:
            schema = json.loads((ROOT / file).read_text(encoding="utf-8"))
            for path in self.tool.keywords(schema):
                with self.subTest(file=file, path=path):
                    implied = self.tool.implied(schema, path)
                    if path[0] == "required":
                        self.assertFalse(implied)

    @unittest.skipUnless(shutil.which("cargo"), "cargo is not installed")
    def test_a_copy_builds_in_its_own_directory_whatever_cargo_is_told(self):
        for setting in ("CARGO_TARGET_DIR", "CARGO_BUILD_TARGET_DIR", "CARGO_BUILD_BUILD_DIR"):
            with self.subTest(setting=setting), tempfile.TemporaryDirectory() as folder:
                copy, shared = Path(folder, "copy"), Path(folder, "shared")
                crate = copy / self.tool.CRATE
                for name, text in {
                    "Cargo.toml": '[package]\nname = "probe"\nversion = "0.1.0"\nedition = "2024"\n',
                    "Cargo.lock": 'version = 4\n\n[[package]]\nname = "probe"\nversion = "0.1.0"\n',
                    "src/lib.rs": "",
                    "tests/probe.rs": "#[test]\nfn passes() {}\n",
                }.items():
                    (crate / name).parent.mkdir(parents=True, exist_ok=True)
                    (crate / name).write_text(text, encoding="utf-8")
                with mock.patch.dict(os.environ, {setting: str(shared)}):
                    results, output = load().run(copy, "probe")  # as if started with the setting
                self.assertEqual(results, {"passes": "ok"}, output)
                self.assertFalse(shared.exists())
                self.assertTrue((crate / "target").is_dir())

    def test_only_tracked_files_are_copied_as_they_are_on_disk(self):
        with tempfile.TemporaryDirectory() as folder:
            source, target = Path(folder, "source"), Path(folder, "copy")
            (source / "docs").mkdir(parents=True)
            (source / ".gitignore").write_text(".env\n", encoding="utf-8")
            (source / "docs/kept.md").write_text("staged\n", encoding="utf-8")
            (source / "docs/removed.md").write_text("staged\n", encoding="utf-8")
            (source / "link").symlink_to("docs/kept.md")
            subprocess.run(["git", "init", "-q"], cwd=source, check=True)
            subprocess.run(["git", "add", "."], cwd=source, check=True)
            (source / "docs/kept.md").write_text("edited\n", encoding="utf-8")
            (source / "docs/removed.md").unlink()
            (source / ".env").write_text("SYNTHETIC_PRIVATE_VALUE\n", encoding="utf-8")
            (source / "notes.txt").write_text("SYNTHETIC_PRIVATE_VALUE\n", encoding="utf-8")
            self.tool.copy_sources(source, target)
            copied = {str(path.relative_to(target)) for path in target.rglob("*") if not path.is_dir()}
            self.assertEqual(copied, {".gitignore", "docs/kept.md", "link"})
            self.assertEqual((target / "docs/kept.md").read_text(encoding="utf-8"), "edited\n")
            self.assertTrue((target / "link").is_symlink())


if __name__ == "__main__":
    unittest.main()
