"""Check the complete client with frames from the TypeScript SDK."""

import asyncio
from contextlib import aclosing
import json
from pathlib import Path
import unittest

from websockets.asyncio.server import serve

from freenet import Client, JSON, wire


class InteropTest(unittest.IsolatedAsyncioTestCase):
    async def test_contract(self):
        key = bytes([7]) * 32
        path = Path(__file__).with_name("reference.json")
        frames = json.loads(path.read_text())
        requests = []

        async def handler(ws):
            async for message in ws:
                requests.append(message)
                names = ("get",) if message == wire.get(key) else (
                    "sub", "change")
                for name in names:
                    await ws.send(bytes.fromhex(frames[name]))

        async with serve(handler, "127.0.0.1", 0) as server:
            port = server.sockets[0].getsockname()[1]
            async with Client(f"ws://127.0.0.1:{port}") as client:
                item = client.contract(key, JSON)
                self.assertEqual(await item.read(), {"n": 1})
                async with aclosing(item.watch()) as changes:
                    value = await asyncio.wait_for(anext(changes), 3)
                    self.assertEqual(value, {"n": 2})
        self.assertEqual(requests, [wire.get(key), wire.subscribe(key)])
