"""Test project creation without a compiler."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from freenet import wasm


class ProjectTests(unittest.TestCase):
    def test_create(self):
        with TemporaryDirectory() as tmp:
            for kind in ("contract", "delegate"):
                path = wasm.create(Path(tmp) / kind, kind)
                manifest = (path / "Cargo.toml").read_text()
                self.assertIn(f"freenet-main-{kind}", manifest)
                self.assertIn(f"#[{kind}]", (path / "src/lib.rs").read_text())
                with self.assertRaises(FileExistsError):
                    wasm.create(path)
            with self.assertRaises(ValueError):
                wasm.create(Path(tmp) / "other", "other")

    @patch("freenet.wasm.subprocess.run")
    def test_build(self, run):
        import json
        with TemporaryDirectory() as tmp:
            target = Path(tmp) / "module.wasm"
            run.return_value.stdout = json.dumps({
                "reason": "compiler-artifact", "filenames": [str(target)]
            })
            target.write_bytes(b"bad")
            with self.assertRaises(ValueError):
                wasm.build(tmp)
            data = b"\0asm\x01\0\0\0"
            target.write_bytes(data)
            self.assertEqual(wasm.build(tmp, locked=True), data)
            self.assertIn("--locked", run.call_args.args[0])
            run.return_value.stdout = ""
            with self.assertRaises(ValueError):
                wasm.build(tmp)
