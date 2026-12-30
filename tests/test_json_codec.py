"""Compare JSON acceptance with the Rust SDK."""

import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest

from freenet import JSON
from tests.test_rust_compat import CRATE


INVALID = (
    b"1e400", b"-1e400", b"[-1e500]", b'{"a":1e309,"a":0}',
    br'"\ud800"', br'{"x":[{"\uDFFF":0}]}', br'{"a":"\ud800","a":0}',
    br'["\uD801\uDa00"]', br'"\\\ud800"', b'NaN', b'Infinity',
)
VALID = (
    br'"\ud83d\uDE00"', br'"\\ud800"', br'"\uD800\uDC00\uDBFF\uDFFF"',
    br'{"\uD801\uDfff":[1e-500,1.25]}', b"1e308", b"null",
)


class JsonTests(unittest.TestCase):
    def test_decode(self):
        for raw in INVALID:
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                JSON.decode(raw)
        for raw in VALID:
            value = JSON.decode(raw)
            self.assertEqual(JSON.decode(JSON.encode(value)), value)

    @unittest.skipUnless(os.getenv("FREENET_TEST_RUST") == "1", "needs Cargo")
    def test_rust(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "Cargo.toml").write_text(CRATE.replace(
                "sdk-compat", "sdk-json-codec"))
            (root / "src").mkdir()
            (root / "src/main.rs").write_text("""
use freenet_stdlib::prelude::{Encoder, JsonEncoder};
fn main() {
    for line in std::io::stdin().lines() {
        let data = line.unwrap();
        let value = JsonEncoder::<serde_json::Value>::deserialize(
            data.as_bytes()
        );
        println!("{}", value.is_ok());
    }
}
""")
            result = subprocess.check_output(
                ["cargo", "run", "--quiet"], cwd=root,
                input=b"\n".join(INVALID + VALID))
            self.assertEqual(result.splitlines(), [b"false"] * len(INVALID)
                             + [b"true"] * len(VALID))
