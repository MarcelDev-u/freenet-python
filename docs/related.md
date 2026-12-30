# Update a contract and its dependencies

A contract can use the state of another contract. Supply that state as
bytes. The codec for the main contract does not apply to a dependency.

## Supply related states

Use an open client. In this example the main contract accepts JSON.
The dependency has a different format. The JSON codec rejects
nonfinite floating-point numbers and unpaired Unicode surrogates
in keys and values.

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

Use `item.watch(include_related=True)` to read dependency updates and
decoded main states in the same loop. A dependency can have a different
codec. The SDK keeps its bytes separate from the main state and reducer.

```python
from contextlib import aclosing
from freenet import RelatedUpdate, encode_key


async def follow(item):
    async with aclosing(item.watch(include_related=True)) as events:
        async for event in events:
            if isinstance(event, RelatedUpdate):
                print(encode_key(event.related_to), event.state, event.delta)
            else:
                print("Main state", event)
```

A `RelatedUpdate` includes the raw instance ID and both payload fields.
An absent field is `None`. An empty field is `b""`. This option exposes
notifications that Core sends on the main subscription. It does not open
a separate subscription to each dependency. For main-state deltas, supply
the usual `initial` and `reduce` arguments. By default, `item.watch()`
still raises `DeltaError` on a related update.

## Write related hooks in Python

Both Python backends support three optional hooks. Add them to the
[maximum register](static.md#write-a-contract) in `contract.py`. In this
example, the parameters hold the raw instance ID of a second register.
Both registers use one byte for a state or a delta.

```python
def related_keys(state, parameters):
    return parameters

def validate_related(state, key, data):
    return len(data) == 1

def update_related(state, key, data, delta):
    return max(state, data) if len(data) == 1 else b""
```

Rebuild the module with `code = wasm.build(project)`. Supply an open
client and the handle of a second register that uses raw bytes.

```python
async def publish_register(client, code, other):
    current = await other.read()
    item = await client.deploy(code, b"a", parameters=other.key,
                               related={other.key: current})
    await item.update_related(other.key, current)
    return await item.read()
```

Each hook can take the parameter bytes as its last argument. The key is
a raw 32-byte instance ID. Use these rules for each hook.

- `related_keys` returns the required IDs as one byte string. Concatenate
  several IDs with `+`. The length must be a multiple of 32. The wrapper
  asks Core for missing states in sorted ID order, once per distinct ID in
  each validation call. Core controls retrieval. An empty state is present.
  The wrapper ignores extra IDs during validation and rejects updates for
  IDs outside the list. Return `b""` to select no IDs.
- `validate_related` checks each selected full state against the main
  state. Return a Boolean. Without `related_keys`, this hook checks all
  supplied entries and cannot detect an omitted ID. Without
  `validate_related`, the wrapper checks only the required IDs for presence.
- `update_related` returns the next main state. The wrapper calls
  `validate_related` first for a full related state. A combined message
  uses the full state. For a delta, `delta` is true and the hook must
  check the bytes itself. The wrapper checks every result with `validate`.
  Here an invalid delta produces an empty result that `validate` rejects.
  Without `update_related`, the wrapper rejects related updates.

The wrapper does not retain related states between calls or subscribe
to changes. A related ID alone does not prove who supplied the data.
Use contract rules to check the data before you accept it.

## Process a complete update batch

Use `update_batch(state, updates, parameters)` in place of `update` and
`update_related`. Omit the last argument if the hook needs no parameters.
Select `--backend static`, `--backend embedded` or `--backend pocketpy`.
The static and embedded compilers use the Rust batch directly and never
load PocketPy. Only `--backend auto` permits a fallback.

The hook receives the current state and a tuple of `freenet.guest.Update`
objects in the order that Core supplies. The tuple can be empty. Each
object has three fields.

| Field | Value |
| --- | --- |
| `related_to` | Raw 32-byte instance ID, or `None` for this contract |
| `state` | Full state bytes, or `None` for a delta alone |
| `delta` | Delta bytes, or `None` for a state alone |

A combined update has both fields. An empty field contains `b""`.
Test for `None` to distinguish a missing field from an empty field.

Use `item.size()` to count the state and delta bytes plus 32 bytes for
a related ID when present. This excludes variant tags and length prefixes.
Use `item.unwrap_delta()` when only a local delta is allowed. It returns
the delta, including an empty one, and raises `InvalidUpdate` for combined
updates, states and all related updates.

The SDK validates the current state and the final state. The batch hook
must check all incoming data, including related IDs and state bytes.
The `related_keys` and `validate_related` hooks still apply during state
validation. They do not filter the batch. Raise `InvalidUpdate` to reject it.

The following hook reads a one-byte minimum from another contract.
Pass that contract's raw instance ID as the deployment parameters.
The other hooks must use a one-byte state for this example.

```python
from freenet.guest import InvalidUpdate, requires


def update_batch(state, updates, parameters):
    found = False
    value = state[0]
    for item in updates:
        if item.related_to is None:
            if item.state is not None:
                if len(item.state) != 1:
                    raise InvalidUpdate("Expected a one-byte state")
                value = max(value, item.state[0])
            if item.delta is not None:
                if len(item.delta) != 1:
                    raise InvalidUpdate("Expected a one-byte delta")
                value = max(value, item.delta[0])
        elif item.related_to == parameters and item.state is not None:
            if len(item.state) != 1:
                raise InvalidUpdate("Invalid minimum")
            value = max(value, item.state[0])
            found = True
    if not found:
        return requires(parameters)
    return bytes([value])
```

With static and embedded, use a direct loop over `updates`, a constant
index such as `updates[-1]`, or `len(updates)`. You can use `if`, `else`,
`continue`, `break`, assignments and early returns. Set a local before
the loop if you need it later. Keep its type fixed. Test optional fields
before you use them as bytes. Finish the hook with a return or raise.
The embedded backend uses its bytecode interpreter for expressions.
Use PocketPy for nested loops and general Python objects.

Return `requires(key)` to request state once. Return
`requires(key, subscribe=True)` to request state and a subscription.
For mixed modes use `requires(first, (second, True))`. The modes map to
`StateOnce` and `StateThenSubscribe` in the Rust SDK. Core controls actual
subscription delivery. The SDK keeps the first occurrence of each ID.
If any request for that ID specifies a subscription, the SDK keeps it.

A request returns no new state. Ask for all missing IDs in one call.
Core can retry the hook with related states in the batch. Check each
ID before use. Local tests on Core 1.0.1 and 1.0.2 verified one retry
with a locally stored contract. A failed request can reject the update.

## Mark a state as missing

Use `await client.put(code, data, related={key: None})` to identify a
dependency without supplying its state. This also works with
`client.deploy`. An empty byte string means that the state is present.

The SDK selects a separate native session for that PUT because the
FlatBuffers reader treats every listed state as present. The session
uses the same endpoint, authentication and limits. It sends the request
once. An endpoint that accepts only FlatBuffers cannot handle this form.
Use bytes for all states with `wire.put` and `put_and_subscribe`.

After a reconnect, the snapshot restores the main state. It cannot
recover related events that occurred during the gap.
