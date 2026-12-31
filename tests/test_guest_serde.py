"""Exchange bincode values with compiled contract and delegate hooks."""

from enum import Enum, EnumMeta
import os
from pathlib import Path
import shutil
from struct import pack
import subprocess
from tempfile import TemporaryDirectory
import unittest

from freenet import BincodeEncoder, _serde_build, bincode, wasm
from tests.serde_record import CODEC
from tests.test_batch import RUN as CONTRACT_RUN, batch
from tests.test_delegate_lifecycle import RUN
from tests.test_serde import SAMPLE, rust_exchange


DELEGATE = """
from serde_record import CODEC
from freenet.serde import Some


def process(message):
    try:
        record = CODEC.decode(message)
        if record.options[1:] != [Some(None), Some(Some(7))]:
            return b"wrong option"
        record.flags[1] = True
        return CODEC.encode(record)
    except ValueError:
        return b"rejected"
"""
CONTRACT = """
from serde_record import CODEC


def validate(state):
    return len(state) > 0


def update(state, data, delta):
    record = CODEC.decode(data)
    record.flags[1] = True
    return CODEC.encode(record)


def summarize(state): return state


def get_delta(state, summary): return state
"""
SIMPLE = """
from freenet import BincodeEncoder

codec = BincodeEncoder(bytes)

def process(data, params):
    return codec.decode(data)
"""


def build(root, source, kind):
    entry = root / (kind + ".py")
    entry.write_text(source)
    target = entry.with_suffix(".wasm")
    target.write_bytes(wasm.build_file(entry, kind=kind, backend="pocketpy"))
    return str(target)


def process(module, payload):
    output = subprocess.check_output(["node", "-e", RUN, module],
                                     input=bincode._inbound(payload))
    reply = bincode._Reply(output)
    if reply.u32():
        raise ValueError("Delegate rejected the input")
    message, = reply.many(reply.message)
    return message.payload


class GuestCodecTests(unittest.TestCase):
    def test_enum_order(self):
        class Reverse(EnumMeta):
            def __iter__(cls):
                return reversed(cls)

        class Status(Enum, metaclass=Reverse):
            Idle = 10
            Ready = 20

        codec = BincodeEncoder(Status)
        self.assertEqual(codec.encode(Status.Ready), pack("<I", 1))
        self.assertIs(codec.decode(pack("<I", 0)), Status.Idle)

    @unittest.skipUnless(os.getenv("FREENET_TEST_POCKETPY"), "needs Zig")
    def test_variant_alias(self):
        source = """
from typing import Annotated
from dataclasses import dataclass
from freenet import BincodeEncoder
from freenet.serde import Variants
class Base:
    pass

@dataclass
class A(Base):
    pass

Alias = A
codec = BincodeEncoder(Annotated[Base, Variants(A, Alias)])
def process(data):
    try:
        return codec.encode(codec.decode(data))
    except ValueError:
        return b"error"
"""
        with TemporaryDirectory() as tmp:
            module = build(Path(tmp), source, "delegate")
            for tag in (0, 1):
                self.assertEqual(process(module, pack("<I", tag)), b"error")

    def test_invalid_guest_fields(self):
        for field in ("_sdk_schema", "(ignored)"):
            source = (f"@dataclass\nclass Entry:\n    {field}: U8 = 2\n"
                      "codec = BincodeEncoder(Entry)")
            with self.assertRaisesRegex(ValueError, "field"):
                _serde_build.lower(source)

    def test_duplicate_fields(self):
        for first, last in [("score", "score"), ("__x", "_Entry__x")]:
            source = (f"@dataclass\nclass Entry:\n    {first}: U8\n"
                      f"    {last}: U16\ncodec = BincodeEncoder(Entry)")
            with self.assertRaisesRegex(ValueError, "Duplicate field"):
                _serde_build.lower(source)

    def test_enum_metadata(self):
        source = ("class Status(Enum):\n    __doc__ = 'A status code.'\n"
                  "    Ready = 1\ncodec = BincodeEncoder(Status)")
        self.assertNotIn("Status.__doc__", _serde_build.lower(source))
        with self.assertRaisesRegex(ValueError, "public enum"):
            _serde_build.lower(source.replace("Ready", "_Ready"))

    def test_trailing_commas(self):
        for codec in ("BincodeEncoder", "JsonEncoder"):
            for schema in ("list[U8,]", "List[U8,]", "Option[U8,]",
                           "Annotated[list[U8,], Fixed(1)]"):
                source = f"codec = {codec}({schema})"
                simple = source.replace("U8,]", "U8]")
                self.assertEqual(_serde_build.lower(source),
                                 _serde_build.lower(simple))
            with self.assertRaises(ValueError):
                _serde_build.lower(f"codec = {codec}(Optional[U8,])")

    def test_singleton_tuple(self):
        for codec in ("BincodeEncoder", "JsonEncoder"):
            for name in ("tuple", "Tuple"):
                source = f"codec = {codec}({name}[U8])"
                self.assertEqual(_serde_build.lower(source),
                                 _serde_build.lower(source.replace(
                                     "U8]", "U8,]")))

    @unittest.skipUnless(os.getenv("FREENET_TEST_POCKETPY"), "needs Zig")
    def test_guest_singleton_tuple(self):
        source = """
from freenet import BincodeEncoder, JsonEncoder
from freenet.serde import U8

binary = BincodeEncoder(tuple[U8])
text = JsonEncoder(tuple[U8])

def process(data):
    return text.encode(binary.decode(data))
"""
        with TemporaryDirectory() as tmp:
            module = build(Path(tmp), source, "delegate")
            self.assertEqual(process(module, b"\x05"), b"[5]")

    def test_nested_annotations(self):
        for schema in ("Optional[Optional[U8]]", "(U8 | None) | None",
                       "Optional[U8 | None]", "Option[U8] | None",
                       "Optional[type(None)]", "type(None) | None",
                       "Option[Optional[type(None)]]",
                       "list[Optional[Option[U8]]]"):
            with self.subTest(schema=schema), self.assertRaisesRegex(
                    ValueError, "Use Option"):
                _serde_build.lower(f"codec = BincodeEncoder({schema})")

    def test_option_aliases(self):
        with self.assertRaisesRegex(ValueError, "Use Option"):
            _serde_build.lower(
                "Unit = type(None)\nBincodeEncoder(schema=Unit | None)")
        for source in ("from typing import Optional as Option",
                       "from freenet.serde import Option as Optional"):
            with self.assertRaisesRegex(ValueError, "without aliases"):
                _serde_build.lower(
                    source + "\ncodec = BincodeEncoder(Option[U8])")

    def test_schema(self):
        with self.assertRaisesRegex(ValueError, "numeric width"):
            _serde_build.lower("codec = BincodeEncoder(list[int])")

    @unittest.skipUnless(os.getenv("FREENET_TEST_POCKETPY") == "1"
                         and shutil.which("node"), "needs Zig and Node.js")
    def test_bytes(self):
        with TemporaryDirectory() as tmp:
            module = build(Path(tmp), SIMPLE, "delegate")
            self.assertEqual(process(module, bytes(8)), b"")
            self.assertEqual(process(module, pack("<Q", 2) + b"ab"), b"ab")
            with self.assertRaises(ValueError):
                process(module, bytes([255]) * 8)

    @unittest.skipUnless(os.getenv("FREENET_TEST_POCKETPY") == "1"
                         and shutil.which("node"), "needs Zig and Node.js")
    def test_chained_constructor(self):
        source = """
from freenet import BincodeEncoder


def process(message):
    keys = BincodeEncoder(list[bytes], max_items=2).decode(message)
    return BincodeEncoder(list[bytes]).encode(keys)
"""
        codec = BincodeEncoder(list[bytes])
        with TemporaryDirectory() as tmp:
            module = build(Path(tmp), source, "delegate")
            data = codec.encode([b"", b"binary"])
            self.assertEqual(process(module, data), data)
            with self.assertRaises(ValueError):
                process(module, codec.encode([b"a", b"b", b"c"]))

    @unittest.skipUnless(os.getenv("FREENET_TEST_POCKETPY") == "1"
                         and os.getenv("FREENET_TEST_RUST") == "1"
                         and shutil.which("node"), "needs Zig, Rust and Node")
    def test_guest_record(self):
        original = rust_exchange(CODEC.encode(SAMPLE))
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            shutil.copyfile(Path(__file__).with_name("serde_record.py"),
                            root / "serde_record.py")
            delegate = build(root, DELEGATE, "delegate")
            contract = build(root, CONTRACT, "contract")

            def update(data):
                batch_data = batch([(None, None, data)])
                return subprocess.check_output(
                    ["node", "-e", CONTRACT_RUN, contract, "", "31",
                     batch_data.hex()])

            changed = process(delegate, original)
            self.assertTrue(CODEC.decode(changed).flags[1])
            self.assertEqual(rust_exchange(changed, changed=True), original)
            expected = pack("<IBQ", 0, 1, len(changed)) + changed + bytes(8)
            self.assertEqual(update(original), expected)
            bad = original[:28] + b"\xff" + original[29:]
            for frame in (bad, original[:-1], original + b"x",
                          original[:-3] + bytes([2, 1, 7]),
                          original[:-2] + bytes([2, 7])):
                self.assertEqual(process(delegate, frame), b"rejected")
                self.assertEqual(update(frame)[:4], pack("<I", 1))
