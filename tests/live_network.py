"""Run an opt-in propagation test on three disposable loopback nodes."""

import argparse
import asyncio
from contextlib import ExitStack
from dataclasses import dataclass
import os
from pathlib import Path
import secrets
import socket
import subprocess
from tempfile import TemporaryDirectory
from unittest.mock import patch

from freenet import Client, Node, TransportError
from tests.live import wait_for_flag


HOST = "127.0.0.1"


@dataclass(frozen=True)
class Peer:
    root: Path
    port: int
    api: int

    @property
    def url(self):
        return (f"ws://{HOST}:{self.api}/v1/contract/command"
                "?encodingProtocol=flatbuffers")

    def command(self, binary, gateway=None):
        args = [
            binary, "network", "--skip-load-from-network",
            "--disable-auto-update", "--telemetry-enabled=false",
            "--network-address", HOST, "--network-port", str(self.port),
            "--ws-api-address", HOST, "--ws-api-port", str(self.api),
            "--min-number-of-connections", "1",
            "--max-number-of-connections", "4",
            "--config-dir", self.root / "config",
            "--data-dir", self.root / "data",
            "--log-dir", self.root / "logs",
        ]
        if gateway is None:
            return args + ["--is-gateway", "--public-network-address", HOST,
                           "--public-network-port", str(self.port)]
        return args + ["--gateway", gateway]

    def gateway(self):
        from cryptography.hazmat.primitives.asymmetric.x25519 import (
            X25519PrivateKey,
        )

        path = self.root / "data/secrets/transport_keypair"
        raw = bytes.fromhex(path.read_text().strip())
        key = X25519PrivateKey.from_private_bytes(raw)
        public = key.public_key().public_bytes_raw()
        return f"{HOST}:{self.port},{public.hex()}"


def peers(root):
    with ExitStack() as stack:
        def port(kind):
            sock = stack.enter_context(socket.socket(socket.AF_INET, kind))
            sock.bind((HOST, 0))
            return sock.getsockname()[1]

        return [Peer(root / name, port(socket.SOCK_DGRAM),
                     port(socket.SOCK_STREAM))
                for name in ("gateway", "publisher", "reader")]


def stop(process):
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=3)


async def start(stack, binary, peer, allowed, gateway=None):
    for folder in ("config", "data", "logs"):
        (peer.root / folder).mkdir(parents=True)
    env = {key: os.environ[key] for key in ("PATH", "SYSTEMROOT")
           if key in os.environ}
    env["HOME"] = str(peer.root)
    with (peer.root / "output.log").open("wb") as out:
        process = subprocess.Popen(peer.command(binary, gateway), env=env,
                                   stdout=out, stderr=subprocess.STDOUT)
    stack.callback(stop, process)
    print(f"Starting {peer.root.name} on UDP {peer.port}, API {peer.api}",
          flush=True)
    async with Node(peer.url, timeout=3) as node:
        while process.poll() is None:
            try:
                connections = await node.connected_peers()
                if any(addr not in allowed for _, addr in connections):
                    raise RuntimeError("Unexpected peer in loopback network")
                if gateway is None or connections:
                    return
            except TransportError:
                pass
            await asyncio.sleep(0.25)
    detail = (peer.root / "output.log").read_bytes()[-1200:].decode(
        errors="replace")
    raise RuntimeError(f"{peer.root.name} exited ({process.returncode}): "
                       f"{detail}")


async def propagate(publisher, reader, code):
    if publisher.url == reader.url:
        raise ValueError("Use distinct nodes")
    initial = bytearray(256)
    initial[7] = 1
    async with Client(publisher.url) as writer, Client(reader.url) as client:
        item = await writer.deploy(code, bytes(initial),
                                   parameters=secrets.token_bytes(16))
        print(f"PUT {item.address}", flush=True)
        if await client[item.key].read() != initial:
            raise AssertionError("Reader did not get the published state")
        print("Remote GET passed", flush=True)
        async with client.get_and_subscribe(item.key) as sub:
            if sub.initial.data != initial:
                raise AssertionError("Unexpected subscription snapshot")
            print("Remote subscription confirmed", flush=True)
            await item.delta(bytes([42]))
            print("Publisher UPDATE accepted", flush=True)
            await wait_for_flag(sub, item.key, 42)
            print("Remote notification passed", flush=True)
            if not await sub.unsubscribe():
                raise AssertionError("Reader did not remove the subscription")
        initial[42] = 1
        if await client[item.key].read() != initial:
            raise AssertionError("Reader did not get the merged state")
        print("Remote unsubscribe and final GET passed", flush=True)


async def exercise(stack, binary, root, code):
    gateway, publisher, reader = peers(root)
    allowed = set()
    await start(stack, binary, gateway, allowed)
    allowed.add((HOST, gateway.port))
    address = gateway.gateway()
    await start(stack, binary, publisher, allowed, address)
    allowed.add((HOST, publisher.port))
    await start(stack, binary, reader, allowed, address)
    await propagate(publisher, reader, code)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("flags", type=Path, help="SDK flags contract WASM")
    parser.add_argument("--node", default="freenet", help="Core executable")
    args = parser.parse_args()
    code = args.flags.read_bytes()
    if not code.startswith(b"\0asm\x01\0\0\0"):
        parser.error("Supply the compiled flags WASM module")
    with TemporaryDirectory() as tmp, ExitStack() as stack:
        stack.enter_context(patch.dict(os.environ, no_proxy=HOST,
                                       NO_PROXY=HOST))
        run = exercise(stack, args.node, Path(tmp), code)
        asyncio.run(asyncio.wait_for(run, timeout=90))


if __name__ == "__main__":
    main()
