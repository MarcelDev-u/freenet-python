"""Check the contract ABI with freenet-stdlib and a compiled guest."""

import json
import os
from pathlib import Path
import shutil
from struct import pack
import subprocess
from tempfile import TemporaryDirectory
import unittest

from freenet import ProtocolError, contract_abi as abi, wasm
from freenet.guest import Update
from tests.test_batch import runner
from tests.test_hook_independence import SOURCE
from tests.test_rust_compat import CRATE


KEY = b"*" * 32
STATE = b"\0\xff"
DELTA = b"\7"


class ContractTests(unittest.TestCase):
    def test_related(self):
        states = {KEY: None, bytes(32): b""}
        frame = abi.encode_related(states)
        self.assertEqual(abi.decode_related(frame), states)
        duplicate = pack("<Q", 2) + (KEY + b"\0") * 2
        with self.assertRaises(ProtocolError):
            abi.decode_related(duplicate)
        missing = abi.UpdateModification.requires((KEY, True))
        self.assertEqual(missing.related, ((KEY, True),))
        with self.assertRaises(ValueError):
            missing.unwrap_valid()
        with self.assertRaises(ValueError):
            abi.UpdateModification.requires()

    def test_invalid(self):
        for kind, raw in [(5, b""), (0, pack("<II", 0, 3)),
                          (1, bytes(4) + b"\2"), (2, pack("<II", 1, 6)),
                          (2, bytes(5) + pack("<Q", 1) + KEY + pack("<I", 2)),
                          (3, pack("<IQ", 0, 2**64 - 1)),
                          (4, pack("<IIQ", 1, 0, 1) + b"\xff")]:
            with self.assertRaises(ProtocolError):
                abi.decode_result(kind, raw)
        with self.assertRaises(ProtocolError):
            abi.decode_updates(pack("<QI", 1, 6) + bytes(8))
        with self.assertRaises(TypeError):
            abi.encode_result(2, True)
        with self.assertRaises(ValueError):
            abi.encode_result(2, abi.ContractError("InvalidState", "bad"))

    @unittest.skipUnless(os.getenv("FREENET_TEST_RUST"), "needs Rust")
    def test_rust(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "Cargo.toml").write_text(
                CRATE.replace("sdk-compat", "sdk-contract-abi"))
            (root / "src").mkdir()
            shutil.copyfile(Path(__file__).with_name("contract_abi.rs"),
                            root / "src/main.rs")
            updates, related, results = json.loads(subprocess.check_output(
                ["cargo", "run", "--quiet"], cwd=root))
        items = [Update(key, state, delta) for key in (None, KEY)
                 for state, delta in [(STATE, None), (None, DELTA),
                                      (STATE, DELTA)]]
        self.assertEqual(abi.encode_updates(items), bytes(updates))
        decoded = abi.decode_updates(bytes(updates))
        self.assertEqual(abi.encode_updates(decoded), bytes(updates))
        self.assertEqual(abi.encode_related({KEY: STATE}), bytes(related))
        expected = [
            True, False, abi.RequestRelated((KEY, KEY)), False, True,
            abi.UpdateModification(STATE),
            abi.UpdateModification.requires((KEY, False), (KEY, True)),
            STATE, DELTA, abi.ContractError("Deser", "ż"),
            abi.ContractError("InvalidUpdate"),
            abi.ContractError("InvalidUpdateWithInfo", ""),
            abi.ContractError("InvalidState"),
            abi.ContractError("InvalidDelta"),
            abi.ContractError("Other", "bad"),
        ]
        for (kind, frame), value in zip(results, expected, strict=True):
            raw = bytes(frame)
            self.assertEqual(abi.decode_result(kind, raw), value)
            self.assertEqual(abi.encode_result(kind, value), raw)
            for bad in (raw[:-1], raw + b"\0"):
                with self.assertRaises(ProtocolError):
                    abi.decode_result(kind, bad)

    @unittest.skipUnless(os.getenv("FREENET_TEST_POCKETPY")
                         and shutil.which("node"), "needs Zig and Node.js")
    def test_guest(self):
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "contract.py"
            path.write_text(SOURCE)
            target = path.with_suffix(".wasm")
            target.write_bytes(wasm.build_file(path, backend="pocketpy"))

            def call(name, kind, *args):
                cmd = ["node", "-e", runner(name, kind), str(target),
                       KEY.hex(), "41"]
                raw = subprocess.check_output(cmd + [v.hex() for v in args])
                return abi.decode_result(kind, raw)

            related = abi.encode_related({KEY: b"yes"})
            self.assertTrue(call("validate_state", 0, related))
            updates = abi.encode_updates([Update(state=b"B")])
            result = call("update_state", 2, updates)
            self.assertEqual(result.unwrap_valid(), b"AB")
            self.assertEqual(call("summarize_state", 3), b"A")
            self.assertEqual(call("get_state_delta", 4, b"B"), b"AB")
