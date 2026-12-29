"""Compare the Python build routes on a disposable local node."""

import argparse
import asyncio
from pathlib import Path
import secrets
from tempfile import TemporaryDirectory
from typing import get_args
import unittest

from freenet import Client, wasm
from freenet.__main__ import _ECHO, _MAXIMUM


async def exercise(port: int, code: bytes, echo: bytes) -> None:
    url = (f"ws://127.0.0.1:{port}/v1/contract/command"
           "?encodingProtocol=flatbuffers")
    params = secrets.token_bytes(16)
    check = unittest.TestCase()
    async with Client(url) as client:
        maximum = await client.deploy(code, b"\x00", parameters=params)
        expected = 0
        for number in (9, 3, 9, 100, 127, 255, 0):
            expected = max(expected, number)
            change = bytes([number])
            if number % 2:
                await maximum.delta(change)
            else:
                await maximum.write(change)
            check.assertEqual(await maximum.read(), bytes([expected]))
        delegate = await client.register_delegate(echo, parameters=params)
        try:
            replies = await delegate.send(b"one", b"two")
            check.assertEqual([msg.payload for msg in replies],
                              [b"echo:one", b"echo:two"])
        finally:
            await delegate.unregister()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--profile", default="release",
                        choices=get_args(wasm.Profile))
    options = parser.parse_args()
    with TemporaryDirectory() as tmp:
        for route in ("static", "embedded"):
            path = Path(tmp) / route
            contract = wasm.create(path / "max", backend=route,
                                   source=_MAXIMUM)
            delegate = wasm.create(path / "echo", "delegate",
                                   backend=route, source=_ECHO)
            code = wasm.build(contract, profile=options.profile)
            echo = wasm.build(delegate, profile=options.profile)
            asyncio.run(exercise(options.port, code, echo))
            print(f"{route} passed. Contract {len(code)} bytes. "
                  f"Delegate {len(echo)} bytes.")


if __name__ == "__main__":
    main()
