"""Check map keys without consuming depth for absent items."""

from dataclasses import dataclass
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from freenet import JsonEncoder
from freenet.serde import Option, U8, positional
from tests.test_guest_serde import build, process


@positional
@dataclass
class Loop:
    value: Option["Loop"]


GUEST = """
from dataclasses import dataclass
from freenet import JsonEncoder
from freenet.serde import Option, U8, positional

@positional
@dataclass
class Loop:
    value: Option["Loop"]

maps = [
    JsonEncoder(dict[U8, U8], max_depth=1),
    JsonEncoder(dict[Option[U8], U8], max_depth=1),
    JsonEncoder(dict[bytes, U8], max_depth=1),
    JsonEncoder(dict[Loop, U8]),
]

def process(message):
    codec = maps[message[0]]
    try:
        return codec.encode(codec.decode(message[1:]))
    except ValueError:
        return b"rejected"
"""


class JsonMapDepth(unittest.TestCase):
    def test_empty(self):
        for key in (U8, Option[U8]):
            codec = JsonEncoder(dict[key, U8], max_depth=1)
            self.assertEqual(codec.encode({}), b"{}")
            self.assertEqual(codec.decode(b"{}"), {})
            with self.assertRaises(ValueError):
                codec.decode(b'{"1":2}')
        nested = JsonEncoder(list[dict[U8, U8]], max_depth=2)
        self.assertEqual(nested.decode(b"[{}]"), [{}])

    def test_invalid(self):
        for key in (bytes, Loop):
            codec = JsonEncoder(dict[key, U8])
            with self.assertRaises(ValueError):
                codec.decode(b"{}")
            with self.assertRaises(ValueError):
                codec.encode({})

    @unittest.skipUnless(os.getenv("FREENET_TEST_POCKETPY"), "needs Zig")
    def test_guest(self):
        with TemporaryDirectory() as tmp:
            guest = build(Path(tmp), GUEST, "delegate")
            for tag in range(4):
                prefix = bytes([tag])
                self.assertEqual(process(guest, prefix + b"{}"),
                                 b"{}" if tag < 2 else b"rejected")
                self.assertEqual(process(guest, prefix + b'{"1":2}'),
                                 b"rejected")
