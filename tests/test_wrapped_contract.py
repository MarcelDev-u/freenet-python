"""Load the raw two-section input accepted by Rust Contract::try_from."""

import os
from pathlib import Path
from struct import pack
import subprocess
from tempfile import TemporaryDirectory
import unittest

from freenet import ContractKey, ProtocolError, encode_key, wasm
from tests.test_rust_compat import CRATE


CODE = b"\0asm\1\0\0\0"
PARAMS = b"a\0\xff"
FRAME = pack("<Q", len(PARAMS)) + PARAMS + pack("<Q", len(CODE)) + CODE
RUST = """
use freenet_stdlib::prelude::*;
use std::io::{self, Read};

fn main() {
    let mut bytes = vec![];
    io::stdin().read_to_end(&mut bytes).unwrap();
    let contract = Contract::try_from(bytes).unwrap();
    let wrapped = WrappedContract::new(contract.data.clone().into(),
                                       contract.parameters.clone());
    assert_eq!(wrapped.key(), contract.key());
    println!("{}", wrapped.key().encoded_contract_id());
    println!("{}", wrapped.code().hash_str());
    assert_eq!(wrapped.params().as_ref(), contract.parameters.as_ref());
    let code: Vec<u8> = wrapped.try_into().unwrap();
    assert_eq!(code, contract.into_code().into_bytes());
}
"""


class WrappedTests(unittest.TestCase):
    def test_sections(self):
        value = wasm.WrappedContract(CODE, PARAMS)
        self.assertEqual(value.key, ContractKey.from_code(CODE, PARAMS))
        self.assertNotEqual(value, wasm.WrappedContract(CODE))
        self.assertEqual(value.to_raw(), FRAME)
        self.assertEqual(wasm.WrappedContract.from_raw(FRAME + b"x"), value)
        empty = wasm.WrappedContract.from_raw(bytes(16))
        self.assertEqual(empty.code, b"")
        self.assertEqual(empty.parameters, b"")
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "spec"
            path.write_bytes(FRAME)
            self.assertEqual(wasm.WrappedContract.from_raw(path), value)
            path.write_bytes(wasm.pack_versioned(CODE))
            loaded = wasm.WrappedContract.from_versioned(path, PARAMS)
            self.assertEqual((loaded.code, loaded.parameters), (CODE, PARAMS))
            self.assertEqual(loaded, value)

    def test_invalid(self):
        for size in range(len(FRAME)):
            with self.assertRaises(ProtocolError):
                wasm.WrappedContract.from_raw(FRAME[:size])
        with self.assertRaises(ProtocolError):
            wasm.WrappedContract.from_raw(bytes([255]) * 8)
        with self.assertRaises(ValueError):
            wasm.WrappedContract.from_versioned(bytes(40))
        with self.assertRaises(TypeError):
            wasm.WrappedContract(CODE, bytearray())

    @unittest.skipUnless(os.getenv("FREENET_TEST_RUST"), "needs Rust")
    def test_rust(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "Cargo.toml").write_text(
                CRATE.replace("sdk-compat", "sdk-wrapped"))
            (root / "src").mkdir()
            (root / "src/main.rs").write_text(RUST)
            for code, params in [(CODE, PARAMS), (b"", b""), (CODE, b"")]:
                value = wasm.WrappedContract(code, params)
                result = subprocess.check_output(
                    ["cargo", "run", "--quiet"], cwd=root,
                    input=value.to_raw() + b"tail")
                self.assertEqual(result.decode().splitlines(),
                                 [value.key.address,
                                  encode_key(value.key.code_hash)])
