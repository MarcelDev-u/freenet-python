# Read a native client request

A host or test can call `freenet.bincode.decode_request(frame)` with a
complete native WebSocket message. It returns a model from
`freenet.requests`. For FlatBuffers use `requests.decode(frame)`.

```python
from freenet import Diagnostics, bincode, requests

frame = bincode.diagnostics(Diagnostics.full())
query = bincode.decode_request(frame)
assert isinstance(query, requests.NodeQuery)
assert query.kind == "diagnostics"
assert query.config == Diagnostics.full()
```

| Request | Fields to inspect |
| --- | --- |
| `Get` | `key`, `fetch_contract`, `subscribe`, `blocking_subscribe` |
| `Put` | `code`, `parameters`, `state`, `related`, both subscription flags |
| `Update` | `key`, `code_hash`, `data`, `delta`, `extra_delta`, `related_to` |
| `Subscribe`, `Unsubscribe` | `key` and the optional `summary` on subscribe |
| `RegisterDelegate` | `code`, `parameters`, `cipher`, `nonce` |
| `UnregisterDelegate` | `key` |
| `ApplicationMessages` | `key`, `parameters` and the ordered `inbound` tuple |
| `NodeQuery` | `kind` and `config` |
| `Authenticate`, `Disconnect`, `Close` | `token`, optional `cause`, or no fields |
| `StreamChunk` | `stream_id`, `index`, `total`, `data` |

A PUT can declare a related ID with no state. The dictionary value is
`None` for a missing state and `b""` for an empty state. A missing summary
and an empty summary also remain distinct. The decoder preserves each
subscription flag independently. Blocking has meaning only for a
subscription. Use `request.key` to get the derived key of a PUT or
delegate registration.

The query kinds are `connected_peers`, `subscription_info`,
`diagnostics` and `neighbor_hosting`. Only diagnostics carries a
`Diagnostics` config. Its contracts are pairs of raw instance ID and
code hash bytes in wire order.

## Receive large requests

Keep one [reassembly buffer](streaming.md) per connection. It checks
indexes, counts, duplicates and the combined byte limit. A chunk on
its own is an envelope. Decode the complete payload after assembly.

```python
from freenet import bincode, requests, wire


def receive(buffer, frame):
    value = bincode.decode_request(frame)
    if isinstance(value, requests.StreamChunk):
        payload = buffer.receive_chunk(value.stream_id, value.index,
                                       value.total, value.data)
        if payload is None:
            return None
        value = bincode.decode_request(payload)
        if isinstance(value, requests.StreamChunk):
            raise wire.ProtocolError("Nested stream chunk")
    return value


buffer = wire.ReassemblyBuffer()
for frame in wire.chunk_request(bincode.close(), 7, native=True):
    assert isinstance(receive(buffer, frame), requests.Close)
```

Limit incoming WebSocket message sizes. The decoder raises
`ProtocolError` on truncated or trailing data, invalid tags or flags,
inconsistent container keys and duplicate related IDs.

## Check the sender

Decoding does not authorize an operation. The native decoder preserves
all [delegate events](delegates.md) so a host can inspect them.
Freenet Core 1.0.1 accepts only `ApplicationMessage` from clients.
Check each item before dispatch. Never trust a client to supply a node
event or a delegate identity. Keep tokens and private payloads out of logs.

## Forward a request without changing its fields

Use `encode_request` to rebuild a decoded native frame. This preserves
the registration cipher and nonce, delegate events, subscription flags,
stream metadata and the order of related contracts.

```python
from freenet import bincode

frame = bincode.register(b"code", b"params")
request = bincode.decode_request(frame)
assert bincode.encode_request(request) == frame
```

The registration builder sets the legacy cipher and nonce to zero.
The encoder keeps the bytes in the request. A proxy can also preserve
flag combinations that the application builders reject. Check the
sender and the operation before you forward a message.

Keep the received bytes if you need a record of the original request.
An independent Rust serializer can write map entries in a different
order. Reassembling and splitting a stream can also change the frames.
