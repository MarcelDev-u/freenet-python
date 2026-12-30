// Build this check with the dependencies in test_serde.py.
use freenet_stdlib::prelude::{BincodeEncoder, Encoder};
use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;
use std::io::{self, Read, Write};

#[derive(Debug, PartialEq, Serialize, Deserialize)]
enum Status {
    Idle,
    Ready,
}

#[derive(Debug, PartialEq, Serialize, Deserialize)]
enum Event {
    Reset,
    Changed { offset: i128, data: Vec<u8> },
}

#[derive(Debug, PartialEq, Serialize, Deserialize)]
struct Record {
    serial: u128,
    status: Status,
    label: String,
    mark: char,
    coordinates: (f32, f64),
    flags: [bool; 3],
    id: [u8; 4],
    index: BTreeMap<String, Option<i32>>,
    events: Vec<Event>,
    options: Vec<Option<Option<u8>>>,
}

fn main() {
    let mut record = Record {
        serial: u128::MAX,
        status: Status::Ready,
        label: "Żółć".into(),
        mark: '🛰',
        coordinates: (0.25, -5.75),
        flags: [true, false, false],
        id: *b"rust",
        index: BTreeMap::from([("a".into(), None), ("b".into(), Some(-9))]),
        options: vec![None, Some(None), Some(Some(7))],
        events: vec![
            Event::Reset,
            Event::Changed {
                offset: i128::MIN,
                data: vec![0, 255],
            },
        ],
    };
    let mut input = Vec::new();
    io::stdin().read_to_end(&mut input).unwrap();
    let decoded = BincodeEncoder::<Record>::deserialize(&input).unwrap();
    record.flags[1] = std::env::args().nth(1).is_some();
    assert_eq!(decoded, record);
    record.flags[1] = false;
    let output = BincodeEncoder::<Record>::serialize(&record).unwrap();
    io::stdout().write_all(&output).unwrap();
}
