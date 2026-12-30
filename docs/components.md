# Compose a PocketPy contract

Use `freenet.guest` in the contract and the client. A component supplies
four methods. Each method receives only that component's data. The
composite calls them in declaration order. It also works as a component
inside another composite.

Save this example as `contract.py`. Each field stores a growing set of
byte values in sorted order. The two sets can grow independently.

```python
from freenet.guest import compose


class Badges:
    def validate(self, state):
        return state == bytes(sorted(set(state)))

    def update(self, state, data, delta):
        return bytes(sorted(set(state + data)))

    def summarize(self, state):
        return state

    def get_delta(self, state, summary):
        known = set(summary)
        return bytes([value for value in state if value not in known])


badges = compose(Badges(), Badges())


def validate(state):
    return badges.validate(state)


def update(state, data, delta):
    return badges.update(state, data, delta)


def summarize(state):
    return badges.summarize(state)


def get_delta(state, summary):
    return badges.get_delta(state, summary)
```

With a disposable node and an open `Client`, run the following function.

```python
from freenet import wasm
from freenet.guest import pack, unpack


async def publish(client):
    code = wasm.build_file("contract.py", backend="pocketpy")
    item = await client.deploy(code, pack(b"ac", b"x"))
    await item.delta(pack(b"b", b""))
    assert unpack(await item.read()) == (b"abc", b"x")
```

## Wire format

- Each field has a four-byte unsigned little-endian length and that many
  bytes. Use `pack(*values)` and `unpack(data)` with the same field order.
  Use `unpack(data, count)` to check the number of fields.
- States, summaries and nonempty deltas have one field per component.
  State fields may be empty when the component accepts empty bytes.
- An empty delta field leaves the component unchanged. An entirely empty
  delta leaves the whole state unchanged. An empty summary supplies
  `b""` to each component's `get_delta` method.
- Use deterministic merge rules. A component must check the delta format
  it accepts. The composite checks the initial and merged states. A
  malformed state or a failed component update rejects the whole update.
- The runtime's memory and execution limits apply. The model's fixed
  byte and field limits do not apply. Changing field order or semantics
  can make existing state incompatible.
