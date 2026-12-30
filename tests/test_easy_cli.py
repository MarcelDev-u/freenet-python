"""Check single-file and project builds without Cargo."""

from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from freenet.__main__ import main


class EasyBuildTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / "contract.py"
        self.source.write_text("source")
        self.output = self.source.with_suffix(".wasm")
        builder = patch("freenet.wasm.build_file", create=True,
                        return_value=b"compiled")
        self.build_file = builder.start()
        self.addCleanup(builder.stop)

    def cli(self, *args):
        self.messages = StringIO()
        argv = ["freenet-async", "build", *map(str, args)]
        with patch.object(sys, "argv", argv), redirect_stderr(self.messages), \
                redirect_stdout(self.messages):
            main()
        return self.messages.getvalue()

    def error(self, text, *args):
        with self.assertRaises(SystemExit) as exc:
            self.cli(*args)
        self.assertNotEqual(exc.exception.code, 0)
        self.assertIn(text, self.messages.getvalue())

    def test_file_defaults(self):
        out = self.cli(self.source)
        self.assertEqual(self.output.read_bytes(), b"compiled")
        self.assertEqual(out, f"{self.output} (8 bytes)\n")
        self.build_file.assert_called_once_with(
            self.source, backend="static", kind="contract", profile="release")

    def test_infer_delegate_and_override(self):
        source = self.root / "delegate.py"
        source.touch()
        self.cli(source, "--backend", "embedded", "--profile", "size")
        self.build_file.assert_called_with(
            source, backend="embedded", kind="delegate", profile="size")
        self.cli(source, "--kind", "contract", "-o", self.output)
        self.build_file.assert_called_with(
            source, backend="static", kind="contract", profile="release")
        self.assertTrue(self.output.is_file())

    @patch("freenet.wasm.build", return_value=b"project")
    def test_project(self, build):
        project = self.root / "example.v2"
        project.mkdir()
        self.cli(project, "--locked")
        build.assert_called_once_with(project, profile="release", locked=True)
        self.assertEqual((self.root / "example.v2.wasm").read_bytes(),
                         b"project")
        for flag, value in [("--kind", "delegate"), ("--backend", "static")]:
            self.error(".py file", project, flag, value)
        self.assertEqual(build.call_count, 1)
        self.build_file.assert_not_called()

    def test_invalid_input(self):
        self.error("project folder", self.source, "--locked")
        self.error(".py file", self.root / "missing.py")
        invalid = self.root / "input.txt"
        invalid.touch()
        self.error(".py file", invalid)
        self.error("output directory", self.source, "-o", invalid / "test")
        self.build_file.assert_not_called()

    def test_replace(self):
        self.output.write_bytes(b"old")
        self.error("--force", self.source)
        self.build_file.assert_not_called()
        self.build_file.side_effect = ValueError("Invalid source")
        self.error("Invalid source", self.source, "--force")
        self.assertEqual(self.output.read_bytes(), b"old")
        self.build_file.side_effect = None
        self.cli(self.source, "--force")
        self.assertEqual(self.output.read_bytes(), b"compiled")

    def test_protect_files(self):
        self.error("different output", self.source, "-o", self.source,
                   "--force")
        other = self.root / "other.py"
        other.write_bytes(b"other")
        self.error("non-WASM", self.source, "-o", other, "--force")
        self.output.symlink_to(self.source)
        self.error("symlink", self.source, "--force")
        self.assertEqual(self.source.read_text(), "source")
        self.assertEqual(other.read_bytes(), b"other")
        self.build_file.assert_not_called()
