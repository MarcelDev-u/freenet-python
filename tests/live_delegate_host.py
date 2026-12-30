"""Run only on a disposable, local Freenet node."""

import asyncio
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from freenet import ApplicationMessage, Client, DelegateKey, wasm
from tests.test_delegate_host import program


async def check(url):
    with TemporaryDirectory() as tmp:
        base = Path(tmp)
        contract = wasm.build(wasm.create(base / "c"))
        child = wasm.build(wasm.create(base / "d", "delegate"))
        for backend in ("static", "embedded"):
            source = program(os.urandom(32), os.urandom(24))
            path = wasm.create(base / backend, "delegate", backend=backend,
                               source=source)
            code = wasm.build(path)
            async with Client(url, timeout=15) as client:
                ref = await client.deploy(contract, bytes(256),
                                          parameters=os.urandom(16))
                agent = await client.register_delegate(code, ref.key)

                async def expect(message, expected):
                    items = await agent.send(message)
                    payloads = [x.payload for x in items
                                if isinstance(x, ApplicationMessage)]
                    assert payloads == [expected], message
                    print(backend, message, "passed")

                try:
                    await expect(b"caller", b"")
                    await expect(b"A", b"ok")
                    await expect(b"read", b"A")
                    await expect(b"BC", b"ok")
                    await expect(b"size", b"\x02")
                    await expect(b"read", b"BC")
                    await expect(b"list", b"\x04\x00\x00\x00demo")
                    await expect(b"delete", b"yes")
                    await expect(b"size", b"missing")
                    await expect(b"context", ref.key)
                    await expect(b"state", bytes(256))
                finally:
                    await agent.unregister()
                agent = await client.register_delegate(code, child)
                key = DelegateKey.from_code(child, b"child")
                try:
                    await expect(b"child", key.instance + key.code_hash)
                    echo = client.delegate(key, parameters=b"child")
                    try:
                        assert (await echo.send(b"hi"))[0].payload == b"hi"
                    finally:
                        await echo.unregister()
                finally:
                    await agent.unregister()


if __name__ == "__main__":
    asyncio.run(check(os.environ["FREENET_TEST_URL"]))
