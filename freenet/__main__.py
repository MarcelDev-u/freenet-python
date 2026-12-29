"""Read contract state or calculate a contract key."""

import argparse
import asyncio
import os
from pathlib import Path
import sys

from . import Client, NodeError, ProtocolError, TransportError
from . import contract_id, encode_key
from .transport import DEFAULT_URL


async def _read(args: argparse.Namespace) -> bytes:
    async with Client(args.url, token=os.getenv("FREENET_TOKEN")) as client:
        return await client[args.key].read()


def main() -> None:
    parser = argparse.ArgumentParser(prog="freenet")
    commands = parser.add_subparsers(dest="command", required=True)
    key = commands.add_parser("id", help="Calculate the contract key offline")
    key.add_argument("wasm", type=Path)
    key.add_argument("--parameters", type=Path)
    read = commands.add_parser("get", help="Write raw state to stdout")
    read.add_argument("key")
    read.add_argument("--url", default=DEFAULT_URL)
    args = parser.parse_args()
    try:
        if args.command == "id":
            params = args.parameters
            data = params.read_bytes() if params else b""
            print(encode_key(contract_id(args.wasm.read_bytes(), data)))
        else:
            sys.stdout.buffer.write(asyncio.run(_read(args)))
    except asyncio.TimeoutError:
        parser.exit(1, "The request timed out.\n")
    except (ValueError, NodeError, ProtocolError, TransportError,
            OSError) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()
