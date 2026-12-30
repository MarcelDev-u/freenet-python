"""Check project selection and CLI output without running Cargo."""

import contextlib
import io
from pathlib import Path
from subprocess import CalledProcessError
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from freenet.__main__ import main


class BuildCommands(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def cli(self, *args):
        messages = io.StringIO()
        with patch.object(sys, "argv", ["freenet", *map(str, args)]), \
                contextlib.redirect_stderr(messages), \
                contextlib.redirect_stdout(messages):
            main()
        return messages.getvalue()

    def test_templates(self):
        for backend in ("static", "embedded"):
            for kind in ("contract", "delegate"):
                path = self.root / backend / kind
                self.cli("init", path, "--backend", backend, "--kind", kind)
                self.assertTrue((path / f"{kind}.py").is_file())
                marker = path / ".freenet-backend"
                self.assertEqual(marker.read_text().strip(), backend)
                with self.assertRaises(SystemExit):
                    self.cli("init", path)

    def test_user_source(self):
        source = self.root / "example.py"
        source.write_text("def process(data):\n    return data\n")
        project = self.root / "project"
        self.cli("init", project, "--backend", "static", "--source", source,
                 "--kind", "delegate")
        self.assertEqual((project / "delegate.py").read_text(),
                         source.read_text())
        source.write_text("raise RuntimeError('must never execute')\n")
        with self.assertRaises(SystemExit):
            self.cli("init", self.root / "bad", "--backend", "embedded",
                     "--source", source)

    @patch("freenet.wasm.build", return_value=b"compiled")
    def test_build(self, build):
        dest = self.root / "test.wasm"
        self.cli("build", self.root, "-o", dest, "--profile", "size",
                 "--locked")
        build.assert_called_once_with(self.root, profile="size", locked=True)
        self.assertEqual(dest.read_bytes(), b"compiled")
        with self.assertRaises(SystemExit):
            self.cli("build", self.root, "-o", dest)
        self.assertEqual(build.call_count, 1)
        build.side_effect = CalledProcessError(1, ["cargo"])
        other = self.root / "missing.wasm"
        with self.assertRaises(SystemExit):
            self.cli("build", self.root, "-o", other)
        self.assertFalse(other.exists())

    @patch("freenet.__main__.Client")
    def test_put_and_update(self, client):
        code = self.root / "example.wasm"
        data = self.root / "state"
        params = self.root / "params"
        code.write_bytes(b"wasm")
        data.write_bytes(b"\x00\xff")
        params.write_bytes(b"parameters")
        session = client.return_value.__aenter__.return_value
        session.deploy.return_value.address = "address"
        url = "ws://localhost:9000"
        out = self.cli("put", code, data, "--parameters", params, "--url", url)
        self.assertEqual(out, "address\n")
        self.assertEqual(client.call_args.args[0], url)
        session.deploy.assert_awaited_once_with(
            b"wasm", b"\x00\xff", parameters=b"parameters")
        self.cli("update", "address", data)
        session.update.assert_awaited_with("address", b"\x00\xff", delta=False)
        self.cli("update", "address", data, "--delta")
        session.update.assert_awaited_with("address", b"\x00\xff", delta=True)
