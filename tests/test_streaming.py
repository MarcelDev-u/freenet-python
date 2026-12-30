"""Check ordered chunks, early close and invalid lengths."""

import asyncio
from contextlib import aclosing
from struct import pack
import unittest
from unittest.mock import AsyncMock

from websockets.asyncio.server import serve

from freenet.node import Node
from freenet.streaming import payloads
from freenet.wire import ProtocolError


KEY = bytes(range(32))
BODY = pack("<III32s32s?Q", 0, 0, 0, KEY, bytes(32), False, 6) + b"abcdef"
HEADER = pack("<IIIQI", 0, 5, 1, len(BODY), 1)


def chunk(n, data):
    return pack("<IIIIIQ", 0, 4, 1, n, 3, len(data)) + data


class StreamTests(unittest.IsolatedAsyncioTestCase):
    async def test_pool_deadline(self):
        async with Node(pool_size=1, timeout=0.05) as node:
            async with node._slots:
                async with aclosing(node.state_chunks(KEY)) as stream:
                    task = asyncio.create_task(anext(stream))
                    done, _ = await asyncio.wait([task], timeout=1)
                    if not done:
                        task.cancel()
                        await asyncio.gather(task, return_exceptions=True)
                        self.fail("The pool wait exceeded the deadline")
                    with self.assertRaises(asyncio.TimeoutError):
                        task.result()
                self.assertTrue(node._slots.locked())
                async with aclosing(node.state_chunks(KEY)) as stream:
                    task = asyncio.create_task(anext(stream))
                    await asyncio.sleep(0)
                    task.cancel()
                    with self.assertRaises(asyncio.CancelledError):
                        await task
            async with node._slots:
                self.assertTrue(node._slots.locked())

    async def test_native(self):
        requests = []
        chunks = [chunk(0, BODY[:4]), chunk(1, BODY[4:-3]),
                  chunk(2, BODY[-3:])]

        async def handler(ws):
            requests.append(await ws.recv())
            for frame in ([HEADER] + chunks if len(requests) == 1 else [BODY]):
                await ws.send(frame)

        async with serve(handler, "127.0.0.1", 0) as server:
            port = server.sockets[0].getsockname()[1]
            async with Node(f"ws://127.0.0.1:{port}") as node:
                parts = [part async for part in node.state_chunks(KEY)]
                self.assertEqual(parts, [b"abc", b"def"])
                async with aclosing(node.state_chunks(KEY)) as stream:
                    self.assertEqual(await anext(stream), b"abcdef")
                self.assertFalse(node._sockets)
        self.assertEqual(requests, [pack("<II", 1, 2) + KEY + bytes(3)] * 2)

    async def test_reverse_header(self):
        meta = pack("<IIIQI", 0, 5, 1, len(BODY), 0) + KEY + bytes(33)
        first = chunk(0, BODY[:4])
        middle = chunk(1, BODY[4:40])
        last = chunk(2, BODY[40:])
        frames = [meta, last, middle, first]
        parts = payloads(AsyncMock(side_effect=frames), 100, KEY)
        self.assertEqual(b"".join([x async for x in parts]), BODY)
        for bad in ([last, last], [last, middle, chunk(0, b"abcd")],
                    [last, middle, chunk(0, b"abc")]):
            receive = AsyncMock(side_effect=[meta] + bad)
            with self.assertRaises(ProtocolError):
                async for _ in payloads(receive, 100, KEY):
                    pass

    async def test_invalid(self):
        first = chunk(0, b"one")
        for frames in ([HEADER, HEADER], [first, first], [HEADER, BODY],
                       [chunk(3, BODY)], [first[:-1]], [chunk(0, BODY * 2)]):
            with self.assertRaises(ProtocolError):
                async for _ in payloads(AsyncMock(side_effect=frames), 100):
                    pass

    async def test_header_identity(self):
        meta = pack("<IIIQI", 0, 5, 1, len(BODY), 0)
        valid = meta + KEY + bytes(33)
        data = pack("<IIIIIQ", 0, 4, 1, 0, 1, len(BODY)) + BODY
        receive = AsyncMock(side_effect=[valid, data])
        self.assertEqual([x async for x in payloads(receive, 100, KEY)],
                         [BODY])
        for header, key in [(valid, None), (valid, bytes(32)),
                            (valid[:-1] + b"\1", KEY),
                            (valid[:-1] + b"\2", KEY)]:
            receive = AsyncMock(side_effect=[header, data])
            with self.assertRaises(ProtocolError):
                async for _ in payloads(receive, 100, key):
                    pass
