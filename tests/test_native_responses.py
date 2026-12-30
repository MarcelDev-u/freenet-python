"""Verify native host results against freenet-stdlib and bincode 1."""

from dataclasses import replace
import os
from pathlib import Path
from struct import pack
import subprocess
from tempfile import TemporaryDirectory
import unittest

from freenet import bincode, delegate_abi as abi, wire
from freenet.requests import StreamChunk
from freenet.streaming import StreamHeader
from tests.random_host import pairs
from tests.test_bincode import APP, FRAMES, ID, KEY, load
from tests.test_responses import frames
from tests.test_rust_compat import CRATE


RUST = """
use std::io::{self, Read};
use freenet_stdlib::client_api::{ClientError, HostResponse};

fn main() {
    let mut buffer = Vec::new();
    io::stdin().read_to_end(&mut buffer).unwrap();
    let mut input = buffer.as_slice();
    let mut full_delegate = false;
    while !input.is_empty() {
        let n = u32::from_le_bytes(input[..4].try_into().unwrap()) as usize;
        let bytes = &input[4..4+n];
        let result: Result<HostResponse, ClientError> =
            bincode::deserialize(bytes).unwrap();
        let reply = result.as_ref().unwrap();
        if let HostResponse::DelegateResponse { values, .. } = reply {
            if values.len() == 9 {
                for (i, action) in values.iter().enumerate() {
                    let raw = bincode::serialize(action).unwrap();
                    assert_eq!(&raw[..4], &(i as u32).to_le_bytes());
                }
                full_delegate = true;
            }
        }
        assert_eq!(bincode::serialize(&result).unwrap(), bytes);
        input = &input[4+n..];
    }
    assert!(full_delegate);
}
"""


def delegate():
    return bincode.DelegateReply(KEY, (
        APP,
        abi.RequestUserInput(2**32 - 1, b'""', (b"", b"\xff")),
        abi.ContextUpdated(b""),
        abi.ContractRequest("get", ID, b"get"),
        abi.PutContractRequest(b"code", b"state", b"p", {ID: None}),
        abi.UpdateContractRequest(ID, b"s", extra_delta=b"", related_to=ID),
        abi.ContractRequest("subscribe", ID),
        abi.DelegateMessage(KEY, KEY, b"hello", b"token", True),
        abi.ContractRequest("unsubscribe", ID, processed=True),
    ))


def fixtures():
    for frame in frames():
        try:
            yield bincode.decode(frame), frame
        except wire.ContractNotFound as error:
            yield error, frame
    for frame in map(bytes.fromhex, load("node.json")):
        yield bincode.decode(frame), frame
    data = FRAMES["fetched"]
    header = StreamHeader(7, len(data), "get", KEY.instance, KEY.code_hash,
                          True)
    yield header, FRAMES["get_header"]
    yield StreamHeader(9, 8, "raw"), FRAMES["raw_header"]
    yield StreamChunk(7, 0, 1, data), FRAMES["get_chunk"]


def additional():
    yield delegate()
    yield bincode.DelegateReply(KEY, ())
    yield StreamHeader(2**32 - 1, 2**64 - 1, "raw")
    yield StreamHeader(5, 85, "get", ID, KEY.code_hash, False)
    yield StreamChunk(1, 1, 2, b"")
    yield wire.Response("get", ID, code_hash=KEY.code_hash)
    yield wire.Response("subscribe", ID, code_hash=KEY.code_hash)
    yield wire.Response("unsubscribe", ID, was_subscribed=False)
    yield bincode.QueryResponse("connected_peers", [
        ("ż\0", ("::1", 65535)), ("", ("127.0.0.1", 0))])
    yield bincode.QueryResponse("diagnostics", dict(
        node_info=None, network_info=None, subscriptions=[],
        system_metrics=None, connected_peers_detailed=[],
        contract_states={"k": dict(subscribers=2**32 - 1,
                                   subscriber_peer_ids=[""],
                                   size_bytes=2**64 - 1)}
    ))


class NativeResponseTests(unittest.TestCase):
    def test_exact(self):
        for value, expected in fixtures():
            with self.subTest(value=value):
                self.assertEqual(bincode.encode_response(value), expected)

    def test_partial(self):
        result = bincode.encode_response(wire.Response("ok"))
        for index in range(2):
            part = result[4 * index:4 * index + 4]
            frame = bincode.encode_response(StreamChunk(7, index, 2, part))
            self.assertEqual(frame, pack("<IIIIIQ", 0, 4, 7, index, 2, 4)
                             + part)
        full = delegate()
        frame = bincode.encode_response(full)
        self.assertEqual(frame[8:72], KEY.instance + KEY.code_hash)
        self.assertEqual(abi.decode_result(bytes(4) + frame[72:]), full.values)

    def test_invalid(self):
        get = bincode.decode(FRAMES["fetched"])
        for value in [
            wire.Response("ok", data=b"ignored"),
            wire.Response("other", ID, code_hash=ID),
            wire.Response("put", ID, data=b"x", code_hash=ID),
            wire.Response("update", ID),
            wire.Response("unsubscribe", ID, was_subscribed=1),
            replace(get, key=ID), replace(get, parameters=b""),
            replace(get, code=None), replace(get, code_hash=ID),
            replace(get, delta=True),
            replace(bincode.decode(FRAMES["delegate"]), kind="ok"),
            replace(bincode.decode(FRAMES["subscribed"]), kind="get"),
            StreamHeader(3, 10, "raw", ID),
            StreamHeader(1, 90, "get", ID, ID),
            StreamHeader(1, 2**64, "raw"),
            StreamChunk(1, True, 2, b""),
            StreamChunk(1, -1, 1, b""),
            bincode.QueryResponse("connected_peers", [("a", ("::1%1", 1))]),
            bincode.QueryResponse("connected_peers", [("a", ("::1", 65536))]),
            bincode.QueryResponse("unknown", []),
            bincode.QueryResponse("diagnostics", {}),
            bincode.QueryResponse("subscription_info", dict(
                connected_peers=[], subscriptions=[], extra=0)),
        ]:
            with self.subTest(value=value), self.assertRaises(ValueError):
                bincode.encode_response(value)
        with self.assertRaises(TypeError):
            bincode.encode_response(b"ok")

    @unittest.skipUnless(os.getenv("FREENET_TEST_RUST"), "needs Rust")
    def test_rust(self):
        values = [value for value, _ in fixtures()] + list(additional())
        values.extend(reply for _, reply in pairs())
        data = bytearray()
        for value in values:
            encoded = bincode.encode_response(value)
            data.extend(pack("<I", len(encoded)) + encoded)
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "Cargo.toml").write_text(
                CRATE.replace("sdk-compat", "sdk-native-responses"))
            (root / "src").mkdir()
            (root / "src/main.rs").write_text(RUST)
            subprocess.run(["cargo", "run", "--quiet"], cwd=root,
                           input=data, check=True)
