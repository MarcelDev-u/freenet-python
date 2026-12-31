"""Check Rust and Python bincode codecs with the same typed record."""

import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
from typing import Annotated, Tuple
import unittest

from freenet import serde as s
from tests.serde_record import Changed, CODEC, Forest, Record, Reset, Status
from tests.serde_record import Tree


SAMPLE = Record(2**128 - 1, Status.READY, "Żółć", "🛰", (0.25, -5.75),
                [True, False, False], b"rust", {"a": None, "b": -9},
                [Reset(), Changed(-(2**127), bytes([0, 255]))],
                [None, s.Some(None), s.Some(s.Some(7))])
CRATE = """
[package]
name = "sdk-schema"
version = "0.1.0"
edition = "2021"

[dependencies]
freenet-stdlib = "=0.12.4"
serde = { version = "1", features = ["derive"] }

[workspace]
"""


def rust_exchange(data, *, changed=False):
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "Cargo.toml").write_text(CRATE)
        (root / "src").mkdir()
        shutil.copyfile(Path(__file__).with_name("schema.rs"),
                        root / "src/main.rs")
        command = ["cargo", "run", "--quiet"]
        if changed:
            command.extend(["--", "changed"])
        return subprocess.check_output(command, input=data, cwd=root)


class SchemaTests(unittest.TestCase):
    def test_collection_schema(self):
        invalid = Annotated[list[s.U8, s.U16], s.Fixed(2)]
        for cls in (s.BincodeEncoder, s.JsonEncoder):
            for schema in (invalid, Tuple):
                with self.subTest(cls=cls, schema=schema):
                    with self.assertRaises(TypeError):
                        cls(schema)
            for schema in (tuple[()], Tuple[()]):
                codec = cls(schema)
                self.assertEqual(codec.decode(codec.encode(())), ())

    @unittest.skipUnless(os.getenv("FREENET_TEST_RUST") == "1", "needs Cargo")
    def test_rust(self):
        data = CODEC.encode(SAMPLE)
        output = rust_exchange(data)
        self.assertEqual(CODEC.decode(output), SAMPLE)
        self.assertEqual(output, data)

    def test_record(self):
        data = CODEC.encode(SAMPLE)
        expected = bytes.fromhex(
            "ffffffffffffffffffffffffffffffff010000000800000000000000"
            "c5bbc3b3c582c487f09f9bb00000803e00000000000017c001000072"
            "75737402000000000000000100000000000000610001000000000000"
            "006201f7ffffff020000000000000000000000010000000000000000"
            "0000000000000000000080020000000000000000ff"
            "0300000000000000000100010107")
        self.assertEqual(data, expected)
        self.assertEqual(CODEC.decode(data), SAMPLE)
        for i in range(len(data)):
            with self.subTest(i=i), self.assertRaises(ValueError):
                CODEC.decode(data[:i])
        with self.assertRaises(ValueError):
            CODEC.decode(data + b"x")

    def test_explicit_option(self):
        codec = s.BincodeEncoder(s.Option[s.Option[s.U8]])
        for obj, data in [(None, [0]), (s.Some(None), [1, 0]),
                          (s.Some(s.Some(7)), [1, 1, 7])]:
            self.assertEqual(codec.encode(obj), bytes(data))
            self.assertEqual(codec.decode(bytes(data)), obj)
        for obj in [7, s.Some(7), s.Some(s.Some(None))]:
            with self.assertRaises(TypeError):
                codec.encode(obj)
        for data in [[], [2], [1], [1, 2], [1, 1], [0, 0]]:
            with self.assertRaises(ValueError):
                codec.decode(bytes(data))
        unit = s.BincodeEncoder(s.Option[type(None)])
        self.assertEqual(unit.decode(unit.encode(s.Some(None))), s.Some(None))
        limited = s.BincodeEncoder(s.Option[s.Option[s.U8]], max_depth=2)
        with self.assertRaises(ValueError):
            limited.decode(bytes([1, 1, 7]))

    def test_numbers(self):
        for width in (8, 16, 32, 64, 128):
            for signed in (True, False):
                name = ("I" if signed else "U") + str(width)
                codec = s.BincodeEncoder(getattr(s, name))
                low = -(2 ** (width - 1)) if signed else 0
                high = low + 2**width - 1
                for n in (low, high):
                    raw = n.to_bytes(width // 8, "little", signed=signed)
                    self.assertEqual(codec.encode(n), raw)
                    self.assertEqual(codec.decode(raw), n)
                for n in (low - 1, high + 1):
                    with self.assertRaises(OverflowError):
                        codec.encode(n)
                with self.assertRaises(TypeError):
                    codec.encode(True)

    def test_forward_reference(self):
        codec = s.BincodeEncoder(Forest)
        value = Forest([Tree([Tree([])])])
        self.assertEqual(codec.decode(codec.encode(value)), value)

    def test_limits(self):
        for schema in (list[type(None)], bytes, dict[str, s.U8]):
            with self.assertRaises(ValueError):
                s.BincodeEncoder(schema).decode(bytes([255]) * 8)
        codec = s.BincodeEncoder(Tree, max_depth=3)
        tree = Tree([Tree([])])
        data = s.BincodeEncoder(Tree).encode(tree)
        with self.assertRaisesRegex(ValueError, "depth"):
            codec.encode(tree)
        with self.assertRaisesRegex(ValueError, "depth"):
            codec.decode(data)
        for limits in (dict(max_items=1), dict(max_bytes=8)):
            codec = s.BincodeEncoder(Record, **limits)
            with self.assertRaises(ValueError):
                codec.encode(SAMPLE)
            with self.assertRaises(ValueError):
                codec.decode(CODEC.encode(SAMPLE))

    def test_reject(self):
        for schema in (int, float, list, tuple[s.U32, ...], str | bytes):
            with self.assertRaises(TypeError):
                s.BincodeEncoder(schema)
        for schema, data in (
            (bool, b"\x02"), (s.U8 | None, b"\x02"), (s.Char, b"\xff"),
            (Status, b"\x02\0\0\0"),
            (dict[s.U8, s.U8], (2).to_bytes(8, "little") + b"abac"),
        ):
            with self.assertRaises(ValueError):
                s.BincodeEncoder(schema).decode(data)
        with self.assertRaises(ValueError):
            s.BincodeEncoder(Annotated[bytes, s.Fixed(2)]).encode(b"x")
