"""Check the subscription lifecycle with a local WebSocket server."""

import asyncio
import unittest

from websockets.asyncio.server import serve
from websockets.exceptions import ConnectionClosedOK

from freenet import Client, Subscription, delegates, wire


KEY = wire.contract_id(b"test", b"params")


def reply(kind, key=KEY, subscribed=True):
    b = wire._Request(256)
    if kind == "get":
        return b.contract(1, b.table(b.key(key), 0, b.CreateByteVector(b"s")))
    if kind == "put":
        return b.contract(2, b.table(b.key(key)))
    if kind == "update":
        return b.contract(4, b.table(b.key(key), b.CreateByteVector(b"sum")))
    if kind == "subscribe":
        return b.contract(6, b.table(b.key(key), flags=(True,)))
    if kind == "notification":
        state = b.table(b.CreateByteVector(b"next"))
        return b.contract(3, b.table(b.key(key), b.union(1, state)))
    if kind == "error":
        return b.finish(5, b.table(b.CreateString("Unknown request")))
    instance = b.table(b.CreateByteVector(key))
    return b.contract(7, b.table(instance, flags=(subscribed,)))


class Subscriptions(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.requests = []
        self.initial = reply("subscribe")
        self.final = reply("unsubscribe")
        self.events = []
        self.closed = asyncio.Event()
        self.server = await serve(self.handle, "127.0.0.1", 0)
        self.addAsyncCleanup(self.stop)
        port = self.server.sockets[0].getsockname()[1]
        self.client = Client(f"ws://127.0.0.1:{port}", timeout=1)
        self.addAsyncCleanup(self.client.aclose)

    async def stop(self):
        self.server.close()
        await self.server.wait_closed()

    async def handle(self, ws):
        requests = []
        self.requests.append(requests)
        try:
            async for data in ws:
                requests.append(data)
                if len(requests) == 1:
                    await ws.send(self.initial)
                    for frame in self.events:
                        await ws.send(frame)
                elif data == wire.subscribe(KEY):
                    await ws.send(reply("subscribe"))
                elif self.final is not None:
                    await ws.send(self.final)
        except ConnectionClosedOK:
            pass
        finally:
            self.closed.set()

    async def test_get_and_unsubscribe(self):
        self.initial = reply("get")
        self.events = [reply("notification")] * 2
        async with self.client.get_and_subscribe(KEY) as sub:
            self.assertIsInstance(sub, Subscription)
            self.assertEqual(sub.initial.data, b"s")
            self.assertEqual((await anext(sub)).data, b"next")
            self.assertTrue(await sub.unsubscribe())
            self.assertFalse(await sub.unsubscribe())
            with self.assertRaises(StopAsyncIteration):
                await anext(sub)
        expected = wire.get(KEY, subscribe=True, blocking_subscribe=True)
        self.assertEqual(self.requests, [
            [expected, wire.subscribe(KEY), wire.unsubscribe(KEY)]
        ])

    async def test_put_and_subscribe(self):
        self.initial = reply("put")
        self.final = reply("unsubscribe", subscribed=False)
        async with self.client.put_and_subscribe(
            b"test", b"s", parameters=b"params", blocking=False, confirm=False,
            related={bytes(32): b"other"},
        ) as sub:
            self.assertEqual(sub.initial.key, KEY)
            self.assertFalse(await sub.unsubscribe())
        expected = wire.put(b"test", b"s", b"params", subscribe=True,
                            related={bytes(32): b"other"})
        self.assertEqual(self.requests, [[expected, wire.unsubscribe(KEY)]])

    async def test_repeat_put_and_subscribe(self):
        self.initial = reply("update")
        self.events = [reply("notification")]
        async with self.client.put_and_subscribe(
            b"test", b"s", parameters=b"params",
        ) as sub:
            self.assertEqual(sub.initial, wire.Response("update", KEY, b"sum"))
            self.assertEqual((await anext(sub)).data, b"next")
        self.assertEqual(self.requests[0][1:], [wire.subscribe(KEY)])

    async def test_update_reply_requires_matching_put(self):
        self.initial = reply("update", key=bytes(32))
        with self.assertRaises(wire.ProtocolError):
            async with self.client.put_and_subscribe(
                b"test", b"s", parameters=b"params",
            ):
                self.fail("Unexpected key accepted")
        self.initial = reply("update")
        with self.assertRaises(wire.ProtocolError):
            async with self.client.get_and_subscribe(KEY):
                self.fail("Update accepted for GET")

    async def test_early_exit(self):
        async with self.client.subscription(KEY, summary=b"s") as sub:
            self.assertEqual(sub.initial.kind, "subscribe")
        await asyncio.wait_for(self.closed.wait(), 1)
        self.assertEqual(self.requests, [[wire.subscribe(KEY, b"s")]])

    async def test_fallback(self):
        self.final = reply("error")
        async with self.client.subscription(KEY) as sub:
            with self.assertRaises(wire.NodeError):
                await sub.unsubscribe()
            await asyncio.wait_for(self.closed.wait(), 1)

    async def test_unsubscribe_timeout(self):
        self.final = None
        async with self.client.subscription(KEY) as sub:
            with self.assertRaises(asyncio.TimeoutError):
                await sub.unsubscribe()
            await asyncio.wait_for(self.closed.wait(), 1)

    async def test_early_updates_are_bounded(self):
        self.initial = reply("get")
        self.events = [reply("notification")] * 65
        with self.assertRaisesRegex(wire.ProtocolError, "early updates"):
            async with self.client.get_and_subscribe(KEY):
                self.fail("Too many notifications accepted")
        await asyncio.wait_for(self.closed.wait(), 1)

    async def test_unexpected_initial(self):
        self.initial = reply("get", key=bytes(32))
        with self.assertRaises(wire.ProtocolError):
            async with self.client.get_and_subscribe(KEY):
                self.fail("Unexpected response accepted")
        await asyncio.wait_for(self.closed.wait(), 1)

    async def test_unexpected_ack(self):
        self.final = reply("unsubscribe", key=bytes(32))
        async with self.client.subscription(KEY) as sub:
            with self.assertRaises(wire.ProtocolError):
                await sub.unsubscribe()
            await asyncio.wait_for(self.closed.wait(), 1)

    async def test_cancel_read(self):
        async with self.client.subscription(KEY) as sub:
            task = asyncio.create_task(anext(sub))
            await asyncio.sleep(0)
            with self.assertRaises(RuntimeError):
                await sub.unsubscribe()
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
            await asyncio.wait_for(self.closed.wait(), 1)

    async def test_pool_excludes_subscriptions(self):
        for frame in (wire.subscribe(KEY), wire.unsubscribe(KEY),
                      wire.get(KEY, subscribe=True),
                      wire.put(b"test", b"s", subscribe=True)):
            with self.assertRaises(wire.ProtocolError):
                await self.client.request(frame)
        self.assertEqual(self.requests, [])

    async def test_pool_excludes_delegate_messages(self):
        key, _ = delegates.register_request(b"test")
        with self.assertRaises(wire.ProtocolError):
            await self.client.request(delegates.messages(key, b"hello"))
        self.assertEqual(self.requests, [])

    def test_wire_flags(self):
        get = wire.get(KEY, subscribe=True, blocking_subscribe=True)
        put = wire.put(b"test", b"s", subscribe=True, blocking_subscribe=True)
        for frame, index in ((get, 2), (put, 3)):
            _, request = wire._envelope(frame)
            body = request.table(1)
            self.assertEqual(body.scalar(index), 1)
            self.assertEqual(body.scalar(index + 1), 1)
        with self.assertRaises(ValueError):
            wire.get(KEY, blocking_subscribe=True)
        with self.assertRaises(ValueError):
            wire.put(b"test", b"s", blocking_subscribe=True)
