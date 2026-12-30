# Use typed contract components

Use `freenet.typed.Contract` for named components with different state,
summary and delta formats. Use [Model](models.md) for a fixed record with
built-in merge rules. A typed contract uses PocketPy. Run the complete
[example](../tests/test_typed.py) with `python -m tests.live_typed` and
FREENET_TEST_URL set to a disposable local node.

```python
from freenet.typed import Codec, Contract, Field


def encode(number):
    return bytes([number])


def decode(data):
    if len(data) != 1:
        raise ValueError("Supply one byte")
    return data[0]


number = Codec(encode, decode)


class Maximum:
    def validate(self, value, ctx):
        return value <= ctx.parameters

    def merge(self, value, changes, ctx):
        for change in changes:
            if change.has_state:
                value = max(value, change.state)
            if change.has_delta:
                value = max(value, change.delta)
        return value

    def summarize(self, value, ctx):
        return value

    def delta(self, value, known, ctx):
        return value if known is None or value > known else 0


field = Field(Maximum(), number)
model = Contract({"a": field, "b": field}, parameters=number)
```

Define the four top-level hooks in the example. Forward their arguments
to the corresponding methods on the model. Build with `--backend auto`.
On the client use `codec=model.state` for deployment, reads and writes.
Send a delta with `await item.delta(model.delta.encode({"a": 4, "b": 7}))`.

- Field order determines the wire format. Each field uses a four-byte
  little-endian length and the encoded bytes.
- Supply optional `summary=` and `delta=` codecs to Field. Both default
  to the state codec. Use `model.summary` and `model.delta` on the client.
- Each component sees the original decoded record in `ctx.record` and
  decoded contract parameters in `ctx.parameters`. Treat these as read-only.
- Local changes contain the component's decoded state and delta. The flags
  distinguish absent fields from a value that decodes to None. For an
  empty delta the SDK gives each delta decoder empty bytes.
- Use `related={key: (state_codec, delta_codec)}` on Contract to decode
  related updates. All components receive these in batch order. Check
  `change.related_to` before using the data. Other IDs keep their raw
  bytes. This lets a component request a new ID at run time.
- A component can return `freenet.guest.requires(key)` from merge. The
  adapter combines all requests for one retry. If any component requests
  a subscription for a key, the combined request keeps that subscription.

**Migration**. If your contract relied on the previous rejection of
unknown update IDs, set `strict_related=True` on Contract. Register every
ID the update hook can request. The flag applies only to updates.

## Validate with related states

Use three arguments for the PocketPy validation hook. Pass the related
map to the model. In each component, check for the required ID before
you use its value.

```python
from freenet.guest import requires


class Gate:
    def validate(self, value, ctx):
        key = ctx.parameters
        if key not in ctx.related:
            return requires(key)
        return value <= ctx.related[key]


def validate(state, params, related):
    return model.validate(state, params, related)
```

Set `related={key: (state_codec, delta_codec)}` on the model. The adapter
decodes each supplied state once. Other IDs keep their raw bytes. A
missing state has no entry in `ctx.related`. An empty state still goes
through the decoder. Raise ValueError to reject malformed data.

Use `ctx.status(key)` in a field validator or merge method.

- `"found"` means that `ctx.related[key]` contains a decoded state.
  In a batch, the last state for the key wins. A delta alone supplies
  no state.
- `"pending"` means an earlier field requested the key in this call.
  A subscription request takes precedence over a single read.
- `"not_found"` means validation received an explicit `None` for the ID.
- `"not_requested"` means none of these conditions apply.

The first applicable status wins. A new call starts with no pending
requests. Check IDs before you trust state from a related contract.

A failure in any field rejects the state. Otherwise the adapter combines
the missing IDs from all fields. Core can retry validation with the
requested states. Validation cannot start subscriptions. Request only
IDs that are missing. Use the three-argument hook without `related_keys`
or `validate_related`.

Only the Rust validation entry point receives this map. With a
three-argument validator, the SDK calls it only from this entry point.
Check the input and result of your update hook. Check state in the
summary and delta hooks if they require local checks. The SDK still
calls one- and two-argument validators for these local checks.

Use `requires` in `merge`
if the update itself needs related data. See the [complete
example](../tests/test_validation.py) and [node
test](../tests/live_validation.py).

## Check components with mypy

The client stubs check the state, summary, delta and parameter types.
Use `Context[P]` for parameters of type `P`. Use `Change[T, D]` for
a local update with state type `T` and delta type `D`. Check
`change.related_to` before using a change. Related values can use
different codecs. Record keys and related IDs are dynamic, so mypy
cannot check each value in `ctx.record` or `ctx.related`.

The generic types exist only in the stubs. In client code use deferred
annotations. In a shared PocketPy module, use quoted annotations or
`from __future__ import annotations`. See [the client checks](../tests/type_records.py).

```sh
mypy tests/type_records.py --warn-unused-ignores --ignore-missing-imports
```

## Port a Rust TypedContract

Use `freenet.typed.TypedContract` for one complete state. It does not
add record headers. Supply your hooks and the same codecs as the Rust
contract. The parameter codec defaults to raw bytes. The summary and
delta codecs default to the state codec.

```python
from freenet import BincodeEncoder, JsonEncoder
from freenet.serde import U8, U16
from freenet.typed import TypedContract

model = TypedContract(Counter(), state=JsonEncoder(U16),
                      parameters=BincodeEncoder(U8),
                      summary=BincodeEncoder(U16), delta=BincodeEncoder(U8))
```

See [the Counter hooks](../tests/test_typed_contract.py) and the
[matching Rust contract](../tests/typed_contract.rs). Use
`model.validate`, `model.update_batch`, `model.summarize` and
`model.get_delta` inside the four guest functions.

- `instance_id(parameters)` must return 32 bytes.
- `verify(value, parameters, related)` returns a Boolean or a request.
- `merge(value, parameters, change, related)` returns the next state or
  a request. Each local change sees the previous result. A request
  stops the batch before later changes are decoded.
- `summarize(value, parameters)` returns the summary.
- `delta(value, parameters, known)` returns the delta.

Use `status, value = related.get(other_model, other_parameters)`.
The lookup decodes only the requested state. Check the status even
if the value is empty. The possible results are `found`, `pending`,
`not_found` and `not_requested`. Use `related.request(key)` and
return `related.requirements()` for a one-time request.

Each local change can read the last related state for each key in the
batch. A related delta alone does not supply a state. Use the field
model `Contract` when you need to process related deltas directly.

## Compose a variable number of child states

Use `Vector(component, initial, merge_summary, merge_delta)` as the
component of a field. Give the field a list codec for state and the
child codecs for summary and delta. See [the counter example](../tests/test_vector.py).

Validation stops at the first rejection or dependency request. Each
child receives the first state of each local vector update and the
same delta. This follows the Rust vector adapter. An empty input state
cannot supply a child state. Related changes keep their original data.

The summary starts with `initial()`. Each merge function takes the
current result and the next child value. Return the new result.
An empty vector has no delta and raises `InvalidDelta`.

Use `change.project(state_fn, delta_fn)` to extract parts of a parent
change. The functions run only for fields that were present. This
keeps an absent value distinct from a value that decodes to `None`.

## Use a single component as the root

Call `model = field.as_contract(instance_id, parameters)`. Supply a
function that returns the 32-byte ID for the decoded parameters. Omit
the parameter codec to use bytes. The model uses the field codecs
directly. It adds no record header.

The component can read the current value in `ctx.record["state"]`.
It receives one local change per merge. It can read the last related
state for each key as bytes in `ctx.related`. Call `ctx.status(key)`
to check for a missing state. Use `Contract` for several named fields
or to receive related deltas.
