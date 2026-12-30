"""Check validation retries and rejection on a disposable Freenet node."""

import asyncio
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from freenet import Client, NodeError, wasm
from freenet.guest import pack
from tests.test_validation import SOURCE


async def check(url):
    with TemporaryDirectory() as tmp:
        path = Path(tmp) / "contract.py"
        path.write_text(SOURCE)
        code = wasm.build_file(path, backend="auto")
        path.write_text("""def validate(state): return True
def update(state, data, delta): return data
def summarize(state): return state
def get_delta(state, summary): return state
""")
        child = wasm.build_file(path)
    test = unittest.TestCase()
    async with Client(url, timeout=30) as client:
        ref = await client.deploy(child, b"b", parameters=os.urandom(16))
        item = await client.deploy(code, pack(b"a"), parameters=ref.key)
        test.assertEqual(await item.read(), pack(b"a"))
        with test.assertRaises(NodeError):
            await item.write(pack(b"c"))
        test.assertEqual(await item.read(), pack(b"a"))
        print("Typed validation retry and rejection passed")


if __name__ == "__main__":
    asyncio.run(check(os.environ["FREENET_TEST_URL"]))
