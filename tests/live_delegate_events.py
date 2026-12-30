"""Use a disposable network with only loopback connections."""

import asyncio
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from freenet import ApplicationMessage, Client, NodeError, contract_id, wasm
from tests.test_delegate_events import SOURCE


async def check(url):
    with TemporaryDirectory() as tmp:
        base = Path(tmp)
        contract = wasm.build(wasm.create(base / "c"))
        async with Client(url, timeout=15) as client:
            for backend in ("static", "embedded", "pocketpy"):
                ref = await client.deploy(contract, bytes(256),
                                          parameters=os.urandom(16))
                project = wasm.create(base / backend, "delegate",
                                      backend=backend, source=SOURCE)
                code = wasm.build(project)
                target = await client.register_delegate(code, ref.key)
                try:
                    messages = await target.send(b"batch")
                    assert [m.payload for m in messages] == [
                        b"first", b"second"]
                    print(backend, "batch passed", flush=True)
                    result = await target.send(b"get")
                    assert result[0].payload == ref.key + bytes(256)
                    print(backend, "get passed", flush=True)
                    reply = await target.send(b"subscribe")
                    assert reply[0].payload == b"subscribe"
                    for msg in (b"delta", bytes(256)):
                        reply = await target.send(msg)
                        assert reply[0].payload == b"update"
                    for _ in range(20):
                        notice = (await target.send(b"notice"))[0].payload
                        if notice and notice[33] == 1:
                            break
                        await asyncio.sleep(.1)
                    assert notice == await ref.read() and notice[33] == 1
                    print(backend, "updates and notification passed")
                    try:
                        reply = await target.send(b"unsubscribe")
                    except NodeError as exc:
                        if "UnsubscribeContractRequest is not implemented" \
                                not in str(exc):
                            raise
                        print(backend, "node lacks delegate unsubscribe")
                    else:
                        assert reply[0].payload == b"unsubscribe"
                    key = target.key.instance + target.key.code_hash
                    sender = await client.register_delegate(code, key)
                    try:
                        result = await sender.send(b"send")
                        assert result[0].payload == b"sent"
                        result = await target.send(b"caller")
                        expected = sender.key.instance + sender.key.code_hash
                        assert isinstance(result[0], ApplicationMessage)
                        assert result[0].payload == expected + b"hello"
                        print(backend, "caller passed", flush=True)
                    finally:
                        await sender.unregister()
                finally:
                    await target.unregister()
                creator = await client.register_delegate(code, bytes(256))
                try:
                    reply = await creator.send(contract)
                    assert reply[0].payload == b"put"
                    item = client[contract_id(contract, b"test")]
                    assert await item.read() == bytes(256)
                    print(backend, "put passed")
                finally:
                    await creator.unregister()


if __name__ == "__main__":
    asyncio.run(check(os.environ["FREENET_TEST_URL"]))
