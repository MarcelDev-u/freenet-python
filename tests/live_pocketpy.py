"""Exercise a guest package and a delegate on an isolated node."""

import asyncio
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from freenet import Client, NodeError, wasm
from tests.test_pocketpy import contract, DELEGATE


async def check(url):
    test = unittest.TestCase()
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        code = wasm.build_file(contract(root), backend="pocketpy")
        agent = wasm.create(root / "agent", "delegate", backend="pocketpy",
                            source=DELEGATE)
        program = wasm.build(agent)
        async with Client(url, timeout=30) as client:
            item = await client.deploy(code, b"A", parameters=os.urandom(8))
            await item.write(b"B")
            await item.delta(b"C")
            await item.delta(b"A")
            test.assertEqual(await item.read(), b"C")
            with test.assertRaises(NodeError):
                await item.write(b"")
            test.assertEqual(await item.read(), b"C")
            delegate = await client.register_delegate(program, b"\x01")
            try:
                reply = await delegate.send(b"ab")
                test.assertEqual(reply[0].payload, b"`c")
            finally:
                await delegate.unregister()
        print("PocketPy contract and delegate passed")


if __name__ == "__main__":
    asyncio.run(check(os.environ["FREENET_TEST_URL"]))
