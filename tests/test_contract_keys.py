"""Use an existing contract hash without downloading the code."""

import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest

from freenet import ContractKey, Response, bincode, wire
from tests.test_api import Script
from tests.test_serde import CRATE


CODE = b"\0asm\1\0\0\0"
PARAMS = b"\0\xff"
HASH = wire.code_hash(CODE)
ID = wire.contract_id(CODE, PARAMS)
RUST = """
use freenet_stdlib::prelude::*;
fn main() {
    let code = ContractCode::from(vec![0,97,115,109,1,0,0,0]);
    let params = Parameters::from(vec![0,255]);
    let key = ContractKey::from_params_and_code(&params, &code);
    let digest = key.encoded_code_hash();
    let from_hash = ContractKey::from_params(digest.clone(), params).unwrap();
    assert_eq!(key.id(), from_hash.id());
    println!("{} {}", key.encoded_contract_id(), digest);
}
"""


class ContractKeys(unittest.IsolatedAsyncioTestCase):
    def test_key(self):
        key = ContractKey.from_code(CODE, PARAMS)
        self.assertEqual((key.instance, key.code_hash), (ID, HASH))
        self.assertEqual(key.address, wire.encode_key(ID))
        for digest in (HASH, wire.encode_key(HASH)):
            other = ContractKey.from_hash(digest, PARAMS)
            self.assertEqual(other, key)
            self.assertEqual(other.code_hash, HASH)
        for bad in (b"", HASH[:-1], HASH + b"\0", "1"):
            with self.assertRaises(ValueError):
                ContractKey.from_hash(bad)
            with self.assertRaises(ValueError):
                ContractKey(bad, HASH)

    async def test_updates(self):
        key = ContractKey.from_hash(HASH, PARAMS)
        for mod in (wire, bincode):
            self.assertEqual(mod.update(key, b"d"),
                             mod.update(ID, b"d", code_hash=HASH))
            with self.assertRaises(ValueError):
                mod.update(key, b"d", code_hash=bytes(32))
        ack = Response("update", ID)
        client = Script(ack, ack, ack)
        await client.update(key, b"d")
        await client[key].write(b"d")
        await client[key].delta(b"d")
        self.assertEqual(client.frames, [
            wire.update(key, b"d"), wire.update(key, b"d"),
            wire.update(key, b"d", delta=True),
        ])
        client._remember(ID, bytes(32))
        with self.assertRaises(ValueError):
            await client[key].write(b"d")

    @unittest.skipUnless(os.getenv("FREENET_TEST_RUST"), "needs Rust")
    def test_rust(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "Cargo.toml").write_text(
                CRATE.replace("sdk-schema", "sdk-full-keys"))
            (root / "src").mkdir()
            (root / "src/main.rs").write_text(RUST)
            output = subprocess.check_output(
                ["cargo", "run", "--quiet"], cwd=root, text=True)
        address, digest = output.split()
        key = ContractKey.from_hash(digest, PARAMS)
        self.assertEqual(key.address, address)
        self.assertEqual(key.code_hash, HASH)
