"""Build shared schemas without treating every dataclass as a record."""

import ast
import os
from pathlib import Path
import shutil
from struct import pack
from tempfile import TemporaryDirectory
import unittest

from freenet import _freeze, _serde_build
from tests.test_guest_serde import build, process


TYPES = """
from dataclasses import dataclass
from freenet.serde import I16

@dataclass
class Reading:
    value: I16

@dataclass
class Count:
    total: int
"""

HELPERS = """
from __future__ import annotations
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from desktop_ui import Widget

def caption(widget: Widget):
    return widget.name

@dataclass
class Reading:
    label: str
    _sdk_schema = "mine"

@dataclass
class Offset:
    value: int
"""

ENTRY = """
from dataclasses import dataclass
from helpers import Reading, Offset
from models import Reading as Sample
from freenet import JsonEncoder as Codec

@dataclass
class Group:
    samples: list[Sample]

@dataclass
class Index:
    pos: int

codec = Codec(schema=Group)

def process(data):
    if Reading._sdk_schema != "mine" or hasattr(Offset, "_sdk_schema"):
        return b"metadata changed"
    group = codec.decode(data)
    group.samples[Index(0).pos].value += Offset(1).value
    return codec.encode(group)
"""


class HelperTests(unittest.TestCase):
    def test_helpers_only(self):
        source = "# JsonEncoder\n" + HELPERS
        self.assertNotIn("Offset._sdk_schema", _serde_build.lower(source))

    def test_local_import(self):
        tree = ast.parse("""
from freenet import JsonEncoder
from helpers import Reading

def process(data):
    from models import Reading
    return JsonEncoder(Reading).decode(data)
""")
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "models.py").write_text(TYPES)
            (root / "helpers.py").write_text(HELPERS)
            modules = _freeze.sources(tree, root)
            self.assertIn("Reading._sdk_schema", modules["models"][0])
            self.assertNotIn("Reading._sdk_schema", modules["helpers"][0])

    def test_nested_width(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "models.py").write_text(TYPES.replace("value: I16",
                                                          "value: int"))
            (root / "helpers.py").write_text(HELPERS)
            for name in ("JsonEncoder", "BincodeEncoder"):
                tree = ast.parse(ENTRY.replace("JsonEncoder", name))
                with self.subTest(name=name), self.assertRaisesRegex(
                        ValueError, "numeric width"):
                    _freeze.sources(tree, root)

    @unittest.skipUnless(os.getenv("FREENET_TEST_POCKETPY") == "1"
                         and shutil.which("node"), "needs Zig and Node.js")
    def test_shared_guest(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "models.py").write_text(TYPES)
            (root / "helpers.py").write_text(HELPERS)
            for name, before, after in [
                ("JsonEncoder", b'{"samples":[{"value":6}]}',
                 b'{"samples":[{"value":7}]}'),
                ("BincodeEncoder", pack("<Qh", 1, 6),
                 pack("<Qh", 1, 7)),
            ]:
                with self.subTest(name=name):
                    entry = ENTRY.replace("JsonEncoder", name)
                    module = build(root, entry, "delegate")
                    self.assertEqual(process(module, before), after)
