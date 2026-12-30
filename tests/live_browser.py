"""Run an SDK wheel inside a web app on a disposable local Core node."""

import argparse
import asyncio
from contextlib import contextmanager
import io
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import tarfile
from tempfile import TemporaryDirectory
from unittest.mock import patch

from freenet import Client, wasm, wire


CONTRACT = """
def validate(state):
    return len(state) > 0

def update(state, data, delta):
    return data

def summarize(state):
    return b""

def get_delta(state, summary):
    return state
"""

DELEGATE = """
def process(message, parameters, ctx):
    app = ctx.web_app()
    if app != parameters:
        return b"denied"
    ctx.write(message)
    data = ctx.read()
    return app + data
"""

CHECK = """
from freenet import Client, NativeSession, DelegateKey, bincode, wire
from importlib.metadata import version

assert version("freenet-async") == sdk_version
app = wire.decode_key(app_id)
assert wire.contract_id(b"test", b"key").hex() == digest
async with Client(url, timeout=10) as client:
    state = client[status]
    assert await state.read() == b"start"
    await state.write(b"python")
    key = DelegateKey.from_hash(delegate_hash, app)
    delegate = client.delegate(key, app)
    reply = await delegate.send(b"hello")
    assert reply[0].payload == app + b"hello", "App identity mismatch"
    await state.write(b"authorized")

async with NativeSession(url, timeout=10) as session:
    await session.send(bincode.get(status))
    assert (await session.recv(decode=bincode.decode)).data == b"authorized"

    data = bytes(range(256)) * 2400
    assert len(data) > wire.CHUNK_THRESHOLD
    digest_bytes = wire.decode_key(target_hash)
    await session.send(bincode.update(target, data, code_hash=digest_bytes))
    assert (await session.recv(decode=bincode.decode)).kind == "update"
    await session.send(bincode.get(target))
    stream = await session.next_stream()
    assert stream.header.key == wire.decode_key(target)
    parts = [part async for part in stream]
    assert len(parts) > 1
    assert bincode.decode(b"".join(parts)).data == data
    await session.disconnect("browser check complete")

async with Client(url) as client:
    await client[status].write(b"passed")
"""

PAGE = """<!doctype html>
<html><head><title>SDK test</title></head><body>
<script src="pyodide.js"></script>
<script type="module">
const settings = SETTINGS;
let stage = "hash";
try {
    const {blake3} = await import("./hashes/blake3.js");
    stage = "runtime";
    const py = await loadPyodide({indexURL: new URL(".", location).href});
    py.registerJsModule("freenet_hash", {blake3});
    stage = "wheels";
    for (const file of settings.wheels) {
        const response = await fetch(file);
        if (!response.ok) throw Error(file);
        py.unpackArchive(await response.arrayBuffer(), "zip");
    }
    stage = "python";
    for (const [k,v] of Object.entries(settings.values)) py.globals.set(k, v);
    await py.runPythonAsync(settings.test);
} catch (error) {
    const ws = new WebSocket(settings.values.url);
    ws.onopen = () => ws.send(new Uint8Array(settings.failure[stage]));
}
</script></body></html>"""


def assets(root, wheel):
    if not wheel.match("freenet_async-*-py3-none-any.whl"):
        raise ValueError("Supply the freenet_async wheel")
    modules = root / "node_modules"
    runtime = modules / "pyodide"
    for name in ("pyodide.js", "pyodide.asm.mjs", "pyodide.asm.wasm",
                 "python_stdlib.zip", "pyodide-lock.json"):
        yield name, runtime / name
    for name in ("blake3", "blake2", "_blake", "_md", "_u64", "utils"):
        file = f"{name}.js"
        yield f"hashes/{file}", modules / "@noble" / "hashes" / file
    for library in ("base58", "flatbuffers"):
        candidates = list(root.glob(f"{library}-*-none-any.whl"))
        if len(candidates) != 1:
            raise ValueError(f"Supply one {library} wheel in {root}")
        yield candidates[0].name, candidates[0]
    yield wheel.name, wheel


def pack(files, page):
    """Use Core's empty metadata and length-prefixed XZ tar format."""
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w:xz", preset=1) as archive:
        for name, path in files:
            if not path.is_file():
                raise FileNotFoundError(f"Missing browser asset ({path})")
            archive.add(path.resolve(), arcname=name, recursive=False)
        index = tarfile.TarInfo("index.html")
        data = page.encode()
        index.size = len(data)
        archive.addfile(index, io.BytesIO(data))
    return bytes(8) + raw.tell().to_bytes(8, "big") + raw.getvalue()


def page(files, values, code_hash):
    # A failed Python startup cannot use the SDK to report an error.
    failures = {}
    for stage in ("hash", "runtime", "wheels", "python"):
        data = f"failed: {stage}".encode()
        failures[stage] = list(wire.update(values["status"], data,
                                           code_hash=code_hash))
    settings = dict(wheels=[n for n, _ in files if n.endswith(".whl")],
                    values=values, test=CHECK, failure=failures)
    return PAGE.replace("SETTINGS", json.dumps(settings).replace("<", "\\x3c"))


@contextmanager
def process(args, *, env=None):
    with subprocess.Popen(args, env=env, stdout=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL) as child:
        try:
            yield child
        finally:
            if child.poll() is None:
                child.terminate()
                try:
                    child.wait(5)
                except subprocess.TimeoutExpired:
                    child.kill()


def node_command(node, base, port):
    args = [node, "local", "--ws-api-address", "127.0.0.1",
            "--ws-api-port", str(port), "--disable-auto-update",
            "--telemetry-enabled=false"]
    for name in ("data", "config", "log"):
        path = base / name
        path.mkdir()
        args.extend([f"--{name}-dir", path])
    return args


async def wait_ready(child, port):
    for _ in range(150):
        if child.poll() is not None:
            raise RuntimeError("Core stopped during startup")
        try:
            _, stream = await asyncio.open_connection("127.0.0.1", port)
            stream.close()
            await stream.wait_closed()
            return
        except ConnectionRefusedError:
            await asyncio.sleep(.1)
    raise RuntimeError("Core did not start in 15 seconds")


async def wait_result(browser, status):
    last = None
    while True:
        if browser.poll() is not None:
            raise RuntimeError("Firefox stopped")
        result = await status.read()
        if result != last:
            print(result, flush=True)
            last = result
        if result.startswith(b"failed"):
            raise RuntimeError("Browser check failed")
        if result == b"passed":
            return
        await asyncio.sleep(.5)


def build_fixture(tmp, kind, source):
    path = wasm.create(tmp / kind, kind, backend="static", source=source)
    # Other tests can compile different fixtures in the same Cargo target.
    manifest = path / "Cargo.toml"
    text = manifest.read_text(encoding="utf-8")
    text = text.replace(f'name = "sdk_{kind}"', f'name = "browser_{kind}"')
    manifest.write_text(text, encoding="utf-8")
    return wasm.build(path)


async def run(args, tmp):
    files = list(assets(args.assets, args.wheel))
    contract = build_fixture(tmp, "contract", CONTRACT)
    delegate = build_fixture(tmp, "delegate", DELEGATE)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    host = f"127.0.0.1:{port}"
    url = f"ws://{host}/v1/contract/command?encodingProtocol=flatbuffers"
    env = {k: os.environ[k] for k in ("PATH", "SYSTEMROOT") if k in os.environ}
    env["HOME"] = str(tmp)
    with process(node_command(args.node, tmp, port), env=env) as node:
        await wait_ready(node, port)
        async with Client(url) as client:
            status = await client.deploy(contract, b"start",
                                         parameters=os.urandom(16))
            target = await client.deploy(contract, b"empty",
                                         parameters=os.urandom(16))
            params = os.urandom(16)
            app_id = wire.contract_id(contract, params)
            values = {
                "url": url,
                "status": status.address,
                "target": target.address,
                "target_hash": wire.encode_key(wire.code_hash(contract)),
                "app_id": wire.encode_key(app_id),
                "delegate_hash": wire.encode_key(wire.code_hash(delegate)),
                "sdk_version": args.wheel.name.split("-")[1],
                "digest": wire.contract_id(b"test", b"key").hex(),
            }
            bundle = pack(files, page(files, values, wire.code_hash(contract)))
            app = await client.deploy(contract, bundle, parameters=params)
            agent = await client.register_delegate(delegate, app.key)
            if (await agent.send(b"hello"))[0].payload != b"denied":
                raise RuntimeError("The delegate accepted a native caller")
            profile = tmp / "profile"
            profile.mkdir()
            address = f"http://{host}/v1/contract/web/{app.address}/"
            with process([args.firefox, "-no-remote", "-headless",
                          "-profile", profile, address]) as browser:
                await asyncio.wait_for(wait_result(browser, status), 60)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wheel", type=Path, required=True)
    parser.add_argument("--assets", type=Path, required=True)
    parser.add_argument("--node", default="freenet")
    mac = Path("/Applications/Firefox.app/Contents/MacOS/firefox")
    browser = shutil.which("firefox") or (str(mac) if mac.is_file() else None)
    parser.add_argument("--firefox", default=browser, required=not browser)
    args = parser.parse_args()
    with TemporaryDirectory() as tmp, patch.dict(
        os.environ, NO_PROXY="127.0.0.1", no_proxy="127.0.0.1"
    ):
        asyncio.run(run(args, Path(tmp)))


if __name__ == "__main__":
    main()
