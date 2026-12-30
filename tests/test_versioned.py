"""Check the shared contract and delegate envelope."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from freenet import wasm, wire


class VersionTests(unittest.TestCase):
    def test_roundtrip(self):
        code = b"\0asm\1\0\0\0"
        data = wasm.pack_versioned(code)
        self.assertEqual(data, bytes(8) + wire.code_hash(code) + code)
        self.assertEqual(wasm.load_versioned(data), (code, "0.0.1"))
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "app"
            path.write_bytes(data)
            self.assertEqual(wasm.load_versioned(path)[0], code)

    def test_invalid(self):
        data = wasm.pack_versioned(b"sample")
        with self.assertRaises(ValueError):
            wasm.pack_versioned(b"", "1.0.0")
        for bad in (b"", data[:39], b"1" + data[1:], data[:-1], data + b"x"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                wasm.load_versioned(bad)
