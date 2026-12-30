"""Check isolation when independent Cargo projects use the same name."""

import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from freenet import wasm


MANIFEST = """[package]
name = "cache-test"
version = "0.1.0"
edition = "2021"

[lib]
name = "same_name"
crate-type = ["cdylib"]

[workspace]
"""


def project(path, marker):
    (path / "src").mkdir(parents=True)
    (path / "Cargo.toml").write_text(MANIFEST)
    source = f'#[no_mangle] pub static ID: [u8;32] = *b"{marker * 32}";'
    (path / "src/lib.rs").write_text(source)
    return path


@unittest.skipUnless(os.getenv("FREENET_TEST_RUST") == "1",
                     "Set FREENET_TEST_RUST=1 to run Cargo")
class BuildCache(unittest.TestCase):
    def test_same_name(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            first = project(root / "first", "A")
            second = project(root / "second", "B")
            target = root / "shared target"
            with patch.dict(os.environ, CARGO_TARGET_DIR=str(target)):
                subprocess.run(["cargo", "build", "--release", "--lib",
                                "--target", "wasm32-unknown-unknown"],
                               cwd=first, check=True)
                release = target / "wasm32-unknown-unknown/release"
                original = (release / "same_name.wasm").read_bytes()
                self.assertEqual(wasm.build(first, locked=True), original)
                self.assertIn(b"B" * 32, wasm.build(second))
                self.assertEqual(wasm.build(first, locked=True), original)

                script = ("from freenet import wasm; import sys; "
                          "code = wasm.build(sys.argv[1]); "
                          "sys.exit(0 if sys.argv[2].encode()*32 in code "
                          "else 1)")
                command = [sys.executable, "-c", script]
                with subprocess.Popen([*command, first, "A"]) as a, \
                        subprocess.Popen([*command, second, "B"]) as b:
                    self.assertEqual(a.wait(), 0)
                    self.assertEqual(b.wait(), 0)
