# Freenet Python SDK

Read, publish, and watch Freenet contracts from Python 3.10 or later.
Use `async with Client()` to manage connections. Use `await client[key].read()`
to get raw bytes, or select a codec to work with Python values.

This independent SDK connects to a Freenet node over WebSockets.
It targets the FlatBuffers interface of
[@freenetorg/freenet-stdlib 0.4.0](https://www.npmjs.com/package/@freenetorg/freenet-stdlib/v/0.4.0).
It also supports the native bincode 1 client protocol of freenet-stdlib
0.12.4. This SDK does not support Hyphanet.

## Guides in the source distribution

| Task | Guide |
| --- | --- |
| Check Rust compatibility and known differences | [Compatibility inventory](docs/compatibility.md) |
| Share typed JSON records with Rust | `docs/json.md` |
| Access guest memory from a WASM host | `docs/memory.md` |
| Build a single Python contract or delegate | `docs/single-file.md` |
| Bundle Python packages and loops | `docs/pocketpy.md` |
| Use C and C++ in a Python contract | `docs/native-hooks.md` |
| Run a three-node test | `docs/network.md` |
| Compile a Python file with a dependency | `docs/imports.md` |
| Use a browser with Pyodide | `docs/browser.md` |
| Handle complete update batches and request dependencies | `docs/related.md` |
| Compose typed components with separate codecs | `docs/typed.md` |
| Create and inspect delegate manifests | `docs/manifest.md` |
| Use contract host functions | `docs/contract-host.md` |
| Compose fixed-width contracts | `docs/models.md` |
| Compose custom contract components | `docs/components.md` |
| Use secrets, context and child delegates | `docs/delegate-host.md` |
| Implement one Python hook in Rust | `docs/hybrid.md` |
| Supply dependencies or update a contract | `docs/related.md` |
| Subscribe, read changes and unsubscribe | `docs/subscriptions.md` |
| Register a delegate and send a message | `docs/delegates.md` |
| Read large states in blocks | `docs/streaming.md` |
| Inspect a node | `docs/node.md` |
| Send bincode messages and read interleaved streams | `docs/native.md` |
| Read native client messages | [Native requests](docs/native-requests.md) |
| Write native replies for a test host | [Native responses](docs/native-responses.md) |
| Migrate typed Rust data | [Bincode](docs/bincode.md) and [JSON](docs/json.md) |
| Share bincode schemas with PocketPy guests | `docs/bincode.md` |
| Handle native node errors | `docs/errors.md` |
| Build Python or Rust contracts and delegates | `docs/wasm.md` |

The Python backends use Rust to build the Freenet interface.
Use `static` for small modules, `embedded` for bounded expressions or
`pocketpy` for loops and Python packages. Each supports a subset of Python.
Rust is optional if you already have compiled modules.

If you have the code hash and parameters, create a complete key.
The client can then update the contract without downloading the code.

```python
from freenet import ContractKey

async def update(client, code_hash, parameters, state):
    key = ContractKey.from_hash(code_hash, parameters)
    await client[key].write(state)
    return key.address
```

Supply the raw 32-byte code hash or its Base58 form. Use
`ContractKey.from_code(code, parameters)` if you have the WASM bytes.
With an existing instance ID and code hash, `ContractKey(instance, digest)`
accepts two 32-byte values. This constructor cannot verify their relation.
Two keys with the same instance ID compare equal, as in Rust.
Both `wire.update` and `bincode.update` accept a complete key. For an
instance ID alone, pass `code_hash=` to these low-level functions. The
high-level client can fetch and cache the missing hash automatically.

## Upgrade to 0.2.0b1

The distribution changed from `freenet-async` to `freenet-sdk`.
Use a fresh virtual environment. Both distributions install the same
`freenet` package. The old command `freenet-async` remains an alias.

## Upgrade from 0.2.0.dev8

- Use `TypedContract` or `Field.as_contract` for a single state without
  record headers. Keep `Contract` for existing named records. These
  state formats are different.
- Use `Vector` for lists of components. An incoming state supplies its
  first element to each child. Python rejects an empty incoming list
  for a nonempty target and reports errors from child summaries.
  The Rust 0.12.4 vector adapter indexes the first element directly
  and ignores errors from child summaries.
- Use `responses.decode` to retain code hashes and negative subscription
  replies. The default client still raises an error on rejection.
- Pass `first_complete=True` to `NativeSession.recv` if a short reply
  can take priority over an earlier stream. The default order is the
  order of the first frames.
- Use `@update_validates` only if the update hook checks the full
  resulting state. See `docs/single-file.md` before you enable it.

## Upgrade from 0.2.0.dev6

- Rebuild delegates to reject incoming contexts of 409600 bytes or
  more before the hook runs. Restart events now reach the hook even
  when their timestamp exceeds the signed 64-bit range. Use
  `ctx.down_since_bytes()` to read the full unsigned timestamp.
- Check existing manifests for compact wakeup lists and lifecycle
  objects. The SDK now reads entries that it previously skipped.
- Use `JsonEncoder(Record)` for a typed schema on the desktop and in
  PocketPy. Existing untyped `JSON` codecs still work.

## Upgrade from 0.2.0.dev5

- Typed updates now pass unknown related IDs to components as raw
  bytes. Set `strict_related=True` on `freenet.typed.Contract` to keep
  rejecting updates for unregistered IDs. Check each ID before use.
- The SDK calls a three-argument validator only during state validation.
  Check the inputs that your update, summary and delta hooks require.
- Simple PocketPy delegates now preserve the incoming application
  context in a byte reply. Use the four-argument event interface to
  set an explicit context on each reply.
- The desktop JSON decoder rejects nonfinite numbers and unpaired
  surrogate escapes.

## Install

Use a virtual environment. Select **one** installation method.

- From the source directory, run `python -m pip install .`.
- From a directory that contains one release wheel, run
  `python -m pip install ./freenet_sdk-*.whl` in a POSIX shell.
- After publication on PyPI, run `python -m pip install --pre freenet-sdk`.

The distribution name is `freenet-sdk`. Import `freenet` in Python.
Run `freenet-sdk` or `python -m freenet` for the SDK commands.
The `freenet` command starts the node. Check the SDK without a node.

```sh
python -c "from freenet import Client"
freenet-sdk --help
```

## Compile a Python file

Install Cargo and the Rust target `wasm32-unknown-unknown`. Use a Python
file with the contract hooks in `docs/single-file.md`. The build reads
supported helper functions from local files and installed packages.
A running node is optional.

```sh
freenet-sdk build contract.py
```

This creates `contract.wasm` next to the file. Use `--force` to replace
a previous build.

To let the builder choose between static compilation and PocketPy, install
the optional build tools and use the following command. PocketPy bundles
Python source in the module. Check the dependencies before distribution.

```sh
python -m pip install '.[wasm]'
freenet-sdk build contract.py --backend auto -o example.wasm
```

## Try a contract on a local node

Install Freenet Core, Cargo and the `wasm32-unknown-unknown` Rust target.
Start a disposable test node with `freenet local` in a separate terminal.
The following example stores one byte. It keeps the larger value on update.

```sh
freenet-sdk init maximum --backend static
freenet-sdk build maximum -o maximum.wasm
printf 'A' > initial.bin
printf 'B' > next.bin
key=$(freenet-sdk put maximum.wasm initial.bin)
freenet-sdk update "$key" next.bin
freenet-sdk get "$key"
```

The last command prints `B`. Use `--parameters FILE` with `put` for a
contract that needs parameters. Use `update --delta` only if the input
file contains a delta in the format that the contract accepts.

## Read a contract

Start a Freenet node. The default endpoint is
`ws://127.0.0.1:7509/v1/contract/command?encodingProtocol=flatbuffers`.
Set `CONTRACT_KEY` to the Base58 key of an existing contract. If the
node requires a bearer token, set `FREENET_TOKEN`. The CLI reads this
variable automatically. In Python, pass the token to `Client`.

```sh
freenet-sdk get "$CONTRACT_KEY" > state.bin
```

The CLI writes raw bytes to standard output. To use a different node,
supply `--url` to `freenet-sdk get` or pass the URL to `Client(url, token=...)`.
Use a trusted endpoint. Use `wss://` for remote connections.

This program reads a contract that stores JSON. In Python, a key can be
a Base58 string or a 32-byte instance ID.

```python
import asyncio
import os

from freenet import Client, JSON


async def main():
    async with Client(token=os.getenv("FREENET_TOKEN")) as client:
        item = client.contract(os.environ["CONTRACT_KEY"], JSON)
        print(await item.read())


asyncio.run(main())
```

Select a codec that matches the contract state.

| Contract state | Python access |
| --- | --- |
| Raw bytes | `client[key]` |
| UTF-8 text | `client.contract(key, TEXT)` |
| JSON | `client.contract(key, JSON)` |
| Custom format | `client.contract(key, Codec(encode, decode))` |

Import `TEXT`, `JSON`, or `Codec` from `freenet`. A custom encoder must
return bytes. Its decoder must accept bytes.

## Wait for an update

Call this function with an open client and a key for a JSON contract
that sends complete states. The function closes the subscription after
the first update.

```python
from contextlib import aclosing

from freenet import JSON


async def next_state(client, key):
    item = client.contract(key, JSON)
    async with aclosing(item.watch()) as states:
        return await anext(states)
```

A watch skips the acknowledgement. It does not fetch the initial state.
A change can occur between a read and a subscription.

For a contract that sends deltas, pass a `reduce(state, delta_bytes)`
function to `watch`. The function must return the new state. If the first
update can be a delta, also pass `initial` and a matching `summary` in bytes.
A delta without a base state or a reducer raises `DeltaError`.

## Publish and update

Use compiled WebAssembly and the parameters that the contract requires.
To calculate the key offline, run the command below. Omit `--parameters`
if the contract has no parameters.

```sh
freenet-sdk id contract.wasm --parameters parameters.bin
```

The example assumes that the contract accepts JSON and permits the write.
The contract controls validation and merge rules.

```python
from pathlib import Path

from freenet import JSON


async def publish(client):
    item = await client.deploy(
        Path("contract.wasm").read_bytes(),
        {"n": 1},
        codec=JSON,
        parameters=Path("parameters.bin").read_bytes(),
    )
    await item.write({"n": 2})
    return item.address
```

Use `await item.delta(data)` to submit a delta in the contract's binary
format. Check the state before you repeat a write after a timeout.

## Work with protocol messages

- Use `await client.get(key, fetch_contract=True)` to get the state in
  `.data` and optional WebAssembly in `.code`.
- Use `await client.put(code, state, parameters=params)` or
  `await client.update(key, data, delta=True)` with bytes.
- Iterate over `client.subscribe(key)` for the acknowledgement and events.
- Import `wire` from `freenet` and use `await client.request(wire.get(key))`
  to send a binary request. If you manage the socket, use one
  `wire.Decoder()` per connection. Call `.feed(frame)` for each frame.
  A return value of `None` means that the decoder needs more chunks.

## Connection limits and errors

Use one event loop per client. The default pool permits four concurrent
requests. Each subscription uses a separate connection. The default
30-second timeout includes the wait for a pool slot. For a subscription,
the timeout covers setup and confirmation. Set `pool_size`,
`timeout`, and `max_size` on `Client` to change the limits.

Handle `asyncio.TimeoutError` for timeouts, `TransportError` for connection
failures, `ProtocolError` for invalid messages, and `NodeError` for rejected
requests. A missing contract raises `ContractNotFound`, a subclass of
`NodeError`.

For build instructions and package checks, see `RELEASE.md` in the
source distribution.

## Verify on a local node

The unit tests use local sockets and TypeScript and Rust fixtures.
For a live test, use a disposable Freenet 1.0.1 node. The test publishes
one contract and registers and removes a delegate. It leaves the contract
in the test store. Do not use a production node.

Install Cargo and the WASM target. Run this in the source directory.
Replace 18759 with the WebSocket port of your local test node.

```sh
python -m tests.live --port 18759
```

This checks initial and repeat deployment, code retrieval, deltas, notifications, explicit
removal of subscriptions, native state reads and delegate messages.
It does not test propagation between peers. Local mode can reject node
diagnostics. See `CONTRIBUTING.md` for fixture checks.

## Development

The author used OpenAI Codex to help write, test, and review this SDK.
Contributors must disclose AI assistance in their pull requests.
See [CONTRIBUTING.md](CONTRIBUTING.md) and [SECURITY.md](SECURITY.md).

The SDK uses the [MIT license](LICENSE). See the
[third-party notices](THIRD_PARTY_NOTICES.md) before you distribute WASM.
