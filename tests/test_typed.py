"""Test typed updates with the same model on the client and the node."""

import unittest

from freenet.guest import Update, pack, requires
from freenet.typed import Codec, Contract, Field


SOURCE = """
from freenet.typed import Codec, Contract, Field


def encode(number):
    return bytes([number])


def decode(data):
    if len(data) != 1:
        raise ValueError("Supply one byte")
    return data[0]


number = Codec(encode, decode)


class Maximum:
    def validate(self, value, ctx):
        return value <= ctx.parameters

    def merge(self, value, changes, ctx):
        for change in changes:
            if change.has_state:
                value = max(value, change.state)
            if change.has_delta:
                value = max(value, change.delta)
        return value

    def summarize(self, value, ctx):
        return value

    def delta(self, value, known, ctx):
        return value if known is None or value > known else 0


field = Field(Maximum(), number)
model = Contract({"a": field, "b": field}, parameters=number)


def validate(state, params):
    return model.validate(state, params)


def update_batch(state, updates, params):
    return model.update_batch(state, updates, params)


def summarize(state, params):
    return model.summarize(state, params)


def get_delta(state, summary, params):
    return model.get_delta(state, summary, params)
"""


class TypedTests(unittest.TestCase):
    def test_batch(self):
        scope = {}
        exec(SOURCE, scope)
        model = scope["model"]
        old = model.state.encode({"a": 1, "b": 3})
        new = model.state.encode({"a": 5, "b": 1})
        delta = model.delta.encode({"a": 2, "b": 7})
        params = bytes([8])
        change = Update(state=new, delta=delta)
        merged = model.update_batch(old, [change], params)
        self.assertEqual(model.state.decode(merged), {"a": 5, "b": 7})
        self.assertFalse(model.validate(merged, bytes([6])))
        self.assertFalse(model.validate(old[:-1], params))
        self.assertEqual(model.summarize(merged, params), merged)
        self.assertEqual(model.get_delta(merged, old, params), merged)

    def test_dependencies(self):
        key = bytes(32)

        class Part:
            def merge(self, value, changes, context):
                if not changes:
                    return requires(key)
                return changes[0].state + context.record["peer"]

        text = Codec(str.encode, bytes.decode)
        part = Field(Part(), text)
        fields = {"name": part, "peer": part}
        app = Contract(fields, related={key: (text, text)},
                       strict_related=True)
        state = pack(b"a", b"b")
        self.assertEqual(app.update_batch(state, []).requests, ((key, False),))
        change = Update(key, state=b"alice")
        result = app.update_batch(state, [change])
        self.assertEqual(result, pack(b"aliceb", b"aliceb"))
        with self.assertRaises(ValueError):
            app.update_batch(state, [Update(bytes([1]) * 32, delta=b"")])

    def test_formats(self):
        class Text:
            def summarize(self, value, ctx):
                return len(value)

            def delta(self, value, known, ctx):
                return value[known:].encode()

        part = Field(Text(), state=Codec(str.encode, bytes.decode),
                     summary=Codec(lambda n: bytes([n]), lambda b: b[0]),
                     delta=Codec(bytes, bytes))
        app = Contract({"text": part})
        old = app.state.encode({"text": "ab"})
        new = app.state.encode({"text": "abcdef"})
        summary = app.summarize(old)
        self.assertEqual(summary, pack(b"\x02"))
        self.assertEqual(app.get_delta(new, summary), pack(b"cdef"))

    def test_combine_requests(self):
        first, second = bytes(32), bytes(range(32))

        class Part:
            def merge(self, value, changes, context):
                if value == b"a":
                    return requires(first)
                return requires(second, (first, True))

        part = Field(Part())
        app = Contract({"a": part, "b": part})
        retry = app.update_batch(pack(b"a", b"b"), [])
        self.assertEqual(retry.requests, ((first, True), (second, False)))
