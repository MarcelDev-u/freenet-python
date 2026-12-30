"""Call the four Rust exports with one contract and one state."""

import os
from pathlib import Path
import shutil
from struct import pack
import subprocess
from tempfile import TemporaryDirectory
import unittest

from freenet import wasm
from tests.test_batch import batch, runner


SOURCE = """
def validate(state, params, related):
    return related.get(params) == b'yes'


def update_batch(state, updates):
    return state + updates[0].state


def summarize(state): return state

def get_delta(state, summary): return state + summary
"""


@unittest.skipUnless(os.getenv("FREENET_TEST_POCKETPY") and
                     shutil.which("node"), "needs Zig and Node.js")
class HookTests(unittest.TestCase):
    def test_related(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "contract.py"
            path.write_text(SOURCE)
            target = path.with_suffix(".wasm")
            target.write_bytes(wasm.build_file(path, backend="pocketpy"))
            key = bytes(range(32))

            def call(name, kind, *args):
                cmd = ["node", "-e", runner(name, kind), str(target),
                       key.hex(), "41"]
                return subprocess.check_output(cmd + [v.hex() for v in args])

            pair = pack("<Q", 1) + key + pack("<BQ", 1, 3)
            invalid = pack("<II", 0, 1)
            self.assertEqual(call("validate_state", 0, bytes(8)), invalid)
            self.assertEqual(call("validate_state", 0, pair + b"bad"), invalid)
            self.assertEqual(call("validate_state", 0, pair + b"yes"),
                             bytes(8))
            self.assertEqual(call("summarize_state", 3), pack("<IQ", 0, 1)
                             + b"A")
            self.assertEqual(call("get_state_delta", 4, b"B"),
                             pack("<IQ", 0, 2) + b"AB")
            updates = batch([(key, b"yes", None)])
            self.assertEqual(call("update_state", 2, updates),
                             pack("<IBQ", 0, 1, 4) + b"Ayes" + bytes(8))
