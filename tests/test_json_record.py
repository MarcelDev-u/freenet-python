"""Compare complete Rust, desktop and WASM JSON records."""

import math
import os
from pathlib import Path
import shutil
from struct import pack
import subprocess
from tempfile import TemporaryDirectory
import unittest

from freenet import JsonEncoder, _serde_build
from freenet.serde import F32, F64, I16, Option, Some, U8, U128
from tests.json_record import CODEC, Changed, Group, Record, Reset, Status
from tests.test_batch import RUN, batch
from tests.test_guest_serde import build, process
from tests.test_serde import CRATE


SAMPLE = Record(2**128 - 1, Status.Ready, 'Żółć\n"\\', '🛰', 0.25,
                {"α": Group([-32768, 32767], None)},
                [Reset(), Changed(bytes([0, 255]))], 7)
DATA = CODEC.encode(SAMPLE)
EXPECTED = DATA.replace(b'"count":7', b'"count":8')
GOOD = [DATA, b" \t" + DATA + b"\n",
        DATA.replace(b',"alias":null', b""),
        DATA.replace('🛰'.encode(), br'\uD83D\uDEF0'),
        DATA[:-1] + b',"unknown":{"list":[null,1]}}']
BAD = [
    DATA[:-1], DATA + b"x", DATA[:-1] + b',"count":1}',
    DATA.replace(b'"count":7', b'"other":7'),
    DATA.replace(b'"Ready"', b'"ready"'),
    DATA.replace(b'"Changed"', b'"Other"'),
    DATA.replace(b'32767', b'32768'),
    DATA.replace(b'32767', b'true'),
    DATA.replace(b'255', b'256'),
    DATA.replace(b'0.25', b'1e500'),
    DATA.replace(b'0.25', b'NaN'),
    DATA.replace(str(2**128 - 1).encode(), str(2**128).encode()),
    DATA.replace('🛰'.encode(), b'xx'),
    DATA.replace('🛰'.encode(), br'\uD83D'),
    DATA.replace('α'.encode(), b'\xff'),
    DATA.replace(b'"count":7', b'"count":-0'),
    DATA.replace(b'"count":7', b'"count":07'),
    DATA.replace(b'"count":7', b'"count":7.0'),
]
BODY = """
from json_record import CODEC


def change(data):
    record = CODEC.decode(data)
    record.count += 1
    return CODEC.encode(record)
"""
DELEGATE = BODY + """
def process(message):
    try:
        return change(message)
    except ValueError:
        return b"rejected"
"""
CONTRACT = BODY + """
def validate(state): return True

def update(state, data, delta): return change(data)

def summarize(state): return state

def get_delta(state, summary): return state
"""


class JsonRecordTests(unittest.TestCase):
    @unittest.skipUnless(os.getenv("FREENET_TEST_POCKETPY"), "needs Zig")
    def test_private_field(self):
        source = """
from dataclasses import dataclass
from freenet import BincodeEncoder, JsonEncoder
from freenet.serde import U8

@dataclass
class _Entry:
    __value: U8

binary = BincodeEncoder(_Entry)
text = JsonEncoder(_Entry)

def process(data):
    if len(data) == 1:
        return text.encode(binary.decode(data))
    return binary.encode(text.decode(data))
"""
        expected = b'{"_Entry__value":8}'
        with TemporaryDirectory() as tmp:
            module = build(Path(tmp), source, "delegate")
            self.assertEqual(process(module, b"\x08"), expected)
            self.assertEqual(process(module, expected), b"\x08")

    def test_records(self):
        for frame in GOOD:
            self.assertEqual(CODEC.decode(frame), SAMPLE)
        for frame in BAD:
            with self.subTest(frame=frame), self.assertRaises(ValueError):
                CODEC.decode(frame)

    def test_float(self):
        codec = JsonEncoder(F64)
        self.assertEqual(math.copysign(1, codec.decode(b"-0")), -1)
        self.assertAlmostEqual(codec.decode(b"9" * 49) / 1e49, 1)
        for token in (b"1e500", b"9" * 400):
            with self.assertRaises(ValueError):
                codec.decode(token)

    def test_options(self):
        codec = JsonEncoder(Option[Option[U8]])
        self.assertIsNone(codec.decode(b"null"))
        self.assertEqual(codec.decode(b"3"), Some(Some(3)))
        with self.assertRaises(ValueError):
            codec.encode(Some(None))
        with self.assertRaises(ValueError):
            _serde_build.lower("JsonEncoder(Optional[Optional[U8]])")

    def test_limits(self):
        limits = (dict(max_items=1), dict(max_bytes=4), dict(max_depth=2))
        for kwargs in limits:
            codec = JsonEncoder(Record, **kwargs)
            with self.assertRaises(ValueError):
                codec.decode(DATA)
            with self.assertRaises(ValueError):
                codec.encode(SAMPLE)
        for schema, value in [(U8, True), (I16, -32769), (U128, 2**128),
                              (F32, float("inf")), (F32, 1e100)]:
            with self.assertRaises(ValueError):
                JsonEncoder(schema).encode(value)

    @unittest.skipUnless(os.getenv("FREENET_TEST_RUST"), "needs Rust")
    def test_rust(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "Cargo.toml").write_text(
                CRATE.replace("sdk-schema", "sdk-json-record"))
            (root / "src").mkdir()
            shutil.copyfile(Path(__file__).with_name("json_record.rs"),
                            root / "src/main.rs")
            for frame in GOOD + BAD:
                with self.subTest(frame=frame):
                    data = subprocess.check_output(
                        ["cargo", "run", "--quiet"], cwd=root, input=frame)
                    self.assertEqual(data, EXPECTED if frame in GOOD else b"")
                    if data:
                        self.assertEqual(CODEC.decode(data).count, 8)

    @unittest.skipUnless(os.getenv("FREENET_TEST_POCKETPY"), "needs Zig")
    def test_guest_float(self):
        source = """
from freenet import JsonEncoder
from freenet.serde import F64

codec = JsonEncoder(F64)

def process(data):
    return codec.encode(codec.decode(data))
"""
        with TemporaryDirectory() as tmp:
            module = build(Path(tmp), source, "delegate")
            self.assertEqual(process(module, b"-0"), b"-0.0")
            for n in (20, 49):
                value = float(process(module, b"9" * n))
                self.assertAlmostEqual(value / 10**n, 1)

    @unittest.skipUnless(os.getenv("FREENET_TEST_POCKETPY"), "needs Zig")
    def test_wasm(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            shutil.copyfile(Path(__file__).with_name("json_record.py"),
                            root / "json_record.py")
            delegate = build(root, DELEGATE, "delegate")
            contract = build(root, CONTRACT, "contract")
            for frame in GOOD + BAD:
                with self.subTest(frame=frame):
                    output = process(delegate, frame)
                    parts = batch([(None, None, frame)])
                    raw = subprocess.check_output(
                        ["node", "-e", RUN, contract, "", "31", parts.hex()])
                    if frame in GOOD:
                        self.assertEqual(output, EXPECTED)
                        prefix = pack("<IBQ", 0, 1, len(EXPECTED))
                        self.assertEqual(raw, prefix + EXPECTED + bytes(8))
                    else:
                        self.assertEqual(output, b"rejected")
                        self.assertEqual(raw[:4], pack("<I", 1))
