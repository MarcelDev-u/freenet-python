# Handle native errors

The native WebSocket interface uses bincode 1. The error names and field
order follow the Rust types in freenet-stdlib 0.12.4. The FlatBuffers
interface sends a text error and cannot supply these fields.

```python
from freenet.errors import ContractError, NativeError


async def inspect(node):
    try:
        return await node.diagnostics()
    except ContractError as error:
        print(error.operation)
    except NativeError as error:
        print(error.kind)
```

All native errors derive from `NodeError`. The name `freenet.node.QueryError`
is an alias for `NativeError`. Catch the most specific error first.

| Error class | When to catch it |
| --- | --- |
| `NativeError` | Any native node error |
| `RequestError` | A request failed, timed out, or lost its connection |
| `ContractError` | A contract request failed |
| `DelegateError` | A delegate request failed |

The last two classes derive from `RequestError`. Inspect `.kind` for the
outer Rust variant and `.tag` for its number. For a request error,
`.operation` gives the nested variant, such as `MissingRelated`, `Update`,
or `MissingSecret`. The fields `.key` and `.code_hash` contain raw bytes
when the node supplies them. The `UnknownClient` error has a `.client_id`.
Unavailable fields are `None`.

Do not log `.cause` or the original frame. These can contain private text.
The exception message omits the cause. For `MissingSecret` and
`ForbiddenSecretAccess`, read `DelegateError.secret_id` to identify
the secret. For other delegate errors this property is `None`.
The exception now retains the key and hash. Do not log the identifier.

For direct access, pass a complete native `Result::Err` frame to
`freenet.errors.decode_error(frame)`. The function returns an exception.
Use `raise decode_error(frame)` to raise it. Invalid frames and unknown
variants raise `ProtocolError`.

## Reject a contract operation

Use named imports from `freenet.guest`. Use a leading guard or an
unconditional raise in a static or embedded contract. Supply a literal
message. PocketPy can also calculate a reason at run time.

```python
from freenet.guest import InvalidUpdate, InvalidDelta


def update(state, data, delta):
    if len(data) != 1:
        raise InvalidDelta()
    if data[0] > state[0]:
        raise InvalidUpdate("Insufficient balance")
    return data
```

| Exception | Rust contract error |
| --- | --- |
| InvalidUpdate() or InvalidUpdate("") | InvalidUpdate |
| InvalidUpdateWithInfo("") | InvalidUpdateWithInfo with an empty reason |
| InvalidUpdate("reason") | InvalidUpdateWithInfo |
| InvalidDelta() | InvalidDelta |
| InvalidState() | InvalidState |
| Deser("reason") | Deser |
| Other("reason") | Other |

The reason crosses the WASM boundary. Core decides which details reach a
client. Use only public information in rejection messages. Other Python
exceptions keep the generic error path.

## Send a FlatBuffers error

For a test server or proxy, call `error.to_flatbuffers()` on a
`NativeError` or `WsApiError`. The default sends the exception text
without private details. Use `include_details=True` only if the receiver
may see the complete Rust error message. It can contain the cause,
a contract or delegate ID, the client ID or a secret identifier hash.

```python
from freenet import ContractKey
from freenet.errors import ContractError, WsApiError

key = ContractKey.from_code(b"example")
failure = ContractError.update_exec_error(key, "invalid state")
frame = failure.to_flatbuffers()
bad_request = WsApiError.deserialization("missing message")
```

`ContractError.invalid_put(key)` and `ContractError.invalid_update(key)`
select different operations. Both carry the cause `invalid put` in
freenet-stdlib 0.12.4. Use `.operation` to distinguish them.

## Send a native error

`bincode.encode_error(error)` returns one complete bincode 1
`Result::Err` frame. It includes the cause and any secret identifier.
Send only details that the peer may read. For example, use the native
timeout variant when a host cannot finish the request in time.

```python
from freenet import bincode
from freenet.errors import RequestError, decode_error

timeout = RequestError(8, operation="Timeout")
frame = bincode.encode_error(timeout)
assert decode_error(frame).operation == "Timeout"
```

Use `ContractError.invalid_put(key)` for a rejected PUT with a complete
contract key. For a missing secret, supply a `DelegateError` with tag 8,
operation `"MissingSecret"`, the 32-byte delegate instance as `key`,
the 32-byte `code_hash` and a `SecretsId` as `secret_id`. The encoder
rejects missing and extra fields. Keep binary frames out of logs.
