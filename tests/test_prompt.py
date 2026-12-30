"""Compare both prompt APIs with freenet-stdlib before Core sees the batch."""

import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

from freenet import RequestUserInput, bincode, embedded, static, wasm
from tests.test_delegate_lifecycle import RUN
from tests.test_rust_compat import CRATE


SOURCE = r"""
def process(data, params, ctx, event):
    ctx.ask_json(7, data, b"yes", b"\xff")
    ctx.ask(8, data)
    return None
"""
VALID = (b'{"title":"Approve","amount":42}', b'[1, false, null, {"a": 2}]',
         b'42', b'-1.25', b'false', b'true', b'null', '"żółć"'.encode())
INVALID = (b"{", b"true false", b"NaN", b'"\xff"', b"")


class PromptTests(unittest.TestCase):
    def test_bad_arguments(self):
        for compile_source in (static.translate, embedded._compile):
            for args in ('7', 'b"id", data', '7, 42', '7, data, True'):
                text = SOURCE.replace(r'7, data, b"yes", b"\xff"', args)
                with self.assertRaises(ValueError):
                    compile_source(text, "delegate")

    @unittest.skipUnless(os.getenv("FREENET_TEST_POCKETPY") == "1"
                         and shutil.which("node"), "needs Zig and Node.js")
    def test_wasm(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "Cargo.toml").write_text(CRATE.replace(
                "sdk-compat", "sdk-prompt"))
            (root / "src").mkdir()
            shutil.copyfile(Path(__file__).with_name("prompt.rs"),
                            root / "src/main.rs")
            expected = {}
            for data in VALID + INVALID:
                expected[data] = subprocess.check_output(
                    ["cargo", "run", "--quiet"], input=data, cwd=root)
                result = bincode._Reply(expected[data])
                if data in INVALID:
                    self.assertEqual(result.u32(), 1)
                    continue
                self.assertEqual(result.u32(), 0)
                prompt, text = result.many(result.message)
                self.assertEqual(json.loads(prompt.message), json.loads(data))
                self.assertEqual(prompt.responses, (b"yes", b"\xff"))
                self.assertIsInstance(text, RequestUserInput)
                self.assertEqual(json.loads(text.message), data.decode())

            source = root / "delegate.py"
            source.write_text(SOURCE)
            for backend in ("static", "embedded", "pocketpy"):
                module = root / "guest.wasm"
                module.write_bytes(wasm.build_file(source, backend=backend,
                                                   kind="delegate"))
                for data, frame in expected.items():
                    with self.subTest(backend=backend, prompt=data):
                        actual = subprocess.check_output(
                            ["node", "-e", RUN, str(module)],
                            input=bincode._inbound(data))
                        self.assertEqual(actual, frame)
