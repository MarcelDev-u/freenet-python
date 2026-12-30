"""Use shared Python annotations without desktop dependencies."""

import os
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import unittest

from freenet import pocketpy, wasm
from tests.test_guest_serde import process


SOURCE = """
from __future__ import annotations
from typing import TYPE_CHECKING as checking
if checking:
    from desktop_app import Dashboard
else:
    from reading import label

def process(data: bytes):
    return label(data)
"""

HELPER = """
from __future__ import annotations
import typing as t
if t.TYPE_CHECKING:
    from desktop_ui import Display

def debug(screen: Display):
    return screen.name

def label(data):
    return b"ok:" + data
"""


class HintTests(unittest.TestCase):
    def test_imports(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "reading.py").write_text(HELPER)
            bridge = pocketpy._bridge(SOURCE, root)
            self.assertIn(pocketpy._quote("reading.py"), bridge)
            self.assertNotIn(pocketpy._quote("desktop_ui")[1:-1], bridge)
            self.assertNotIn(pocketpy._quote("__future__")[1:-1], bridge)

    def test_scope(self):
        pocketpy._bridge("""
from typing import TYPE_CHECKING

def local():
    TYPE_CHECKING = True
    return TYPE_CHECKING

if TYPE_CHECKING:
    TYPE_CHECKING = False
else:
    answer = 42

if TYPE_CHECKING:
    import desktop_only
""", Path("."))

    def test_runtime_imports(self):
        for prefix in ("TYPE_CHECKING = True",
                       "from typing import TYPE_CHECKING\nTYPE_CHECKING = 1",
                       "from myflags import TYPE_CHECKING"):
            source = prefix + "\nif TYPE_CHECKING:\n    import missing_app"
            with self.assertRaisesRegex(ValueError, "missing_app"):
                pocketpy._bridge(source, Path("."))
        with self.assertRaisesRegex(ValueError, "missing_app"):
            pocketpy._bridge("import typing\nif not typing.TYPE_CHECKING:"
                             "\n    import missing_app", Path("."))

    @unittest.skipUnless(os.getenv("FREENET_TEST_POCKETPY") and
                         shutil.which("node"), "needs Zig and Node.js")
    def test_guest(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            helper = root / "reading.py"
            helper.write_text(HELPER)
            path = root / "delegate.py"
            path.write_text(SOURCE)
            module = path.with_suffix(".wasm")
            module.write_bytes(wasm.build_file(
                path, kind="delegate", backend="auto"))
            self.assertEqual(process(module, b"abc"), b"ok:abc")
            self.assertEqual(helper.read_text(), HELPER)
            self.assertEqual((root / "delegate.py").read_text(), SOURCE)
