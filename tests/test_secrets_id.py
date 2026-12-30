"""Compare namespaced and regular secret IDs with Rust."""

import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest

from freenet import BincodeEncoder, DelegateKey, SecretsId, wire
from tests.test_serde import CRATE


RUST = """
use freenet_stdlib::prelude::*;
fn main() {
    let ids = [
        SecretsId::new(vec![0,255,42]),
        SecretsId::new(vec![]),
        DelegateKey::new([1;32], CodeHash::new([2;32])).into(),
    ];
    for id in ids {
        let mut b = flatbuffers::FlatBufferBuilder::new();
        let k = b.create_vector(id.key());
        let h = b.create_vector(id.hash());
        let table = b.start_table();
        b.push_slot_always(4,k);
        b.push_slot_always(6,h);
        let root = b.end_table(table);
        b.finish(root, None);
        let data = bincode::serialize(&id).unwrap();
        println!("{}",serde_json::json!([id.encode(),data,b.finished_data()]));
    }
}
"""


class SecretTests(unittest.TestCase):
    def test_key(self):
        item = SecretsId.from_key(b"private")
        self.assertEqual(item.hash, wire.code_hash(b"private"))
        self.assertNotIn("private", repr(item))
        with self.assertRaises(ValueError):
            SecretsId(b"k", bytes(31))

    def test_reject(self):
        for size in (0, 31, 33):
            b = wire._Request(128)
            b.Finish(b.table(b.CreateByteVector(b"k"),
                             b.CreateByteVector(bytes(size))))
            with self.assertRaises(wire.ProtocolError):
                SecretsId.from_flatbuffers(bytes(b.Output()))

    @unittest.skipUnless(os.getenv("FREENET_TEST_RUST"), "needs Rust")
    def test_rust(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            crate = CRATE.replace("sdk-schema", "sdk-secret-ids")
            (root / "Cargo.toml").write_text(crate.replace(
                "[dependencies]", '[dependencies]\nflatbuffers="24.12.23"'))
            (root / "src").mkdir()
            (root / "src/main.rs").write_text(RUST)
            rows = subprocess.check_output(
                ["cargo", "run", "--quiet"], cwd=root, text=True).splitlines()
        owner = DelegateKey(bytes([1]) * 32, bytes([2]) * 32)
        ids = [SecretsId.from_key(bytes([0, 255, 42])),
               SecretsId.from_key(b""), SecretsId.from_delegate(owner)]
        self.assertNotEqual(ids[1], ids[2])
        codec = BincodeEncoder(SecretsId)
        for item, row in zip(ids, rows, strict=True):
            address, data, frame = json.loads(row)
            self.assertEqual(item.address, address)
            self.assertEqual(codec.encode(item), bytes(data))
            self.assertEqual(codec.decode(bytes(data)), item)
            self.assertEqual(SecretsId.from_flatbuffers(bytes(frame)), item)
            for cut in (0, 4, 17):
                with self.assertRaises(wire.ProtocolError):
                    SecretsId.from_flatbuffers(bytes(frame[:cut]))
