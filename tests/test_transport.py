"""Check the connection lifecycle on a local WebSocket server."""

import asyncio
import unittest
from contextlib import aclosing
from unittest.mock import patch

from websockets.asyncio.server import serve

from freenet import Client, NativeSession, Node, wire
from freenet.transport import Transport, TransportError


class Defaults(unittest.IsolatedAsyncioTestCase):
    async def test_core_websocket_endpoint(self):
        base = "ws://127.0.0.1:7509/v1/contract/command?encodingProtocol="
        with patch("freenet.transport._DirectConnect",
                   side_effect=OSError) as connect:
            async with Client() as client, Node() as node:
                with self.assertRaises(TransportError):
                    await client.get(bytes(32))
                with self.assertRaises(TransportError):
                    await node.connected_peers()
            with self.assertRaises(TransportError):
                async with NativeSession():
                    self.fail("Unexpected connection")
        codecs = ("flatbuffers", "native", "native")
        self.assertEqual(connect.call_count, len(codecs))
        for call, codec in zip(connect.call_args_list, codecs):
            self.assertEqual(call.args[0], base + codec)
            headers = call.kwargs["additional_headers"]
            self.assertEqual(headers["encoding-protocol"], codec)


class Decoder:
    def __init__(self, *, max_size):
        self.max_size = max_size

    def feed(self, frame):
        if frame != b"part":
            return wire.Response("get", data=frame)


class Connections(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.connections = []
        self.pending = asyncio.Event()
        self.server = await serve(self.handle, "127.0.0.1", 0)
        self.addAsyncCleanup(self.stop)
        port = self.server.sockets[0].getsockname()[1]
        self.url = f"ws://127.0.0.1:{port}"
        decoder = patch.object(wire, "Decoder", Decoder)
        decoder.start()
        self.addCleanup(decoder.stop)

    async def stop(self):
        self.server.close()
        await self.server.wait_closed()

    async def handle(self, ws):
        self.connections.append(ws)
        async for message in ws:
            if message == b"hang":
                self.pending.set()
                await ws.wait_closed()
                return
            if message == b"close":
                return
            if message == b"text":
                await ws.send("text")
            elif message == b"stream":
                await ws.send(b"ack")
                await ws.send(b"part")
                await ws.send(b"notification")
            else:
                await ws.send(message)

    async def test_pool_and_header(self):
        async with Transport(self.url, pool_size=2, token="abc") as client:
            items = [bytes([index]) for index in range(10)]
            results = await asyncio.gather(*(client.request(item)
                                             for item in items))
            self.assertEqual(items, [result.data for result in results])
            self.assertEqual(2, len(self.connections))
            for ws in self.connections:
                headers = ws.request.headers
                self.assertEqual("Bearer abc", headers["Authorization"])
                self.assertEqual("flatbuffers", headers["encoding-protocol"])
                self.assertEqual("/", ws.request.path)

    async def test_cancel_drops_socket(self):
        async with Transport(self.url, pool_size=1) as client:
            task = asyncio.create_task(client.request(b"hang"))
            await asyncio.wait_for(self.pending.wait(), 2)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
            self.assertEqual(b"next", (await client.request(b"next")).data)
            self.assertEqual(2, len(self.connections))

    async def test_deadlines(self):
        async with Transport(self.url, timeout=0.1) as client:
            with self.assertRaises(asyncio.TimeoutError):
                await client.request(b"hang")
            with self.assertRaises(asyncio.TimeoutError):
                await anext(client.stream(b"hang"))

    async def test_invalid_replies(self):
        def reject(response):
            raise wire.ProtocolError("Invalid response")

        async with Transport(self.url) as client:
            with self.assertRaises(wire.ProtocolError):
                await client.request(b"bad", check=reject)
            with self.assertRaises(wire.ProtocolError):
                await client.request(b"text")
            with self.assertRaises(TransportError):
                await client.request(b"close")
            self.assertEqual(3, len(self.connections))

    async def test_stream_has_own_connection(self):
        async with Transport(self.url, pool_size=1) as client:
            async with aclosing(client.stream(b"stream")) as events:
                self.assertEqual(b"ack", (await anext(events)).data)
                self.assertEqual(b"data", (await client.request(b"data")).data)
                self.assertEqual(b"notification", (await anext(events)).data)
                self.assertEqual(2, len(self.connections))
            await asyncio.wait_for(self.connections[0].wait_closed(), 2)

    async def test_close_while_stream_is_open(self):
        client = Transport(self.url)
        events = client.stream(b"stream")
        await anext(events)
        await client.aclose()
        await asyncio.wait_for(self.connections[0].wait_closed(), 2)
        await events.aclose()
        await client.aclose()
        with self.assertRaises(TransportError):
            await client.request(b"read")

    def test_invalid_config(self):
        for config in ({"pool_size": 0}, {"max_size": -1},
                       {"timeout": float("nan")}, {"token": "abc\r\n"}):
            with self.assertRaises(ValueError):
                Transport(self.url, **config)
