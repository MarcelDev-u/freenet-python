"""Check notification order and native request sizes on local sockets."""

import asyncio
from contextlib import aclosing
import unittest

from websockets.asyncio.server import serve

from freenet import (
    Client, Diagnostics, ProtocolError, Response, bincode, responses, wire,
)
from freenet.node import Node
from tests.test_node import FRAMES

KEY = wire.contract_id(b"test")
HASH = wire.code_hash(b"test")
OTHER = bytes(32)


def frame(kind, value=b"", delta=False, related=None):
    return responses.encode(Response(kind, KEY, value, delta=delta,
                                     related_to=related, code_hash=HASH))


async def early(ws):
    await ws.recv()
    await ws.send(frame("notification", b"before"))
    await ws.send(frame("subscribe"))
    await ws.send(frame("notification", b"after"))
    await ws.wait_closed()


class RuntimeTests(unittest.IsolatedAsyncioTestCase):
    async def host(self, handler):
        server = await serve(handler, "127.0.0.1", 0)
        self.addAsyncCleanup(server.wait_closed)
        self.addCleanup(server.close)
        return f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}"

    async def test_reconnect_boundary(self):
        calls = []

        async def handler(ws):
            calls.append(await ws.recv())
            if len(calls) == 1:
                await ws.send(frame("subscribe"))
                await ws.send(frame("notification", b"10"))
                return
            await ws.send(frame("notification", b"1", True))
            await ws.send(frame("notification", b"old"))
            await ws.send(frame("notification", b"change", True, OTHER))
            await ws.send(frame("get", b"11"))
            calls.append(await ws.recv())
            await ws.send(frame("notification", b"1", True))
            await ws.send(frame("subscribe"))
            await ws.send(frame("notification", b"1", True))
            await ws.wait_closed()

        def add(state, delta):
            return str(int(state) + int(delta)).encode()

        async with Client(await self.host(handler), timeout=2) as client:
            watch = client[KEY].watch(reduce=add, reconnect_attempts=1,
                                      include_related=True)
            async with aclosing(watch):
                async def read():
                    return await asyncio.wait_for(anext(watch), 3)

                self.assertEqual(await read(), b"10")
                self.assertEqual(await read(), b"11")
                change = await read()
                self.assertEqual(change.delta, b"change")
                self.assertEqual(await read(), b"12")
                self.assertEqual(await read(), b"13")

    async def test_early_notifications(self):
        async with Client(await self.host(early), timeout=2) as client:
            async with aclosing(client.subscribe(KEY)) as events:
                self.assertEqual((await anext(events)).kind, "subscribe")
                self.assertEqual((await anext(events)).data, b"before")
                self.assertEqual((await anext(events)).data, b"after")
            for attempts in (0, 1):
                watch = client[KEY].watch(reconnect_attempts=attempts)
                async with aclosing(watch):
                    self.assertEqual(await anext(watch), b"before")
                    self.assertEqual(await anext(watch), b"after")

    async def test_early_without_confirmation(self):
        async def handler(ws):
            await ws.recv()
            await ws.send(frame("notification", b"before"))
            await ws.wait_closed()

        async with Client(await self.host(handler), timeout=0.3) as client:
            async with aclosing(client[KEY].watch()) as watch:
                with self.assertRaises(asyncio.TimeoutError):
                    await asyncio.wait_for(anext(watch), 2)

    async def test_explicit_snapshot_keeps_early_updates(self):
        async def handler(ws):
            await ws.recv()
            await ws.send(frame("notification", b"early"))
            await ws.send(frame("get", b"base"))
            await ws.recv()
            await ws.send(frame("subscribe"))
            await ws.wait_closed()

        async with Client(await self.host(handler), timeout=2) as client:
            async with client.get_and_subscribe(KEY) as sub:
                self.assertEqual(sub.initial.data, b"base")
                event = await asyncio.wait_for(anext(sub), 2)
                self.assertEqual(event.data, b"early")

    async def test_buffer_limit(self):
        async def handler(ws):
            await ws.recv()
            for _ in range(65):
                await ws.send(frame("notification"))
            await ws.wait_closed()

        async with Client(await self.host(handler)) as client:
            with self.assertRaisesRegex(ProtocolError, "early updates"):
                await anext(client.subscribe(KEY))

    async def test_large_diagnostics(self):
        config = Diagnostics(contracts=tuple(
            (n.to_bytes(32, "little"), HASH) for n in range(8192)))
        request = bincode.diagnostics(config)
        frames = []

        async def handler(ws):
            buffer = wire.ReassemblyBuffer()
            async for data in ws:
                frames.append(data)
                if len(data) > wire.CHUNK_THRESHOLD:
                    break
                if buffer.receive_frame(data, native=True) is not None:
                    break
            await ws.send(FRAMES[2])

        async with Node(await self.host(handler), timeout=2) as node:
            await node.diagnostics(config)
        self.assertEqual(list(map(len, frames)), [262168, 262168, 46])
        self.assertEqual(frames, list(wire.chunk_request(
            request, 0, native=True)))
