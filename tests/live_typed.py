"""Run typed state, delta and parameter checks on a disposable node."""

import asyncio
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from freenet import Client, NodeError, wasm
from tests.test_typed import SOURCE


async def check(url):
    scope = {}
    exec(SOURCE, scope)
    model = scope["model"]
    test = unittest.TestCase()
    with TemporaryDirectory() as tmp:
        path = Path(tmp) / "contract.py"
        path.write_text(SOURCE)
        code = wasm.build_file(path, backend="auto")
    async with Client(url, timeout=30) as client:
        item = await client.deploy(code, {"a": 1, "b": 3}, codec=model.state,
                                   parameters=bytes([8]))
        await item.write({"a": 5, "b": 1})
        await item.delta(model.delta.encode({"a": 2, "b": 7}))
        test.assertEqual(await item.read(), {"a": 5, "b": 7})
        with test.assertRaises(NodeError):
            await item.write({"a": 9, "b": 2})
        test.assertEqual(await item.read(), {"a": 5, "b": 7})
        print("Typed contract passed")


if __name__ == "__main__":
    asyncio.run(check(os.environ["FREENET_TEST_URL"]))
