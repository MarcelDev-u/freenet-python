"""Run an opt-in smoke test on a disposable Freenet node."""

import argparse
import asyncio
from contextlib import aclosing
from pathlib import Path
import secrets
from tempfile import TemporaryDirectory
import unittest

from freenet import Client, wasm
from freenet.node import Node


async def wait_for_flag(sub, key, index):
    async for change in sub:
        if change.key != key or change.related_to is not None:
            raise AssertionError("Unexpected contract notification")
        if change.delta:
            if index in change.data:
                return
        elif len(change.data) == 256 and change.data[index] == 1:
            return
    raise AssertionError("The subscription ended before the update")


async def exercise(url, code, delegate):
    check = unittest.TestCase()
    params = secrets.token_bytes(16)
    async with Client(url) as client, Client(url) as writer:
        async with client.put_and_subscribe(
                code, bytes(256), parameters=params) as sub:
            key = sub.initial.key
            await writer[key].delta(bytes([7]))
            await asyncio.wait_for(wait_for_flag(sub, key, 7), 10)
            check.assertTrue(await sub.unsubscribe())
        async with client.get_and_subscribe(
                key, fetch_contract=True) as sub:
            check.assertEqual(sub.initial.code, code)
            check.assertEqual(sub.initial.data[7], 1)
            await writer[key].delta(bytes([42]))
            await asyncio.wait_for(wait_for_flag(sub, key, 42), 10)
            check.assertTrue(await sub.unsubscribe())
        repeated = await client.deploy(code, bytes(256), parameters=params)
        check.assertEqual(repeated.key, key)
        async with client.put_and_subscribe(
                code, bytes(256), parameters=params) as sub:
            check.assertEqual(sub.initial.key, key)
            await writer[key].delta(bytes([99]))
            await asyncio.wait_for(wait_for_flag(sub, key, 99), 10)
            check.assertTrue(await sub.unsubscribe())
        state = await repeated.read()
        check.assertEqual((state[7], state[42], state[99]), (1, 1, 1))
        async with Node(url) as node:
            async with aclosing(node.state_chunks(key)) as parts:
                result = b"".join([part async for part in parts])
            check.assertEqual(result, state)
        echo = await client.register_delegate(delegate, parameters=params)
        try:
            responses = await echo.send(b"one", b"two")
            check.assertEqual([m.payload for m in responses], [b"one", b"two"])
        finally:
            await echo.unregister()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, required=True)
    port = parser.parse_args().port
    url = (f"ws://127.0.0.1:{port}/v1/contract/command"
           "?encodingProtocol=flatbuffers")
    with TemporaryDirectory() as tmp:
        path = Path(tmp)
        code = wasm.build(wasm.create(path / "flags"))
        delegate = wasm.build(wasm.create(path / "echo", "delegate"))
        asyncio.run(exercise(url, code, delegate))
    print("The live SDK checks passed.")


if __name__ == "__main__":
    main()
