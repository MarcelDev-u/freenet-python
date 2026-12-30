"""Compare UpdateData operations across the authoring backends."""

import os
from pathlib import Path
import shutil
from struct import pack
import subprocess
from tempfile import TemporaryDirectory
import unittest

from freenet import wasm
from freenet.guest import InvalidUpdate, Update
from tests.test_batch import CASES, RUN, batch


SOURCE = """
def validate(state):
    return True

def update_batch(state, updates):
    if state == b'd':
        return updates[-1].unwrap_delta()
    for item in updates:
        state += bytes([item.size()])
    return state + bytes([updates[0].size()])

def summarize(state): return state

def get_delta(state, summary): return state
"""

ITEMS = CASES + [(None, None, b"abc")]


class UpdateTests(unittest.TestCase):
    def test_sizes(self):
        sizes = [Update(*data).size() for data in ITEMS]
        self.assertEqual(sizes, [0, 0, 2, 33, 33, 33, 3])

    def test_delta(self):
        for data in ITEMS:
            value = Update(*data)
            if value.state is None and value.related_to is None:
                self.assertEqual(value.unwrap_delta(), value.delta)
            else:
                with self.assertRaises(InvalidUpdate):
                    value.unwrap_delta()

    @unittest.skipUnless(os.getenv("FREENET_TEST_POCKETPY") and
                         shutil.which("node"), "needs Zig and Node.js")
    def test_guest(self):
        with TemporaryDirectory() as tmp:
            file = Path(tmp) / "contract.py"
            file.write_text(SOURCE)
            module = file.with_suffix(".wasm")

            def call(state, items):
                return subprocess.check_output(
                    ["node", "-e", RUN, str(module), "", state.hex(),
                     batch(items).hex()])

            def valid(state):
                return pack("<IBQ", 0, 1, len(state)) + state + bytes(8)

            for backend in ("static", "embedded", "pocketpy"):
                module.write_bytes(wasm.build_file(file, backend=backend))
                sizes = bytes(Update(*data).size() for data in ITEMS)
                self.assertEqual(call(b"", ITEMS), valid(sizes + b"\0"))
                for item in ITEMS:
                    with self.subTest(backend=backend, item=item):
                        try:
                            result = valid(Update(*item).unwrap_delta())
                        except InvalidUpdate:
                            result = pack("<II", 1, 1)
                        self.assertEqual(call(b"d", [item]), result)
