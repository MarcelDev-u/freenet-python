# Use a native session

Use `NativeSession` when you have a bincode 1 codec for the Rust
`freenet-stdlib` 0.12.4 protocol. The session opens one native WebSocket.
It does not accept FlatBuffers requests.

This example sends a connected peers query. The node can deny the query.
The program prints the response size or the error kind.

```python
import asyncio
from struct import pack

from freenet import NativeSession
from freenet.errors import NativeError


async def main():
    async with NativeSession() as session:
        await session.send(pack("<II", 4, 0))
        try:
            print(len(await session.recv()))
        except NativeError as error:
            print(error.kind)


asyncio.run(main())
```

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
An incomplete read, cancellation during a transfer, or a protocol error
closes the connection. Discard partial output. Do not retry a write until
you check its effect. Use a new session to reconnect.
