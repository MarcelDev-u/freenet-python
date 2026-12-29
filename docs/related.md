# Update a contract and its dependencies

A contract can use the state of another contract. Supply that state as
bytes. The codec for the main contract does not apply to a dependency.

## Supply related states

Use an open client. In this example the main contract accepts JSON.
The dependency has a different format.

```python
from freenet import JSON


async def publish(client, wasm, dependency):
    raw = await client[dependency].read()
    item = await client.deploy(
        wasm, {"count": 0}, codec=JSON, related={dependency: raw}
    )
    return item
```

The same `related` argument works with `client.put` and `wire.put`.
Use a Base58 string or a 32-byte instance ID for each key. If you give
the same ID in both forms, the SDK raises `ValueError`. An empty byte
string is a valid state. Omit a dependency if you have no state for it.

## Send an update

Use the row that matches the contract rules. Each example assumes
an open client, a contract handle named `item`, and the required data.

| Contents | Call |
| --- | --- |
| State | `await item.write(state)` |
| Delta | `await item.delta(change)` |
| State and delta | `await item.write(state, extra_delta=change)` |
| Related state | `await item.update_related(key, raw)` |
| Related delta | `await item.update_related(key, change, delta=True)` |
| Related state and delta | `await item.update_related(key, raw, extra_delta=change)` |

Each call sends an update to `item`. The related forms tell this contract
about a dependency. They do not write to the dependency. A delta must
contain bytes in the format that the contract accepts.

For raw access use `await client.update(target, data, related_to=key)`.
Omit `related_to` for the main contract. Set `delta=True` for a delta
alone or `extra_delta=change` for a state and a delta. Do not set both.

## Supply the code hash

An UPDATE needs the BLAKE3 hash of the target WASM code. The instance ID
is a different value. The client remembers up to 1024 verified hashes
after a successful PUT or a GET with code. It fetches the code on a cache
miss. If the node omits the code, the client raises `ProtocolError`.

To skip that fetch, supply the known hash to `client.update`. The
low-level encoder always requires this argument. For example, use
`wire.update(target, data, code_hash=wire.code_hash(wasm))`. The hash
contains 32 raw bytes. Do not use a hex string.

## Read notifications

Use `client.subscribe` for a stream that can contain related data.
Check `event.related_to` for the dependency ID. It is `None` for an
update to the main state. If `event.delta` is true, `event.data` holds
only a delta. Otherwise it holds a state and `event.extra_delta` holds
the optional delta. Check for `None` because a delta can be empty.

The typed `item.watch()` stream raises `DeltaError` on a related update.
It cannot use the dependency data as the main state.
