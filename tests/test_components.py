"""Check the component wire format and the four guest hooks."""

import unittest

from freenet.guest import compose, pack, unpack


CONTRACT = """
from freenet.guest import compose


class Count:
    def validate(self, state):
        if len(state) > 255:
            return False
        for item in state:
            if item != 120:
                return False
        return True

    def update(self, state, data, delta):
        if delta:
            if data[:1] != b"+":
                raise ValueError("Invalid count delta")
            data = data[1:]
        if len(data) > len(state):
            return data
        return state

    def summarize(self, state):
        return bytes([len(state)])

    def get_delta(self, state, summary):
        if summary and summary[0] >= len(state):
            return b""
        return b"+" + state


class Maximum:
    def validate(self, state):
        return len(state) == 1

    def update(self, state, data, delta):
        return bytes([max(state[0], data[0])])

    def summarize(self, state):
        return state

    def get_delta(self, state, summary):
        return b"" if summary == state else state


record = compose(Count(), Maximum())


def validate(state):
    return record.validate(state)


def update(state, data, delta):
    return record.update(state, data, delta)


def summarize(state):
    return record.summarize(state)


def get_delta(state, summary):
    return record.get_delta(state, summary)
"""


class Components(unittest.TestCase):
    def setUp(self):
        scope = {}
        exec(CONTRACT, scope)
        self.model = scope["record"]
        self.old = pack(b"", b"A")
        self.new = pack(b"xxxxxx", b"A")

    def test_wire(self):
        self.assertEqual(self.old, bytes(4) + b"\x01\0\0\0A")
        fields = (b"", b"x" * 300, bytes(65536))
        self.assertEqual(unpack(pack(*fields)), fields)
        with self.assertRaises(TypeError):
            pack("text")
        with self.assertRaises(ValueError):
            compose()
        with self.assertRaises(TypeError):
            compose(object())

    def test_invalid_state(self):
        for state in (b"", self.old[:-1], self.old + b"\0",
                      self.old + bytes(4), b"\xff" * 4, pack(b"", b"")):
            with self.subTest(state=state):
                self.assertFalse(self.model.validate(state))
                with self.assertRaises(ValueError):
                    self.model.update(self.old, state, False)
        with self.assertRaises(ValueError):
            self.model.update(self.old, pack(b""), True)
        with self.assertRaises(ValueError):
            self.model.get_delta(self.old, pack(b""))

    def test_invalid_merge(self):
        with self.assertRaises(ValueError):
            self.model.update(self.old, pack(b"+invalid", b""), True)
        with self.assertRaises(ValueError):
            self.model.update(self.old, pack(b"x", b""), True)

    def test_delta(self):
        self.assertTrue(self.model.validate(self.old))
        self.assertEqual(self.model.summarize(self.old), pack(b"\x00", b"A"))
        summary = self.model.summarize(self.old)
        self.assertEqual(self.model.get_delta(self.old, summary), b"")
        delta = self.model.get_delta(self.new, summary)
        self.assertEqual(delta, pack(b"+xxxxxx", b""))
        self.assertEqual(self.model.update(self.old, delta, True), self.new)
        self.assertEqual(self.model.update(self.new, b"", True), self.new)
        self.assertEqual(self.model.get_delta(self.new, b""),
                         pack(b"+xxxxxx", b"A"))

    def test_nested(self):
        model = compose(*([self.model] * 12))
        state = pack(*([self.old] * 12))
        full = pack(*([self.new] * 12))
        self.assertTrue(model.validate(state))
        delta = model.get_delta(full, model.summarize(state))
        self.assertEqual(model.update(state, delta, True), full)
        self.assertEqual(model.update(state, full, False), full)
