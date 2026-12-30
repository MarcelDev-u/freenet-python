# Use a native session

Use the bundled `freenet.bincode` codec for the native client protocol
of `freenet-stdlib` 0.12.4. The codec uses bincode 1 with fixed-width
integers. It runs in Python. You do not need Cargo or a Rust extension
for the codec.

This example reads contract state from one native WebSocket. Supply a
Base58 contract key. The caller must match each reply to its request.

```python
import asyncio
import os

from freenet import NativeSession, bincode, decode_key


async def main():
    key = decode_key(os.environ["CONTRACT_KEY"])
    async with NativeSession(token=os.getenv("FREENET_TOKEN")) as session:
        await session.send(bincode.get(key))
        reply = await session.recv(decode=bincode.decode)
        if reply.kind != "get" or reply.key != key:
            raise ValueError("Unexpected GET reply")
        print(len(reply.data))


asyncio.run(main())
```

## Select a request

| Operation | Functions in `freenet.bincode` |
| --- | --- |
| Contract | `put`, `get`, `update`, `subscribe`, `unsubscribe` |
| Delegate | `register`, `messages`, `unregister` |
| Node | `connected_peers`, `subscription_info`, `diagnostics`, `neighbor_hosting` |
| Session | `authenticate`, `disconnect`, `close` |

- Contract functions use the same arguments as `wire`. For `put`, use
  `related={key: None}` to mark a missing state. For `subscribe`, the
  default `None` omits the summary. Use `b""` for an empty summary.
- For `update`, pass `code_hash=reply.code_hash` from the matching GET.
  The decoder checks returned code against the hash and instance ID.
- A subscription reply has a `subscribed` flag. An unsubscribe reply has
  a `was_subscribed` flag. A missing contract raises `ContractNotFound`.
- Delegate functions use the types in [the delegate guide](delegates.md).
  The codec accepts application messages, prompts and context changes.
  The node handles internal delegate events. It can reject user replies.
  An unregister request can return a reply with `kind == "ok"`.
- A query returns a `QueryResponse`. Its `kind` matches the function name.
  Its `report` contains the same fields as [the node API](node.md).
- Use the session methods to close a connection. The codec functions
  only produce bytes.

## Send a complete FlatBuffers reply

A test server can use `freenet.responses` with a `wire.Response`.
Include the 32-byte code hash when the response has a contract key.
A GET with code must also have matching parameters and an instance ID.

```python
from freenet import responses, wire

code = b"example"
value = wire.Response("get", wire.contract_id(code), b"state",
                      code_hash=wire.code_hash(code))
frame = responses.encode(value)
assert wire.decode(frame).data == b"state"
```

Pass a `ContractNotFound` exception for a missing ID. For a rejected
subscription use `bincode.SubscribeResponse` with `subscribed=False`.
A `DelegateResponse` can carry application messages, user prompts and
context changes. Handle internal delegate actions before encoding.
Native query reports and stream headers have no FlatBuffers equivalent.
Use `responses.error(message)` for a public text error. Only include
text that the client may read.

## Raw requests and streaming

- `await session.send(request, encode=encoder)` calls `encoder(request)`.
  The encoder must return a complete serialized `ClientRequest` as bytes.
  Omit the encoder for bytes. Requests above 512 KiB use 256 KiB chunks.
  The maximum request size is 64 MiB.
- `await session.recv(decode=decoder)` calls the decoder with the complete
  serialized success result, including the Rust result and response tags.
  Omit the decoder to get those bytes. The SDK raises a typed exception for
  a serialized client error. It does not pass the error to the decoder.
- Iterate over `session.recv_stream()` to read one result in parts.
  A short result also works. The session checks the result prefix before
  it yields data. A large error must fit in memory. Use one reader for
  this method. The caller must match responses to requests and check their keys.
- Use `await session.disconnect("done")` to send a reason of up to 123
  UTF-8 bytes. Normal context exit calls `await session.close()`.

The session accepts `url`, `token`, `timeout`, and `max_size`. The timeout
applies to each receive operation and to the transmission of one request.
The session accepts chunks from several replies on one socket. The
SDK holds chunks that arrive early until it can yield them in index
order. Duplicate indices cause a protocol error. The SDK delivers
replies in the order of their first frame by default.

Use `await session.recv(first_complete=True)` to read a complete reply
without waiting for earlier streams to finish. For example, a short
reply can arrive between two chunks of a GET. The session returns the
short reply and keeps the partial GET for a later read. If several
replies are already complete, the earliest first frame wins. This
option also works on `recv_stream()`. It buffers the entire selected
reply before yielding its first part.

## Read independent replies

Call `await session.next_stream()` to get a `NativeStream` after the
first frame. A short reply also gets a handle. Claim one reply at a
time. Each handle can have its own reader. No background task reads
the socket.

Use `await session.next_stream(header_only=True)` only when you expect
a stream header. This skips short replies and chunks without a header.
The session keeps those replies for later reads. Both selectors share
the queue limits and timeout described below.

```python
from contextlib import aclosing


async def receive(session):
    async with aclosing(await session.next_stream()) as stream:
        if stream.header is not None:
            print(stream.stream_id, stream.total_bytes, stream.header.content)
        return await stream.assemble()
```

- The header is a `StreamHeader` or `None`. For a GET, `content` is
  `"get"`. The header gives the instance ID in `key`, the `code_hash`
  and the `includes_contract` flag. For `"raw"`, those fields are
  `None`. The byte count includes the result tags and other framing
  inside the serialized reply. It excludes the WebSocket envelopes.
- Without a header, `total_bytes` is `None`. A chunk still supplies a
  `stream_id`. An unchunked reply has no stream ID.
- Use `async for part in stream` to read bytes in order. The SDK checks
  the GET header against the reply as the bytes arrive. Treat the
  metadata and partial data as provisional until the read finishes.
  `assemble()` returns all remaining bytes. Decode a complete reply
  with `bincode.decode`. A valid client error raises a typed exception
  when you read the handle. Other replies remain available.

## Cancel a reply or pause a reader

Use `async with aclosing(await session.next_stream()) as stream` or
`async with aclosing(session.recv_stream()) as stream`. To stop one
reply, exit the block or cancel the task that reads the handle. Closing
an active handle cancels its reader. The session can receive other
replies. The node still sends the remaining chunks. The session checks
their framing and discards the data on subsequent reads. Discard any
partial result.

Close a handle as soon as you stop reading. If Python collects an
unread handle, the session discards the reply. Collection can occur
after the next read needs space. Use `aclosing` for prompt cleanup.

The queue holds up to eight replies. A cancelled stream uses a slot
until all its chunks arrive. Each stream has at most 256 chunks of
up to 256 KiB. The `max_size` limit applies both to each reply and to
the sum of queued payload bytes. Allow additional memory for one
incoming frame, the WebSocket buffers, errors and assembled results.
After cancellation, the SDK can retain up to 77 bytes per pending
chunk to check the GET header.

Read independent handles concurrently. When a frame cannot fit, the
session keeps that frame and pauses socket reads until another handle
releases space. The session timeout also limits each wait for space.
If a sequential `recv()` or `recv_stream()` cannot proceed without
claiming a second reply and no other reader can free space, it raises
`ProtocolError` immediately.

A timeout, invalid framing, cancellation before a reply is claimed,
or a failed send closes the connection. Create a new session and check
the effect of any write before you retry.

To check a large GET on a disposable local node, set `FREENET_TEST_URL`
to its WebSocket endpoint. Run `python -m tests.live_streaming` with
the Rust WASM tools installed.

Use [custom bincode schemas](bincode.md) for application data.

## Inspect a FlatBuffers request

Use `freenet.requests.decode` to read a complete client message in a
test, host or proxy. The return type identifies the request.

```python
from freenet import requests, wire

frame = wire.get(bytes(32), fetch_contract=True)
request = requests.decode(frame)
assert isinstance(request, requests.Get)
assert request.key == bytes(32) and request.fetch_contract
```

The decoder accepts contract operations, delegate registrations, removals
and messages, authentication, disconnect and stream chunks. A chunk is
one piece of a serialized message. Collect the pieces before decoding the
inner request. The native protocol also supports node queries and close.
Use `wire.subscribe(key, None)` for an absent summary and
`wire.subscribe(key, b"")` for a present empty summary.

The decoder derives contract and delegate identities from supplied code
and parameters. Decoding a request does not authenticate the sender or
grant permissions. The application message path accepts application
data and user answers. A host must check the caller before dispatch.
Treat tokens and message contents as private. Repeated table references
share an expansion budget of twice the frame length for each collection.

## Inspect complete replies

Use `responses.decode(frame)` for a FlatBuffers host reply when you
need its reported code hash or a negative subscription acknowledgment.
It returns the same response types as `bincode.decode`. For normal node
requests, `wire.decode` treats a rejected subscription as an error.

```python
from freenet import responses

def read_reply(frame):
    reply = responses.decode(frame)
    if reply.kind == "put":
        return responses.unwrap_put(reply)
    if reply.kind == "get":
        return responses.unwrap_get(reply)
```

A PUT needs both the instance ID and code hash for a full contract key.
A GET returns state bytes and either a `WrappedContract` or `None`.
When code is present the decoder checks its hash and instance ID.
Without code the reported hash is metadata from the sender.
Check a decoded client request with `isinstance(request, requests.Disconnect)`
to distinguish a disconnect without a cause from another request.

## Test a native client with a local host

Use the same codec for a mock node or an inspection tool. This example
accepts one complete GET and returns a state without code. A missing
record returns a contract lookup failure.

```python
from freenet import bincode, requests, wire


def handle(frame, records):
    request = bincode.decode_request(frame)
    if not isinstance(request, requests.Get) or request.fetch_contract:
        raise ValueError("This example accepts state-only GET requests")
    if request.key not in records:
        return bincode.encode_response(wire.ContractNotFound(request.key))
    digest, state = records[request.key]
    reply = wire.Response("get", request.key, state, code_hash=digest)
    return bincode.encode_response(reply)
```

For errors, send `bincode.encode_error(error)`. This includes the raw
error details. Use a separate `wire.ReassemblyBuffer` per connection for
large requests. Decode the assembled bytes again. A decoded request
does not authenticate the sender.

See [the loopback test](../tests/test_native_host.py) for a complete
exchange. It sends a 600 KiB PUT, handles a timeout and reads the
contract over the same connection. It keeps missing related states
separate from empty states.
