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
  it yields data. A large error must fit in memory. Keep one reader per
  session. The caller must match responses to requests and check their keys.
- Use `await session.disconnect("done")` to send a reason of up to 123
  UTF-8 bytes. Normal context exit calls `await session.close()`.

The session accepts `url`, `token`, `timeout`, and `max_size`. The timeout
applies to each receive operation and to the transmission of one request.
The response limit applies to the complete serialized result. Chunks must
arrive in order without messages from another stream between them.

Use `contextlib.aclosing(session.recv_stream())` if you stop a read early.
An incomplete read, cancellation during a transfer, or a stream error
closes the connection. Discard partial output. Do not retry a write until
you check its effect. Use a new session to reconnect.
