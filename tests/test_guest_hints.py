"""Use shared Python annotations without desktop dependencies."""

import os
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import unittest

from freenet import pocketpy
from tests.test_guest_serde import build, process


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
            self.assertIn("reading.py", bridge)
            self.assertNotIn("desktop_ui", bridge)
            self.assertNotIn("__future__", bridge)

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
            module = build(root, SOURCE, "delegate")
            self.assertEqual(process(module, b"abc"), b"ok:abc")
            self.assertEqual(helper.read_text(), HELPER)
            self.assertEqual((root / "delegate.py").read_text(), SOURCE)
