"""Compare manifest failure categories and wakeups with the Rust SDK."""

import os
from pathlib import Path
from struct import pack
import subprocess
from tempfile import TemporaryDirectory
import unittest

from freenet.delegate_abi import Installed, NodeStarted
from freenet.manifest import DelegateManifest, ManifestError, inspect_manifest
from tests.test_manifest import HEADER, section
from tests.test_serde import CRATE


RUST = """
use freenet_stdlib::prelude::*;
use std::io::{self, Read};

fn main() {
    let mut input = io::stdin().lock();
    let mut size = [0; 4];
    while input.read_exact(&mut size).is_ok() {
        let mut data = vec![0; u32::from_le_bytes(size) as usize];
        input.read_exact(&mut data).unwrap();
        use ManifestError::*;
        println!("{}", match DelegateManifest::from_wasm(&data) {
            Err(NotWasm) => "not_wasm",
            Err(Malformed) => "malformed",
            Err(Duplicate) => "duplicate",
            Err(TooLarge(n)) => {assert_eq!(n, 4097); "too_large"},
            Err(Decode(_)) => "decode",
            Err(BadVersion) => "bad_version",
            Ok(_) => "ok",
            Err(_) => panic!("Unexpected manifest error"),
        });
    }
    let m = DelegateManifest::new(vec![], vec![]).with_wakeup("tag", 1);
    println!("{}", String::from_utf8(m.to_bytes()).unwrap());
}
"""

BIG = section(bytes(4097))
VALID = section(b'{"manifest_version":1}')
CASES = [(b"", "not_wasm"), (HEADER, "ok"), (HEADER + VALID, "ok"),
         (HEADER + BIG, "too_large"), (HEADER + VALID * 2, "duplicate"),
         (HEADER + BIG + VALID, "duplicate"),
         (HEADER + BIG + b"\x01", "malformed"),
         (HEADER + section(b'{"manifest_version":0}'), "bad_version"),
         (HEADER + section(b'{"manifest_version":-1}'), "decode"),
         (HEADER + section(b"\xff"), "decode"),
         (HEADER + section(b"{}"), "decode")]


class ErrorTests(unittest.TestCase):
    def test_errors(self):
        for data, expected in CASES:
            with self.subTest(expected=expected):
                if expected == "ok":
                    inspect_manifest(data)
                    continue
                with self.assertRaises(ManifestError) as caught:
                    inspect_manifest(data)
                self.assertEqual(caught.exception.kind, expected)
                if expected == "too_large":
                    self.assertEqual(caught.exception.size, 4097)

    def test_schedule(self):
        spec = DelegateManifest()
        new = spec.with_wakeup("tag", 1)
        self.assertEqual(spec.wakeups, ())
        self.assertEqual(new.effective_wakeups(), {"tag": 60})
        large = spec.with_wakeup("x" * 4096, 1)
        self.assertGreater(len(large.to_bytes(check_size=False)), 4096)
        with self.assertRaises(ManifestError):
            large.attach(HEADER)
        self.assertEqual(Installed().kind, "installed")
        self.assertEqual(NodeStarted(0).kind, "node_started")

    @unittest.skipUnless(os.getenv("FREENET_TEST_RUST"), "needs Rust")
    def test_rust(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "Cargo.toml").write_text(
                CRATE.replace("sdk-schema", "sdk-manifest-errors"))
            (root / "src").mkdir()
            (root / "src/main.rs").write_text(RUST)
            raw = b"".join(pack("<I", len(x)) + x for x, _ in CASES)
            result = subprocess.check_output(
                ["cargo", "run", "--quiet"], cwd=root, input=raw)
        expected = [name.encode() for _, name in CASES]
        expected.append(DelegateManifest().with_wakeup("tag", 1).to_bytes())
        self.assertEqual(result.splitlines(), expected)
