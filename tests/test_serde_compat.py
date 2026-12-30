"""Check the migration cases against Rust and a PocketPy delegate."""

from dataclasses import dataclass, make_dataclass
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from typing import Annotated
import unittest

from freenet import BincodeEncoder, JsonEncoder
from freenet.serde import F64, I16, I128, Option, Some, U8, Variants
from tests.test_guest_serde import build, process
from tests.test_serde import CRATE


@dataclass
class Record:
    value: U8


DUPLICATES = (2).to_bytes(8, "little") + bytes([4, 1, 4, 9])
CASES = [
    (b'\x0b{"\\u0078":{"1":7}}', b'{"x":{"1":7}}'),
    (b'\x0b{"x":{"\\u0031":7}}', b"reject"),
    (b'\x0b{"x":{"1":7}, "y": { "2":3}}', b'{"x":{"1":7},"y":{"2":3}}'),
    (b'\x02{"value":1,"extra":01e400}', b"reject"),
    (b'\x02{"value":1,"extra":1.e400}', b"reject"),
    (b'\x02{"value":1,"extra":-0.8E+400}', b'{"value":1}'),
    (b'\x0c1e400', b"reject"),
    (b'\x08{"-0":7}', b'{"0":7}'),
    (b'\x08{"-0":7,"0":2}', b'{"0":2}'),
    (b'\x09{"-0":7}', b"reject"),
    (b'\x08{"\\u0031":7}', b"reject"),
    (b'\x09{"\\u0031":7}', b"reject"),
    (b'\x01{"\\u0031":7}', b'{"1":7}'),
    (b'\x0a{"tr\\u0075e":7}', b"reject"),
    (b'\x02{"value":1,"extra":1e400}', b'{"value":1}'),
    (b'\x02{"val\\u0075e":1,"extra":[{"a":-1e400}]}', b'{"value":1}'),
    (b'\x02{"value":1,"extra":1e+}', b"reject"),
    (b'\x02{"value":1e400}', b"reject"),
    (b'\x01{"a":1e400,"a":7}', b"reject"),
    (b'\x02{"value":1,"extra":2,"extra":3}', b'{"value":1}'),
    (b'\x02{"value":1,"extra":2,"extra":3,"value":1}', b"reject"),
    (b"\x06" + DUPLICATES, (1).to_bytes(8, "little") + bytes([4, 9])),
    (b"\x07-0", b"0"),
    (b"\x07-0.0", b"reject"),
    (b"\x00\x07tail", b"\x07"),
    (b'\x01{"a":1,"a":2}', b'{"a":2}'),
    (b'\x01{"a":256,"a":2}', b"reject"),
    (b'\x01{"a":2,"a":256}', b"reject"),
    (b'\x02{"value":1,"value":2}', b"reject"),
    (b"\x03", b"null"),
    (b"\x05", b"null"),
    (b'\x04{"x":{"a":1,"a":2}}', b'{"x":{"a":2}}'),
]
GUEST = """
from dataclasses import dataclass
from freenet import BincodeEncoder, JsonEncoder
from freenet.serde import F64, I16, I128, Option, Some, U8

@dataclass
class Record:
    value: U8

codecs = [
    BincodeEncoder(U8, compatibility="rust"),
    JsonEncoder(dict[str, U8], compatibility="rust"),
    JsonEncoder(Record, compatibility="rust"),
    JsonEncoder(Option[Option[U8]], compatibility="rust"),
    JsonEncoder(dict[str, dict[str, U8]], compatibility="rust"),
    JsonEncoder(Option[type(None)], compatibility="rust"),
    BincodeEncoder(dict[U8, U8], compatibility="rust"),
    JsonEncoder(I128, compatibility="rust"),
    JsonEncoder(dict[I128, U8], compatibility="rust"),
    JsonEncoder(dict[I16, U8], compatibility="rust"),
    JsonEncoder(dict[bool, U8], compatibility="rust"),
    JsonEncoder(dict[str, dict[I16, U8]], compatibility="rust"),
    JsonEncoder(F64, compatibility="rust"),
]

def process(data):
    codec = codecs[data[0]]
    try:
        if data[0] in (3, 5):
            return codec.encode(Some(None))
        return codec.encode(codec.decode(data[1:]))
    except ValueError:
        return b"reject"
"""
RUST = """
use freenet_stdlib::prelude::*;
use serde::{Deserialize, Serialize};
use std::collections::BTreeMap as Map;
use std::io;

#[derive(Serialize, Deserialize)]
struct Record { value: u8 }

fn json<T: Serialize + serde::de::DeserializeOwned>(data: &[u8]) -> Vec<u8> {
    JsonEncoder::<T>::deserialize(data)
        .and_then(|v| JsonEncoder::<T>::serialize(&v))
        .unwrap_or_else(|_| b"reject".to_vec())
}

fn main() {
    let inputs: Vec<Vec<u8>> = serde_json::from_reader(io::stdin()).unwrap();
    let mut replies = Vec::new();
    for input in inputs {
        let data = &input[1..];
        let result = match input[0] {
            0 => vec![BincodeEncoder::<u8>::deserialize(data).unwrap()],
            1 => json::<Map<String, u8>>(data),
            2 => json::<Record>(data),
            3 => JsonEncoder::<Option<Option<u8>>>::serialize(&Some(None))
                .unwrap(),
            4 => json::<Map<String, Map<String, u8>>>(data),
            5 => JsonEncoder::<Option<()>>::serialize(&Some(())).unwrap(),
            6 => {
                type C = BincodeEncoder<Map<u8, u8>>;
                C::serialize(&C::deserialize(data).unwrap()).unwrap()
            }
            7 => json::<i128>(data),
            8 => json::<Map<i128, u8>>(data),
            9 => json::<Map<i16, u8>>(data),
            10 => json::<Map<bool, u8>>(data),
            11 => json::<Map<String, Map<i16, u8>>>(data),
            12 => json::<f64>(data),
            _ => unreachable!(),
        };
        replies.push(result);
    }
    serde_json::to_writer(io::stdout(), &replies).unwrap();
}
"""


class CompatibilityTests(unittest.TestCase):
    def test_duplicate_variant_names(self):
        class Message:
            pass

        def added():
            return make_dataclass("Added", [("x", U8)], bases=(Message,))

        first, second = added(), added()
        schema = Annotated[Message, Variants(first, second)]
        for mode in ("strict", "rust"):
            codec = JsonEncoder(schema, compatibility=mode)
            with self.assertRaises(ValueError):
                codec.encode(second(5))
            with self.assertRaises(ValueError):
                codec.decode(b'{"Added":{"x":5}}')
            binary = BincodeEncoder(schema, compatibility=mode)
            data = binary.encode(second(5))
            self.assertEqual(binary.decode(data), second(5))

    def test_strict(self):
        for codec in BincodeEncoder, JsonEncoder:
            with self.assertRaises(ValueError):
                codec(U8, compatibility="unsupported")
        with self.assertRaises(ValueError):
            BincodeEncoder(U8).decode(b"\x07tail")
        with self.assertRaises(ValueError):
            JsonEncoder(dict[str, U8]).decode(b'{"a":1,"a":2}')
        with self.assertRaises(ValueError):
            JsonEncoder(Option[Option[U8]]).encode(Some(None))

    def test_desktop(self):
        codecs = [
            BincodeEncoder(U8, compatibility="rust"),
            JsonEncoder(dict[str, U8], compatibility="rust"),
            JsonEncoder(Record, compatibility="rust"),
            JsonEncoder(Option[Option[U8]], compatibility="rust"),
            JsonEncoder(dict[str, dict[str, U8]], compatibility="rust"),
            JsonEncoder(Option[type(None)], compatibility="rust"),
            BincodeEncoder(dict[U8, U8], compatibility="rust"),
            JsonEncoder(I128, compatibility="rust"),
            JsonEncoder(dict[I128, U8], compatibility="rust"),
            JsonEncoder(dict[I16, U8], compatibility="rust"),
            JsonEncoder(dict[bool, U8], compatibility="rust"),
            JsonEncoder(dict[str, dict[I16, U8]], compatibility="rust"),
            JsonEncoder(F64, compatibility="rust"),
        ]
        for frame, expected in CASES:
            codec = codecs[frame[0]]
            with self.subTest(frame=frame):
                if expected == b"reject":
                    with self.assertRaises(ValueError):
                        codec.decode(frame[1:])
                elif frame[0] in (3, 5):
                    self.assertEqual(codec.encode(Some(None)), expected)
                    self.assertIsNone(codec.decode(expected))
                else:
                    value = codec.decode(frame[1:])
                    self.assertEqual(codec.encode(value), expected)

    def test_unicode_in_ignored_fields(self):
        for mode in ("strict", "rust"):
            codec = JsonEncoder(Record, compatibility=mode)
            for raw in (br'{"value":7,"extra":"\ud800"}',
                        br'{"value":7,"extra":{"\udc00":1}}'):
                with self.subTest(mode=mode, raw=raw), self.assertRaises(
                        ValueError):
                    codec.decode(raw)
            valid = br'{"value":7,"extra":"\ud83d\ude00"}'
            self.assertEqual(codec.decode(valid), Record(7))

    def test_strict_keys_and_overflow(self):
        codec = JsonEncoder(dict[I128, U8])
        self.assertEqual(codec.decode(b'{"\\u0031":7}'), {1: 7})
        with self.assertRaises(ValueError):
            codec.decode(b'{"-0":7}')
        with self.assertRaises(ValueError):
            JsonEncoder(Record).decode(b'{"value":1,"extra":1e400}')

    def test_strict_and_invalid(self):
        with self.assertRaises(ValueError):
            BincodeEncoder(dict[U8, U8]).decode(DUPLICATES)
        with self.assertRaises(ValueError):
            JsonEncoder(Record).decode(b'{"value":1,"x":1,"x":2}')
        with self.assertRaises(ValueError):
            JsonEncoder(I128).decode(b"-0")
        with self.assertRaises(ValueError):
            JsonEncoder(U8, compatibility="rust").decode(b"-0")
        with self.assertRaises(ValueError):
            BincodeEncoder(dict[U8, U8], compatibility="rust",
                           max_items=1).decode(DUPLICATES)
        with self.assertRaises(ValueError):
            BincodeEncoder(dict[U8, U8], compatibility="rust").decode(
                DUPLICATES[:-1])

    def test_limits(self):
        with self.assertRaises(ValueError):
            BincodeEncoder(U8, compatibility="rust", max_bytes=1).decode(
                b"\x07tail")
        with self.assertRaises(ValueError):
            JsonEncoder(dict[str, U8], compatibility="rust",
                        max_items=1).decode(b'{"a":1,"a":2}')
        with self.assertRaises(ValueError):
            JsonEncoder(Option[U8], compatibility="rust").encode(Some(None))
        with self.assertRaises(ValueError):
            JsonEncoder(U8, compatibility="rust").decode(b"1 true")

    @unittest.skipUnless(os.getenv("FREENET_TEST_RUST"), "needs Rust")
    def test_rust(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "Cargo.toml").write_text(
                CRATE.replace("sdk-schema", "sdk-compat-typed"))
            (root / "src").mkdir()
            (root / "src/main.rs").write_text(RUST)
            frames = json.dumps([list(data) for data, _ in CASES])
            result = subprocess.check_output(
                ["cargo", "run", "--quiet"], cwd=root, input=frames.encode())
            self.assertEqual(json.loads(result), [list(v) for _, v in CASES])

    @unittest.skipUnless(os.getenv("FREENET_TEST_POCKETPY"), "needs Zig")
    def test_guest(self):
        with TemporaryDirectory() as tmp:
            guest = build(Path(tmp), GUEST, "delegate")
            for frame, expected in CASES:
                with self.subTest(frame=frame):
                    self.assertEqual(process(guest, frame), expected)
