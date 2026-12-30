# Write a native host reply

Use `bincode.encode_response(value)` to send a successful result from
a test host, proxy or protocol adapter. It returns one complete native
frame, including the Rust `Result::Ok` tag. Send it as binary data.

```python
from freenet import ContractKey, Response, bincode

key = ContractKey.from_code(b"code", b"params")
reply = Response("get", key.instance, b"state", code_hash=key.code_hash,
                 code=b"code", parameters=b"params")
frame = bincode.encode_response(reply)
assert bincode.decode(frame) == reply
```

Use the following values for contract operations.

| Value | Meaning |
| --- | --- |
| `Response("ok")` | Success without a payload |
| `Response("get", ...)` | State in `data`, with optional code and parameters |
| `Response("put", ...)` | Published contract |
| `Response("update", ...)` | State summary in `data` |
| `Response("notification", ...)` | State or delta, with optional related ID |
| `bincode.SubscribeResponse("subscribe", ..., subscribed=False)` | Negative subscription result |
| `Response("unsubscribe", ..., was_subscribed=True)` | Previous subscription status |
| `ContractNotFound(instance_id)` | A successful search found no contract |

Supply both `key` and `code_hash` as 32-byte values for GET, PUT, update,
notification and subscribe. A plain subscribe response implies success.
For GET, omit code and parameters together or supply code with matching
parameters. Omitted parameters default to empty bytes when code is present.
For notifications, set `delta=True` for a delta alone or use `extra_delta`
for a combined state and delta. Set `related_to` for a related update.
Fields that do not belong to the response raise an exception.

## Delegates and reports

Pass `DelegateResponse` for application messages, prompts and context
updates. For a runtime fixture, `bincode.DelegateReply(key, values)`
takes a `DelegateKey` and a tuple of all supported
`freenet.delegate_abi.Outbound` actions. Internal actions can contain
private data. Keep them inside the runtime. The application decoder
rejects internal actions.

Pass `bincode.QueryResponse(kind, report)` with a report shaped like
the return value of the corresponding `Node` method. Use
`connected_peers`, `subscription_info`, `diagnostics` or
`neighbor_hosting`. Include all report fields, with `None` for absent
options. Socket addresses use numeric IPv4 or IPv6 without a scope ID.
Rust stores the average neighbor hosting size as a 32-bit float.

## Stream a result

```python
from freenet import Response, StreamHeader, bincode
from freenet.requests import StreamChunk

body = bincode.encode_response(Response("ok"))
header = StreamHeader(9, len(body), "raw")
first = bincode.encode_response(header)
second = bincode.encode_response(StreamChunk(9, 0, 1, body))
```

For a GET header, use `"get"` and supply the key, code hash and
`includes_contract` flag. The byte count covers the serialized result.
The encoder writes individual frames. The caller manages stream order,
chunk counts and size limits. Use `wire.chunk_response(body, stream_id,
native=True)` to split a complete result automatically.
