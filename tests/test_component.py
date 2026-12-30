"""Compare the root component hooks with the Rust byte adapters."""

import os
from pathlib import Path
import shutil
from struct import pack
import subprocess
from tempfile import TemporaryDirectory
import unittest

from freenet.guest import Update
from freenet.typed import Field
from tests.test_batch import batch, runner
from tests.test_guest_serde import build
from tests.test_serde import CRATE


SOURCE = """
from freenet import BincodeEncoder
from freenet.serde import U8
from freenet.typed import Field


class Counter:
    def validate(self, value, ctx):
        return value <= 100

    def merge(self, value, changes, ctx):
        change = changes[0]
        if change.has_state:
            value += change.state
        if change.has_delta:
            value += change.delta
        return value

    def summarize(self, value, ctx):
        return value

    def delta(self, value, known, ctx):
        return max(0, value - known)


def identity(p):
    return bytes([p] * 32)


number = BincodeEncoder(U8)
model = Field(Counter(), number).as_contract(identity, number)


def validate(state, params, related):
    return model.validate(state, params, related)


def update_batch(state, updates, params):
    return model.update_batch(state, updates, params)


def summarize(state, params):
    return model.summarize(state, params)


def get_delta(state, summary, params):
    return model.get_delta(state, summary, params)
"""

CASES = [(None, b"\x03", None), (None, None, b"\x04"),
         (None, b"\x05", b"\x06")]


class ComponentTests(unittest.TestCase):
    def test_context(self):
        key = bytes(32)

        class Check:
            def validate(self, value, ctx):
                return ctx.status(key) == "not_found"

            def merge(self, value, changes, ctx):
                return ctx.record["state"] + ctx.related[key]

        root = Field(Check()).as_contract(lambda p: key)
        self.assertTrue(root.validate(b"", related={key: None}))
        self.assertFalse(root.validate(b""))
        updates = [Update(delta=b""), Update(delta=b""),
                   Update(key, state=b"x")]
        self.assertEqual(root.update_batch(b"a", updates), b"axx")
        with self.assertRaises(ValueError):
            Update()

    @unittest.skipUnless(os.getenv("FREENET_TEST_RUST"), "needs Rust")
    def test_rust(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = CRATE.replace("sdk-schema", "sdk-component-proof")
            config = config.replace('freenet-stdlib = "=0.12.4"',
                                    'freenet-stdlib = {version="=0.12.4",'
                                    'features=["unstable"]}')
            (root / "Cargo.toml").write_text(config)
            (root / "src").mkdir()
            shutil.copyfile(Path(__file__).with_name("component.rs"),
                            root / "src/main.rs")
            expected = subprocess.check_output(
                ["cargo", "run", "--quiet"], cwd=root)
        scope = {}
        exec(SOURCE, scope)
        model = scope["model"]
        self.assertEqual(model.instance_id(2), b"\x02" * 32)
        params = b"\x02"
        self.assertTrue(model.validate(b"\x04", params))
        self.assertFalse(model.validate(b"\xff", params))
        updates = [Update(*case) for case in CASES]
        value = model.update_batch(b"\x04", updates, params)
        summary = model.summarize(b"\x04", params)
        delta = model.get_delta(value, summary, params)
        self.assertEqual(value + summary + delta, expected)

    @unittest.skipUnless(os.getenv("FREENET_TEST_POCKETPY") and
                         shutil.which("node"), "needs Zig and Node.js")
    def test_guest(self):
        with TemporaryDirectory() as tmp:
            module = build(Path(tmp), SOURCE, "contract")

            def call(name, kind, *args):
                return subprocess.check_output(
                    ["node", "-e", runner(name, kind), module, "02"]
                    + [arg.hex() for arg in args])

            self.assertEqual(call("validate_state", 0, b"\x04", bytes(8)),
                             bytes(8))
            self.assertEqual(call("update_state", 2, b"\x04", batch(CASES)),
                             pack("<IBQBQ", 0, 1, 1, 22, 0))
            self.assertEqual(call("summarize_state", 3, b"\x04"),
                             pack("<IQB", 0, 1, 4))
            self.assertEqual(call("get_state_delta", 4, b"\x16", b"\x04"),
                             pack("<IQB", 0, 1, 18))
