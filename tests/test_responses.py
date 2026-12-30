"""Compare application-facing FlatBuffers responses with freenet-stdlib."""

from dataclasses import replace
import os
from pathlib import Path
from struct import pack
import subprocess
from tempfile import TemporaryDirectory
import unittest

from freenet import bincode, responses, wire
from freenet.delegate_abi import ContractRequest
from freenet.streaming import StreamHeader
from tests.test_bincode import FRAMES, ID, KEY
from tests.test_rust_compat import CRATE


RUST = """
use std::io::{self, Read, Write};
use freenet_stdlib::client_api::{ClientError, HostResponse};

fn main() {
    let mut buffer = Vec::new();
    io::stdin().read_to_end(&mut buffer).unwrap();
    let mut input = buffer.as_slice();
    while !input.is_empty() {
        let size = u32::from_le_bytes(input[..4].try_into().unwrap());
        let end = 4 + size as usize;
        let result: Result<HostResponse, ClientError> =
            bincode::deserialize(&input[4..end]).unwrap();
        let data = match result {
            Ok(value) => value.into_fbs_bytes().unwrap(),
            Err(value) => value.into_fbs_bytes().unwrap(),
        };
        io::stdout().write_all(&(data.len() as u32).to_le_bytes()).unwrap();
        io::stdout().write_all(&data).unwrap();
        input = &input[end..];
    }
}
"""


def frames():
    for name in ("ok", "fetched", "published", "updated", "subscribed",
                 "removed", "missing", "delegate"):
        yield FRAMES[name]
    for target in (None, ID):
        for delta, extra in [(False, None), (True, None), (False, b"x")]:
            update = bincode.update(KEY.instance, b"s", delta=delta,
                                    code_hash=KEY.code_hash, extra_delta=extra,
                                    related_to=target)
            yield FRAMES["notification"][:12] + update[8:]


def convert(frame):
    try:
        value = bincode.decode(frame)
    except wire.ContractNotFound as error:
        return responses.encode(error)
    return responses.encode(value)


def read(frame):
    try:
        return wire.decode(frame)
    except wire.ContractNotFound as exc:
        return "missing", exc.key
    except wire.NodeError as exc:
        return "error", str(exc)


class ResponseTests(unittest.TestCase):
    def test_roundtrip(self):
        for frame in frames():
            try:
                reply = bincode.decode(frame)
            except wire.ContractNotFound as error:
                expected = "missing", error.key
            else:
                expected = reply
                if reply.kind in ("put", "update", "notification"):
                    expected = replace(reply, code_hash=None)
                elif reply.kind == "subscribe":
                    expected = "error", "Subscription rejected"
            self.assertEqual(read(convert(frame)), expected)

    def test_optional(self):
        for kind in ("subscribe", "get"):
            value = wire.Response(kind, ID, code_hash=KEY.code_hash)
            frame = responses.encode(value)
            self.assertEqual(read(frame), wire.Response(kind, ID))
            _, body = wire._envelope(frame)
            self.assertEqual(body.table(1).table(0).vector(1), KEY.code_hash)
        for msg in ("", "ż\0data"):
            self.assertEqual(read(responses.error(msg)), ("error", msg))

    def test_invalid(self):
        for value in (wire.Response("put"),
                      wire.Response("update", ID, code_hash=b"x"),
                      wire.Response("unsubscribe", ID),
                      replace(bincode.decode(FRAMES["fetched"]), code=b"x")):
            with self.assertRaises(ValueError):
                responses.encode(value)
        internal = ContractRequest("get", ID)
        delegate = bincode.decode(FRAMES["delegate"])
        for bad in (StreamHeader(1, 8, "raw"),
                    bincode.QueryResponse("connected_peers", []),
                    replace(delegate, values=(internal,))):
            with self.assertRaises(TypeError):
                responses.encode(bad)

    @unittest.skipUnless(os.getenv("FREENET_TEST_RUST"), "needs Rust")
    def test_rust(self):
        data = b"".join(pack("<I", len(f)) + f for f in frames())
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "Cargo.toml").write_text(
                CRATE.replace("sdk-compat", "sdk-host-flatbuffers"))
            (root / "src").mkdir()
            (root / "src/main.rs").write_text(RUST)
            out = subprocess.check_output(
                ["cargo", "run", "--quiet"], cwd=root, input=data)
        for frame in frames():
            size = int.from_bytes(out[:4], "little")
            rust, out = out[4:4 + size], out[4 + size:]
            encoded = convert(frame)
            self.assertEqual(read(encoded), read(rust))
            tag, body = wire._envelope(rust)
            if tag == 1 and body.scalar(0) not in (5, 7):
                _, actual = wire._envelope(encoded)
                self.assertEqual(actual.table(1).table(0).vector(1),
                                 body.table(1).table(0).vector(1))
        self.assertEqual(out, b"")
