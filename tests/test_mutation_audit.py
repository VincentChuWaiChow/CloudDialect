"""The mutation audit can judge every schema rule and keeps its copies apart and clean."""

import importlib.util
import json
import os
from pathlib import Path
import queue
import re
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


def write(folder, files):
    for name, text in files.items():
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text(text, encoding="utf-8")


PROBE = {
    "Cargo.toml": '[package]\nname = "probe"\nversion = "0.1.0"\nedition = "2024"\n',
    "Cargo.lock": 'version = 4\n\n[[package]]\nname = "probe"\nversion = "0.1.0"\n',
}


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

    def test_no_planted_defect_opens_a_connection_or_starts_a_process(self):
        # The defects are compiled and run. Rust code gets to a network or a process only through
        # one of these names. One defect needs such a name, so it takes a function and drops it.
        names = re.compile(r"\b(?:net|process|os|unsafe|extern)\b")
        dropped = "let _ = std::net::TcpStream::connect::<&str>;"
        used = lambda source: names.search(source.replace(dropped, ""))
        self.assertIsNone(used(dropped))
        for source in (
            'std::net::TcpStream::connect("127.0.0.1:9")',
            "std::net::TcpStream::connect_timeout(&address, limit)",
            'std::net::TcpStream::connect::<&str> ("127.0.0.1:9")',
            'let dial = std::net::TcpStream::connect::<&str>;\ndial("127.0.0.1:9")',
            'use std::net::ToSocketAddrs;\n"localhost:9".to_socket_addrs()',
            'let run = std::process::Command::new("true");\nrun.spawn()',
            "use std::os::unix::process::CommandExt;\ncommand.exec()",
        ):
            with self.subTest(source=source):
                self.assertTrue(used(source))
        for (target, test), rows in self.tool.MUST_CATCH.items():
            for _, criterion, file, defect in rows:
                if not file.endswith(".rs"):
                    continue
                with self.subTest(target=target, criterion=criterion):
                    # The whole file, because a defect could use what the file has imported.
                    self.assertIsNone(used(defect((ROOT / file).read_text(encoding="utf-8"))))

    @unittest.skipUnless(shutil.which("cargo"), "cargo is not installed")
    def test_a_copy_builds_in_its_own_directory_whatever_cargo_is_told(self):
        for setting in ("CARGO_TARGET_DIR", "CARGO_BUILD_TARGET_DIR", "CARGO_BUILD_BUILD_DIR"):
            with self.subTest(setting=setting), tempfile.TemporaryDirectory() as folder:
                copy, shared = Path(folder, "copy"), Path(folder, "shared")
                crate = copy / self.tool.CRATE
                write(crate, {**PROBE, "src/lib.rs": "", "tests/probe.rs": "#[test]\nfn passes() {}\n"})
                with mock.patch.dict(os.environ, {setting: str(shared)}):
                    results, output = load().run(copy, "probe")  # as if started with the setting
                self.assertEqual(results, {"passes": "ok"}, output)
                self.assertFalse(shared.exists())
                self.assertTrue((crate / "target").is_dir())

    @unittest.skipUnless(shutil.which("cargo"), "cargo is not installed")
    def test_every_defect_is_judged_by_a_build_with_that_defect_alone(self):
        rules, source = "catalog/rules.json", f"{self.tool.CRATE}/src/lib.rs"
        reads = f'std::fs::read_to_string("../../{rules}").unwrap().contains("rule")'
        with tempfile.TemporaryDirectory() as folder:
            copy, copies = Path(folder), queue.Queue()
            copies.put(copy)
            write(copy / self.tool.CRATE, {
                **PROBE, "src/lib.rs": "pub const GOOD: bool = true;\n",
                "tests/catalog_index.rs": f"#[test]\nfn holds() {{\n    assert!(probe::GOOD && {reads});\n}}\n",
            })
            write(copy, {rules: '{"rule": 1}\n'})
            rows = self.tool.evaluate([("catalog_index", "holds", 1, "probe", *edit) for edit in (
                (source, lambda text: text.replace("true", "false")),
                (rules, lambda document: document.update(other=2)),
                (rules, lambda document: document.pop("rule")),
            )], copies)
        self.assertEqual([row["status"] for row in rows], ["killed", "survived", "killed"])

    @unittest.skipUnless(shutil.which("cargo"), "cargo is not installed")
    def test_a_file_that_only_has_to_compile_catches_a_defect_by_not_compiling(self):
        source = f"{self.tool.CRATE}/src/lib.rs"
        with tempfile.TemporaryDirectory() as folder:
            copy, copies = Path(folder), queue.Queue()
            copies.put(copy)
            write(copy / self.tool.CRATE, {
                **PROBE, "src/lib.rs": "pub fn number() -> u8 {\n    1\n}\n",
                "signatures.rs": "pub fn check() {\n    let _: fn() -> u8 = probe::number;\n}\n",
                "tests/uses.rs": '#[path = "../signatures.rs"]\npub mod signatures;\n\n#[test]\nfn holds() {}\n',
            })
            rows = self.tool.evaluate([("uses", "signatures.rs", 1, "probe", source, edit) for edit in (
                lambda text: text.replace("u8", "u16"),  # the file no longer compiles
                lambda text: text.replace("1", "2"),
                lambda text: text.replace("u8", "u9"),  # nor does the library, which shows nothing
            )], copies)
        self.assertEqual([row["status"] for row in rows], ["killed", "survived", "invalid"])
        self.assertIn("mismatched types", rows[0]["reason"])

    @unittest.skipUnless(os.name == "posix", "needs a shell")
    def test_another_test_cannot_hide_a_stack_overflow(self):
        # Rust writes the message in pieces, so the line of another test can come in between.
        with tempfile.TemporaryDirectory() as folder:
            copy = Path(folder)
            write(copy / self.tool.CRATE, {
                "binary": "#!/bin/sh\nprintf \"thread '\" >&2\necho 'test other ... ok'\necho \"deep' (7) has overflowed its stack\" >&2\n",
            })
            (copy / self.tool.CRATE / "binary").chmod(0o755)
            results, output = self.tool.run(copy, "probe", binary=copy / self.tool.CRATE / "binary")
        self.assertEqual(results, {"other": "ok", "deep": "FAILED"})
        # An invalid case quotes the end of the output, and Cargo writes its reason to standard error.
        self.assertTrue(output.endswith("overflowed its stack\n"), output)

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

    def test_a_link_out_of_the_copy_is_refused(self):
        # An edit would be written through it: to a file elsewhere, to the source or to another copy.
        for goal in ("../outside.json", "../missing.json", "../copy/kept.json", "{0}/outside.json", "{0}/source/kept.json", "{0}"):
            with self.subTest(goal=goal), tempfile.TemporaryDirectory() as folder:
                source = Path(folder, "source")
                write(Path(folder), {"outside.json": "{}\n", "source/kept.json": "{}\n"})
                (source / "link").symlink_to(goal.format(folder))
                subprocess.run(["git", "init", "-q"], cwd=source, check=True)
                subprocess.run(["git", "add", "."], cwd=source, check=True)
                with self.assertRaisesRegex(SystemExit, "a link leads out"):
                    self.tool.copy_sources(source, Path(folder, "copy"))

    def test_a_tracked_file_behind_a_new_link_is_refused(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder, "source")
            write(Path(folder), {"outside/kept.json": "SYNTHETIC_PRIVATE_VALUE\n", "source/docs/kept.json": "{}\n"})
            subprocess.run(["git", "init", "-q"], cwd=source, check=True)
            subprocess.run(["git", "add", "."], cwd=source, check=True)
            shutil.rmtree(source / "docs")
            (source / "docs").symlink_to("../outside")
            with self.assertRaisesRegex(SystemExit, "a link leads out"):
                self.tool.copy_sources(source, Path(folder, "copy"))
            self.assertFalse(Path(folder, "copy/docs/kept.json").exists())


if __name__ == "__main__":
    unittest.main()
