"""Use Result::Err frames from freenet-stdlib 0.12.4 and bincode 1."""

import json
from pathlib import Path
from struct import pack
import unittest

from websockets.asyncio.server import serve

from freenet import NativeSession, SecretsId
from freenet.errors import (
    ContractError, DelegateError, NativeError, RequestError, decode_error,
)
from freenet.node import Node, QueryError
from freenet.wire import NodeError, ProtocolError


FRAMES = {
    name: bytes.fromhex(data) for name, data in
    json.loads(Path(__file__).with_name("errors.json").read_text()).items()
}


class ErrorTests(unittest.IsolatedAsyncioTestCase):
    def test_rust_errors(self):
        classes = {"Request": RequestError, "ContractError": ContractError,
                   "DelegateError": DelegateError, "": NativeError}
        self.assertEqual(len(FRAMES), 27)
        for label, frame in FRAMES.items():
            group, _, name = label.rpartition(".")
            with self.subTest(label=label):
                error = decode_error(frame)
                self.assertIs(type(error), classes[group])
                self.assertIsInstance(error, NodeError)
                self.assertEqual(error.kind, "RequestError" if group else name)
                self.assertEqual(error.operation, name if group else None)
                self.assertEqual(error.tag, int.from_bytes(frame[4:8],
                                                           "little"))
                self.assertNotIn("sensitive", str(vars(error)))
                self.assertNotIn("cause", repr(error))
                self.assertNotIn("cause", str(error))
                if b"cause" in frame:
                    self.assertEqual(error.cause, "cause")
                if bytes([1]) * 32 in frame:
                    self.assertEqual(error.key, bytes([1]) * 32)
                if bytes([2]) * 32 in frame:
                    self.assertEqual(error.code_hash, bytes([2]) * 32)
        self.assertEqual(decode_error(FRAMES["UnknownClient"]).client_id, 9876)
        self.assertIs(QueryError, NativeError)

    async def test_secret_ids(self):
        names = ("MissingSecret", "ForbiddenSecretAccess")
        frames = [FRAMES["DelegateError." + name] for name in names]
        expected = SecretsId(b"sensitive", bytes([3]) * 32)

        async def handler(socket):
            for frame in frames:
                await socket.send(frame)

        async with serve(handler, "127.0.0.1", 0) as server:
            port = server.sockets[0].getsockname()[1]
            async with NativeSession(f"ws://127.0.0.1:{port}") as session:
                for name in names:
                    with self.assertRaises(DelegateError) as raised:
                        await session.recv()
                    error = raised.exception
                    self.assertEqual(error.operation, name)
                    self.assertEqual(error.secret_id, expected)
                    self.assertNotIn("sensitive", repr(error))
                    self.assertNotIn("secret_id", vars(error))
        other = decode_error(FRAMES["DelegateError.Missing"])
        self.assertIsNone(other.secret_id)

    def test_malformed(self):
        for frame in FRAMES.values():
            for n in range(len(frame)):
                with self.assertRaises(ProtocolError):
                    decode_error(frame[:n])
            with self.assertRaises(ProtocolError):
                decode_error(frame + b"x")
        for frame in (bytes(8), pack("<II", 1, 14), pack("<III", 1, 8, 4),
                      pack("<IIII", 1, 8, 0, 7), pack("<IIII", 1, 8, 1, 5),
                      pack("<IIQ", 1, 6, 1) + b"\xff"):
            with self.assertRaises(ProtocolError):
                decode_error(frame)

    async def test_long_state_error(self):
        text = b"x" * 512
        frame = pack("<IIQ", 1, 9, len(text)) + text

        async def handler(ws):
            await ws.recv()
            chunks = (frame[:2], frame[2:100], frame[100:])
            for n, data in enumerate(chunks):
                header = pack("<IIIIIQ", 0, 4, 7, n, len(chunks), len(data))
                await ws.send(header + data)

        async with serve(handler, "127.0.0.1", 0) as server:
            port = server.sockets[0].getsockname()[1]
            async with Node(f"ws://127.0.0.1:{port}") as node:
                with self.assertRaises(QueryError) as result:
                    await anext(node.state_chunks(bytes(32)))
                self.assertEqual(result.exception.cause, text.decode())
                self.assertFalse(node._sockets)
