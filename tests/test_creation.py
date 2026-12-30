"""Compare child creation replies with freenet-stdlib in WASM."""

import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

from freenet import bincode, embedded, static, wasm
from tests.test_delegate_lifecycle import RUN


SOURCE = """
from freenet.guest import (SUCCESS, ERR_DEPTH_EXCEEDED, ERR_CREATIONS_EXCEEDED,
                           ERR_INVALID_WASM, ERR_STORE_FAILED)


def process(data, params, ctx):
    if data == b"legacy":
        return ctx.create_delegate(data, params, CIPHER, NONCE)
    code, key = ctx.try_create_delegate(data, params, CIPHER, NONCE)
    if code == SUCCESS:
        return key
    if code == ERR_DEPTH_EXCEEDED:
        return b"depth" + key
    if code == ERR_CREATIONS_EXCEEDED:
        return b"limit" + key
    if code == ERR_INVALID_WASM:
        return b"module" + key
    if code == ERR_STORE_FAILED:
        return b"store" + key
    return bytes([-code])
""".replace("CIPHER", repr(bytes(32))).replace("NONCE", repr(bytes(24)))

RUST = """
use freenet_stdlib::prelude::*;
use freenet_stdlib::prelude::error_codes::*;

struct Child;
#[delegate]
impl DelegateInterface for Child {
    fn process(ctx: &mut DelegateCtx, params: Parameters<'static>,
               _: Option<MessageOrigin>, inbound: InboundDelegateMsg)
        -> Result<Vec<OutboundDelegateMsg>, DelegateError> {
        let InboundDelegateMsg::ApplicationMessage(msg) = inbound else {
            return Ok(vec![]);
        };
        let result = ctx.create_delegate(&msg.payload, params.as_ref(),
                                         &[0; 32], &[0; 24]);
        let payload = match result {
            Ok((key, hash)) => [key, hash].concat(),
            Err(code) if msg.payload == b"legacy" => {
                return Err(DelegateError::Other(
                    format!("create_delegate failed ({code})")));
            }
            Err(ERR_DEPTH_EXCEEDED) => b"depth".to_vec(),
            Err(ERR_CREATIONS_EXCEEDED) => b"limit".to_vec(),
            Err(ERR_INVALID_WASM) => b"module".to_vec(),
            Err(ERR_STORE_FAILED) => b"store".to_vec(),
            Err(code) => vec![(-code) as u8],
        };
        Ok(vec![ApplicationMessage::new(payload).processed(true).into()])
    }
}
"""


class CreationTests(unittest.TestCase):
    def test_mixed_imports(self):
        source = SOURCE.replace("SUCCESS,", "DelegateError, SUCCESS,")
        source = source.replace('return b"depth" + key',
                                'raise DelegateError("too deep")')
        self.assertIn("delegate_reject", static.translate(source, "delegate"))

    def test_assignment(self):
        for backend in (static, embedded):
            with TemporaryDirectory() as tmp:
                project = Path(tmp) / "d"
                for target in ("key", "n, k, v", "n, n"):
                    source = SOURCE.replace("code, key =", target + " =")
                    with self.assertRaises(ValueError):
                        backend.create(project, source, "delegate")

    @unittest.skipUnless(os.getenv("FREENET_TEST_POCKETPY") == "1"
                         and shutil.which("node"), "needs Zig and Node.js")
    def test_results(self):
        def run(module, status, message=b"child"):
            return subprocess.check_output(
                ["node", "-e", RUN, str(module), "", str(status)],
                input=bincode._inbound(message))

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            module = root / "child.wasm"
            rust = wasm.create(root / "rust", "delegate")
            (rust / "src/lib.rs").write_text(RUST)
            module.write_bytes(wasm.build(rust))
            cases = (0, -20, -21, -23, -24, -98)
            expected = {n: run(module, n) for n in cases}
            self.assertEqual(len(set(expected.values())), len(expected))
            errors = {n: run(module, n, b"legacy") for n in (-20, -23)}
            self.assertNotEqual(errors[-20], errors[-23])
            for mode in ("static", "embedded", "pocketpy"):
                project = wasm.create(root / mode, "delegate",
                                      backend=mode, source=SOURCE)
                module.write_bytes(wasm.build(project))
                for status, reply in expected.items():
                    with self.subTest(mode=mode, status=status):
                        self.assertEqual(run(module, status), reply)
                for status, reply in errors.items():
                    self.assertEqual(run(module, status, b"legacy"), reply)
