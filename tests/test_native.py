"""Check the native session with a loopback WebSocket."""

import asyncio
from contextlib import aclosing
from struct import pack, unpack
import unittest

from websockets.asyncio.server import serve

from freenet import NativeSession, NodeError, ProtocolError, TransportError
from freenet.native import _frames
from freenet.wire import CHUNK_THRESHOLD

QUERY = pack("<II", 4, 0)
PEERS = pack("<IIIQ", 0, 2, 0, 0)
OK = pack("<II", 0, 3)


def chunks(data):
    for index, part in enumerate((data[:3], data[3:])):
        yield pack("<IIIIIQ", 0, 4, 1, index, 2, len(part)) + part


class SessionTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.events = []
        self.requests = []
        self.done = asyncio.Event()
        self.server = await serve(self.handle, "127.0.0.1", 0)
        self.addAsyncCleanup(self.stop)
        port = self.server.sockets[0].getsockname()[1]
        url = f"ws://127.0.0.1:{port}?encodingProtocol=flatbuffers"
        self.session = NativeSession(url, timeout=1)

    async def stop(self):
        self.server.close()
        await self.server.wait_closed()

    async def handle(self, ws):
        self.path = ws.request.path
        self.encoding = ws.request.headers["encoding-protocol"]
        async for message in ws:
            self.requests.append(message)
            if message == QUERY:
                for event in self.events:
                    await ws.send(event)
        self.done.set()

    async def test_codec_and_close(self):
        self.events = [PEERS, OK]
        async with self.session as session:
            await session.send(0, encode=lambda x: pack("<II", 4, x))
            answer = await session.recv(decode=lambda x: unpack("<IIIQ", x))
            self.assertEqual(answer, (0, 2, 0, 0))
            self.assertEqual(await session.recv(), OK)
        await asyncio.wait_for(self.done.wait(), 2)
        self.assertEqual(self.requests, [QUERY, pack("<I", 5)])
        self.assertEqual(self.path, "/?encodingProtocol=native")
        self.assertEqual(self.encoding, "native")
        with self.assertRaises(TransportError):
            await session.recv()

    async def test_disconnect(self):
        async with self.session as session:
            with self.assertRaises(ValueError):
                await session.disconnect("x" * 124)
            await session.disconnect("ok")
        await asyncio.wait_for(self.done.wait(), 2)
        self.assertEqual(self.requests, [pack("<I?Q", 2, True, 2) + b"ok"])

    async def test_chunked_request(self):
        data = bytes(CHUNK_THRESHOLD + 1)
        async with self.session as session:
            await session.send(data)
        await asyncio.wait_for(self.done.wait(), 2)
        frames = self.requests[:-1]
        self.assertEqual(len(frames), 3)
        for i, frame in enumerate(frames):
            self.assertEqual(unpack("<IIIIQ", frame[:24]),
                             (6, 0, i, 3, len(frame) - 24))
        self.assertEqual(b"".join(x[24:] for x in frames), data)
        self.assertEqual(list(_frames(data[:-1], 0)), [data[:-1]])

    async def test_get_stream(self):
        meta = pack("<IIIQI", 0, 5, 1, len(OK), 0)
        self.events = [meta + bytes(64) + b"\1", *chunks(OK)]
        async with self.session as session:
            await session.send(QUERY)
            parts = [part async for part in session.recv_stream()]
            self.assertEqual(b"".join(parts), OK)

    async def test_bad_header(self):
        self.events = [pack("<IIIQI", 0, 5, 1, 8, 0) + bytes(64) + b"\2"]
        async with self.session as session:
            await session.send(QUERY)
            with self.assertRaises(ProtocolError):
                await session.recv()
            with self.assertRaises(TransportError):
                await session.send(QUERY)

    async def test_error_then_success(self):
        self.events = [*chunks(pack("<II", 1, 4)), OK]
        async with self.session as session:
            await session.send(QUERY)
            with self.assertRaises(NodeError) as caught:
                await session.recv()
            self.assertEqual(caught.exception.kind, "NodeUnavailable")
            self.assertEqual(await session.recv(), OK)

    async def test_early_close(self):
        first = pack("<IIIIIQ", 0, 4, 1, 0, 2, 8) + PEERS[:8]
        self.events = [first]
        async with self.session as session:
            await session.send(QUERY)
            async with aclosing(session.recv_stream()) as stream:
                self.assertEqual(await anext(stream), PEERS[:8])
                with self.assertRaises(RuntimeError):
                    await session.recv()
            await asyncio.wait_for(self.done.wait(), 2)

    async def test_cancel_read(self):
        async with self.session as session:
            task = asyncio.create_task(session.recv())
            await asyncio.sleep(0)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
            await asyncio.wait_for(self.done.wait(), 2)
