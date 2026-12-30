"""Check how single-file builds select the static compiler or PocketPy."""

import contextlib
import io
import os
from pathlib import Path
from subprocess import CalledProcessError
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from freenet import static, wasm
from freenet.__main__ import main


ECHO = "def process(message): return message"
GUEST = "def process(message): return bytes([x ^ 1 for x in message])"


class AutoBuild(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.file = self.root / "delegate.py"

    def build(self, source):
        self.file.write_text(source)
        return wasm.build_file(self.file, backend="auto", kind="delegate")

    @patch("freenet.wasm._backend")
    @patch("freenet.wasm._cargo")
    def test_static_first(self, cargo, backend):
        def read(path, options, locked, objects):
            self.assertIsNone(objects)
            return (path / "src/lib.rs").read_text()

        cargo.side_effect = read
        self.assertEqual(self.build(ECHO), static.translate(ECHO, "delegate"))
        (self.root / "rules.py").write_text("def identity(x): return x")
        source = "from rules import identity\n" + ECHO.replace(
            "return message", "return identity(message)")
        expected = static.translate(ECHO, "delegate")
        self.assertEqual(self.build(source), expected)
        backend.assert_not_called()

    @patch("freenet.wasm._backend")
    @patch("freenet.wasm._cargo")
    def test_runtime_inputs(self, cargo, backend):
        files = [self.root / "bridge.o"]
        backend.return_value.prepare.return_value = files
        helper = self.root / "rules.py"
        helper.write_text("def identity(x): return x[:]")
        host = "def process(m,p,ctx): return bytes([x for x in ctx.read()])"
        for source in (GUEST, host, "from rules import identity\n"
                       "def process(x): return identity(x)"):
            with self.subTest(source=source):
                backend.reset_mock()
                self.build(source)
                backend.assert_called_once_with("pocketpy")
                call = backend.return_value.prepare.call_args
                self.assertEqual(call.kwargs["root"], self.root.resolve())
                self.assertEqual(cargo.call_args.args[3], files)

    @patch("freenet.wasm._backend")
    @patch("freenet.wasm._cargo")
    def test_bad_input(self, cargo, backend):
        for source in ("def process(x): return x +", "def helper(x): return x",
                       "def process(x): ...", "def process(x, x): return x",
                       "def process(): return b''", ECHO + "\n" + ECHO,
                       "def process(x, p, ctx): return ctx.invalid()",
                       "raise RuntimeError('no')\n" + ECHO):
            with self.subTest(source=source), self.assertRaises(ValueError):
                self.build(source)
        self.file.write_text("def validate(state): return True")
        with self.assertRaisesRegex(ValueError, "Missing hooks"):
            wasm.build_file(self.file, backend="auto")
        cargo.assert_not_called()
        backend.assert_not_called()

    @patch("freenet.wasm._backend")
    @patch("freenet.wasm._cargo", side_effect=CalledProcessError(1, ["cargo"]))
    def test_no_retry_after_cargo(self, cargo, backend):
        with self.assertRaises(CalledProcessError):
            self.build(ECHO)
        cargo.assert_called_once()
        backend.assert_not_called()

    @patch("freenet.wasm.build_file", return_value=b"compiled")
    def test_cli(self, compiler):
        self.file.write_text(ECHO)
        args = ["freenet-async", "build", str(self.file), "--backend", "auto"]
        with patch.object(sys, "argv", args), contextlib.redirect_stdout(
                io.StringIO()):
            main()
        compiler.assert_called_once_with(self.file, kind="delegate",
                                         backend="auto", profile="release")

    @unittest.skipUnless(os.getenv("FREENET_TEST_POCKETPY"), "needs Zig")
    def test_real_modules(self):
        self.assertNotIn(b"blueloveTH", self.build(ECHO))
        self.assertIn(b"blueloveTH", self.build(GUEST))
