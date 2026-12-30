"""Check individual reply contexts at the guest boundary."""

import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

from freenet import ApplicationMessage, UserInputResponse, bincode, wasm
from freenet import embedded, static
from tests.test_delegate_lifecycle import RUN
from tests.test_rust_compat import CRATE


SOURCE = """
def process(data, params, ctx, event):
    context = ctx.event_context()
    processed = ctx.event_processed()
    ctx.reply(b"old" if processed else b"new", context=context)
    if event == b"user":
        return None
    ctx.reply(b"second", data)
    ctx.reply(b"default")
    return b"return"
"""


class ReplyContextTests(unittest.TestCase):
    def test_bad_arguments(self):
        for compile_source in (static.translate, embedded._compile):
            for args in ('data, True', 'data, data, data', 'data, ctx=data'):
                text = SOURCE.replace('b"second", data', args)
                with self.assertRaises(ValueError):
                    compile_source(text, "delegate")

    @unittest.skipUnless(os.getenv("FREENET_TEST_POCKETPY") == "1"
                         and shutil.which("node"), "needs Zig and Node.js")
    def test_wasm(self):
        messages = [
            ApplicationMessage(b"second-id", b"first-id"),
            ApplicationMessage(b"", b"\0\xff", True),
            UserInputResponse(2, b"yes", b"answer-id"),
            ApplicationMessage(bytes(409599)),
            ApplicationMessage(bytes(409600)),
        ]
        self.compare(SOURCE, messages)

    @unittest.skipUnless(os.getenv("FREENET_TEST_POCKETPY") == "1"
                         and shutil.which("node"), "needs Zig and Node.js")
    def test_simple_reply(self):
        self.compare("def process(data, params, ctx): return data", [
            ApplicationMessage(b"echo"),
            ApplicationMessage(b"echo", b"\x00\xff", True),
        ], "echo")

    def compare(self, program, messages, *args):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "Cargo.toml").write_text(CRATE.replace(
                "sdk-compat", "sdk-reply-context"))
            (root / "src").mkdir()
            shutil.copyfile(Path(__file__).with_name("reply_context.rs"),
                            root / "src/main.rs")
            inputs = [bincode._inbound(m) for m in messages]
            expected = [subprocess.check_output(
                ["cargo", "run", "--quiet", *args], input=data, cwd=root)
                for data in inputs]
            source = root / "delegate.py"
            source.write_text(program)
            for backend in ("static", "embedded", "pocketpy"):
                module = root / "guest.wasm"
                module.write_bytes(wasm.build_file(source, backend=backend,
                                                   kind="delegate"))
                for i, data in enumerate(inputs):
                    with self.subTest(backend=backend, case=i):
                        actual = subprocess.check_output(
                            ["node", "-e", RUN, str(module)], input=data)
                        self.assertEqual(len(actual), len(expected[i]))
                        self.assertEqual(actual, expected[i])
