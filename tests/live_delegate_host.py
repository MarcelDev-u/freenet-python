"""Run only on a disposable, local Freenet node."""

import asyncio
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from freenet import ApplicationMessage, BincodeEncoder, Client, DelegateKey
from freenet import wasm
from tests.test_delegate_host import program


CHECKS = """
from freenet import BincodeEncoder
from freenet.guest import decode_secret_key_list


def list_keys(ctx, request):
    prefix = BincodeEncoder(bytes).decode(request)
    keys = decode_secret_key_list(ctx.list_secrets(prefix))
    return BincodeEncoder(list[bytes]).encode(keys)


def check(ctx):
    for n in [-1, 67108865, 2147483648, 4294967296, b"wrong"]:
        try:
            ctx.random_bytes(n)
            return b"bad"
        except RuntimeError:
            pass
    return ctx.random_bytes(0) + b"ok"
"""


async def check(url):
    with TemporaryDirectory() as tmp:
        base = Path(tmp)
        contract = wasm.build(wasm.create(base / "c"))
        child = wasm.build(wasm.create(base / "d", "delegate"))
        for backend in ("static", "embedded", "pocketpy"):
            source = program(os.urandom(32), os.urandom(24))
            if backend == "pocketpy":
                source = CHECKS + source.replace(
                    "    if message == b\"utility\":",
                    "    if message == b'checks': return check(ctx)\n"
                    "    if len(message) != 32 and "
                    "message[:5] == b'keys:':\n"
                    "        return list_keys(ctx, message[5:])\n"
                    "    if message == b'utility':")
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
                    if backend == "pocketpy":
                        await expect(b"checks", b"ok")
                    result = await agent.send(b"utility")
                    assert len(result[0].payload) == 65537
                    print(backend, "utilities passed")
                    await expect(b"caller", b"")
                    await expect(os.urandom(32), b"missing")
                    await expect(ref.key, b"present")
                    await expect(b"read", b"missing")
                    await expect(b"", b"ok")
                    await expect(b"read", b"")
                    await expect(b"size", b"\x00")
                    await expect(b"A", b"ok")
                    await expect(b"read", b"A")
                    await expect(b"BC", b"ok")
                    await expect(b"size", b"\x02")
                    await expect(b"read", b"BC")
                    await expect(b"list", b"\x04\x00\x00\x00demo")
                    if backend == "pocketpy":
                        for prefix, keys in [(b"de", [b"demo"]), (b"x", [])]:
                            query = BincodeEncoder(bytes).encode(prefix)
                            response = BincodeEncoder(list[bytes]).encode(keys)
                            await expect(b"keys:" + query, response)
                    await expect(b"delete", b"yes")
                    await expect(b"size", b"missing")
                    await expect(b"prefix", ref.key[:7])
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
