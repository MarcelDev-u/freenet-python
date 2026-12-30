"""Test typed state requests with Rust 0.12.4 WASM exports."""

import os
from pathlib import Path
import shutil
from struct import pack
import subprocess
from tempfile import TemporaryDirectory
import unittest

from freenet.guest import Update, pack as record
from tests.test_batch import batch, runner
from freenet import wasm


SOURCE = """
from freenet.typed import Contract, Field, RAW
from freenet.guest import requires


class Part:
    def validate(self, value, ctx):
        key = ctx.parameters
        status = ctx.status(key)
        if status == "not_requested":
            if value == b"b":
                return False
            return requires(key)
        if status == "pending":
            return True
        if status == "not_found":
            return False
        return status == "found" and ctx.related[key] == b""

    def merge(self, value, changes, ctx):
        key = ctx.parameters
        if ctx.status(key) == "not_requested":
            return requires(key)
        if ctx.status(key) == "pending":
            return requires(key, subscribe=True)
        return ctx.related[key] + changes[0].delta


part = Field(Part())
fields = {"a": part, "b": part}
registered = b"12345678901234567890123456789012"
model = Contract(fields, related={registered: (RAW, RAW)})


def validate(state, params, related):
    return model.validate(state, params, related)


def update_batch(state, updates, params):
    return model.update_batch(state, updates, params)


def summarize(state): return state

def get_delta(state, summary): return state
"""


KEY = bytes(range(32))
STATE = record(b"a", b"b")


class StatusTests(unittest.TestCase):
    def test_partial_registration(self):
        scope = {}
        exec(SOURCE, scope)
        model = scope["model"]
        self.assertFalse(model.validate(STATE, KEY, {KEY: None}))
        self.assertTrue(model.validate(STATE, KEY, {KEY: b""}))
        self.assertEqual(model.validate(STATE, KEY).requests, ((KEY, False),))
        self.assertEqual(model.update_batch(STATE, [], KEY).requests,
                         ((KEY, True),))
        changes = [Update(KEY, b"old", b"d"), Update(KEY, b"new")]
        self.assertEqual(model.update_batch(STATE, changes, KEY),
                         record(b"newd", b"newd"))

    @unittest.skipUnless(os.getenv("FREENET_TEST_POCKETPY") and
                         shutil.which("node"), "needs Zig and Node.js")
    def test_wasm(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "contract.py"
            path.write_text(SOURCE)
            target = path.with_suffix(".wasm")
            target.write_bytes(wasm.build_file(path, backend="pocketpy"))

            def call(name, kind, data):
                cmd = ["node", "-e", runner(name, kind), str(target),
                       KEY.hex(), STATE.hex(), data.hex()]
                return subprocess.check_output(cmd)

            pair = pack("<Q", 1) + KEY
            self.assertEqual(call("validate_state", 0, bytes(8)),
                             pack("<II", 0, 2) + pair)
            self.assertEqual(call("validate_state", 0, pair + b"\0"),
                             pack("<II", 0, 1))
            found = pair + b"\1" + bytes(8)
            self.assertEqual(call("validate_state", 0, found),
                             bytes(8))
            self.assertEqual(call("update_state", 2, batch([])),
                             pack("<IBQ", 0, 0, 1) + KEY + pack("<I", 1))
            result = record(b"sd", b"sd")
            data = batch([(KEY, b"s", b"d")])
            self.assertEqual(call("update_state", 2, data),
                             pack("<IBQ", 0, 1, len(result)) + result
                             + bytes(8))
