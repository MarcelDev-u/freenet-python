"""Test typed dependency requests on the client and in the guest."""

import os
from pathlib import Path
import shutil
import struct
import subprocess
from tempfile import TemporaryDirectory
import unittest

from freenet import pocketpy, wasm
from freenet.guest import _run_validation, pack, requires
from freenet.typed import Contract, Field
from tests.test_batch import runner

SOURCE = """
from freenet.guest import requires
from freenet.typed import Codec, Contract, Field, RAW


def limit(data):
    if len(data) != 1:
        raise ValueError("Supply one byte")
    return data[0]


class Gate:
    def validate(self, value, ctx):
        if len(value) != 1:
            return False
        key = ctx.parameters
        if key not in ctx.related:
            return requires(key)
        return value[0] <= ctx.related[key]


def validate(state, params, related):
    codecs = {params: (Codec(bytes, limit), RAW)}
    model = Contract({"value": Field(Gate())}, related=codecs)
    return model.validate(state, params, related)


def update_batch(state, updates):
    return updates[0].state


def summarize(state): return state

def get_delta(state, summary): return state
"""


class ValidationTests(unittest.TestCase):
    def test_combine(self):
        class Needs:
            def validate(self, value, ctx):
                if value == b"bad":
                    return False
                return requires(value)

        field = Field(Needs())
        model = Contract({"a": field, "b": field, "c": field})
        a, b = bytes(32), bytes(range(32))
        result = model.validate(pack(a, b, a))
        self.assertEqual(result.requests, ((a, False), (b, False)))
        self.assertFalse(model.validate(pack(a, b, b"bad")))
        self.assertFalse(model.validate(pack(a, b, a), related={a: b""}))

    def test_decoded(self):
        scope = {}
        exec(SOURCE, scope)
        validate = scope["validate"]
        key = bytes(32)
        state = pack(b"a")
        result = validate(state, key, {key: None})
        self.assertEqual(result.requests, ((key, False),))
        self.assertTrue(validate(state, key, {key: b"b"}))
        self.assertFalse(validate(state, key, {key: b"A"}))
        self.assertFalse(validate(state, key, {key: b""}))
        self.assertFalse(validate(state, key, {key: 1}))

    def test_bad_map(self):
        def valid(state, params, related):
            return True

        count = struct.pack("<Q", 1)
        for data in (b"", bytes(9), count, count + bytes(32) + b"\x02",
                     count + bytes(32) + b"\x01" + count):
            with self.assertRaises(ValueError):
                _run_validation(valid, b"", data, b"")

    def test_choose_one_interface(self):
        with self.assertRaisesRegex(ValueError, "one related"):
            pocketpy.translate(SOURCE + "\ndef related_keys(s): return s",
                               "contract")

    @unittest.skipUnless(os.getenv("FREENET_TEST_POCKETPY") and
                         shutil.which("node"), "needs Zig and Node.js")
    def test_entry(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "contract.py"
            path.write_text(SOURCE)
            target = path.with_suffix(".wasm")
            target.write_bytes(wasm.build_file(path, backend="auto"))
            key = bytes(range(32))
            state = pack(b"a")

            def call(data):
                args = ["node", "-e", runner("validate_state", 0),
                        str(target), key.hex(), state.hex(), data.hex()]
                return subprocess.check_output(args)

            request = struct.pack("<IIQ", 0, 2, 1) + key
            self.assertEqual(call(bytes(8)), request)
            pair = struct.pack("<Q", 1) + key
            self.assertEqual(call(pair + b"\0"), request)
            prefix = pair + struct.pack("<BQ", 1, 1)
            self.assertEqual(call(prefix + b"b"), bytes(8))
            self.assertEqual(call(prefix + b"A"), struct.pack("<II", 0, 1))
