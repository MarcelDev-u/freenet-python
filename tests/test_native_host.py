"""Use the public codecs on both ends of a local WebSocket."""

import unittest

from websockets.asyncio.server import serve

from freenet import NativeSession, bincode, requests, wire
from freenet.errors import RequestError


class NativeHostTests(unittest.IsolatedAsyncioTestCase):
    async def test_publish_and_fetch(self):
        seen = []

        async def host(socket):
            chunks = wire.ReassemblyBuffer()
            records = {}
            async for frame in socket:
                request = bincode.decode_request(frame)
                if isinstance(request, requests.StreamChunk):
                    data = chunks.receive_chunk(
                        request.stream_id, request.index,
                        request.total, request.data)
                    if data is None:
                        continue
                    request = bincode.decode_request(data)
                seen.append(request)
                if isinstance(request, requests.Close):
                    return
                if isinstance(request, requests.Put):
                    records[request.key] = request
                    reply = wire.Response(
                        "put", request.key,
                        code_hash=wire.code_hash(request.code))
                    await socket.send(bincode.encode_response(reply))
                elif isinstance(request, requests.Get):
                    if request.key not in records:
                        error = RequestError(8, operation="Timeout")
                        await socket.send(bincode.encode_error(error))
                        continue
                    record = records[request.key]
                    reply = wire.Response(
                        "get", request.key, record.state, code=record.code,
                        parameters=record.parameters,
                        code_hash=wire.code_hash(record.code))
                    result = bincode.encode_response(reply)
                    for part in wire.chunk_response(result, 9, native=True):
                        await socket.send(part)

        state = bytes(range(256)) * 2400
        related = {bytes(32): None, b"a" * 32: b""}
        code, params = b"example", b"v1"
        key = wire.contract_id(code, params)
        async with serve(host, "127.0.0.1", 0) as server:
            port = server.sockets[0].getsockname()[1]
            async with NativeSession(f"ws://127.0.0.1:{port}",
                                     timeout=5) as client:
                await client.send(bincode.put(code, state, params,
                                              related=related))
                put = await client.recv(decode=bincode.decode)
                self.assertEqual((put.kind, put.key), ("put", key))
                await client.send(bincode.get(bytes(32)))
                with self.assertRaises(RequestError) as caught:
                    await client.recv()
                self.assertEqual(caught.exception.operation, "Timeout")
                await client.send(bincode.get(key, fetch_contract=True))
                get = await client.recv(decode=bincode.decode)
                self.assertEqual(get.data, state)
                self.assertEqual((get.code, get.parameters), (code, params))

        self.assertEqual([type(item) for item in seen], [
            requests.Put, requests.Get, requests.Get, requests.Close])
        self.assertEqual(seen[0].related, related)
        self.assertTrue(seen[2].fetch_contract)
