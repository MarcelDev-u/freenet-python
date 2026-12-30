"""Check the delegate ABI for missing and empty results."""

import os
from pathlib import Path
import shutil
from struct import pack
import subprocess
from tempfile import TemporaryDirectory
import unittest

from freenet import bincode, embedded, pocketpy, static, wasm
from tests.test_delegate_lifecycle import RUN


SOURCE = """
def process(data, params, ctx, event):
    if event == b"get":
        return data
    if data == b"secret":
        value = ctx.get_secret(data)
        if value is not None:
            return value
        return b"missing"
    if data == b"size":
        n = ctx.get_secret_len(data)
        if n is None:
            return b"missing"
        return bytes([n])
    state = ctx.get_contract_state(data)
    if state is None:
        ctx.get_contract(data)
        return None
    return state
"""


class OptionalReads(unittest.TestCase):
    def test_source(self):
        for backend in (static, embedded, pocketpy):
            with TemporaryDirectory() as tmp:
                project = backend.create(Path(tmp) / "d", SOURCE, "delegate")
                code = (project / "src/lib.rs").read_text()
                self.assertIn("ctx.get_secret(", code)
        bad = SOURCE.replace("state is None", "params is None")
        for backend in (static, embedded):
            with TemporaryDirectory() as tmp, self.assertRaises(ValueError):
                backend.create(Path(tmp) / "d", bad, "delegate")

    @unittest.skipUnless(os.getenv("FREENET_TEST_POCKETPY") == "1"
                         and shutil.which("node"), "needs Zig and Node.js")
    def test_fallback(self):
        with TemporaryDirectory() as tmp:
            for mode in ("static", "embedded", "pocketpy"):
                with self.subTest(mode=mode):
                    project = wasm.create(Path(tmp) / mode, "delegate",
                                          backend=mode, source=SOURCE)
                    target = project / "guest.wasm"
                    target.write_bytes(wasm.build(project))
                    self.check_reads(target)

    def check_reads(self, target):
        def call(payload, length):
            return subprocess.check_output(
                ["node", "-e", RUN, str(target), str(length)],
                input=bincode._inbound(payload))

        def reply(data):
            return pack("<IQ", 0, 1) + bincode._inbound(
                bincode.ApplicationMessage(data, processed=True))

        key = bytes(32)
        # One outbound GET with the same ID and an empty context.
        expected = pack("<IQI", 0, 1, 3) + key + bytes(9)
        self.assertEqual(call(key, -1), expected)
        self.assertEqual(call(key, 0), reply(b""))
        for msg in (b"secret", b"size"):
            self.assertEqual(call(msg, -1), reply(b"missing"))
        self.assertEqual(call(b"secret", 0), reply(b""))
        self.assertEqual(call(b"size", 0), reply(b"\0"))
