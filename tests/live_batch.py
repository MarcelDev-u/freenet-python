"""Check the update retry on a disposable local Core node."""

import asyncio
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from freenet import Client, NodeError, wasm
from tests.test_batch import CONTRACT


async def check(url):
    test = unittest.TestCase()
    with TemporaryDirectory() as tmp:
        path = Path(tmp) / "contract.py"
        path.write_text(CONTRACT)
        code = wasm.build_file(path, backend="pocketpy")
    async with Client(url, timeout=30) as client:
        child = await client.deploy(code, b"child", parameters=os.urandom(8))
        item = await client.deploy(code, b"parent", parameters=child.key)
        await item.delta(b"fetch")
        test.assertEqual(await item.read(), b"parentchild")
        with test.assertRaises(NodeError):
            await item.delta(b"invalid")
        test.assertEqual(await item.read(), b"parentchild")
        print("Batch retry and rejection passed")


if __name__ == "__main__":
    asyncio.run(check(os.environ["FREENET_TEST_URL"]))
