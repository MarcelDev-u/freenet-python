"""Compare default Rust struct and enum layouts on both runtimes."""

from dataclasses import dataclass
import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory
import unittest

from freenet import JsonEncoder
from freenet.serde import Option, Some
from tests.json_layouts import (
    BINARY, JSON, Count, Record, SetValue, Status, Stop, Swap, Unit,
)
from tests.test_guest_serde import build, process
from tests.test_serde import CRATE


VALUE = Record({Count(-3): 5}, {Some(Count(7)): 8}, Status.Enabled,
               Unit(), Count(-12), Swap(1, 2),
               [Stop(), Count(-71), Swap(1, 2), SetValue(-15, None)])
DATA = (b'{"counts":{"-3":5},"extra":{"7":8},"status":"Enabled",'
        b'"unit":null,"amount":-12,"pair":[1,2],"events":'
        b'["Stop",{"Count":-71},{"Swap":[1,2]},'
        b'{"SetValue":{"value":-15,"flag":null}}]}')
BLOB = BINARY.encode(VALUE)
GOOD = [
    DATA,
    (b'[{"-3":5},{"7":8},"Enabled",null,-12,[1,2],'
     + DATA.split(b'"events":')[1][:-1] + b']'),
    DATA.replace(b'"Enabled"', b'{"Enabled":null}'),
    DATA.replace(b'"Stop"', b'{"Stop":null}'),
    DATA.replace(b'{"value":-15,"flag":null}', b'[-15,null]'),
    DATA.replace(b',"flag":null', b''),
]
BAD = [
    DATA.replace(b'null', b'{}'),
    DATA.replace(b'"-3"', b'"-32769"'),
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
use std::io;
use std::collections::BTreeMap;

#[derive(Serialize, Deserialize, Eq, PartialEq, Ord, PartialOrd)]
struct Unit;
#[derive(Serialize, Deserialize, Eq, PartialEq, Ord, PartialOrd)]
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
    counts: BTreeMap<Count, u8>,
    extra: BTreeMap<Option<Count>, u8>,
    status: Status, unit: Unit, amount: Count, pair: Swap, events: Vec<Change>,
}

fn main() {
    let bad = BTreeMap::from([(vec![0u8], 1u8)]);
    assert!(JsonEncoder::serialize(&bad).is_err());
    let units = BTreeMap::from([(Unit, 1u8)]);
    assert!(JsonEncoder::serialize(&units).is_err());
    let frames: Vec<Vec<u8>> = serde_json::from_reader(io::stdin()).unwrap();
    let mut replies = Vec::new();
    for frame in frames {
        let reply = JsonEncoder::<Record>::deserialize(&frame).ok().map(|v| {
            let mut data = JsonEncoder::serialize(&v).unwrap();
            data.extend(BincodeEncoder::serialize(&v).unwrap());
            data
        });
        replies.push(reply);
    }
    serde_json::to_writer(io::stdout(), &replies).unwrap();
}
"""


class LayoutTests(unittest.TestCase):
    def test_marker_field(self):
        for slots in (True, False):
            @dataclass(slots=slots)
            class Flags:
                _sdk_positional: bool = True

            for mode in ("strict", "rust"):
                codec = JsonEncoder(Flags, compatibility=mode)
                wire = b'{"_sdk_positional":true}'
                self.assertEqual(codec.encode(Flags()), wire)
                self.assertEqual(codec.decode(wire), Flags())
                with self.assertRaises(ValueError):
                    JsonEncoder(dict[Flags, bool]).encode({})

    @unittest.skipUnless(os.getenv("FREENET_TEST_POCKETPY"), "needs Zig")
    def test_guest_marker_field(self):
        source = """
from dataclasses import dataclass
from freenet import JsonEncoder
@dataclass
class Flags:
    _sdk_positional: bool = True
codec = JsonEncoder(Flags)
def process(data):
    return codec.encode(Flags())
"""
        with TemporaryDirectory() as tmp:
            module = build(Path(tmp), source, "delegate")
            self.assertEqual(process(module, b"x"),
                             b'{"_sdk_positional":true}')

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
        with self.assertRaises(ValueError):
            JsonEncoder(dict[Option[Count], bool]).encode({None: True})

    @unittest.skipUnless(os.getenv("FREENET_TEST_RUST"), "needs Rust")
    def test_serde(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "Cargo.toml").write_text(
                CRATE.replace("sdk-schema", "sdk-json-layouts"))
            (root / "src").mkdir()
            (root / "src/main.rs").write_text(RUST)
            frames = json.dumps([list(data) for data in GOOD + BAD])
            output = subprocess.check_output(
                ["cargo", "run", "--quiet"], cwd=root, input=frames.encode())
            expected = [list(DATA + BLOB)] * len(GOOD) + [None] * len(BAD)
            self.assertEqual(json.loads(output), expected)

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
