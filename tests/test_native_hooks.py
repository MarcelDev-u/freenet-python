"""Check project selection, compilation and cleanup for C and C++ hooks."""

import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from freenet import _native_hooks, wasm
from tests.test_hybrid import RUST, SOURCE


UPDATE = """
#ifdef __cplusplus
extern "C"
#endif
uint8_t merge(uint8_t, uint8_t);

int32_t freenet_update(
    const uint8_t *state, size_t n, const uint8_t *data, size_t m,
    int32_t delta, const uint8_t *params, size_t k,
    uint8_t *out, size_t capacity
) {
    if (m != n) return -1;
    if (out) {
        if (capacity < n) return -1;
        for (size_t i = 0; i < n; ++i) out[i] = merge(state[i], data[i]);
    }
    return n;
}
"""
HELPER = """
#ifdef __cplusplus
extern "C"
#endif
uint8_t merge(uint8_t a, uint8_t b) { return a | b; }
"""


def project(path, backend, ext):
    root = wasm.create(path, backend=backend, source=SOURCE)
    src = root / "src"
    (src / f"update.{ext}").write_text(UPDATE)
    (src / "native").mkdir()
    helper = "merge.cpp" if ext == "c" else "merge.c"
    (src / "native" / helper).write_text(HELPER)
    return root


class NativeHooks(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "my contract"

    def test_compiler_selection(self):
        with patch.dict(os.environ, {"FREENET_ZIG": "/path to/zig"},
                        clear=True):
            self.assertEqual(_native_hooks._compiler(True)[:2],
                             ["/path to/zig", "c++"])
            os.environ["FREENET_CLANG"] = "clang"
            with self.assertRaisesRegex(ValueError, "FREENET_ZIG"):
                _native_hooks._compiler(False)
            del os.environ["FREENET_ZIG"]
            self.assertIn("--target=wasm32-unknown-unknown",
                          _native_hooks._compiler(False))

    def test_conflict(self):
        src = project(self.path, "static", "c") / "src"
        for other in ("update.cpp", "update.rs"):
            hook = src / other
            hook.write_text(RUST)
            with self.assertRaisesRegex(ValueError, "Choose one"):
                wasm.build(self.path)
            self.assertEqual(hook.read_text(), RUST)
            hook.unlink()
        (src / "update.c").unlink()
        with self.assertRaisesRegex(ValueError, "update"):
            wasm.build(self.path)

    @patch("freenet._native_hooks._compile")
    def test_restore_after_link_error(self, compile_file):
        src = project(self.path, "embedded", "cpp") / "src"
        original = (src / "lib.rs").read_bytes()
        with self.assertRaisesRegex(RuntimeError, "failed"):
            with _native_hooks.prepare(self.path) as objects:
                self.assertEqual(len(objects), 2)
                generated = (src / "lib.rs").read_text()
                self.assertIn("fn freenet_update(", generated)
                raise RuntimeError("failed")
        self.assertFalse(objects[0].parent.exists())
        self.assertEqual(compile_file.call_count, 2)
        self.assertEqual((src / "lib.rs").read_bytes(), original)
        self.assertFalse((src / "update.rs").exists())

    @patch("freenet._native_hooks._compile")
    def test_inactive_files(self, compile_file):
        project(self.path, "static", "c")
        (self.path / "contract.py").write_text(
            SOURCE.replace("...", "return state"))
        with patch("freenet.wasm._cargo", return_value=b"test"):
            self.assertEqual(wasm.build(self.path), b"test")
        compile_file.assert_not_called()

    @unittest.skipUnless(os.getenv("FREENET_TEST_NATIVE") == "1",
                         "Set FREENET_TEST_NATIVE=1 for C and C++ builds")
    def test_rebuild_helpers(self):
        for backend, ext in (("static", "c"), ("embedded", "cpp")):
            with self.subTest(backend=backend):
                root = project(self.path / backend, backend, ext)
                code = wasm.build(root)
                self.assertTrue(code.startswith(b"\0asm"))
                helper = next((root / "src/native").iterdir())
                helper.write_text(HELPER.replace("a | b", "a & b"))
                self.assertNotEqual(wasm.build(root, locked=True), code)
                helper.unlink()
                with self.assertRaises(subprocess.CalledProcessError):
                    wasm.build(root)
