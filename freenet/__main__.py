"""Build Freenet modules and inspect contracts."""

import argparse
import asyncio
import os
from pathlib import Path
from subprocess import CalledProcessError
import sys
from tempfile import TemporaryDirectory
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
        if args.backend == "pocketpy" and args.kind == "contract":
            source = source.replace(
                "max(state, data)",
                "data if len(data) == 1 and data[0] > state[0] else state")
    print(wasm.create(args.directory, args.kind, backend=args.backend,
                      source=source))


def _output(args: argparse.Namespace, project: bool) -> Path:
    source: Path = args.source
    output: Path
    if args.output is not None:
        output = args.output
    elif project:
        directory = source
        if directory.name in ("", ".."):
            directory = source.resolve()
        output = directory.with_name(directory.name + ".wasm")
    else:
        output = source.with_suffix(".wasm")
    if not output.parent.is_dir():
        raise ValueError(f"Create the output directory ({output.parent})")
    if output.is_symlink():
        raise ValueError(f"Choose an output path without a symlink ({output})")
    if output.exists():
        if not output.is_file() or source.samefile(output):
            raise ValueError(f"Choose a different output file ({output})")
        if output.suffix.lower() != ".wasm":
            raise ValueError(f"Cannot replace a non-WASM file ({output})")
        if not args.force:
            raise FileExistsError(
                f"Output already exists ({output}). Use --force or -o FILE."
            )
    return output


def _build(args: argparse.Namespace) -> None:
    source: Path = args.source
    project = source.is_dir()
    if project:
        if args.kind or args.backend:
            raise ValueError("Use --backend and --kind only with a .py file")
    else:
        if not source.is_file() or source.suffix != ".py":
            raise ValueError(f"Supply a .py file or project folder ({source})")
        if args.locked:
            raise ValueError("Use --locked with a project folder")
    output = _output(args, project)
    if project:
        code = wasm.build(source, profile=args.profile, locked=args.locked)
    else:
        kind = "delegate" if source.name == "delegate.py" else "contract"
        code = wasm.build_file(source, backend=args.backend or "static",
                               kind=args.kind or kind, profile=args.profile)
    if args.force and output.exists():
        # Check the destination again after Cargo runs.
        _output(args, project)
        with TemporaryDirectory(dir=output.parent) as tmp:
            temp = Path(tmp) / "module.wasm"
            temp.write_bytes(code)
            temp.replace(output)
    else:
        with output.open("xb") as file:
            file.write(code)
    print(f"{output} ({len(code)} bytes)")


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
    build = commands.add_parser("build", help="Compile a .py file or project")
    build.add_argument("source", type=Path,
                       help="Python file or project folder")
    build.add_argument("-o", "--output", type=Path,
                       help="Write a .wasm file next to the source by default")
    build.add_argument("--backend",
                       choices=("static", "embedded", "pocketpy", "auto"),
                       help="Default: static. Auto can bundle PocketPy.")
    build.add_argument("--kind", choices=("contract", "delegate"),
                       help="Treat delegate.py as a delegate by default")
    build.add_argument("--force", action="store_true",
                       help="Replace an existing .wasm file")
    build.add_argument("--locked", action="store_true",
                       help="Require a current Cargo.lock in a project")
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
