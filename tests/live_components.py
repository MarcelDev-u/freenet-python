"""Run a composite contract on a disposable node with the PocketPy backend."""

import asyncio
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from freenet import Client, NodeError, wasm
from freenet.guest import pack
from tests.test_components import CONTRACT


async def check(url):
    test = unittest.TestCase()
    with TemporaryDirectory() as tmp:
        path = Path(tmp) / "contract.py"
        path.write_text(CONTRACT)
        code = wasm.build_file(path, backend="pocketpy")
    async with Client(url, timeout=30) as client:
        record = await client.deploy(code, pack(b"", b"A"),
                                     parameters=os.urandom(8))
        await record.write(pack(b"xx", b"B"))
        summary = pack(b"\x02", b"B")
        async with client.subscription(record.key, summary=summary) as sub:
            await record.delta(pack(b"+xxxx", b""))
            change = await asyncio.wait_for(anext(sub), timeout=5)
            test.assertTrue(change.delta)
            test.assertEqual(change.data, pack(b"+xxxx", b""))
        expected = pack(b"xxxx", b"B")
        test.assertEqual(await record.read(), expected)
        with test.assertRaises(NodeError):
            await record.write(pack(b"xx"))
        test.assertEqual(await record.read(), expected)
        print("Composite contract passed")


if __name__ == "__main__":
    asyncio.run(check(os.environ["FREENET_TEST_URL"]))
