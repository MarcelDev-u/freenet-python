"""Build Python contracts with a Rust update hook."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from freenet import wasm


SOURCE = """
def validate(state):
    return len(state) == 1


def update(state, data, delta):
    ...


def summarize(state):
    return state


def get_delta(state, summary):
    return b"" if state == summary else state
"""
RUST = """pub(super) fn update(
    state: &[u8], data: &[u8], _: bool, _: &[u8],
) -> Option<Vec<u8>> {
    if data.len() != state.len() { return None; }
    Some(state.iter().zip(data).map(|(a, b)| a | b).collect())
}
"""


class HybridTests(unittest.TestCase):
    def test_rust_delegate_needs_no_interpreter(self):
        with TemporaryDirectory() as tmp:
            path = wasm.create(Path(tmp) / "rust", kind="delegate",
                               backend="embedded",
                               source="def process(message): ...")
            lib = (path / "src/lib.rs").read_text()
            self.assertIn("native_process", lib)
            self.assertNotIn("enum Value", lib)

    def test_select_one_hook(self):
        for backend in ("static", "embedded"):
            with self.subTest(backend=backend), TemporaryDirectory() as tmp:
                path = wasm.create(Path(tmp) / "project", backend=backend,
                                   source=SOURCE)
                src = path / "src"
                hook = src / "update.rs"
                hook.write_text(RUST)
                compiler = wasm._backend(backend)
                compiler.prepare(path)
                generated = (src / "lib.rs").read_text()
                self.assertIn('path = "update.rs"', generated)
                self.assertIn("fn summarize(", generated)
                self.assertFalse((src / "update.bin").exists())
                if os.environ.get("FREENET_TEST_RUST") == "1":
                    self.assertTrue(wasm.build(path).startswith(b"\0asm"))
                (path / "contract.py").write_text(
                    SOURCE.replace("...", "return max(state, data)"))
                compiler.prepare(path)
                self.assertNotIn("native_update", (src / "lib.rs").read_text())
                self.assertEqual(hook.read_text(), RUST)
