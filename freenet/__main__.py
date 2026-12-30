"""Build Freenet modules and inspect contracts."""

import argparse
import asyncio
import os
from pathlib import Path
from subprocess import CalledProcessError
import sys
from typing import get_args

from . import Client, NodeError, ProtocolError, TransportError
from . import contract_id, encode_key, wasm
from .transport import DEFAULT_URL


_MAXIMUM = """def validate(state):
    return len(state) == 1


def update(state, data, delta):
    return max(state, data)


def summarize(state):
    return state


def get_delta(state, summary):
    return b"" if summary == state else state
"""
_ECHO = """def process(message):
    return b"echo:" + message
"""


def _create(args: argparse.Namespace) -> None:
    source = None
    if args.source:
        source = args.source.read_text(encoding="utf-8")
    elif args.backend != "rust":
        source = _MAXIMUM if args.kind == "contract" else _ECHO
    print(wasm.create(args.directory, args.kind, backend=args.backend,
                      source=source))


def _build(args: argparse.Namespace) -> None:
    if args.output.exists():
        raise FileExistsError(f"Output already exists ({args.output})")
    code = wasm.build(args.directory, profile=args.profile, locked=args.locked)
    with args.output.open("xb") as file:
        file.write(code)
    print(f"{args.output} ({len(code)} bytes)")


async def _request(args: argparse.Namespace) -> None:
    async with Client(args.url, token=os.getenv("FREENET_TOKEN")) as client:
        if args.command == "get":
            sys.stdout.buffer.write(await client[args.key].read())
        elif args.command == "put":
            params = args.parameters
            contract = await client.deploy(
                args.wasm.read_bytes(), args.state.read_bytes(),
                parameters=params.read_bytes() if params else b"",
            )
            print(contract.address)
        else:
            await client.update(args.key, args.data.read_bytes(),
                                delta=args.delta)


def main() -> None:
    parser = argparse.ArgumentParser(prog="freenet-async")
    commands = parser.add_subparsers(dest="command", required=True)
    key = commands.add_parser("id", help="Calculate the contract key offline")
    key.add_argument("wasm", type=Path)
    key.add_argument("--parameters", type=Path)
    read = commands.add_parser("get", help="Write raw state to stdout")
    read.add_argument("key")
    put = commands.add_parser("put", help="Publish and print the key")
    put.add_argument("wasm", type=Path)
    put.add_argument("state", type=Path)
    put.add_argument("--parameters", type=Path)
    update = commands.add_parser("update", help="Send a state or delta")
    update.add_argument("key")
    update.add_argument("data", type=Path)
    update.add_argument("--delta", action="store_true",
                        help="Send a delta instead of a complete state")
    for command in (read, put, update):
        command.add_argument("--url", default=DEFAULT_URL)
    init = commands.add_parser("init", help="Create a new WASM project")
    init.add_argument("directory", type=Path)
    init.add_argument("--backend", choices=get_args(wasm.Backend),
                      default="rust", help="Select the source language route")
    init.add_argument("--kind", choices=("contract", "delegate"),
                      default="contract")
    init.add_argument("--source", type=Path, help="Read Python source text")
    build = commands.add_parser("build", help="Build a trusted WASM project")
    build.add_argument("directory", type=Path)
    build.add_argument("-o", "--output", required=True, type=Path,
                       help="Write to a new file")
    build.add_argument("--locked", action="store_true")
    build.add_argument("--profile", default="release",
                       choices=get_args(wasm.Profile))
    args = parser.parse_args()
    try:
        if args.command == "init":
            _create(args)
        elif args.command == "build":
            _build(args)
        elif args.command == "id":
            params = args.parameters
            data = params.read_bytes() if params else b""
            print(encode_key(contract_id(args.wasm.read_bytes(), data)))
        else:
            asyncio.run(_request(args))
    except asyncio.TimeoutError:
        parser.exit(1, "The request timed out.\n")
    except (ValueError, NodeError, ProtocolError, TransportError,
            OSError, CalledProcessError, SyntaxError) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()
