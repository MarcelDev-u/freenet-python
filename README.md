# Freenet Async

Use Python 3.10 or later to read, publish and watch contracts on a Freenet
node. This independent SDK targets the FlatBuffers interface of
[@freenetorg/freenet-stdlib 0.4.0](https://www.npmjs.com/package/@freenetorg/freenet-stdlib/v/0.4.0).
It does not support Hyphanet, delegates or contract compilation.

## Start

Run these commands in the repository.

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install .
freenet --help
```

Start your node. The default endpoint is
`ws://127.0.0.1:50509/v1/contract/command?encodingProtocol=flatbuffers`.
Set `FREENET_TOKEN` for the CLI if the node requires a bearer token.
Use a trusted endpoint. Use TLS for remote connections.

```sh
freenet id contract.wasm --parameters parameters.bin
freenet get "$CONTRACT_KEY" > state.bin
```

The first command works offline. The second command writes the state as
bytes. A contract key is a Base58 string or 32 bytes in Python.

## Read and watch JSON

Use a codec that matches the contract. Use `client[key]` for raw bytes,
`client.contract(key, TEXT)` for UTF-8 or `Codec(encode, decode)` for a
custom format.

```python
import asyncio
from contextlib import aclosing
import os

from freenet import Client, JSON

async def main():
    async with Client(token=os.getenv("FREENET_TOKEN")) as client:
        post = client.contract(os.environ["CONTRACT_KEY"], JSON)
        print(await post.read())
        async with aclosing(post.watch()) as states:
            async for state in states:
                print(state)

asyncio.run(main())
```

A watch skips the acknowledgement. It does not get the initial state.
A change can occur between a read and a subscription. If the contract
uses deltas, supply a matching `summary`, an `initial` state and a
`reduce(state, delta_bytes)` function to `watch`. A delta without a
base or reducer raises `DeltaError`.

## Publish and update

Use compiled WASM and the parameters that the contract requires. This
example assumes that the contract accepts JSON and permits the update.

```python
from pathlib import Path
from freenet import JSON

async def publish(client):
    post = await client.deploy(Path("contract.wasm").read_bytes(),
                               {"n": 1}, codec=JSON)
    await post.write({"n": 2})
    return post.address
```

Use `post.delta(data)` to submit a contract-specific delta. The contract
sets the validation and merge rules. Check state after a timeout before
you repeat a write.

## Low-level access

- Use `await client.get(key, fetch_contract=True)` to get a response with
  state in `.data` and optional WASM in `.code`.
- Use `await client.put(code, state, parameters=params)` or
  `await client.update(key, data, delta=True)` with bytes.
- Iterate over `client.subscribe(key)` for the acknowledgement and events.
- Use `await client.request(wire.get(key))` for a binary request.
  Import `wire` from `freenet`. Use `wire.Decoder().feed` on successive
  frames with the same decoder if you manage the socket yourself.

Use one event loop per client. The pool permits four concurrent requests
by default. Each subscription uses a separate connection. The default
30-second timeout includes the wait for a pool slot. For a subscription,
the timeout applies to the first response only. Use `pool_size`, `timeout`
and `max_size` to change the limits. Handle `asyncio.TimeoutError`,
`TransportError`, `ProtocolError` and `NodeError`. A missing contract
raises `ContractNotFound`, a subclass of `NodeError`.

## Verify

```sh
python -m pip install '.[dev]'
flake8
python -m unittest discover
python -m build
```

Tests use local sockets and TypeScript fixtures. They do not prove
compatibility with a running Freenet node. See check.yml.example for
the fixture generation commands.
