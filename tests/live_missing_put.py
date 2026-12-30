"""Publish an incomplete related map to a disposable local Core node."""

import asyncio
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from freenet import Client, wasm


async def check(url):
    test = unittest.TestCase()
    with TemporaryDirectory() as tmp:
        module = wasm.build(wasm.create(Path(tmp) / "flags"))
    async with Client(url, timeout=30) as client:
        item = await client.deploy(module, bytes(256),
                                   parameters=os.urandom(8),
                                   related={bytes(32): None})
        test.assertEqual(await item.read(), bytes(256))
        print("Native missing-state PUT passed")


if __name__ == "__main__":
    asyncio.run(check(os.environ["FREENET_TEST_URL"]))
