"""Rebuild the client fixtures and check Python output with the Rust SDK."""

import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

from freenet import wasm


CRATE = """
[package]
name = "sdk-compat"
version = "0.1.0"
edition = "2021"

[dependencies]
freenet-stdlib = "=0.12.4"
bincode = "1"
serde_json = "1"

[workspace]
"""


@unittest.skipUnless(os.getenv("FREENET_TEST_RUST") == "1", "needs Cargo")
class CompatibilityTests(unittest.TestCase):
    def test_artifacts(self):
        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            (base / "Cargo.toml").write_text(CRATE)
            src = base / "src/bin"
            src.mkdir(parents=True)
            fixtures = Path(__file__).parent
            for name in ("bincode.rs", "artifacts.rs"):
                shutil.copyfile(fixtures / name, src / name)
            cmd = ["cargo", "run", "--quiet", "--bin"]
            frames = subprocess.check_output(cmd + ["bincode"], cwd=base)
            expected = (fixtures / "bincode.json").read_bytes()
            self.assertEqual(json.loads(frames), json.loads(expected))
            spec = wasm.DelegateManifest(
                lifecycle=("installed", "node_started"),
                capabilities=("background",),
                wakeups=(("a", 9), ("b", 800000), ("a", 222), ("", 1)))
            code = spec.attach(b"\0asm\1\0\0\0")
            data = wasm.pack_versioned(code)
            output = subprocess.check_output(cmd + ["artifacts"], cwd=base,
                                             input=data)
            version, manifest, schedule, raw = json.loads(output)
            self.assertEqual(bytes(raw), spec.to_bytes())
            info = wasm.inspect_manifest(code)
            self.assertEqual(wasm.load_versioned(data), (code, version))
            self.assertEqual(info.lifecycle, tuple(manifest["lifecycle"]))
            caps = tuple(manifest["capabilities"])
            self.assertEqual(info.capabilities, caps)
            self.assertEqual(info.effective_wakeups(), dict(schedule))
