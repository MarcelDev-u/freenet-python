"""Test project creation without a compiler."""

from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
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
            targets = [{"name": "sample", "crate_types": ["cdylib"]}]
            package = {"manifest_path": str(Path(tmp) / "Cargo.toml"),
                       "targets": targets}
            outputs = []

            def cargo(args, **options):
                if args[1] == "metadata":
                    result = json.dumps({"packages": [package]})
                    return SimpleNamespace(stdout=result)
                self.assertEqual(args[:2], ["cargo", "rustc"])
                output = Path(args[-1].removeprefix("--emit=link="))
                self.assertEqual(output.name, "sample.wasm")
                self.assertFalse(output.exists())
                outputs.append(output)
                if data:
                    output.write_bytes(data)

            run.side_effect = cargo
            data = b"bad"
            with self.assertRaisesRegex(ValueError, "header"):
                wasm.build(tmp)
            data = b"\0asm\1\0\0\0"
            self.assertEqual(wasm.build(tmp, locked=True), data)
            for call in run.call_args_list[-2:]:
                self.assertIn("--locked", call.args[0])
            self.assertNotEqual(outputs[0], outputs[1])
            self.assertTrue(all(not p.exists() for p in outputs))
            data = b""
            with self.assertRaisesRegex(ValueError, "one WASM"):
                wasm.build(tmp)
            targets.clear()
            with self.assertRaisesRegex(ValueError, "cdylib"):
                wasm.build(tmp)
