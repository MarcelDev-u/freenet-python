"""Protect typed maps against silent key collisions."""

from dataclasses import dataclass, field
from enum import Enum
import os
from struct import pack
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from freenet import BincodeEncoder, JsonEncoder
from freenet.serde import F32, F64, U8, positional
from tests.test_guest_serde import build, process


@positional
@dataclass(frozen=True, eq=False)
class Identity:
    number: U8


@positional
@dataclass(frozen=True)
class Same:
    number: U8 = field(compare=False)


@dataclass(frozen=True, eq=False)
class Nested:
    counts: dict[U8, U8]


@dataclass(frozen=True, eq=False)
class Complex:
    counts: dict[tuple[U8, U8], U8]


class Kind(Enum):
    A = 1
    B = 2

    def __eq__(self, other):
        return isinstance(other, Kind)

    def __hash__(self):
        return 1


GUEST = """
from freenet import BincodeEncoder
from freenet.serde import F32, U8

codec = BincodeEncoder(dict[F32, U8])

def process(data):
    other = 1.00000001 if data else 2.0
    try:
        if data == b"zero":
            return codec.encode({1e-49: 2, -1e-49: 3})
        if data[0:1] == b"r":
            return codec.encode(codec.decode(data[1:]))
        return codec.encode({1.0: 2, other: 3})
    except ValueError:
        return b"rejected"
"""


class MapCollisionTests(unittest.TestCase):
    def test_enum_uses_declared_names(self):
        class Status(Enum):
            Ready = 1
            Offline = 2

            @property
            def name(self):
                return "Ready"

        for mode in ("strict", "rust"):
            codec = JsonEncoder(Status, compatibility=mode)
            self.assertEqual(codec.encode(Status.Offline), b'"Offline"')
            self.assertIs(codec.decode(b'"Offline"'), Status.Offline)

    def test_identity_keys(self):
        values = {Identity(1): 2, Identity(1): 3}
        for mode in ("strict", "rust"):
            for cls in (BincodeEncoder, JsonEncoder):
                codec = cls(dict[Identity, U8], compatibility=mode)
                with self.subTest(mode=mode, cls=cls), self.assertRaises(
                        ValueError):
                    codec.encode(values)

    def test_decode_equal_keys(self):
        raw = pack("<QBBBB", 2, 1, 2, 2, 3)
        for mode in ("strict", "rust"):
            with self.assertRaises(ValueError):
                JsonEncoder(dict[Same, U8], compatibility=mode).decode(
                    b'{"1":2,"2":3}')
            with self.assertRaises(ValueError):
                BincodeEncoder(dict[Same, U8], compatibility=mode).decode(raw)

    def test_signed_zero(self):
        for schema, values in [
            (F32, {1e-49: 2, -1e-49: 3}),
            (tuple[F32, U8], {(1e-49, 1): 2, (-1e-49, 1): 3}),
        ]:
            with self.assertRaises(ValueError):
                BincodeEncoder(dict[schema, U8]).encode(values)
        codec = BincodeEncoder(dict[F32, U8])
        self.assertEqual(codec.encode({-0.0: 2}), pack("<QfB", 1, -0.0, 2))

    def test_duplicate_wire_keys(self):
        for cls, schema, raw in [
            (BincodeEncoder, Identity, pack("<QBBBB", 2, 1, 2, 1, 3)),
            (JsonEncoder, Identity, b'{"1":2,"1":3}'),
            (BincodeEncoder, F32, pack("<QfBfB", 2, 0.0, 2, -0.0, 3)),
            (BincodeEncoder, F64, pack("<QdBdB", 2, 0.0, 2, -0.0, 3)),
            (BincodeEncoder, F32, pack("<QIBIB", 2, 0x7fc00000, 2,
                                       0x7fc00000, 3)),
        ]:
            with self.subTest(cls=cls, schema=schema, raw=raw):
                with self.assertRaises(ValueError):
                    cls(dict[schema, U8]).decode(raw)
                codec = cls(dict[schema, U8], compatibility="rust")
                result = codec.decode(raw)
                self.assertEqual(list(result.values()), [3])
                codec.encode(result)

    def test_nested_map_key(self):
        for cls, key in [(Nested, 1), (Complex, (1, 2))]:
            first = cls({key: 2})
            same = cls({key: 2})
            other = cls({key: 4})
            strict = BincodeEncoder(dict[cls, U8])
            rust = BincodeEncoder(dict[cls, U8], compatibility="rust")
            one = BincodeEncoder(cls).encode(first)
            raw = pack("<Q", 2) + one + bytes([3]) + one + bytes([4])
            with self.assertRaises(ValueError):
                strict.decode(raw)
            self.assertEqual(list(rust.decode(raw).values()), [4])
            for codec in strict, rust:
                with self.assertRaises(ValueError):
                    codec.encode({first: 3, same: 4})
                data = codec.encode({first: 3, other: 4})
                self.assertEqual(list(codec.decode(data).values()), [3, 4])

    def test_enum_identity(self):
        codec = BincodeEncoder(Kind)
        self.assertEqual(codec.encode(Kind.B), pack("<I", 1))
        self.assertIs(codec.decode(pack("<I", 1)), Kind.B)

    def test_enum_map(self):
        for mode in ("strict", "rust"):
            codec = BincodeEncoder(dict[Kind, U8], compatibility=mode)
            with self.assertRaises(ValueError):
                codec.decode(pack("<QIBIB", 2, 0, 1, 1, 2))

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
            self.assertEqual(process(module, b"zero"), b"rejected")
            raw = pack("<QfBfB", 2, 0.0, 2, -0.0, 3)
            self.assertEqual(process(module, b"r" + raw), b"rejected")
            self.assertEqual(codec.decode(process(module, b"")),
                             {1.0: 2, 2.0: 3})
