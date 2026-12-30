"""Check the update retry on a disposable local Core node."""

import asyncio
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from freenet import Client, NodeError, wasm
from tests.test_batch import CONTRACT


async def check(url, backend="pocketpy", source=CONTRACT):
    test = unittest.TestCase()
    with TemporaryDirectory() as tmp:
        path = Path(tmp) / "contract.py"
        path.write_text(source)
        code = wasm.build_file(path, backend=backend)
    async with Client(url, timeout=30) as client:
        child = await client.deploy(code, b"child", parameters=os.urandom(8))
        item = await client.deploy(code, b"parent", parameters=child.key)
        await item.delta(b"fetch")
        test.assertEqual(await item.read(), b"parentchild")
        with test.assertRaises(NodeError):
            await item.delta(b"invalid")
        test.assertEqual(await item.read(), b"parentchild")
        print(backend, "batch retry and rejection passed")


async def check_all(url):
    from tests.test_compiled_batch import SOURCE
    await check(url)
    for backend in ("static", "embedded"):
        await check(url, backend, SOURCE)


if __name__ == "__main__":
    asyncio.run(check_all(os.environ["FREENET_TEST_URL"]))
