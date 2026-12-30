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
            ("def check(x):\n    y = x", "return"),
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

    def check_inline(self, helper, expression, expected):
        (self.root / "helpers.py").write_text(helper)
        entry = "from helpers import keep\ndef process(m): return "
        inline = "def process(m): return " + expected
        for compiler in (static.translate, embedded._compile):
            with self.subTest(compiler=compiler.__module__):
                self.assertEqual(compiler(entry + expression, "delegate",
                                          root=self.root),
                                 compiler(inline, "delegate"))

    def test_guard_locals_and_defaults(self):
        helper = """
def at_most(n, limit=63):
    return n <= limit

def keep(data, fallback=b"", limit=63):
    size: int = len(data)
    valid = at_most(size, limit)
    if not valid:
        return fallback
    if data == b"x":
        result = b"special"
        return result
    return data
"""
        self.check_inline(helper, "keep(m)",
                          'b"" if not len(m) <= 63 else '
                          '(b"special" if m == b"x" else m)')
        self.check_inline(helper, "keep(m, b'!', 2)",
                          'b"!" if not len(m) <= 2 else '
                          '(b"special" if m == b"x" else m)')

    def test_nested_calls(self):
        helper = """
def head(data):
    return data[0]

def keep(data, yes=True):
    if len(data) == 0:
        return b""
    else:
        first = head(data)
        n = min(first, 9)
        return bytes([n])
"""
        self.check_inline(helper, "keep(m)",
                          'b"" if len(m) == 0 else bytes([min(m[0], 9)])')
        self.check_inline('def keep(x): return x + b"!"',
                          'keep(keep(m))', 'm + b"!" + b"!"')

    def test_preserve_eager_order(self):
        cases = [
            ("return b'ignored'", "keep(m[0])"),
            ("return b'x' if True else bytes([x])", "keep(m[0])"),
            ("return bytes([x, x])", "keep(m[0])"),
            ("unused = x[0]; return b'ok'", "keep(m)"),
            ("a = x[0]; b = x[1]; return bytes([b, a])", "keep(m)"),
            ("a = x[0]; return b'' if len(x) == 0 else bytes([a])",
             "keep(m)"),
        ]
        for body, call in cases:
            (self.root / "helpers.py").write_text("def keep(x): " + body)
            for compiler in (static.translate, embedded._compile):
                with self.subTest(body=body, call=call, compiler=compiler):
                    with self.assertRaisesRegex(ValueError, "eager"):
                        compiler("from helpers import keep\n"
                                 "def process(m): return " + call,
                                 "delegate", root=self.root)

    def test_expansion_stays_bounded(self):
        body = "def keep(x):\n    n0 = x[0]\n"
        for i in range(50):
            body += f"    n{i+1} = n{i} + n{i}\n"
        for result in ('b""', 'bytes([n50])'):
            (self.root / "helpers.py").write_text(
                body + "    return " + result)
            with self.assertRaisesRegex(ValueError, "eager"):
                static.translate(APP, "delegate", root=self.root)

    def test_reject_unsafe_functions(self):
        for body in (
            "def keep(x, y=side_effect()): return x",
            "def keep(x): x = x + b'b'; return x",
            "def keep(x): a = x; a = b'a'; return a",
            "def keep(x): a = a; return x",
            "def keep(x): print(x); return x",
            "def keep(x): return x; y = x",
            "def keep(x):\n    if len(x) == 0: a = b''\n    return a",
        ):
            (self.root / "helpers.py").write_text(body)
            with self.subTest(body=body), self.assertRaises(ValueError):
                static.translate(APP, "delegate", root=self.root)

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
