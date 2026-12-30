"""Protect typed maps against silent key collisions."""

from dataclasses import dataclass, field
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from freenet import BincodeEncoder, JsonEncoder
from freenet.serde import F32, U8, positional
from tests.test_guest_serde import build, process


@positional
@dataclass(frozen=True, eq=False)
class Identity:
    number: U8


@positional
@dataclass(frozen=True)
class Same:
    number: U8 = field(compare=False)


GUEST = """
from freenet import BincodeEncoder
from freenet.serde import F32, U8

codec = BincodeEncoder(dict[F32, U8])

def process(data):
    other = 1.00000001 if data else 2.0
    try:
        return codec.encode({1.0: 2, other: 3})
    except ValueError:
        return b"rejected"
"""


class MapCollisionTests(unittest.TestCase):
    def test_identity_keys(self):
        values = {Identity(1): 2, Identity(1): 3}
        for mode in ("strict", "rust"):
            for cls in (BincodeEncoder, JsonEncoder):
                codec = cls(dict[Identity, U8], compatibility=mode)
                with self.subTest(mode=mode, cls=cls), self.assertRaises(
                        ValueError):
                    codec.encode(values)

    def test_decode_equal_keys(self):
        codec = JsonEncoder(dict[Same, U8])
        with self.assertRaises(ValueError):
            codec.decode(b'{"1":2,"2":3}')

    def test_float_keys(self):
        codec = BincodeEncoder(dict[F32, U8])
        with self.assertRaises(ValueError):
            codec.encode({1.0: 2, 1.00000001: 3})
        values = {1.0: 2, 2.0: 3}
        self.assertEqual(codec.decode(codec.encode(values)), values)

    @unittest.skipUnless(os.getenv("FREENET_TEST_POCKETPY"), "needs Zig")
    def test_guest(self):
        with TemporaryDirectory() as tmp:
            module = build(Path(tmp), GUEST, "delegate")
            codec = BincodeEncoder(dict[F32, U8])
            self.assertEqual(process(module, b"collision"), b"rejected")
            self.assertEqual(codec.decode(process(module, b"")),
                             {1.0: 2, 2.0: 3})
