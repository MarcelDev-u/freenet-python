"""Load a Rust delegate with its version and separate parameters."""

import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest

from freenet import bincode, wasm, wire
from tests.test_serde import CRATE


CODE = b"\0asm\1\0\0\0"
PARAMS = b"\xff\0"
RUST = """
use freenet_stdlib::prelude::*;
fn main() {
    let path = std::env::args().nth(1).unwrap();
    let code = DelegateCode::load_raw(std::path::Path::new(&path)).unwrap();
    let data = code.to_bytes_versioned(APIVersion::Version0_0_1).unwrap();
    let params = Parameters::from(vec![255,0]);
    let module = DelegateContainer::try_from((data.clone(), &params)).unwrap();
    let contract =
        ContractCode::load_versioned_from_bytes(data.clone()).unwrap();
    assert_eq!(contract.0.to_bytes_versioned(contract.1).unwrap(), data);
    println!("{}", serde_json::json!([
        data, module.key().encode(), module.code_hash().encode(),
        bincode::serialize(&module).unwrap(),
        bincode::serialize(&params).unwrap()
    ]));
}
"""


class DelegateModuleTests(unittest.TestCase):
    def test_roundtrip(self):
        module = wasm.WrappedDelegate(CODE, PARAMS)
        self.assertEqual(module.size, len(CODE) + len(PARAMS))
        self.assertEqual(module.key.code_hash, wire.code_hash(CODE))
        payload = module.to_versioned()
        self.assertEqual(payload, wasm.pack_versioned(CODE))
        self.assertNotEqual(module, wasm.WrappedDelegate.from_versioned(
            payload))
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "delegate.wasm"
            path.write_bytes(CODE)
            self.assertEqual(wasm.WrappedDelegate.from_raw(path, PARAMS),
                             module)
            path.write_bytes(payload)
            restored = wasm.WrappedDelegate.from_versioned(path, PARAMS)
            self.assertEqual(restored, module)
            self.assertEqual(restored.parameters, PARAMS)
        with self.assertRaises(ValueError):
            wasm.WrappedDelegate.from_versioned(payload + b"x", PARAMS)

    @unittest.skipUnless(os.getenv("FREENET_TEST_RUST"), "needs Rust")
    def test_rust(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "Cargo.toml").write_text(
                CRATE.replace("sdk-schema", "sdk-delegate-module"))
            (root / "src").mkdir()
            (root / "src/main.rs").write_text(RUST)
            (root / "delegate.wasm").write_bytes(CODE)
            data = subprocess.check_output(
                ["cargo", "run", "--quiet", "--", "delegate.wasm"], cwd=root)
        blob, address, digest, body, params = json.loads(data)
        module = wasm.WrappedDelegate.from_versioned(bytes(blob), PARAMS)
        self.assertEqual(module.key.address, address)
        self.assertEqual(module.code, CODE)
        self.assertEqual(module.to_versioned(), bytes(blob))
        self.assertEqual(wire.encode_key(module.key.code_hash), digest)
        self.assertEqual(bincode.register(CODE, PARAMS)[8:-56], bytes(body))
        self.assertEqual(bytes(params), len(PARAMS).to_bytes(8, "little")
                         + PARAMS)
