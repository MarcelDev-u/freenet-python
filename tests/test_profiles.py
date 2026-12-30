"""Check project selection and Cargo options without a Rust compiler."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from freenet import wasm


class Profiles(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.project = self.root / "sample"
        self.marker = self.project / ".freenet-backend"
        name = patch("freenet.wasm._module_name", return_value="sample.wasm")
        name.start()
        self.addCleanup(name.stop)
        cargo = patch("freenet.wasm.subprocess.run")
        self.addCleanup(cargo.stop)
        self.run = cargo.start()

        def compile_module(args, **kwargs):
            output = Path(args[-1].removeprefix("--emit=link="))
            output.write_bytes(b"\0asm\1\0\0\0")

        self.run.side_effect = compile_module

    def test_profiles(self):
        wasm.create(self.project)
        manifest = self.project / "Cargo.toml"
        before = manifest.read_bytes()
        wasm.build(self.project)
        self.assertIn("--release", self.run.call_args.args[0])
        for profile in ("dev", "size", "speed"):
            with self.subTest(profile=profile):
                wasm.build(self.project, profile=profile, locked=True)
                args = self.run.call_args.args[0]
                self.assertIn("--locked", args)
                self.assertNotIn("--release", args)
                name = args[args.index("--profile") + 1]
                prefix = f"profile.{name}."
                self.assertIn(prefix + 'strip="symbols"', args)
                if profile == "dev":
                    self.assertEqual(name, "dev")
                    self.assertIn(prefix + "debug=false", args)
                else:
                    self.assertIn(prefix + "lto=true", args)
                    level = '"z"' if profile == "size" else "3"
                    self.assertIn(prefix + f"opt-level={level}", args)
        self.assertEqual(manifest.read_bytes(), before)

    @patch("freenet.wasm.import_module")
    def test_select_python_backend(self, load):
        self.project.mkdir()
        for name in ("static", "embedded"):
            with self.subTest(backend=name):
                load.reset_mock()
                backend = load.return_value
                backend.create.return_value = self.project
                source = "def process(message): return message"
                path = wasm.create(self.project, "delegate", backend=name,
                                   source=source)
                load.assert_called_once_with(f".{name}", "freenet")
                backend.create.assert_called_once_with(
                    self.project, source, "delegate"
                )
                self.marker.write_text(name + "\n")
                wasm.build(path)
                self.assertEqual(load.call_count, 2)
                backend.prepare.assert_called_once_with(self.project)

    def test_invalid_options(self):
        for options in ({"backend": "other"}, {"backend": "static"},
                        {"backend": "embedded", "source": "   "},
                        {"backend": "rust", "source": "x"}):
            with self.assertRaises(ValueError):
                wasm.create(self.project, **options)
        self.assertFalse(self.project.exists())
        wasm.create(self.project)
        self.marker.write_text("invalid")
        with self.assertRaisesRegex(ValueError, "release"):
            wasm.build(self.project, profile="custom")
        with self.assertRaisesRegex(ValueError, "static"):
            wasm.build(self.project)
        self.run.assert_not_called()

    @patch("freenet.wasm.import_module")
    def test_bad_source_stops_build(self, load):
        self.project.mkdir()
        self.marker.write_text("static")
        load.return_value.prepare.side_effect = SyntaxError("Bad source")
        with self.assertRaises(SyntaxError):
            wasm.build(self.project)
        self.run.assert_not_called()
