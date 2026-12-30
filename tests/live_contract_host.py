"""Call PocketPy contract host functions on a disposable Core node."""

import asyncio
import os
import unittest

from freenet import Client, NodeError
from tests.test_contract_host import LOG, PROBE, build


async def check(url):
    test = unittest.TestCase()
    async with Client(url, timeout=30) as client:
        for source in (LOG, PROBE):
            item = await client.deploy(build(source), b"1",
                                       parameters=os.urandom(8))
            await item.delta(b"2")
            test.assertEqual(await item.read(), b"2")
            if source == PROBE:
                await item.delta(b"large")
                test.assertEqual(await item.read(), b"large")
                for invalid in (b"bad", b"overflow"):
                    with test.assertRaises(NodeError):
                        await item.delta(invalid)
                    test.assertEqual(await item.read(), b"large")
    print("Contract diagnostics and invalid random length passed.")


if __name__ == "__main__":
    asyncio.run(check(os.environ["FREENET_TEST_URL"]))
