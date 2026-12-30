"""Run native hook checks on a disposable local Core node."""

import asyncio
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from freenet import Client, NodeError, wasm
from tests.test_native_hooks import project


DELEGATE = """
int32_t freenet_process(const uint8_t *msg, size_t n, const uint8_t *p,
                        size_t m, uint8_t *out, size_t cap) {
    if (m != 1) return -1;
    if (n == 0) return 0;
    if (out) {
        if (cap < n) return -1;
        for (size_t i = 0; i < n; ++i) out[i] = msg[i] ^ p[0];
    }
    return n;
}
"""


async def check(url):
    test = unittest.TestCase()
    with TemporaryDirectory() as tmp:
        for backend in ("static", "embedded"):
            for ext in ("c", "cpp"):
                base = Path(tmp) / backend / ext
                code = wasm.build(project(base / "c", backend, ext))
                delegate = wasm.create(base / "d", kind="delegate",
                                       backend=backend,
                                       source="def process(message): ...")
                (delegate / f"src/process.{ext}").write_text(DELEGATE)
                program = wasm.build(delegate)
                async with Client(url, timeout=10) as client:
                    item = await client.deploy(code, b"\x01",
                                               parameters=os.urandom(8))
                    await item.delta(b"\x02")
                    test.assertEqual(await item.read(), b"\x03")
                    with test.assertRaises(NodeError):
                        await item.delta(b"bad")
                    test.assertEqual(await item.read(), b"\x03")
                    agent = await client.register_delegate(program, b"\x01")
                    try:
                        reply = await agent.send(b"ab")
                        test.assertEqual(reply[0].payload, b"`c")
                    finally:
                        await agent.unregister()
                print(backend, ext, "passed", flush=True)


if __name__ == "__main__":
    asyncio.run(check(os.environ["FREENET_TEST_URL"]))
