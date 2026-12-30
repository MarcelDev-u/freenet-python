"""Verify the high-level PUT protocol selection and response checks."""

from struct import pack
import unittest

from websockets.asyncio.server import serve

from freenet import Client, ProtocolError, bincode, wire


class MissingPutTests(unittest.IsolatedAsyncioTestCase):
    async def test_native(self):
        requests = []
        code, params = b"example", b"user"
        key = wire.contract_id(code, params)
        digest = wire.code_hash(code)
        related = {bytes(32): None, bytes(range(32)): b""}

        async def handler(ws):
            data = await ws.recv()
            requests.append((ws.request.path, ws.request.headers, data))
            await ws.send(pack("<III", 0, 0, 1) + key + digest)
            await ws.wait_closed()

        async with serve(handler, "127.0.0.1", 0) as server:
            port = server.sockets[0].getsockname()[1]
            url = f"ws://127.0.0.1:{port}/?x=y&encodingProtocol=flatbuffers"
            async with Client(url, token="abc") as c:
                item = await c.deploy(code, b"state", parameters=params,
                                      related=related)
                self.assertEqual(item.key, key)
                self.assertEqual(c._hashes[key], digest)
                with self.assertRaises(ProtocolError):
                    await c.put(b"other", b"state", related=related)
        self.assertEqual(len(requests), 2)
        path, headers, data = requests[0]
        self.assertEqual(path, "/?x=y&encodingProtocol=native")
        self.assertEqual(headers["Authorization"], "Bearer abc")
        self.assertEqual(headers["encoding-protocol"], "native")
        expected = bincode.put(code, b"state", params, related=related)
        self.assertEqual(data, expected)

    async def test_duplicate(self):
        key = bytes(32)
        async with Client() as client:
            with self.assertRaises(ValueError):
                await client.put(b"code", b"", related={
                    key: None, wire.encode_key(key): b""})
