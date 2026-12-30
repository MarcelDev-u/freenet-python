"""Compare bounded context reads with the Rust delegate ABI."""

import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

from freenet import ApplicationMessage, bincode, embedded, static, wasm
from tests.test_delegate_lifecycle import RUN


SOURCE = """
def process(data, params, ctx):
    if data == b"invalid":
        return ctx.read_prefix(-1)
    return ctx.read_prefix(data[0])
"""

BUFFER = """
def process(data, params, ctx):
    out = [88, 88, 88, 88]
    n = ctx.read_into(out)
    return bytes([n]) + bytes(out)
"""

RUST = """
use freenet_stdlib::prelude::*;

struct Prefix;
#[delegate]
impl DelegateInterface for Prefix {
    fn process(ctx: &mut DelegateCtx, _: Parameters<'static>,
               _: Option<MessageOrigin>, inbound: InboundDelegateMsg)
        -> Result<Vec<OutboundDelegateMsg>, DelegateError> {
        let InboundDelegateMsg::ApplicationMessage(msg) = inbound else {
            return Ok(vec![]);
        };
        let mut buf = vec![0; msg.payload[0] as usize];
        let count = ctx.read_into(&mut buf);
        buf.truncate(count);
        Ok(vec![ApplicationMessage::new(buf).processed(true).into()])
    }
}
"""


def read(module, size, limit):
    env = dict(os.environ, TEST_CONTEXT_SIZE=str(size),
               TEST_CONTEXT_LIMIT=str(limit))
    return subprocess.check_output(
        ["node", "-e", RUN, str(module)], env=env,
        input=bincode._inbound(bytes([limit])))


class PrefixTests(unittest.TestCase):
    def test_limit_type(self):
        for backend in (static, embedded):
            with TemporaryDirectory() as tmp, self.assertRaises(ValueError):
                bad = SOURCE.replace("data[0]", "data")
                backend.create(Path(tmp) / "d", bad, "delegate")

    @unittest.skipUnless(os.getenv("FREENET_TEST_POCKETPY") == "1"
                         and shutil.which("node"), "needs Zig and Node.js")
    def test_prefix(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            module = root / "guest.wasm"
            rust = wasm.create(root / "rust", "delegate")
            (rust / "src/lib.rs").write_text(RUST)
            module.write_bytes(wasm.build(rust))
            cases = [(409599, 7), (0, 9), (3, 10), (200, 0), (-9, 8)]
            expected = [read(module, size, n) for size, n in cases]
            for mode in ("static", "embedded", "pocketpy"):
                project = wasm.create(root / mode, "delegate",
                                      backend=mode, source=SOURCE)
                module.write_bytes(wasm.build(project))
                bad = subprocess.check_output(
                    ["node", "-e", RUN, str(module)],
                    input=bincode._inbound(b"invalid"))
                self.assertEqual(bincode._Reply(bad).u32(), 1)
                for (size, n), reply in zip(cases, expected):
                    with self.subTest(mode=mode, size=size, limit=n):
                        self.assertEqual(read(module, size, n), reply)
            project = wasm.create(root / "list", "delegate",
                                  backend="pocketpy", source=BUFFER)
            module.write_bytes(wasm.build(project))
            for size, data in [(2, b"\x02\0\1XX"), (409599, b"\4\0\1\2\3")]:
                result = bincode._Reply(read(module, size, 4))
                self.assertEqual(result.u32(), 0)
                message, = result.many(result.message)
                self.assertEqual(message, ApplicationMessage(
                    data, processed=True))
