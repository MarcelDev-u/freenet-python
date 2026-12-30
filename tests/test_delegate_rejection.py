"""Compare the delegate result bytes with freenet-stdlib."""

import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest

from freenet import bincode, wasm
from tests.test_delegate_lifecycle import RUN


SOURCE = """
from freenet.guest import DelegateDeser, DelegateError


def process(data, params, ctx, event):
    if data == b"x":
        raise DelegateDeser("bad profile")
    raise DelegateError(data.decode())
"""

REFERENCE = """
use freenet_stdlib::prelude::*;
fn main() {
    for err in [DelegateError::Deser("bad profile".into()),
                DelegateError::Other("żółć".into()),
                DelegateError::Other("Invalid input".into())] {
        let result: Result<Vec<OutboundDelegateMsg>, _> = Err(err);
        for b in bincode::serialize(&result).unwrap() {
            print!("{b:02x}");
        }
        println!();
    }
}
"""


def reference(root):
    (root / "Cargo.toml").write_text("""
[package]
name = "delegate_rejection"
version = "0.1.0"
edition = "2021"
[dependencies]
freenet-stdlib = "=0.12.4"
bincode = "1"
""")
    (root / "src").mkdir()
    (root / "src/main.rs").write_text(REFERENCE)
    raw = subprocess.check_output(["cargo", "run", "--quiet"], cwd=root)
    return list(map(bytes.fromhex, raw.decode().splitlines()))


class DelegateRejectionTests(unittest.TestCase):
    @unittest.skipUnless(os.getenv("FREENET_TEST_POCKETPY"), "needs Zig")
    def test_errors(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            expected = reference(root)
            for backend in ("static", "embedded", "pocketpy"):
                source = SOURCE
                if backend != "pocketpy":
                    source = source.replace("data.decode()", "data")
                for count in (1, 4):
                    with self.subTest(backend=backend, args=count):
                        code = source
                        if count == 1:
                            code = code.replace(", params, ctx, event", "")
                        project = wasm.create(root / (backend + str(count)),
                                              "delegate", backend=backend,
                                              source=code)
                        target = project / "guest.wasm"
                        target.write_bytes(wasm.build(project))
                        for data, want in zip((b"x", "żółć".encode(), b"\xff"),
                                              expected):
                            actual = subprocess.check_output(
                                ["node", "-e", RUN, str(target)],
                                input=bincode._inbound(data))
                            self.assertEqual(actual, want)
