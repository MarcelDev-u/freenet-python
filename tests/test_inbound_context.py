"""Reject an invalid context before the delegate can call the host."""

import os
from pathlib import Path
import shutil
from struct import pack
import subprocess
from tempfile import TemporaryDirectory
import unittest

from freenet import ApplicationMessage, bincode, wasm
from tests.test_delegate_lifecycle import RUN


SOURCE = """
def process(data, params, ctx):
    if data == b"write":
        ctx.write(data)
        return data
    return data
"""


@unittest.skipUnless(os.getenv("FREENET_TEST_POCKETPY") == "1"
                     and shutil.which("node"), "needs Zig and Node.js")
class ContextTests(unittest.TestCase):
    def test_limit(self):
        with TemporaryDirectory() as tmp:
            source = Path(tmp) / "delegate.py"
            target = source.with_suffix(".wasm")
            for backend in ("static", "embedded", "pocketpy"):
                for event in ("", ", event"):
                    text = SOURCE.replace("ctx):", "ctx" + event + "):")
                    source.write_text(text)
                    target.write_bytes(wasm.build_file(
                        source, kind="delegate", backend=backend))
                    with self.subTest(backend=backend, event=event):
                        self.check_guest(target, bool(event))

    def check_guest(self, target, callback):
        # The runner throws on any host call, including ctx.write.
        def run(raw):
            return subprocess.check_output(
                ["node", "-e", RUN, str(target)], input=raw)

        msg = ApplicationMessage(b"read", bytes(409599))
        result = bincode._Reply(run(bincode._inbound(msg)))
        self.assertEqual(result.u32(), 0)
        reply, = result.many(result.message)
        self.assertEqual(reply.context, b"" if callback else msg.context)

        error = b"Invalid context length"
        expected = pack("<IIQ", 1, 0, len(error)) + error
        for size in (409600, 409601):
            raw = (pack("<IQ", 0, 5) + b"write" + pack("<Q", size)
                   + bytes(size) + b"\0")
            self.assertEqual(run(raw), expected)
