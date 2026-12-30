"""Compare default Rust struct and enum layouts on both runtimes."""

import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

from freenet import JsonEncoder
from tests.json_layouts import (
    BINARY, JSON, Count, Record, SetValue, Status, Stop, Swap, Unit,
)
from tests.test_guest_serde import build, process
from tests.test_serde import CRATE


VALUE = Record(Status.Enabled, Unit(), Count(-12), Swap(1, 2),
               [Stop(), Count(-71), Swap(1, 2), SetValue(-15, None)])
DATA = (b'{"status":"Enabled","unit":null,"amount":-12,"pair":[1,2],'
        b'"events":'
        b'["Stop",{"Count":-71},{"Swap":[1,2]},'
        b'{"SetValue":{"value":-15,"flag":null}}]}')
BLOB = BINARY.encode(VALUE)
GOOD = [
    DATA,
    b'["Enabled",null,-12,[1,2],' + DATA.split(b'"events":')[1][:-1] + b']',
    DATA.replace(b'"Enabled"', b'{"Enabled":null}'),
    DATA.replace(b'"Stop"', b'{"Stop":null}'),
    DATA.replace(b'{"value":-15,"flag":null}', b'[-15,null]'),
    DATA.replace(b',"flag":null', b''),
]
BAD = [
    DATA.replace(b'null', b'{}'),
    DATA.replace(b'-12', b'[-12]'),
    DATA.replace(b'[1,2]', b'[1]'),
    DATA.replace(b'[1,2]', b'[1,2,3]'),
    DATA.replace(b'[1,2]', b'[1,256]'),
    DATA.replace(b'-71', b'{"value":-71}'),
    DATA.replace(b'"Stop"', b'{"Stop":0}'),
    DATA.replace(b'"Enabled"', b'{"Enabled":false}'),
    DATA.replace(b'{"value":-15,"flag":null}', b'[-15]'),
    DATA.replace(b'{"value":-15,"flag":null}', b'[]'),
    GOOD[1][:-1] + b',false]',
]
GUEST = """
from json_layouts import BINARY, JSON

def process(message):
    try:
        if message[0] == 255:
            value = BINARY.decode(message[1:])
            return BINARY.encode(JSON.decode(JSON.encode(value)))
        return JSON.encode(BINARY.decode(BINARY.encode(JSON.decode(message))))
    except ValueError:
        return b"rejected"
"""
RUST = """
use freenet_stdlib::prelude::*;
use serde::{Deserialize, Serialize};
use std::io::{self, Read, Write};
use std::collections::BTreeMap;

#[derive(Serialize, Deserialize, Eq, PartialEq, Ord, PartialOrd)]
struct Unit;
#[derive(Serialize, Deserialize)]
struct Count(i16);
#[derive(Serialize, Deserialize)]
struct Swap(u8, u8);
#[derive(Serialize, Deserialize)]
enum Change {
    Stop, Count(i16), Swap(u8, u8),
    SetValue { value: i16, flag: Option<bool> },
}
#[derive(Serialize, Deserialize)]
enum Status { Enabled }
#[derive(Serialize, Deserialize)]
struct Record {
    status: Status, unit: Unit, amount: Count, pair: Swap, events: Vec<Change>,
}

fn main() {
    let bad = BTreeMap::from([(vec![0u8], 1u8)]);
    assert!(JsonEncoder::serialize(&bad).is_err());
    let units = BTreeMap::from([(Unit, 1u8)]);
    assert!(JsonEncoder::serialize(&units).is_err());
    let mut buffer = Vec::new();
    io::stdin().read_to_end(&mut buffer).unwrap();
    if let Ok(value) = JsonEncoder::<Record>::deserialize(&buffer) {
        let json = JsonEncoder::serialize(&value).unwrap();
        let blob = BincodeEncoder::serialize(&value).unwrap();
        io::stdout().write_all(&json).unwrap();
        io::stdout().write_all(&blob).unwrap();
    }
}
"""


class LayoutTests(unittest.TestCase):
    def test_records(self):
        self.assertEqual(JSON.encode(VALUE), DATA)
        self.assertEqual(BINARY.decode(BLOB), VALUE)
        for frame in GOOD:
            self.assertEqual(JSON.decode(frame), VALUE)
        for frame in BAD:
            with self.subTest(frame=frame), self.assertRaises(ValueError):
                JSON.decode(frame)
        with self.assertRaises(ValueError):
            JsonEncoder(Swap).encode(Count(2))
        with self.assertRaises(ValueError):
            JsonEncoder(dict[Unit, bool]).decode(b'{"null":true}')

    @unittest.skipUnless(os.getenv("FREENET_TEST_RUST"), "needs Rust")
    def test_serde(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "Cargo.toml").write_text(
                CRATE.replace("sdk-schema", "sdk-json-layouts"))
            (root / "src").mkdir()
            (root / "src/main.rs").write_text(RUST)
            for frame in GOOD + BAD:
                with self.subTest(frame=frame):
                    data = subprocess.check_output(
                        ["cargo", "run", "--quiet"], cwd=root, input=frame)
                    self.assertEqual(data, DATA + BLOB if frame in GOOD
                                     else b"")

    @unittest.skipUnless(os.getenv("FREENET_TEST_POCKETPY"), "needs Zig")
    def test_guest(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            shutil.copy(Path(__file__).with_name("json_layouts.py"), root)
            guest = build(root, GUEST, "delegate")
            self.assertEqual(process(guest, b"\xff" + BLOB), BLOB)
            for frame in GOOD + BAD:
                with self.subTest(frame=frame):
                    reply = process(guest, frame)
                    self.assertEqual(reply, DATA if frame in GOOD
                                     else b"rejected")
