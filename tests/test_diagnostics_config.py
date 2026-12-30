"""Compare the three Rust diagnostic presets with Python."""

import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest

from freenet import ContractKey, Diagnostics
from tests.test_serde import CRATE


RUST = """
use freenet_stdlib::client_api::NodeDiagnosticsConfig as Config;
use freenet_stdlib::prelude::*;
fn main() {
    let key = ContractKey::from_id_and_code(
        ContractInstanceId::new([1;32]), CodeHash::new([2;32]));
    let values = [Config::basic_status(), Config::full(),
                  Config::for_update_propagation_debugging(key)];
    for value in values {
        let data = bincode::serialize(&value).unwrap();
        println!("{}", serde_json::json!(data));
    }
}
"""

KEY = ContractKey(bytes([1]) * 32, bytes([2]) * 32)


class ConfigTests(unittest.TestCase):
    def test_scoped_report(self):
        debug = Diagnostics.for_update_propagation_debugging(KEY)
        self.assertEqual(debug.contracts, ((KEY.instance, KEY.code_hash),))
        self.assertNotEqual(debug, Diagnostics.full())
        self.assertEqual(Diagnostics.basic_status(), Diagnostics())
        self.assertEqual(debug.encode()[11:75], KEY.instance + KEY.code_hash)

    @unittest.skipUnless(os.getenv("FREENET_TEST_RUST"), "needs Rust")
    def test_rust(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "Cargo.toml").write_text(
                CRATE.replace("sdk-schema", "sdk-diagnostics-presets"))
            (root / "src").mkdir()
            (root / "src/main.rs").write_text(RUST)
            rows = subprocess.check_output(
                ["cargo", "run", "--quiet"], cwd=root).splitlines()
        values = [Diagnostics.basic_status(), Diagnostics.full(),
                  Diagnostics.for_update_propagation_debugging(KEY)]
        self.assertEqual([x.encode() for x in values],
                         [bytes(json.loads(row)) for row in rows])
