"""Check static Python authoring without a Rust installation."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from freenet import static


COUNTER = """
def validate(state: bytes) -> bool:
    return len(state) == 1

def update(state, data, delta):
    return max(state, data)

def summarize(state):
    return state

def get_delta(state, summary):
    return b"" if state == summary else state
"""
ECHO = "def process(message): return b'echo:' + message"


class StaticTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "project"

    def test_project(self):
        path = static.create(self.root, COUNTER)
        self.assertEqual((path / "contract.py").read_text(), COUNTER)
        self.assertEqual((path / ".freenet-backend").read_text().strip(),
                         "static")
        target = path / "src/lib.rs"
        original = target.read_text()
        self.assertIn("std::cmp::max", original)
        self.assertIn("validate(&next, params)", original)
        (path / "contract.py").write_text(COUNTER.replace("max", "min"))
        static.prepare(path)
        self.assertIn("std::cmp::min", target.read_text())
        with self.assertRaises(FileExistsError):
            static.create(self.root, COUNTER)

    def test_delegate(self):
        path = static.create(self.root, ECHO, "delegate")
        target = path / "src/lib.rs"
        original = target.read_text()
        self.assertIn("fn process_message", original)
        (path / "delegate.py").write_text("import sys")
        with self.assertRaises(ValueError):
            static.prepare(path)
        self.assertEqual(original, target.read_text())
        (path / "contract.py").write_text(COUNTER)
        with self.assertRaisesRegex(ValueError, "exactly one"):
            static.prepare(path)

    def test_reject_unsupported_source(self):
        for source in [
            "import os", "def process(msg): return print(msg)",
            "@effect\n" + ECHO, ECHO + "\n" + ECHO,
            "def process(x): return x[0]",
            "def process(x): return x if x else b''",
            "def process(x): return bytes([len(x) + x])",
            "def process(x: int): return x",
            "def process(x): return x.upper()",
            "def process(x=None): return x",
            "def process(x): return x + b'a' * 4",
            "def process(x): return bytes([2 ** 100])",
            "def process(x): return x[1:]",
            "def process(x): return x if x[0] == 1 else False",
            "def process(x): return __import__('os')",
            "def process(x): return bytes([y for y in x])",
        ]:
            with self.subTest(source=source):
                with self.assertRaisesRegex(ValueError, "Line"):
                    static.create(self.root, source, "delegate")
                self.assertFalse(self.root.exists())

    def test_missing_hooks(self):
        with self.assertRaisesRegex(ValueError, "get_delta"):
            static.translate(COUNTER.split("def get_delta")[0])
        with self.assertRaisesRegex(ValueError, "contract or delegate"):
            static.translate(COUNTER, "other")
        with self.assertRaisesRegex(ValueError, "65536"):
            static.translate(" " * 65537)

    def test_checked_operations(self):
        code = static.translate("""
def process(message, params):
    first = message[0] | params[-1]
    result = bytes([first + 1])
    return result if not (first == 255) else b""
""", "delegate")
        self.assertIn("checked_add", code)
        self.assertIn("checked_neg", code)
        self.assertIn("u8::try_from", code)
        self.assertNotIn("params[-1]", code)
