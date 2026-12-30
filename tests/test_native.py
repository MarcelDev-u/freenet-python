"""Check the native session with a loopback WebSocket."""

import asyncio
from contextlib import aclosing
import gc
from struct import pack, unpack
import unittest

from websockets.asyncio.server import serve

from freenet import NativeSession, NodeError, ProtocolError, TransportError
from freenet.native import _frames
from tests.test_bincode import FRAMES
from freenet.wire import CHUNK_THRESHOLD

QUERY = pack("<II", 4, 0)
PEERS = pack("<IIIQ", 0, 2, 0, 0)
OK = pack("<II", 0, 3)


def block(number, data):
    return pack("<IIIIIQ", 0, 4, number, 0, 1, len(data)) + data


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
        self.url = url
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
        self.events = [FRAMES["get_header"], FRAMES["get_chunk"]]
        async with self.session as session:
            await session.send(QUERY)
            stream = await session.next_stream()
            self.assertEqual(stream.stream_id, 7)
            self.assertEqual(stream.total_bytes, len(FRAMES["fetched"]))
            self.assertEqual(stream.header.content, "get")
            self.assertEqual(stream.header.key, FRAMES["fetched"][12:44])
            self.assertEqual(stream.header.code_hash, FRAMES["fetched"][44:76])
            self.assertTrue(stream.header.includes_contract)
            self.assertEqual(await stream.assemble(), FRAMES["fetched"])

    async def test_independent_streams(self):
        first, last = chunks(PEERS)
        self.events = [first, FRAMES["raw_header"], OK, block(9, OK), last]
        async with self.session as session:
            await session.send(QUERY)
            peers = await session.next_stream()
            self.assertIsNone(peers.header)
            self.assertEqual(peers.stream_id, 1)
            raw = await session.next_stream()
            self.assertEqual(raw.header.content, "raw")
            self.assertIsNone(raw.header.key)
            self.assertEqual(await raw.assemble(), OK)
            short = await session.next_stream()
            self.assertIsNone(short.stream_id)
            self.assertEqual(await short.assemble(), OK)
            self.assertEqual(await peers.assemble(), PEERS)

    async def test_concurrent_consumers(self):
        first, last = chunks(PEERS)
        self.events = [first, FRAMES["get_header"], FRAMES["get_chunk"], last]
        async with self.session as session:
            await session.send(QUERY)
            a = await session.next_stream()
            b = await session.next_stream()
            results = await asyncio.gather(a.assemble(), b.assemble())
            self.assertEqual(results, [PEERS, FRAMES["fetched"]])

    async def test_ready_reply_bypasses_waiting_readers(self):
        self.events = [pack("<IIIQI", 0, 5, i, len(OK), 1) for i in range(3)]
        async with self.session as session:
            await session.send(QUERY)
            handles = [await session.next_stream() for _ in range(3)]
            tasks = [asyncio.create_task(h.assemble()) for h in handles]
            try:
                await asyncio.sleep(0)
                self.events = [block(2, OK)]
                await session.send(QUERY)
                self.assertEqual(await asyncio.wait_for(tasks[2], 0.5), OK)
                self.assertFalse(tasks[0].done())
                self.assertFalse(tasks[1].done())
                self.events = [block(1, OK), block(0, OK), PEERS]
                await session.send(QUERY)
                self.assertEqual(await asyncio.gather(*tasks[:2]), [OK, OK])
                self.assertEqual(await session.recv(), PEERS)
            finally:
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)

    async def test_reverse_interleaved(self):
        first, last = chunks(PEERS)
        self.events = [last, block(2, OK), first]
        async with self.session as session:
            await session.send(QUERY)
            a = await session.next_stream()
            b = await session.next_stream()
            self.assertEqual(await b.assemble(), OK)
            self.assertEqual(await a.assemble(), PEERS)
            self.assertEqual(session._inbox.buffered, 0)

    async def test_cancel_before_first_chunk(self):
        first, last = chunks(PEERS)
        self.events = [last, first, OK]
        async with self.session as session:
            await session.send(QUERY)
            stream = await session.next_stream()
            self.assertEqual(session._inbox.buffered, len(PEERS) - 3)
            await stream.aclose()
            self.assertEqual(session._inbox.buffered, 0)
            self.assertEqual(await session.recv(), OK)
            self.assertFalse(session._inbox.active)

    async def test_interleaving_in_order(self):
        first, last = chunks(PEERS)
        self.events = [first, block(2, OK), pack("<II", 1, 4), OK, last]
        async with self.session as session:
            await session.send(QUERY)
            self.assertEqual(await session.recv(), PEERS)
            self.assertEqual(await session.recv(), OK)
            with self.assertRaises(NodeError):
                await session.recv()
            self.assertEqual(await session.recv(), OK)

    async def test_invalid_key(self):
        header = bytearray(FRAMES["get_header"])
        header[26] ^= 1
        self.events = [bytes(header), FRAMES["get_chunk"]]
        async with self.session as session:
            await session.send(QUERY)
            with self.assertRaisesRegex(ProtocolError, "metadata"):
                await session.recv()

    async def test_pending_limit(self):
        self.events = [FRAMES["raw_header"]] + [OK] * 8
        async with self.session as session:
            await session.send(QUERY)
            with self.assertRaisesRegex(ProtocolError, "Too many"):
                await session.recv()
            self.assertEqual(session._inbox.buffered, 0)
            self.assertFalse(session._inbox.active)

    async def test_envelope_limit(self):
        self.events = [FRAMES["raw_header"], block(9, OK)]
        async with NativeSession(self.url, max_size=len(OK)) as session:
            await session.send(QUERY)
            self.assertEqual(await session.recv(), OK)

    async def test_timeout_after_header(self):
        self.events = [FRAMES["raw_header"]]
        async with self.session as session:
            await session.send(QUERY)
            stream = await session.next_stream()
            with self.assertRaises(asyncio.TimeoutError):
                await stream.assemble()
            with self.assertRaises(TransportError):
                await session.send(QUERY)

    async def test_byte_limit(self):
        self.events = [FRAMES["raw_header"], PEERS, PEERS]
        async with NativeSession(self.url, max_size=30) as session:
            await session.send(QUERY)
            with self.assertRaisesRegex(ProtocolError, "buffer"):
                await session.recv()
            with self.assertRaises(TransportError):
                await session.next_stream()

    async def paused(self, session, task, expected):
        async def wait():
            while session._pending is None:
                if task.done():
                    self.fail("Reader did not pause")
                await asyncio.sleep(0)

        await asyncio.wait_for(wait(), 1)
        self.assertEqual(session._pending, expected)
        self.assertFalse(task.done())

    async def test_slow_consumer(self):
        frame = block(9, OK)
        self.events = [PEERS, FRAMES["raw_header"], frame, OK]
        async with NativeSession(self.url, max_size=20, timeout=1) as session:
            await session.send(QUERY)
            slow = await session.next_stream()
            fast = await session.next_stream()
            task = asyncio.create_task(fast.assemble())
            await self.paused(session, task, frame)
            self.assertEqual(session._inbox.buffered, len(PEERS))
            self.assertEqual(await slow.assemble(), PEERS)
            self.assertEqual(await asyncio.wait_for(task, 1), OK)
            self.assertEqual(await session.recv(), OK)

    async def test_consumer_cancel_during_pause(self):
        frame = block(9, OK)
        self.events = [PEERS, FRAMES["raw_header"], frame, OK]
        async with NativeSession(self.url, max_size=20, timeout=1) as session:
            await session.send(QUERY)
            slow = await session.next_stream()
            fast = await session.next_stream()
            task = asyncio.create_task(fast.assemble())
            await self.paused(session, task, frame)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
            self.assertEqual(await slow.assemble(), PEERS)
            self.assertEqual(await session.recv(), OK)
            self.assertFalse(session._inbox.active)

    async def test_drop_unread_handles(self):
        self.events = [OK] * 8 + [PEERS]
        async with self.session as session:
            await session.send(QUERY)
            handles = [await session.next_stream() for _ in range(8)]
            del handles
            gc.collect()
            self.assertEqual(await session.recv(), PEERS)
            self.assertEqual(session._inbox.buffered, 0)
            self.assertFalse(session._inbox.active)

    async def test_drop_unread_header(self):
        self.events = [FRAMES["raw_header"], block(9, OK), PEERS]
        async with self.session as session:
            await session.send(QUERY)
            handle = await session.next_stream()
            del handle
            gc.collect()
            self.assertEqual(await session.recv(), PEERS)
            self.assertEqual(session._inbox.buffered, 0)
            self.assertFalse(session._inbox.active)

    async def test_wait_for_slot(self):
        self.events = [OK] * 8 + [PEERS]
        async with self.session as session:
            await session.send(QUERY)
            handles = [await session.next_stream() for _ in range(8)]
            task = asyncio.create_task(session.next_stream())
            await self.paused(session, task, PEERS)
            await handles.pop().aclose()
            stream = await asyncio.wait_for(task, 1)
            self.assertEqual(await stream.assemble(), PEERS)
            for handle in handles:
                self.assertEqual(await handle.assemble(), OK)

    async def test_stalled_consumer(self):
        self.events = [PEERS, FRAMES["raw_header"], block(9, OK)]
        async with NativeSession(self.url, max_size=20, timeout=1) as session:
            await session.send(QUERY)
            slow = await session.next_stream()
            fast = await session.next_stream()
            with self.assertRaises(asyncio.TimeoutError):
                await fast.assemble()
            self.assertIsNone(session._pending)
            with self.assertRaises(TransportError):
                await slow.assemble()

    async def test_close_unread(self):
        self.events = [FRAMES["raw_header"], PEERS, block(9, OK), OK]
        async with self.session as session:
            await session.send(QUERY)
            stream = await session.next_stream()
            await stream.aclose()
            self.assertEqual(await session.recv(), PEERS)
            self.assertEqual(await session.recv(), OK)
            self.assertFalse(session._inbox.active)

    async def test_cancel_handle(self):
        self.events = [FRAMES["raw_header"], FRAMES["get_header"]]
        async with self.session as session:
            await session.send(QUERY)
            a = await session.next_stream()
            b = await session.next_stream()
            task = asyncio.create_task(a.assemble())
            await asyncio.sleep(0)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
            self.events = [block(9, OK), FRAMES["get_chunk"]]
            await session.send(QUERY)
            self.assertEqual(await b.assemble(), FRAMES["fetched"])

    async def test_close_active_handle(self):
        self.events = [FRAMES["raw_header"]]
        async with self.session as session:
            await session.send(QUERY)
            stream = await session.next_stream()
            task = asyncio.create_task(stream.assemble())
            await asyncio.sleep(0)
            await stream.aclose()
            with self.assertRaises(asyncio.CancelledError):
                await task
            self.events = [block(9, OK), PEERS]
            await session.send(QUERY)
            self.assertEqual(await session.recv(), PEERS)

    async def test_invalid_cancelled_tail(self):
        self.events = [FRAMES["raw_header"], block(9, PEERS), OK]
        async with self.session as session:
            await session.send(QUERY)
            await (await session.next_stream()).aclose()
            with self.assertRaisesRegex(ProtocolError, "length"):
                await session.recv()
            with self.assertRaises(TransportError):
                await session.recv()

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
        last = pack("<IIIIIQ", 0, 4, 1, 1, 2, 12) + PEERS[8:]
        self.events = [first, last, OK]
        async with self.session as session:
            await session.send(QUERY)
            async with aclosing(session.recv_stream()) as stream:
                self.assertEqual(await anext(stream), PEERS[:8])
                with self.assertRaises(RuntimeError):
                    await session.recv()
            self.assertEqual(await session.recv(), OK)

    async def test_cancel_read(self):
        async with self.session as session:
            task = asyncio.create_task(session.recv())
            await asyncio.sleep(0)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
            await asyncio.wait_for(self.done.wait(), 2)

    async def test_first_complete(self):
        first, last = chunks(PEERS)
        self.events = [first, FRAMES["get_header"], OK, FRAMES["get_chunk"]]
        async with self.session as session:
            await session.send(QUERY)
            self.assertEqual(await session.recv(first_complete=True), OK)
            answer = await session.recv(first_complete=True)
            self.assertEqual(answer, FRAMES["fetched"])
            self.events = [last]
            await session.send(QUERY)
            self.assertEqual(await session.recv(), PEERS)
            self.assertFalse(session._inbox.active)

    async def test_first_error(self):
        self.events = [FRAMES["raw_header"], pack("<II", 1, 4), block(9, OK)]
        async with self.session as session:
            await session.send(QUERY)
            with self.assertRaises(NodeError):
                await session.recv(first_complete=True)
            self.assertEqual(await session.recv(), OK)

    async def test_header_only(self):
        self.events = [PEERS, block(2, OK), FRAMES["raw_header"]]
        async with self.session as session:
            await session.send(QUERY)
            stream = await session.next_stream(header_only=True)
            self.assertEqual(stream.header.content, "raw")
            self.events = [block(9, OK)]
            await session.send(QUERY)
            self.assertEqual(await stream.assemble(), OK)
            self.assertEqual(await session.recv(), PEERS)
            self.assertEqual(await session.recv(), OK)

    async def test_header_limit(self):
        self.events = [OK] * 9
        async with self.session as session:
            await session.send(QUERY)
            with self.assertRaisesRegex(ProtocolError, "Too many"):
                await session.next_stream(header_only=True)
            with self.assertRaises(TransportError):
                await session.recv()
