use freenet_stdlib::prelude::*;
use std::io::{self, Read};

fn main() {
    let mut input = Vec::new();
    io::stdin().read_to_end(&mut input).unwrap();
    let (contract, version) = ContractCode::load_versioned_from_bytes(input.clone()).unwrap();
    let (delegate, _) = DelegateCode::load_versioned_from_bytes(input.clone()).unwrap();
    assert_eq!(contract.to_bytes_versioned(version).unwrap(), input);
    assert_eq!(delegate.to_bytes_versioned(version).unwrap(), input);
    let manifest = DelegateManifest::from_wasm(contract.data())
        .unwrap()
        .unwrap();
    let schedule: Vec<_> = manifest
        .effective_wakeups()
        .into_iter()
        .map(|(tag, interval)| (String::from_utf8(tag).unwrap(), interval.as_secs()))
        .collect();
    println!(
        "{}",
        serde_json::json!([version.to_string(), manifest, schedule, manifest.to_bytes()])
    );
}
