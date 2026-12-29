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
The exception message omits the cause. The decoder discards secret
identifiers and their hashes.

For direct access, pass a complete native `Result::Err` frame to
`freenet.errors.decode_error(frame)`. The function returns an exception.
Use `raise decode_error(frame)` to raise it. Invalid frames and unknown
variants raise `ProtocolError`.
