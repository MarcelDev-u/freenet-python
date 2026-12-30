use freenet_stdlib::prelude::{Encoder, JsonEncoder};
use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;
use std::io::{self, Read, Write};

#[derive(Serialize, Deserialize)]
enum Status {
    Idle,
    Ready,
}

#[derive(Serialize, Deserialize)]
enum Event {
    Reset,
    Changed { data: Vec<u8> },
}

#[derive(Serialize, Deserialize)]
struct Group {
    scores: Vec<i16>,
    alias: Option<String>,
}

#[derive(Serialize, Deserialize)]
struct Record {
    serial: u128,
    status: Status,
    label: String,
    mark: char,
    weight: f32,
    groups: BTreeMap<String, Group>,
    events: Vec<Event>,
    count: u8,
}

fn main() {
    let mut buffer = Vec::new();
    io::stdin().read_to_end(&mut buffer).unwrap();
    let Ok(mut record) = JsonEncoder::<Record>::deserialize(&buffer) else {
        return;
    };
    record.count += 1;
    let bytes = JsonEncoder::<Record>::serialize(&record).unwrap();
    io::stdout().write_all(&bytes).unwrap();
}
