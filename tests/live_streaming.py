"""Check native stream metadata on a disposable Core node."""

import asyncio
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from freenet import NativeSession, Node, bincode, wasm


SOURCE = """
def validate(state):
    return len(state) > 0


def update(state, data, delta):
    return state


def summarize(state):
    return b""


def get_delta(state, summary):
    return state
"""


async def check(url):
    test = unittest.TestCase()
    with TemporaryDirectory() as tmp:
        path = Path(tmp) / "contract.py"
        path.write_text(SOURCE)
        code = wasm.build_file(path)
    state = bytes(range(256)) * 2400
    async with NativeSession(url) as session:
        await session.send(bincode.put(code, state, os.urandom(8)))
        key = (await session.recv(decode=bincode.decode)).key
        await session.send(bincode.get(key))
        cancelled = await session.next_stream()
        test.assertTrue(await anext(cancelled))
        await cancelled.aclose()
        for fetch in (False, True):
            await session.send(bincode.get(key, fetch_contract=fetch))
            stream = await session.next_stream()
            test.assertIsNotNone(stream.header)
            test.assertEqual(stream.header.key, key)
            test.assertEqual(stream.header.includes_contract, fetch)
            parts = [part async for part in stream]
            test.assertGreater(len(parts), 1)
            data = b"".join(parts)
            test.assertEqual(stream.total_bytes, len(data))
            reply = bincode.decode(data)
            test.assertEqual(reply.data, state)
            test.assertEqual(reply.code_hash, stream.header.code_hash)
    async with Node(url) as node:
        parts = [part async for part in node.state_chunks(key)]
        test.assertEqual(b"".join(parts), state)
    print("Native GET headers and state chunks passed.")


if __name__ == "__main__":
    asyncio.run(check(os.environ["FREENET_TEST_URL"]))
