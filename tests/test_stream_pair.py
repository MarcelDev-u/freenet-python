"""Check incremental and whole-message delivery without a WebSocket."""

import asyncio
import gc
import unittest

from freenet.streaming import StreamHeader, ws_stream_pair
from freenet.wire import CHUNK_SIZE, StreamError


class PairTests(unittest.IsolatedAsyncioTestCase):
    async def test_get(self):
        header = StreamHeader(4, 3, "get", bytes(32), bytes(32), True)
        handle, sender = ws_stream_pair(header)
        self.assertEqual(handle.content, "get")
        self.assertTrue(handle.header.includes_contract)
        self.assertEqual(handle.total_bytes, 3)
        task = asyncio.create_task(handle.assemble())
        with sender:
            sender.send_chunk(b"a")
            await asyncio.sleep(0)
            sender.send_chunk(b"bc")
        self.assertEqual(await asyncio.wait_for(task, 1), b"abc")
        with self.assertRaises(RuntimeError):
            handle.into_stream()

    async def test_incremental(self):
        handle, sender = ws_stream_pair(StreamHeader(1, 100, "raw"))
        sender.send_chunk(b"")
        sender.send_chunk(b"b")
        del sender
        gc.collect()
        self.assertEqual([x async for x in handle], [b"", b"b"])

    async def test_close(self):
        handle, sender = ws_stream_pair(StreamHeader(1, 2, "raw"))
        task = asyncio.create_task(handle.assemble())
        await asyncio.sleep(0)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        with self.assertRaises(StreamError) as error:
            sender.send_chunk(b"ab")
        self.assertEqual(error.exception.kind, "channel_closed")
        self.assertEqual(error.exception.details, {})
        handle, sender = ws_stream_pair(StreamHeader(1, 2, "raw"))
        del handle
        gc.collect()
        with self.assertRaises(StreamError):
            sender.send_chunk(b"ab")

    async def test_unread_iterator(self):
        for close in (True, False):
            with self.subTest(close=close):
                handle, sender = ws_stream_pair(StreamHeader(1, 8, "raw"))
                stream = handle.into_stream()
                sender.send_chunk(b"queued")
                if close:
                    await stream.aclose()
                    await stream.aclose()
                else:
                    del stream
                    gc.collect()
                with self.assertRaises(StreamError) as error:
                    sender.send_chunk(b"ab")
                self.assertEqual(error.exception.kind, "channel_closed")
                with self.assertRaises(RuntimeError):
                    handle.into_stream()

    async def test_iterator_owns_reader(self):
        handle, sender = ws_stream_pair(StreamHeader(1, 2, "raw"))
        stream = handle.into_stream()
        del handle
        gc.collect()
        with sender:
            sender.send_chunk(b"ab")
        self.assertEqual([x async for x in stream], [b"ab"])

    async def test_busy_reader_rejects_throw(self):
        handle, sender = ws_stream_pair(StreamHeader(1, 2, "raw"))
        stream = handle.into_stream()
        task = asyncio.create_task(anext(stream))
        await asyncio.sleep(0)
        with self.assertRaises(RuntimeError):
            await stream.athrow(ValueError())
        try:
            sender.send_chunk(b"ab")
        finally:
            sender.close()
            result = await asyncio.gather(task, return_exceptions=True)
        self.assertEqual(result, [b"ab"])
        await stream.aclose()

    async def test_invalid_throw_keeps_data(self):
        handle, sender = ws_stream_pair(StreamHeader(1, 2, "raw"))
        stream = handle.into_stream()
        sender.send_chunk(b"a")
        with self.assertRaises(TypeError):
            await stream.athrow(5)
        self.assertEqual(await anext(stream), b"a")
        with self.assertRaises(TypeError):
            await stream.athrow(5)
        with sender:
            sender.send_chunk(b"b")
        self.assertEqual([x async for x in stream], [b"b"])

    async def test_throw_before_read(self):
        handle, sender = ws_stream_pair(StreamHeader(1, 2, "raw"))
        stream = handle.into_stream()
        with self.assertRaises(ValueError):
            await stream.athrow(ValueError())
        with self.assertRaises(StreamError):
            sender.send_chunk(b"ab")

    async def test_lengths(self):
        for size, n, kind in [(0, 0, None), (1, 1, None),
                              (1, CHUNK_SIZE + 1, None),
                              (1, CHUNK_SIZE + 2, "overflow"),
                              (5, 4, "truncated"),
                              (2**64 - 1, 0, "overflow")]:
            handle, sender = ws_stream_pair(StreamHeader(4, size, "raw"))
            with sender:
                sender.send_chunk(bytes(n))
            if kind:
                with self.assertRaises(StreamError) as error:
                    await handle.assemble()
                self.assertEqual(error.exception.kind, kind)
                self.assertEqual(error.exception.details, {
                    "received": n, "expected": min(size, 64 << 20),
                })
            else:
                self.assertEqual(await handle.assemble(), bytes(n))
