"""Read complete Rust ClientRequest frames with the installed client API."""

from itertools import product
import json
import os
from pathlib import Path
from struct import pack
import subprocess
from tempfile import TemporaryDirectory
import unittest

from freenet import Diagnostics, ProtocolError, bincode, delegate_abi as abi
from freenet import requests as req, wire
from tests.random_host import pairs
from tests.test_bincode import APP, ANSWER, CODE, FRAMES, ID, KEY, PARAMS
from tests.test_requests import cases
from tests.test_rust_compat import CRATE


RUST = """
use freenet_stdlib::client_api::ClientRequest;
use std::io;

fn main() {
    let frames: Vec<Vec<u8>> = serde_json::from_reader(io::stdin()).unwrap();
    let mut replies = Vec::new();
    for frame in &frames {
        let request: ClientRequest = bincode::deserialize(frame).unwrap();
        replies.push(bincode::serialize(&request).unwrap());
    }
    serde_json::to_writer(io::stdout(), &replies).unwrap();
}
"""


def variants():
    for _, expected, native in cases():
        yield native, expected
    yield bincode.close(), req.Close()
    for name in ("connected_peers", "subscription_info", "neighbor_hosting"):
        yield getattr(bincode, name)(), req.NodeQuery(name)
    for flags in product((False, True), repeat=6):
        keys = ((ID, KEY.code_hash), (KEY.instance, ID))
        config = Diagnostics(*flags[:3], keys, *flags[3:])
        yield bincode.diagnostics(config), req.NodeQuery("diagnostics", config)
    for fetch, sub, wait in product((False, True), repeat=3):
        flags = pack("<???", fetch, sub, wait)
        yield bincode.get(ID)[:-3] + flags, req.Get(ID, fetch, sub, wait)
    related = {ID: None, bytes(32): b"", KEY.instance: b"x"}
    for sub, wait in product((False, True), repeat=2):
        put = bincode.put(CODE, b"s", PARAMS, related=related)
        yield (put[:-2] + pack("<??", sub, wait),
               req.Put(CODE, PARAMS, b"s", related, sub, wait))
    cipher, nonce = bytes(range(32)), bytes(range(24))
    yield (FRAMES["register"][:-56] + cipher + nonce,
           req.RegisterDelegate(CODE, PARAMS, cipher, nonce))
    events = (
        APP, ANSWER, abi.GetContractResponse(ID, None),
        abi.GetContractResponse(ID, b"", b"c"),
        abi.ContractResult("put", ID, "bad"),
        abi.ContractResult("update", ID, ""),
        abi.ContractResult("subscribe", ID),
        abi.ContractResult("unsubscribe", ID),
        abi.ContractNotification(ID, b"state", b"c"),
        abi.DelegateMessage(KEY, KEY, b"msg", b"ctx", True),
        abi.WakeupFired(b"timer"), abi.Installed(), abi.NodeStarted(),
        abi.NodeStarted(2**64 - 1),
    )
    header = bincode.messages(KEY, parameters=PARAMS)[:-8]
    batch = pack("<Q", len(events)) + b"".join(map(abi.encode_inbound, events))
    yield header + batch, req.ApplicationMessages(KEY, PARAMS, events)


class NativeRequestTests(unittest.TestCase):
    def test_rebuild(self):
        for frame, expected in variants():
            with self.subTest(request=type(expected).__name__):
                request = bincode.decode_request(frame)
                self.assertEqual(bincode.encode_request(request), frame)
                self.assertEqual(bincode.encode_request(expected), frame)

    def test_rust_fixtures(self):
        requests = {
            "get": req.Get(ID, True, True, False),
            "put": req.Put(CODE, PARAMS, b"\3", {ID: None}, True, True),
            "update": req.Update(KEY.instance, KEY.code_hash, b"\5", False,
                                 b"\6", ID),
            "subscribe": req.Subscribe(ID, b"\x09"),
            "unsubscribe": req.Unsubscribe(ID),
            "register": req.RegisterDelegate(CODE, PARAMS, bytes(32),
                                             bytes(24)),
            "messages": req.ApplicationMessages(KEY, PARAMS, (APP, ANSWER)),
            "unregister": req.UnregisterDelegate(KEY),
            "authenticate": req.Authenticate("abc"),
            "disconnect": req.Disconnect("done"),
            "close": req.Close(),
            "peers": req.NodeQuery("connected_peers"),
            "subscriptions": req.NodeQuery("subscription_info"),
            "diagnostics": req.NodeQuery("diagnostics", Diagnostics.full()),
            "hosting": req.NodeQuery("neighbor_hosting"),
        }
        for name, value in requests.items():
            decoded = bincode.decode_request(FRAMES[name])
            self.assertEqual(decoded, value)
            self.assertEqual(bincode.encode_request(decoded), FRAMES[name])

    def test_variants(self):
        for frame, expected in variants():
            value = bincode.decode_request(frame)
            self.assertEqual(value, expected)
            self.assertIsInstance(value, req.ClientRequest)
            if isinstance(value, req.Authenticate):
                self.assertNotIn(value.token, repr(value))
            if isinstance(value, req.RegisterDelegate):
                self.assertNotIn("cipher", repr(value))
                self.assertNotIn("nonce", repr(value))

    def test_random_pairs(self):
        for request, reply in pairs():
            frame = bincode.encode_request(request)
            self.assertEqual(bincode.decode_request(frame), request)
            result = bincode.encode_response(reply)
            self.assertEqual(bincode.decode(result), reply)

    def test_registration(self):
        cipher, nonce = bytes(range(32)), bytes(range(24))
        for bad in (req.RegisterDelegate(CODE, PARAMS, cipher[:-1], nonce),
                    req.RegisterDelegate(CODE, PARAMS, cipher, nonce + b"x"),
                    req.NodeQuery("connected_peers", Diagnostics()),
                    req.NodeQuery("diagnostics"),
                    req.NodeQuery("unknown")):
            with self.assertRaises(ValueError):
                bincode.encode_request(bad)
        with self.assertRaises(TypeError):
            bincode.encode_request(b"bad")
        frame = bincode.register(CODE, PARAMS)
        self.assertEqual(frame[-56:], bytes(56))
        self.assertEqual(bincode.encode_request(bincode.decode_request(frame)),
                         frame)

    def test_chunk(self):
        payload = bincode.put(CODE, bytes(wire.CHUNK_SIZE))
        frames = list(wire.chunk_request(payload, 2**32 - 1, native=True))
        buffer = wire.ReassemblyBuffer()
        for index in (1, 0):
            chunk = bincode.decode_request(frames[index])
            self.assertEqual(bincode.encode_request(chunk), frames[index])
            self.assertEqual(chunk.stream_id, 2**32 - 1)
            self.assertEqual((chunk.index, chunk.total), (index, 2))
            complete = buffer.receive_chunk(chunk.stream_id, chunk.index,
                                            chunk.total, chunk.data)
        self.assertEqual(bincode.decode_request(complete),
                         req.Put(CODE, b"", bytes(wire.CHUNK_SIZE), {},
                                 False, False))

    def test_invalid(self):
        for frame, _ in variants():
            for bad in (frame[:3], frame[:-1], frame + b"x"):
                with self.assertRaises(ProtocolError):
                    bincode.decode_request(bad)
        key = KEY.instance
        put = bincode.put(CODE, b"", related={ID: None, bytes(32): b""})
        messages = bincode.messages(KEY)
        for bad in (
            "text", pack("<I", 7), pack("<II", 1, 5), pack("<II", 4, 4),
            pack("<II", 0, 3), bincode.get(ID)[:-1] + b"\2",
            bincode.subscribe(ID)[:-1] + b"\2",
            bincode.authenticate("a")[:-1] + b"\xff",
            bincode.disconnect("a")[:-1] + b"\xff",
            FRAMES["update"][:72] + pack("<I", 6),
            FRAMES["register"].replace(key, ID),
            FRAMES["put"].replace(key, ID),
            put.replace(ID, bytes(32)),
            messages[:-8] + bytes([255]) * 8,
            messages[:-8] + pack("<QI", 1, 11),
            messages[:-8] + pack("<QIQQ", 1, 0, 0, 409600) + bytes(409601),
        ):
            with self.assertRaises(ProtocolError):
                bincode.decode_request(bad)

    @unittest.skipUnless(os.getenv("FREENET_TEST_RUST"), "needs Rust")
    def test_rust(self):
        cases = list(variants())
        for request, _ in pairs():
            frame = bincode.put(request.code, request.state,
                                request.parameters, related=request.related)
            cases.append((frame, request))
        frames, expected = zip(*cases)
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "Cargo.toml").write_text(CRATE.replace(
                "sdk-compat", "sdk-native-requests"))
            (root / "src").mkdir()
            (root / "src/main.rs").write_text(RUST)
            output = subprocess.check_output(
                ["cargo", "run", "--quiet"], cwd=root,
                input=json.dumps(list(map(list, frames))).encode())
        for data, value in zip(json.loads(output), expected, strict=True):
            received = bincode.decode_request(bytes(data))
            self.assertEqual(received, value)
            self.assertEqual(bincode.encode_request(received), bytes(data))
