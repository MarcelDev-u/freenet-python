"""Check the guest key list against the Rust host format."""

import os
from pathlib import Path
from struct import pack
import subprocess
from tempfile import TemporaryDirectory
import unittest

from freenet import bincode, wasm
from freenet.guest import decode_secret_key_list, encode_secret_key_list
from tests.test_delegate_lifecycle import RUN


SOURCE = """
from freenet.guest import decode_secret_key_list, encode_secret_key_list


def process(data):
    keys = []
    for key in decode_secret_key_list(data):
        keys.append(key)
    return encode_secret_key_list(keys)
"""

REFERENCE = """
use freenet_stdlib::prelude::*;
use std::io::{Read, Write};

fn main() {
    let mut raw = Vec::new();
    std::io::stdin().read_to_end(&mut raw).unwrap();
    let keys = decode_secret_key_list(&raw);
    let data = encode_secret_key_list(keys.iter().map(Vec::as_slice));
    std::io::stdout().write_all(&data).unwrap();
}
"""


class SecretKeyTests(unittest.TestCase):
    def test_partial(self):
        for keys in ([], [b""], [b"\x00\xff", bytes(range(256)), b"a"]):
            raw = encode_secret_key_list(iter(keys))
            for tail in (b"", b"\x01", bytes([255]) * 4, b"\2\0\0\0a"):
                self.assertEqual(decode_secret_key_list(raw + tail), keys)
        with self.assertRaises(TypeError):
            encode_secret_key_list(["abc"])
        with self.assertRaises(TypeError):
            decode_secret_key_list("abc")

    @unittest.skipUnless(os.getenv("FREENET_TEST_POCKETPY"), "needs Zig")
    def test_guest(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "Cargo.toml").write_text("""
[package]
name = "secret_list"
version = "0.1.0"
edition = "2021"
[dependencies]
freenet-stdlib = "=0.12.4"
""")
            (root / "src").mkdir()
            (root / "src/main.rs").write_text(REFERENCE)
            path = root / "delegate.py"
            path.write_text(SOURCE)
            target = root / "delegate.wasm"
            target.write_bytes(wasm.build_file(
                path, kind="delegate", backend="pocketpy"))
            data = encode_secret_key_list([b"", b"\x00\xff", b"alpha"])
            for raw in (b"", data, data[:-1], data + b"\x01", b"\xff" * 4):
                expected = subprocess.check_output(
                    ["cargo", "run", "--quiet"], cwd=root, input=raw)
                reply = bincode.ApplicationMessage(expected, processed=True)
                actual = subprocess.check_output(
                    ["node", "-e", RUN, str(target)],
                    input=bincode._inbound(raw))
                self.assertEqual(actual, pack("<IQ", 0, 1)
                                 + bincode._inbound(reply))
