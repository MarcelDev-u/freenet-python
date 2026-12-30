"""Exchange typed JSON map keys with Rust and PocketPy."""

from enum import Enum
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest

from freenet import BincodeEncoder, JsonEncoder
from freenet.serde import I16, U8, U128
from tests.test_guest_serde import build, process
from tests.test_serde import CRATE


class Mode(Enum):
    Enabled = 1


CODEC = JsonEncoder(tuple[dict[I16, U8], dict[bool, U8],
                          dict[Mode, U8], dict[U128, U8]])
SAMPLE = ({-32768: 7, 0: 8}, {False: 9, True: 10}, {Mode.Enabled: 11},
          {2**128 - 1: 12})
DATA = (b'[{"-32768":7,"0":8},{"false":9,"true":10},{"Enabled":11},'
        b'{"340282366920938463463374607431768211455":12}]')
BAD = [DATA.replace(b"-32768", key)
       for key in (b"01", b"-0", b"-32769", b"32768", b"+2", b" 1", b"1e2",
                   b"1.0", b"1_0", b"", b"9" * 41)] + [
    DATA.replace(b"true", b"True"),
    DATA.replace(b"Enabled", b"enabled"),
    DATA.replace(b"11455", b"11456"),
]
GUEST = """
from enum import Enum
from freenet import BincodeEncoder, JsonEncoder
from freenet.serde import I16, U8, U128

class Mode(Enum):
    Enabled = 1

wide = BincodeEncoder(dict[U128, U8])
codec = JsonEncoder(tuple[dict[I16, U8], dict[bool, U8],
                          dict[Mode, U8], dict[U128, U8]])

def process(message):
    try:
        if message[0] != 91:
            table = wide.decode(message)
            for key, value in table.items():
                if table[key] != value:
                    return b"lookup failed"
            return wide.encode(table)
        return codec.encode(codec.decode(message))
    except ValueError:
        return b"rejected"
"""
RUST = """
use freenet_stdlib::prelude::{Encoder, JsonEncoder};
use serde::{Deserialize, Serialize};
use std::collections::BTreeMap as Map;
use std::io::{self, Read, Write};

#[derive(Serialize, Deserialize, Eq, PartialEq, Ord, PartialOrd)]
enum Mode { Enabled }

type Codec = JsonEncoder<(Map<i16,u8>, Map<bool,u8>,
                          Map<Mode,u8>, Map<u128,u8>)>;

fn main() {
    let mut buffer = Vec::new();
    io::stdin().read_to_end(&mut buffer).unwrap();
    if let Ok(value) = Codec::deserialize(&buffer) {
        let bytes = Codec::serialize(&value).unwrap();
        io::stdout().write_all(&bytes).unwrap();
    }
}
"""


class JsonKeyTests(unittest.TestCase):
    def test_map(self):
        self.assertEqual(CODEC.decode(DATA), SAMPLE)
        self.assertEqual(CODEC.encode(SAMPLE), DATA)
        for frame in BAD:
            with self.subTest(frame=frame), self.assertRaises(ValueError):
                CODEC.decode(frame)
        for schema, key in [(I16, True), (I16, 32768), (bool, 1),
                            (Mode, "Enabled"), (bytes, b"a")]:
            with self.subTest(schema=schema), self.assertRaises(ValueError):
                JsonEncoder(dict[schema, U8]).encode({key: 1})

    @unittest.skipUnless(os.getenv("FREENET_TEST_RUST"), "needs Rust")
    def test_rust(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "Cargo.toml").write_text(
                CRATE.replace("sdk-schema", "sdk-json-keys"))
            (root / "src").mkdir()
            (root / "src/main.rs").write_text(RUST)
            for frame in [DATA] + BAD:
                with self.subTest(frame=frame):
                    data = subprocess.check_output(
                        ["cargo", "run", "--quiet"], cwd=root, input=frame)
                    self.assertEqual(data, DATA if frame == DATA else b"")

    @unittest.skipUnless(os.getenv("FREENET_TEST_POCKETPY"), "needs Zig")
    def test_guest(self):
        with TemporaryDirectory() as tmp:
            guest = build(Path(tmp), GUEST, "delegate")
            wide = BincodeEncoder(dict[U128, U8])
            payload = wide.encode({2**127 + 1: 9, 2**128 - 1: 3})
            self.assertEqual(process(guest, payload), payload)
            for frame in [DATA] + BAD:
                with self.subTest(frame=frame):
                    reply = process(guest, frame)
                    self.assertEqual(reply, DATA if frame == DATA
                                     else b"rejected")
