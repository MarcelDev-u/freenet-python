"""Check which dependency code enters a contract or delegate."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from freenet import embedded, static, wasm


APP = """from helpers import keep as choose

def process(message):
    return choose(message)
"""
HELPERS = """from bounds import fits

def unused():
    raise RuntimeError("Not part of this module")

def keep(data):
    return data if fits(data) else b""
"""
INLINE = """def process(message):
    return message if len(message) <= 63 else b""
"""


class Imports(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.app = self.root / "example.py"
        self.app.write_text(APP)
        (self.root / "helpers.py").write_text(HELPERS)
        package = self.root / "bounds"
        package.mkdir()
        (package / "__init__.py").write_text(
            'raise RuntimeError("Do not import this package")\n'
            'from .size import check as fits\n')
        self.size = package / "size.py"
        self.size.write_text('LIMIT = 63\ndef check(x):\n    """Limit."""\n'
                             '    return len(x) <= LIMIT\n')

    def test_only_reachable_expressions(self):
        for compile_hook in (static.translate, embedded._compile):
            for src in (APP, "import helpers as h\n"
                        "def process(msg): return h.keep(msg)"):
                self.assertEqual(compile_hook(src, "delegate", root=self.root),
                                 compile_hook(INLINE, "delegate"))

    def test_refresh(self):
        for module in (static, embedded):
            path = module.create(self.root / module.__name__, INLINE,
                                 "delegate")
            (path / "delegate.py").write_text(APP)
            (path / "helpers.py").write_text("def keep(x): return x")
            module.prepare(path)
            source = path / "src"
            first = sorted(p.read_bytes() for p in source.iterdir())
            (path / "helpers.py").write_text("def keep(x): return b'a'")
            module.prepare(path)
            self.assertNotEqual(first, sorted(p.read_bytes()
                                              for p in source.iterdir()))

    def test_reject_unsupported_helpers(self):
        cases = [
            ("def check(x): return check(x)", "Recursive"),
            ("def check(x): return x == unknown", "unsupported global"),
            ("def check(x): return print(x)", "unsupported global"),
            ("def check(x): return x + 1", "Expected"),
            ("@effect\ndef check(x): return True", "plain positional"),
            ("def check(x):\n    y = x\n    return y", "one return"),
            ("def check(x, y): return x == y", "expects 2"),
        ]
        for body, error in cases:
            self.size.write_text(body)
            with self.subTest(body=body), patch("subprocess.run") as cargo:
                with self.assertRaisesRegex(ValueError, error):
                    wasm.build_file(self.app, kind="delegate")
                cargo.assert_not_called()

    def test_check_arguments_before_substitution(self):
        (self.root / "helpers.py").write_text("def keep(x): return b'a'")
        for compile_hook in (static.translate, embedded._compile):
            with self.assertRaisesRegex(ValueError, "Unknown typo"):
                compile_hook(APP.replace("choose(message)", "choose(typo)"),
                             "delegate", root=self.root)
        local = APP.replace("return choose(message)",
                            "alias = message\n    return choose(alias)")
        static.translate(local, "delegate", root=self.root)

    def test_missing_package(self):
        self.app.write_text("from unknown_sdk_package123 import fn\n"
                            "def process(x): return fn(x)")
        with self.assertRaisesRegex(ValueError, "unknown_sdk_package123"):
            wasm.build_file(self.app, kind="delegate")

    def test_no_shadow_or_side_effects(self):
        for body in ("def process(choose): return choose(choose)",
                     "def process(x): return choose(x + b'a')",
                     "def process(x): return choose(data=x)"):
            with self.assertRaises(ValueError):
                static.translate("from helpers import keep as choose\n"
                                 + body, "delegate", root=self.root)

    @unittest.skipUnless(os.getenv("FREENET_TEST_RUST") == "1",
                         "Set FREENET_TEST_RUST=1 to run Cargo")
    def test_build_file(self):
        files = set(self.root.iterdir())
        for backend in ("static", "embedded"):
            code = wasm.build_file(self.app, kind="delegate", backend=backend)
            self.assertTrue(code.startswith(b"\0asm"))
        self.assertEqual(set(self.root.iterdir()), files)
