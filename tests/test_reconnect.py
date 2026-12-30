"""Simulate dropped connections before and after the acknowledgement."""

from contextlib import aclosing
import unittest

from websockets.asyncio.server import serve

from freenet import Client, ProtocolError, TransportError, wire
from tests.test_subscriptions import KEY, reply


class ReconnectTests(unittest.IsolatedAsyncioTestCase):
    async def test_resume(self):
        requests = []

        async def handler(ws):
            frames = [await ws.recv()]
            requests.append(frames)
            if len(requests) == 1:
                return
            if len(requests) == 2:
                await ws.send(reply("subscribe"))
                await ws.send(reply("notification"))
                return
            await ws.send(reply("get"))
            frames.append(await ws.recv())
            await ws.send(reply("subscribe"))
            await ws.send(reply("notification"))
            await ws.wait_closed()

        async with serve(handler, "127.0.0.1", 0) as server:
            port = server.sockets[0].getsockname()[1]
            async with Client(f"ws://127.0.0.1:{port}") as client:
                updates = client[KEY].watch(summary=b"v", reconnect_attempts=2)
                async with aclosing(updates):
                    for value in (b"next", b"s", b"next"):
                        self.assertEqual(await anext(updates), value)
        initial = wire.subscribe(KEY, b"v")
        refresh = wire.get(KEY, subscribe=True, blocking_subscribe=True)
        self.assertEqual(requests, [[initial], [initial],
                                    [refresh, wire.subscribe(KEY)]])

    async def test_budget(self):
        calls = []

        async def handler(ws):
            calls.append(await ws.recv())
            if len(calls) == 3:
                await ws.send(reply("put"))

        async with serve(handler, "127.0.0.1", 0) as server:
            port = server.sockets[0].getsockname()[1]
            async with Client(f"ws://127.0.0.1:{port}") as client:
                with self.assertRaises(TransportError):
                    await anext(client.subscribe(KEY, reconnect_attempts=1))
                with self.assertRaises(ProtocolError):
                    await anext(client.subscribe(KEY, reconnect_attempts=1))
                with self.assertRaises(ValueError):
                    await anext(client.subscribe(KEY, reconnect_attempts=-1))
        self.assertEqual(len(calls), 3)
