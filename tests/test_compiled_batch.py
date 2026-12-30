"""Call compiled hooks through the pinned Rust update entry point."""

import os
from pathlib import Path
import shutil
from struct import pack
import subprocess
from tempfile import TemporaryDirectory
import unittest

from freenet import embedded, static, wasm
from tests.test_batch import CASES, KEY, RUN, batch


SOURCE = """
from freenet.guest import requires, InvalidUpdate


def validate(state):
    return state != b'invalid'


def update_batch(state, updates, parameters):
    if not updates or updates[0].delta == b'skip':
        return state
    if updates[0].delta == b'fetch':
        for item in updates:
            if item.related_to == parameters and item.state is not None:
                return state + item.state
        return requires(parameters)
    if updates[-1].delta == b'modes':
        other = b'bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb'
        return requires(parameters, other, (other, True), parameters)
    if len(updates) == 1:
        if updates[0].delta == b'bad':
            raise InvalidUpdate("Insufficient balance")
        return updates[0].delta
    for item in updates:
        if item.related_to is None:
            state += b'-'
        else:
            state += b'+' + item.related_to
        if item.state is None:
            state += b'-'
        else:
            state += b'+' + item.state
        if item.delta is None:
            state += b'-'
        else:
            state += b'+' + item.delta
    return state


def summarize(state): return state


def get_delta(state, summary): return state
"""


class CompiledBatchTests(unittest.TestCase):
    def test_bad_hooks(self):
        for compiler in (static.translate, embedded._compile):
            for source in (SOURCE + "def update(a,b,c): return a",
                           SOURCE.replace("item.state", "item.unknown"),
                           SOURCE.replace("requires(parameters)",
                                          "requires()"),
                           SOURCE.replace("in updates:", "in state:")):
                with self.assertRaises(ValueError):
                    compiler(source, "contract")

    @unittest.skipUnless(os.getenv("FREENET_TEST_RUST") == "1" and
                         shutil.which("node"), "needs Rust and Node.js")
    def test_rust_batch(self):
        for backend in ("static", "embedded"):
            with self.subTest(backend=backend), TemporaryDirectory() as tmp:
                file = Path(tmp) / "contract.py"
                file.write_text(SOURCE)
                code = wasm.build_file(file, backend=backend)
                self.assertNotIn(b"blueloveTH", code)
                module = file.with_suffix(".wasm")
                module.write_bytes(code)
                self.check_module(module)

    def check_module(self, module):
        def call(items):
            args = ["node", "-e", RUN, str(module), KEY.hex(), "30",
                    batch(items).hex()]
            return subprocess.check_output(args)

        def state(data):
            return pack("<IBQ", 0, 1, len(data)) + data + bytes(8)

        self.assertEqual(call([]), state(b"0"))
        expected = (b"0-+---+-+s+d+" + KEY + b"+x-+" + KEY + b"-+y+"
                    + KEY + b"++z")
        self.assertEqual(call(CASES), state(expected))
        modes = pack("<IBQ", 0, 0, 2) + KEY + bytes(4)
        self.assertEqual(call([(None, None, b"modes")]),
                         modes + b"b" * 32 + pack("<I", 1))
        self.assertEqual(call([(None, None, b"invalid")])[:4], pack("<I", 1))
        self.assertIn(b"Insufficient balance", call([(None, None, b"bad")]))
        self.assertEqual(call([(None, None, b"")]), state(b""))
        self.assertEqual(call([(None, None, b"fetch"), (KEY, b"x", None)]),
                         state(b"0x"))
