"""Check the WASM message boundary independently of the client protocol."""

import json
import os
from pathlib import Path
import shutil
from struct import pack
import subprocess
from tempfile import TemporaryDirectory
import unittest

from freenet import ApplicationMessage, DelegateKey, ProtocolError, bincode
from freenet import delegate_abi as abi
from tests.test_rust_compat import CRATE


KEY = DelegateKey(bytes([2]) * 32, bytes([3]) * 32)
ID = bytes([1]) * 32
CTX = b"\0\xff"


class DelegateTests(unittest.TestCase):
    def test_application_boundary(self):
        for event in (abi.Installed(), abi.WakeupFired(b"x"),
                      abi.DelegateMessage(KEY, KEY, b"data")):
            with self.assertRaises(TypeError):
                bincode.messages(KEY, event)
        self.assertIsNone(abi.decode_origin(abi.encode_origin(None)))
        self.assertEqual(abi.decode_result(abi.encode_result(())), ())

    def test_limits(self):
        last = abi.ContextUpdated(bytes(409599))
        self.assertEqual(abi.decode_outbound(abi.encode_outbound(last)), last)
        with self.assertRaises(ValueError):
            abi.encode_outbound(abi.ContextUpdated(bytes(409600)))
        with self.assertRaises(ValueError):
            abi.encode_inbound(abi.NodeStarted(2**64))
        with self.assertRaises(ValueError):
            abi.encode_outbound(abi.UpdateContractRequest(
                ID, b"", delta=True, extra_delta=b""))
        with self.assertRaises(TypeError):
            abi.encode_outbound(abi.ContractRequest("get", ID, processed=1))

    def test_context(self):
        message = abi.UserInputResponse(1, b"", b"a")
        limit = abi.MAX_CONTEXT
        last = abi.append_context(message, bytes(limit - 2))
        self.assertEqual(len(abi.get_context(last)), limit - 1)
        self.assertEqual(abi.get_context(message), b"a")
        self.assertEqual(abi.get_context(abi.with_context(last, b"")), b"")
        with self.assertRaises(ValueError):
            abi.append_context(last, b"x")
        with self.assertRaises(ValueError):
            abi.with_context(message, bytes(limit))
        for value in (abi.Installed(), abi.NodeStarted(),
                      abi.WakeupFired(b"x"),
                      abi.ContextUpdated(b"data"),
                      abi.RequestUserInput(1, b"null", ())):
            self.assertIsNone(abi.get_context(value))
            with self.assertRaises(ValueError):
                abi.with_context(value, b"x")
            with self.assertRaises(ValueError):
                abi.append_context(value, b"x")

    def test_bad_input(self):
        cases = [
            (abi.decode_origin, pack("<I", 2) + ID),
            (abi.decode_result, pack("<IQ", 0, 2**64 - 1)),
            (abi.decode_result, pack("<IIQ", 1, 1, 1) + b"\xff"),
            (abi.decode_result, pack("<II", 1, 2)),
            (abi.decode_inbound, pack("<II", 10, 2)),
            (abi.decode_inbound, pack("<II", 10, 1) + b"\2"),
            (abi.decode_inbound, pack("<I", 3) + ID + pack("<I", 2)),
            (abi.decode_outbound, pack("<IQ", 2, 409600) + bytes(409600)),
            (abi.decode_outbound, pack("<I", 5) + ID + pack("<I", 6)),
            (abi.decode_outbound, abi.encode_outbound(
                ApplicationMessage(b""))[:-1] + b"\2"),
        ]
        for decode, frame in cases:
            with self.assertRaises(ProtocolError):
                decode(frame)

    def test_put(self):
        other = bytes(32)
        put = abi.PutContractRequest(b"code", b"state", b"p",
                                     {other: None, ID: b""}, CTX, True)
        raw = abi.encode_outbound(put)
        self.assertEqual(abi.decode_outbound(raw), put)
        for bad in (raw.replace(ID, other), raw.replace(b"code", b"fake")):
            with self.assertRaises(ProtocolError):
                abi.decode_outbound(bad)

    @unittest.skipUnless(os.getenv("FREENET_TEST_RUST"), "needs Rust")
    def test_rust_frames(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "Cargo.toml").write_text(CRATE.replace(
                "sdk-compat", "sdk-delegate-abi"))
            (root / "src").mkdir()
            shutil.copyfile(Path(__file__).with_name("delegate_abi.rs"),
                            root / "src/main.rs")
            frames = json.loads(subprocess.check_output(
                ["cargo", "run", "--quiet"], cwd=root))
        changed, replaced, flags = frames[4:]
        groups = []
        for name, items in zip(("inbound", "outbound", "origin", "result"),
                               frames[:4], strict=True):
            decode = getattr(abi, "decode_" + name)
            encode = getattr(abi, "encode_" + name)
            group = []
            for item in items:
                raw = bytes(item)
                value = decode(raw)
                group.append(value)
                self.assertEqual(encode(value), raw)
                for bad in (raw[:-1], raw + b"\0", b"\xff" * 4 + raw[4:]):
                    with self.assertRaises(ProtocolError):
                        decode(bad)
            groups.append(group)
        events, actions, origins, results = groups
        self.assertEqual(origins, [ID, KEY])
        self.assertEqual(events[2], abi.GetContractResponse(ID, None, CTX))
        self.assertEqual(events[3], abi.GetContractResponse(ID, b"", CTX))
        self.assertEqual(events[8].target, KEY)
        self.assertTrue(events[8].processed)
        self.assertEqual(events[-1], abi.NodeStarted(2**64 - 1))
        self.assertEqual(actions[4].related, {ID: None})
        self.assertEqual(actions[-1], abi.UpdateContractRequest(
            ID, b"\6", extra_delta=b"\7", related_to=ID, context=CTX))
        self.assertEqual(results, [tuple(actions),
                                   abi.DelegateError("deser", "bad"),
                                   abi.DelegateError("other", "ż")])

        self.assertEqual([abi.processed(value) for value in actions], flags)
        for event, raw in zip(events, changed, strict=True):
            if abi.get_context(event) is not None:
                event = abi.append_context(event, b"*")
            self.assertEqual(abi.encode_inbound(event), bytes(raw))
        for action, raw in zip(actions, replaced, strict=True):
            if abi.get_context(action) is not None:
                action = abi.with_context(action, b"*")
            self.assertEqual(abi.encode_outbound(action), bytes(raw))
