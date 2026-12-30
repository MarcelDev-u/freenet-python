"""Compare the declared host imports and a compiled guest."""

import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest

from freenet.host_imports import DECLARED_HOST_IMPORTS, HostImport
from freenet.host_imports import inspect_imports
from tests.test_contract_host import PROBE, build
from tests.test_rust_compat import CRATE


HEADER = b"\0asm\1\0\0\0"


class ImportTests(unittest.TestCase):
    def test_sections(self):
        item = b"\x02\x07\x01\x01a\x01b\0\0"
        self.assertEqual(inspect_imports(HEADER), ())
        expected = (HostImport("a", "b"),)
        self.assertEqual(inspect_imports(HEADER + item), expected)
        for bad in (item[:-1], item + item, item[:-2] + b"\x01\x00",
                    b"\x02\x02\x01\x08", b"\x02\x02\x00\x00"):
            with self.assertRaises(ValueError):
                inspect_imports(HEADER + bad)

    @unittest.skipUnless(os.getenv("FREENET_TEST_RUST"), "needs Rust")
    def test_rust(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "Cargo.toml").write_text(CRATE.replace(
                "sdk-compat", "sdk-imports"))
            (root / "src").mkdir()
            (root / "src/main.rs").write_text("""
fn main() {
    for entry in freenet_stdlib::host_imports::DECLARED_HOST_IMPORTS {
        println!("{} {}", entry.module, entry.name);
    }
}
""")
            lines = subprocess.check_output(
                ["cargo", "run", "--quiet"], cwd=root, text=True)
            imports = tuple(HostImport(*s.split()) for s in lines.splitlines())
            self.assertEqual(imports, DECLARED_HOST_IMPORTS)

    @unittest.skipUnless(os.getenv("FREENET_TEST_POCKETPY"), "needs Zig")
    def test_guest(self):
        with self.assertWarns(RuntimeWarning):
            imports = inspect_imports(build(PROBE))
        self.assertLessEqual(set(imports), set(DECLARED_HOST_IMPORTS))
        self.assertIn(HostImport("freenet_time", "__frnt__time__utc_now"),
                      imports)
