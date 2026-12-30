"""Compare native chunk ordering and duplicate handling with Rust."""

from itertools import permutations
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest

from freenet.streaming import _Inbox
from freenet.wire import ProtocolError
from tests.test_streaming import chunk


CRATE = """
[package]
name = "sdk-chunks"
version = "0.1.0"
edition = "2021"
[dependencies]
freenet-stdlib = { version = "=0.12.4", features = ["net"] }
"""

REFERENCE = """
use freenet_stdlib::client_api::streaming::ReassemblyBuffer;
fn main() {
    for indices in std::env::args().skip(1) {
        let mut buf = ReassemblyBuffer::new();
        for digit in indices.bytes() {
            let i = digit - b'0';
            match buf.receive_chunk(1, i.into(), 3, vec![digit; 3].into()) {
                Ok(Some(data)) => {
                    println!("{}", String::from_utf8(data).unwrap());
                }
                Ok(None) => (),
                Err(_) => { println!("error"); break; }
            }
        }
    }
}
"""


class ReassemblyTests(unittest.TestCase):
    @unittest.skipUnless(os.getenv("FREENET_TEST_RUST"), "needs Rust")
    def test_orders(self):
        cases = ["".join(order) for order in permutations("012")]
        cases.extend(["00", "22", "121", "3"])
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "Cargo.toml").write_text(CRATE)
            (root / "src").mkdir()
            (root / "src/main.rs").write_text(REFERENCE)
            output = subprocess.check_output(
                ["cargo", "run", "--quiet", "--", *cases], cwd=root)
        actual = []
        for order in cases:
            inbox = _Inbox(9)
            try:
                for digit in order:
                    inbox.push(chunk(int(digit), digit.encode() * 3))
            except ProtocolError:
                actual.append(b"error")
            else:
                reply = inbox.waiting.popleft()
                self.assertTrue(reply.complete)
                actual.append(b"".join(reply.parts))
        self.assertEqual(actual, output.splitlines())
