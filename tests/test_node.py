"""Use native responses from freenet-stdlib 0.12.4 and bincode 1."""

import json
from pathlib import Path
from struct import pack
import unittest

from websockets.asyncio.server import serve

from freenet.node import Diagnostics, Node, QueryError, _Reader
from freenet.wire import ProtocolError


FRAMES = [bytes.fromhex(line) for line in json.loads(
    Path(__file__).with_name("node.json").read_text())]


class NodeTests(unittest.IsolatedAsyncioTestCase):
    async def test_native_reports(self):
        requests = []

        async def handler(ws):
            requests.append((ws.request.path, await ws.recv()))
            await ws.send(FRAMES[len(requests) - 1])

        async with serve(handler, "127.0.0.1", 0) as server:
            port = server.sockets[0].getsockname()[1]
            url = f"ws://127.0.0.1:{port}/?encodingProtocol=flatbuffers"
            async with Node(url) as node:
                peers = await node.connected_peers()
                self.assertEqual(peers[1], ("z", ("::1", 456)))
                info = await node.subscription_info()
                self.assertEqual(info["connected_peers"], peers)
                report = await node.diagnostics(Diagnostics.full())
                self.assertEqual(report["subscriptions"],
                                 info["subscriptions"])
                self.assertEqual(report["contract_states"]["k"]["size_bytes"],
                                 7)
                hosting = await node.neighbor_hosting()
                self.assertEqual(hosting["stats"]["false_positive_forwards"],
                                 4)
        for tag, (path, data) in enumerate(requests):
            self.assertEqual(path, "/?encodingProtocol=native")
            config = b"\1" * 3 + bytes(8) + b"\1" * 3 if tag == 2 else b""
            self.assertEqual(data, pack("<II", 4, tag) + config)

    def test_errors(self):
        with self.assertRaises(QueryError) as rejected:
            _Reader(pack("<IIQ", 1, 6, 13) + b"not supported").report(0)
        self.assertEqual(rejected.exception.cause, "not supported")
        for tag, frame in enumerate(FRAMES):
            for bad in (frame[:-1], frame + b"x", frame[:5]):
                with self.assertRaises(ProtocolError):
                    _Reader(bad).report(tag)
        with self.assertRaises(ValueError):
            Diagnostics(contracts=((bytes(32), b"x"),)).encode()
