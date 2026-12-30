"""Decode client FlatBuffers with the Rust and Python SDKs."""

import os
from pathlib import Path
from struct import pack, pack_into
import subprocess
from tempfile import TemporaryDirectory
import unittest

from freenet import bincode as bc, delegates as d, requests as r, wire
from tests.test_rust_compat import CRATE


ID = bytes(range(32))
HASH = bytes(reversed(ID))
KEY = d.DelegateKey(ID, HASH)
APP = d.ApplicationMessage(b"\0m", b"ctx", True)
ANSWER = d.UserInputResponse(2**32-1, b"", b"ok")
RUST = """
use std::io::{self, Read, Write};
use freenet_stdlib::client_api::ClientRequest;
fn main() {
    let mut buffer = Vec::new();
    io::stdin().read_to_end(&mut buffer).unwrap();
    let mut input = buffer.as_slice();
    while !input.is_empty() {
        let size = u32::from_le_bytes(input[..4].try_into().unwrap());
        let end = 4 + size as usize;
        let req = ClientRequest::try_decode_fbs(&input[4..end]).unwrap();
        let data = bincode::serialize(&req).unwrap();
        io::stdout().write_all(&(data.len() as u32).to_le_bytes()).unwrap();
        io::stdout().write_all(&data).unwrap();
        input = &input[end..];
    }
}
"""


def cases():
    yield (wire.put(b"w", b"s", b"p", related={ID: b""}, subscribe=True),
           r.Put(b"w", b"p", b"s", {ID: b""}, True, False),
           bc.put(b"w", b"s", b"p", related={ID: b""}, subscribe=True))
    for related in (None, ID):
        for delta, extra in [(False, None), (True, None), (False, b"")]:
            def build(api):
                return api.update(ID, b"s", code_hash=HASH, delta=delta,
                                  extra_delta=extra, related_to=related)

            yield (build(wire), r.Update(ID, HASH, b"s", delta, extra,
                                         related), build(bc))
    flags = dict(fetch_contract=True, subscribe=True, blocking_subscribe=True)
    yield (wire.get(ID, **flags), r.Get(ID, True, True, True),
           bc.get(ID, **flags))
    for summary in [None, b"", b"x"]:
        yield (wire.subscribe(ID, summary), r.Subscribe(ID, summary),
               bc.subscribe(ID, summary))
    yield wire.unsubscribe(ID), r.Unsubscribe(ID), bc.unsubscribe(ID)
    yield (d.register(b"c", b"p"),
           r.RegisterDelegate(b"c", b"p", bytes(32), bytes(24)),
           bc.register(b"c", b"p"))
    yield (d.messages(KEY, APP, ANSWER, parameters=b"p"),
           r.ApplicationMessages(KEY, b"p", (APP, ANSWER)),
           bc.messages(KEY, APP, ANSWER, parameters=b"p"))
    yield d.unregister(KEY), r.UnregisterDelegate(KEY), bc.unregister(KEY)
    for reason in (None, "", "ż\0a"):
        yield (wire.disconnect(reason), r.Disconnect(reason),
               bc.disconnect(reason))
    yield (wire.authenticate("private"), r.Authenticate("private"),
           bc.authenticate("private"))
    b = wire._Request(128)
    data = b.CreateByteVector(b"t")
    b.StartObject(4)
    for slot, scalar in enumerate((255, 0, 1)):
        b.PrependUint32Slot(slot, scalar, 0)
    b.PrependUOffsetTRelativeSlot(3, data, 0)
    yield (b.finish(5, b.EndObject()), r.StreamChunk(255, 0, 1, b"t"),
           pack("<IIIIQ", 6, 255, 0, 1, 1) + b"t")


class RequestTests(unittest.TestCase):
    def test_variants(self):
        for frame, expected, _ in cases():
            self.assertEqual(r.decode(frame), expected)
        self.assertNotIn("private", repr(r.decode(
            wire.authenticate("private"))))

    def test_identity(self):
        code = b"abc"
        digest = wire.code_hash(code)
        for build, key in [(wire.put(code, b""), wire.contract_id(code)),
                           (d.register(code), d.DelegateKey.from_code(code))]:
            self.assertEqual(r.decode(build.replace(digest, ID)).key, key)

    def test_invalid(self):
        for frame, _, _ in cases():
            for n in (0, 4, len(frame) // 2):
                with self.assertRaises(wire.ProtocolError):
                    r.decode(frame[:n])
        for bad in [wire.authenticate("x").replace(b"x\0", b"\xff\0"),
                    wire.disconnect("x").replace(b"x\0", b"xx")]:
            with self.assertRaises(wire.ProtocolError):
                r.decode(bad)
        for frame, nested, slot in [
                (d.register(b"abc"), False, 1),
                (d.register(b""), False, 2),
                (d.unregister(KEY), True, 0),
                (d.unregister(KEY), True, 1),
                (wire.update(ID, b"a", code_hash=HASH), True, 1)]:
            data = bytearray(frame)
            _, obj = wire._envelope(frame)
            item = obj.table(1)
            if nested:
                item = item.table(0)
            pack_into("<I", data, item.target(slot), 2)
            with self.assertRaises(wire.ProtocolError):
                r.decode(bytes(data))

    def test_invalid_messages(self):
        for size in (409599, 409600):
            b = wire._Request(size + 256)
            message = b.table(b.CreateByteVector(b"x"),
                              b.CreateByteVector(bytes(size)))
            items = b.tables([b.union(1, message)])
            body = b.table(d._key(b, KEY), b.CreateByteVector(b""), items)
            frame = b.finish(2, b.union(1, body))
            if size == 409599:
                self.assertEqual(len(r.decode(frame).inbound[0].context), size)
            else:
                with self.assertRaises(wire.ProtocolError):
                    r.decode(frame)
        for tag in (0, 1, 2, 255):
            b = wire._Request(128)
            value = b.union(255, b.table(b.key(ID)))
            with self.assertRaises(wire.ProtocolError):
                r.decode(b.finish(tag, value))

    def test_expansion(self):
        b = wire._Request(1024)
        value = d._inbound(b, b"x" * 256)
        items = b.tables([value] * 100)
        body = b.table(d._key(b, KEY), b.CreateByteVector(b""), items)
        with self.assertRaises(wire.ProtocolError):
            r.decode(b.finish(2, b.union(1, body)))

    @unittest.skipUnless(os.getenv("FREENET_TEST_RUST"), "needs Rust")
    def test_rust_frames(self):
        def wrap(data):
            return pack("<I", len(data)) + data

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "Cargo.toml").write_text(
                CRATE.replace("sdk-compat", "sdk-client-flatbuffers"))
            (root / "src").mkdir()
            (root / "src/main.rs").write_text(RUST)
            data = b"".join(wrap(frame) for frame, _, _ in cases())
            out = subprocess.check_output(
                ["cargo", "run", "--quiet"], cwd=root, input=data)
        self.assertEqual(out, b"".join(wrap(raw) for _, _, raw in cases()))
