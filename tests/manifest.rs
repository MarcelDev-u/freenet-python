use freenet_stdlib::prelude::DelegateManifest;
use std::io::{self, BufRead};

fn main() {
    for line in io::stdin().lock().lines() {
        let out = DelegateManifest::from_bytes(line.unwrap().as_bytes())
            .map(|m| m.to_bytes())
            .unwrap_or_else(|_| b"null".to_vec());
        println!("{}", String::from_utf8(out).unwrap());
    }
}
