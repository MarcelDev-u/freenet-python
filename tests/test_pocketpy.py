"""Check Python guest builds without importing user code."""

import ast
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from freenet import _freeze, pocketpy, wasm


CONTRACT = """
from rules import newer


def validate(state):
    return len(state) == 1


def update(state, data, delta):
    for candidate in [state, data]:
        if newer(candidate, state):
            state = candidate
    return state


def summarize(state):
    return state


def get_delta(state, summary):
    return b"" if summary == state else state
"""
DELEGATE = """
def process(message, parameters):
    return bytes([value ^ parameters[0] for value in message])
"""


def contract(root):
    folder = root / "rules"
    folder.mkdir()
    (folder / "__init__.py").write_text("from rules.compare import newer")
    (folder / "compare.py").write_text(
        "def newer(x, y):\n    return x[0] > y[0]\n")
    entry = root / "contract.py"
    entry.write_text(CONTRACT)
    return entry


class GuestTests(unittest.TestCase):
    def test_identifier(self):
        source = "def process(data):\n    ilość = data\n    return ilość"
        with self.assertRaisesRegex(ValueError, "ilość"):
            pocketpy.translate(source, "delegate")
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "helper.py").write_text(source, encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "ilość"):
                _freeze.sources(ast.parse("import helper"), root)
        pocketpy.translate(source.replace("ilość", "字") + "  # ilość",
                           "delegate")
        pocketpy.translate('def process(data): return "ilość".encode()',
                           "delegate")

    def test_package(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            contract(root)
            (root / "rules/compare.py").write_text(
                "raise RuntimeError('do not run me')")
            modules = _freeze.sources(ast.parse(CONTRACT), root)
            self.assertEqual(set(modules), {"rules", "rules.compare"})
            self.assertTrue(modules["rules"][1])
            self.assertFalse(modules["rules.compare"][1])

    def test_missing(self):
        with self.assertRaisesRegex(ValueError, "missing_guest_module"):
            pocketpy._bridge("import missing_guest_module", Path("."))

    def test_guest_imports(self):
        tree = ast.parse("import bisect\nfrom freenet.guest import compose")
        modules = _freeze.sources(tree, Path("."))
        self.assertEqual(set(modules), {"freenet", "freenet.guest"})
        self.assertEqual(modules["freenet"], ("", True))

    def test_future(self):
        with self.assertRaisesRegex(ValueError, "__future__"):
            pocketpy._bridge("from __future__ import division", Path("."))

    def test_signatures(self):
        with self.assertRaisesRegex(ValueError, "arguments"):
            pocketpy.translate("def process(): pass", "delegate")
        with self.assertRaisesRegex(ValueError, "Missing hooks"):
            pocketpy.translate(DELEGATE, "contract")

    @unittest.skipUnless(os.getenv("FREENET_TEST_POCKETPY"), "needs Zig")
    def test_guest(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            code = wasm.build_file(contract(root), backend="pocketpy")
            self.assertIn(b"blueloveTH", code)
            self.assertTrue(code.startswith(b"\0asm"))
            project = wasm.create(root / "agent", "delegate",
                                  backend="pocketpy", source=DELEGATE)
            self.assertIn(b"blueloveTH", wasm.build(project))

    @unittest.skipUnless(os.getenv("FREENET_TEST_POCKETPY"), "needs Zig")
    def test_change_only_dependency(self):
        with TemporaryDirectory() as tmp:
            project = wasm.create(Path(tmp) / "app", backend="pocketpy",
                                  source=CONTRACT)
            contract(project)
            before = wasm.build(project)
            module = project / "rules/compare.py"
            module.write_text("def newer(x, y): return x[0] < y[0]")
            self.assertTrue(before != wasm.build(project))
