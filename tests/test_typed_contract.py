"""Compare a single typed contract with the Rust adapter."""

import os
from pathlib import Path
import shutil
from struct import pack
import subprocess
from tempfile import TemporaryDirectory
import unittest

from freenet import wasm
from freenet.guest import Deser, Update
from freenet.typed import RelatedStates
from tests.test_batch import batch, runner
from tests.test_serde import CRATE


SOURCE = """
from freenet import BincodeEncoder, JsonEncoder
from freenet.serde import U8, U16
from freenet.typed import TypedContract


class Counter:
    def instance_id(self, p):
        return bytes([p] * 32)

    def verify(self, value, p, related):
        return value <= p

    def merge(self, value, p, change, related):
        status, other = related.get(model, p)
        if status != "found":
            related.request(self.instance_id(p))
            return related.requirements()
        if change.has_state:
            if not change.has_delta:
                return change.state + other
            value += change.state
        return value + change.delta + other

    def summarize(self, value, p):
        return value + p

    def delta(self, value, p, known):
        return value - known


number = BincodeEncoder(U8)
model = TypedContract(Counter(), state=JsonEncoder(U16), parameters=number,
                      summary=BincodeEncoder(U16), delta=number)


def validate(state, params, related):
    return model.validate(state, params, related)


def update_batch(state, updates, params):
    return model.update_batch(state, updates, params)


def summarize(state, params):
    return model.summarize(state, params)


def get_delta(state, summary, params):
    return model.get_delta(state, summary, params)
"""

KEY = b"\x05" * 32
CASES = [(None, b"3", None), (None, None, b"\x04"),
         (None, b"5", b"\x06"), (KEY, b"7", None)]


class AdapterTests(unittest.TestCase):
    def setUp(self):
        scope = {}
        exec(SOURCE, scope)
        self.model = scope["model"]
        self.updates = [Update(*case) for case in CASES]

    def test_related(self):
        related = RelatedStates()
        self.assertEqual(related.get(self.model, 5), ("not_requested", None))
        related.merge(RelatedStates({KEY: None}))
        self.assertEqual(related.get(self.model, 5), ("not_found", None))
        related.request(KEY)
        self.assertEqual(related.get(self.model, 5), ("pending", None))
        related.merge(RelatedStates({KEY: b"0", bytes(32): b"bad"}))
        self.assertEqual(related.get(self.model, 5), ("found", 0))
        with self.assertRaises(ValueError):
            related.get(self.model, 0)
        with self.assertRaises(ValueError):
            related.request(b"x")

    def test_order(self):
        model = self.model
        self.assertTrue(model.validate(b"2", b"\x05"))
        self.assertFalse(model.validate(b"6", b"\x05"))
        apply = model.update_batch
        pending = apply(b"2", self.updates[:-1] + [Update(state=b"!")],
                        b"\x05")
        self.assertEqual(pending.requests, ((KEY, False),))
        self.assertEqual(apply(b"2", self.updates, b"\x05"), b"39")
        self.assertEqual(apply(b"2", self.updates[-1:], b"\x05"), b"2")
        with self.assertRaises(Deser):
            apply(b"2", [Update(delta=b""), self.updates[-1]], b"\x05")

    @unittest.skipUnless(os.getenv("FREENET_TEST_RUST"), "needs Rust")
    def test_rust(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "Cargo.toml").write_text(
                CRATE.replace("sdk-schema", "sdk-typed-counter"))
            (root / "src").mkdir()
            shutil.copyfile(Path(__file__).with_name("typed_contract.rs"),
                            root / "src/main.rs")
            expected = subprocess.check_output(
                ["cargo", "run", "--quiet"], cwd=root)
        params = b"\x05"
        state = self.model.update_batch(b"2", self.updates, params)
        summary = self.model.summarize(b"2", params)
        delta = self.model.get_delta(state, summary, params)
        self.assertEqual(state + summary + delta, expected)

    @unittest.skipUnless(os.getenv("FREENET_TEST_POCKETPY") and
                         shutil.which("node"), "needs Zig and Node.js")
    def test_guest(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "contract.py"
            path.write_text(SOURCE)
            module = path.with_suffix(".wasm")
            module.write_bytes(wasm.build_file(path, backend="auto"))

            def call(name, kind, *args):
                return subprocess.check_output(
                    ["node", "-e", runner(name, kind), str(module), "05"]
                    + [arg.hex() for arg in args])

            self.assertEqual(call("validate_state", 0, b"2", bytes(8)),
                             bytes(8))
            self.assertEqual(call("update_state", 2, b"2", batch(CASES)),
                             pack("<IBQ", 0, 1, 2) + b"39" + bytes(8))
            summary = pack("<H", 7)
            self.assertEqual(call("summarize_state", 3, b"2"),
                             pack("<IQ", 0, 2) + summary)
            self.assertEqual(call("get_state_delta", 4, b"39", summary),
                             pack("<IQB", 0, 1, 32))

            for name, kind, args in [
                ("validate_state", 0, (b"!", bytes(8))),
                ("update_state", 2, (b"2", batch([(None, None, b"")]))),
                ("summarize_state", 3, (b"!",)),
                ("get_state_delta", 4, (b"2", b"")),
            ]:
                with self.subTest(name=name):
                    error = call(name, kind, *args)
                    self.assertEqual(error[:8], pack("<II", 1, 0))
                    self.assertTrue(error[16:].decode())
