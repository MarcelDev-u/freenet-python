"""Check public chunking and reassembly against freenet-stdlib."""

import os
from pathlib import Path
from struct import pack, unpack_from
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from freenet import wire
from tests.test_reassembly import CRATE


RUST = """
use freenet_stdlib::client_api::{ClientRequest, ClientError, streaming::*};
use std::io::{self, Read, Write};

fn main() {
    let mut buffer = Vec::new();
    io::stdin().read_to_end(&mut buffer).unwrap();
    let mut input = buffer.as_slice();
    let mut output = io::stdout().lock();
    let mut send = |frame: Vec<u8>| {
        output.write_all(&(frame.len() as u32).to_le_bytes()).unwrap();
        output.write_all(&frame).unwrap();
    };
    for n in [0, 1, CHUNK_SIZE, CHUNK_SIZE + 1] {
        let data = vec![42; n];
        for part in chunk_request(data.clone(), u32::MAX) {
            let size = u32::from_le_bytes(input[..4].try_into().unwrap());
            let end = 4 + size as usize;
            let req = ClientRequest::try_decode_fbs(&input[4..end]).unwrap();
            let raw = bincode::serialize(&part).unwrap();
            assert_eq!(bincode::serialize(&req).unwrap(), raw);
            send(raw);
            input = &input[end..];
        }
        for part in chunk_response(data, u32::MAX) {
            send(bincode::serialize(&Ok::<_, ClientError>(&part)).unwrap());
            send(part.into_fbs_bytes().unwrap());
        }
    }
    assert!(input.is_empty());
    assert!(ensure_chunkable(64 << 20).is_ok());
    assert!(ensure_chunkable((64 << 20) + 1).is_err());
}
"""


class ChunkTests(unittest.TestCase):
    def test_roundtrip(self):
        for native in (True, False):
            for response in (True, False):
                builder = (wire.chunk_response if response else
                           wire.chunk_request)
                buf = wire.ReassemblyBuffer()
                for data in (b"", b"x", bytes(wire.CHUNK_SIZE) + b"y"):
                    frames = list(builder(data, 0, native=native))
                    for f in reversed(frames):
                        result = buf.receive_frame(
                            f, native=native, response=response)
                    self.assertEqual(result, data)
                    with self.assertRaises(wire.ProtocolError):
                        buf.receive_frame(frames[0], native=native,
                                          response=not response)

    def test_size(self):
        for size in (0, 1, 64 << 20):
            wire.ensure_chunkable(size)
        for size in ((64 << 20) + 1, 1 << 60):
            with self.assertRaises(wire.StreamError) as error:
                wire.ensure_chunkable(size)
            total = 257 if size == (64 << 20) + 1 else 2**32 - 1
            self.assertEqual(error.exception.details,
                             {"total": total, "max": 256})
        for invalid in (-1, 2**32, True):
            with self.assertRaises(ValueError):
                next(wire.chunk_request(b"x", invalid))

    def test_errors(self):
        buf = wire.ReassemblyBuffer(2)
        buf.receive_chunk(1, 1, 2, b"z")
        fields = {
            "zero_total_chunks": {},
            "total_chunks_too_large": {"total": 257, "max": 256},
            "index_out_of_range": {"stream_id": 1, "index": 2, "total": 2},
            "total_chunks_mismatch": {"stream_id": 1, "expected": 2,
                                      "actual": 3},
            "duplicate_chunk": {"stream_id": 1, "index": 1},
        }
        for index, count, reason in [
                (0, 0, "zero_total_chunks"),
                (0, 257, "total_chunks_too_large"),
                (2, 2, "index_out_of_range"),
                (0, 3, "total_chunks_mismatch"),
                (1, 2, "duplicate_chunk")]:
            with self.assertRaises(wire.StreamError) as error:
                buf.receive_chunk(1, index, count, b"a")
            self.assertEqual(error.exception.kind, reason)
            self.assertEqual(error.exception.details, fields[reason])
        with self.assertRaises(wire.StreamError) as error:
            buf.receive_chunk(1, 0, 2, b"xx")
        self.assertEqual(error.exception.details,
                         {"received": 3, "expected": 2})
        self.assertEqual(buf.receive_chunk(1, 0, 2, b"a"), b"az")

    def test_expiry(self):
        buf = wire.ReassemblyBuffer(8)
        with patch.object(wire, "monotonic", return_value=0) as clock:
            for number in range(8):
                buf.receive_chunk(number, 0, 2, b"x")
            with self.assertRaises(wire.StreamError) as error:
                buf.receive_chunk(8, 0, 2, b"x")
            self.assertEqual(error.exception.kind,
                             "too_many_concurrent_streams")
            self.assertEqual(error.exception.details, {"count": 8, "max": 8})
            self.assertTrue(buf.remove_stream(0))
            self.assertFalse(buf.remove_stream(0))
            clock.return_value = 30
            buf.receive_chunk(8, 0, 2, b"y")
            clock.return_value = 60
            self.assertEqual(buf.receive_chunk(8, 1, 2, b"z"), b"yz")
            self.assertFalse(buf.remove_stream(1))
            self.assertEqual(buf.receive_chunk(1, 0, 1, bytes(8)), bytes(8))

    @unittest.skipUnless(os.getenv("FREENET_TEST_RUST"), "needs Rust")
    def test_rust_frames(self):
        payloads = [b"*" * size for size in
                    (0, 1, wire.CHUNK_SIZE, wire.CHUNK_SIZE + 1)]
        key = 2**32 - 1
        data = b"".join(pack("<I", len(f)) + f for payload in payloads
                        for f in wire.chunk_request(payload, key))
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            crate = CRATE.replace("sdk-chunks", "sdk-public-chunks")
            (root / "Cargo.toml").write_text(crate + 'bincode = "1"\n')
            (root / "src").mkdir()
            (root / "src/main.rs").write_text(RUST)
            output = subprocess.check_output(
                ["cargo", "run", "--quiet"], cwd=root, input=data)
        pos = 0

        def read():
            nonlocal pos
            size, = unpack_from("<I", output, pos)
            pos += 4 + size
            return output[pos-size:pos]

        for payload in payloads:
            for frame in wire.chunk_request(payload, key, native=True):
                self.assertEqual(read(), frame)
            buf = wire.ReassemblyBuffer()
            for frame in wire.chunk_response(payload, key, native=True):
                self.assertEqual(read(), frame)
                reply = buf.receive_frame(read(), response=True)
            self.assertEqual(reply, payload)
        self.assertEqual(pos, len(output))
