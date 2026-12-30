"""Test composition over a variable number of child states."""

import os
from pathlib import Path
import shutil
from struct import pack
import subprocess
from tempfile import TemporaryDirectory
import unittest

from freenet.guest import InvalidDelta, Update, requires
from freenet.typed import Change, Codec, RAW, Vector
from tests.test_batch import batch, runner
from tests.test_guest_serde import build


SOURCE = """
from freenet import BincodeEncoder
from freenet.serde import U8
from freenet.typed import Contract, Field, Vector


class Counter:
    def validate(self, value, ctx):
        return value <= 100

    def merge(self, value, changes, ctx):
        for change in changes:
            if change.has_state:
                value += change.state
            if change.has_delta:
                value += change.delta
        return value

    def summarize(self, value, ctx):
        return value

    def delta(self, value, known, ctx):
        return max(0, value - known)


def add(a, b):
    return a + b


def zero():
    return 0


component = Vector(Counter(), zero, add, add)
number = BincodeEncoder(U8)
field = Field(component, BincodeEncoder(list[U8]), number, number)
model = Contract({"items": field})


def validate(state, params, related):
    return model.validate(state, params, related)


def update_batch(state, updates, params):
    return model.update_batch(state, updates, params)


def summarize(state, params):
    return model.summarize(state, params)


def get_delta(state, summary, params):
    return model.get_delta(state, summary, params)
"""


class VectorTests(unittest.TestCase):
    def setUp(self):
        scope = {}
        exec(SOURCE, scope)
        self.model = scope["model"]
        self.vector = scope["component"]

    def test_project(self):
        nullable = Codec(bytes, lambda data: None)
        original = Change(None, b"", None, nullable, RAW)
        child = original.project(lambda x: x, lambda x: 42)
        self.assertTrue(child.has_state)
        self.assertIsNone(child.state)
        self.assertFalse(child.has_delta)
        self.assertIsNone(child.delta)

    def test_stop(self):
        class Wait:
            def validate(self, value, ctx):
                return requires(bytes(32))

            def merge(self, value, changes, ctx):
                return requires(bytes(32))

        vector = Vector(Wait(), list, max, max)
        expected = ((bytes(32), False),)
        self.assertEqual(vector.validate([1], None).requests, expected)
        self.assertEqual(vector.merge([1], (), None).requests, expected)
        self.assertTrue(vector.validate([], None))
        self.assertEqual(vector.summarize([], None), [])
        with self.assertRaises(InvalidDelta):
            vector.delta([], 0, None)

    def test_projection(self):
        model = self.model
        original = model.state.encode({"items": [2, 4]})
        incoming = model.state.encode({"items": [3, 99]})
        delta = model.delta.encode({"items": 1})
        new = model.update_batch(original, [
            Update(state=incoming, delta=delta), Update(delta=delta)])
        self.assertEqual(model.state.decode(new), {"items": [7, 9]})
        self.assertFalse(model.validate(model.state.encode({"items": [101]})))
        self.assertEqual(model.summary.decode(model.summarize(new)),
                         {"items": 16})
        self.assertEqual(model.delta.decode(model.get_delta(new, delta)),
                         {"items": 14})
        empty = model.state.encode({"items": []})
        with self.assertRaises(ValueError):
            model.update_batch(original, [Update(state=empty)])

    @unittest.skipUnless(os.getenv("FREENET_TEST_POCKETPY") and
                         shutil.which("node"), "needs Zig and Node.js")
    def test_guest(self):
        state = self.model.state.encode({"items": [2, 4]})
        delta = self.model.delta.encode({"items": 1})
        with TemporaryDirectory() as tmp:
            module = build(Path(tmp), SOURCE, "contract")
            result = subprocess.check_output(
                ["node", "-e", runner("update_state", 2), module, "",
                 state.hex(), batch([(None, state, delta)]).hex()])
        new = self.model.state.encode({"items": [5, 7]})
        self.assertEqual(result, pack("<IBQ", 0, 1, len(new)) + new + bytes(8))
