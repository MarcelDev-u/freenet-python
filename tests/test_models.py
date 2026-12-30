"""Test the wire layout and the generated merge rules."""

from dataclasses import dataclass
import unittest

from freenet import embedded, static
from freenet.models import Component, Model


@dataclass(frozen=True)
class Score:
    best: int
    time: int
    badges: bytes
    available: int


class Models(unittest.TestCase):
    def setUp(self):
        self.model = Model(Score, time=Component(2, "min"),
                           best=Component(2), badges=Component(2, "union"),
                           available=Component(1, "intersection"))
        self.left = Score(255, 400, b"\x01\x80", 5)
        self.right = Score(256, 200, b"\x02\x40", 3)

    def test_wire_order(self):
        codec = self.model.codec
        data = codec.encode(self.left)
        self.assertEqual(data, bytes.fromhex("00ff0190018005"))
        self.assertEqual(codec.decode(data), self.left)
        with self.assertRaises(ValueError):
            codec.decode(data[:-1])
        with self.assertRaises(ValueError):
            codec.encode(Score(1, 0, b"", 3))
        with self.assertRaises(OverflowError):
            codec.encode(Score(-1, 0, b"ab", 3))
        with self.assertRaises(TypeError):
            codec.encode(Score(True, 0, b"ab", 3))

    def test_merge(self):
        source = self.model.source()
        static.translate(source)
        embedded._compile(source, "contract")
        hooks = {}
        exec(source, hooks)
        update = hooks["update"]
        a, b = map(self.model.encode, (self.left, self.right))
        both = update(a, b, False)
        self.assertEqual(self.model.decode(both),
                         Score(256, 200, b"\x03\xc0", 1))
        self.assertEqual(update(b, a, True), both)
        self.assertEqual(update(a, a, True), a)
        self.assertFalse(hooks["validate"](update(a, b + b, True)))
        self.assertEqual(hooks["get_delta"](a, a), b"")
        self.assertEqual(hooks["get_delta"](a, b), a)

    def test_invalid_layout(self):
        with self.assertRaises(ValueError):
            Model(Score, best=Component(2))
        with self.assertRaises(ValueError):
            Component(0)
        with self.assertRaises(ValueError):
            Component(1, "sum")

    def test_maximum_layout(self):
        from dataclasses import make_dataclass
        fields = [(f"a{i}", int) for i in range(8)]
        record = make_dataclass("Large", fields)
        for rule in ("union", "max"):
            layout = {key: Component(21 if key == "a0" else 1, rule)
                      for key, _ in fields}
            source = Model(record, **layout).source()
            static.translate(source)
            embedded._compile(source, "contract")
