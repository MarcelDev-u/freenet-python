# Use a delegate

A delegate runs on the connected node. Install only WebAssembly code
that you trust. Use the raw module bytes and the parameter bytes that
the delegate requires. The node controls access to the delegate.

## Register and send messages

This example requires a compiled Freenet echo delegate. It sends two
messages in one batch. The echo delegate returns their payloads in order.

```python
import asyncio
import os
from pathlib import Path

from freenet import ApplicationMessage, Client


async def main():
    code = Path("echo.wasm").read_bytes()
    async with Client(token=os.getenv("FREENET_TOKEN")) as client:
        echo = await client.register_delegate(code, parameters=b"demo")
        print(echo.key.address)
        replies = await echo.send(b"first", ApplicationMessage(b"second"))
        for reply in replies:
            if isinstance(reply, ApplicationMessage):
                print(reply.payload)


asyncio.run(main())
```

A byte string is short for `ApplicationMessage(payload)`. You can supply
`context` and `processed` on an application message. The node can replace
the context. The input context must contain fewer than 409600 bytes.
The SDK checks both parts of the key on each delegate response.

Closing the client leaves the delegate installed. To use it again, keep
`echo.key` and the parameters, or reconstruct the key from the code.

```python
from freenet import DelegateKey


async def reuse(client, code):
    key = DelegateKey.from_code(code, parameters=b"demo")
    echo = client.delegate(key, parameters=b"demo")
    return await echo.send(b"again")
```

`DelegateKey.from_hash(code_hash, parameters)` accepts a raw or Base58
code hash. The Base58 instance address alone does not include that hash.

## Receive updates

`send` returns the first tuple of messages. It can be empty. Use `listen`
to keep the connection open for later messages if the node and delegate
support them. Each call uses a separate socket to keep delegate traffic
out of the request pool. The client timeout applies to the first reply.
Use `aclosing` to release the socket when you stop early.

```python
from contextlib import aclosing


async def monitor(delegate):
    async with aclosing(delegate.listen(b"start")) as batches:
        async for batch in batches:
            for event in batch:
                print(type(event).__name__)
```

- `ApplicationMessage` carries a binary payload, context, and processed flag.
- `RequestUserInput` carries the request ID, a message, and possible answers.
- `ContextUpdated` carries the new context.

The Rust 0.12.4 decoder accepts `UserInputResponse` and an unsigned 32-bit
request ID. The SDK can encode this message with `prompt.reply(answer)`.
**Freenet v1.0.1 rejects this message from clients.** On that node, only
the node can deliver a user response. The client receives `NodeError`
if it tries to send one.

## Unregister

Call `await echo.unregister()` only when you intend to remove the
registration. A local owner can delete the delegate and its stored data.
Other callers can have different permissions. Do not use this operation
to close a message stream.

## Encode requests directly

Import `delegates` and `wire` from `freenet`. Each function below returns
a FlatBuffers request.

- `delegates.register(code, parameters)`
- `delegates.messages(key, b"hello", parameters=parameters)`
- `delegates.unregister(key)`

Use `delegates.register_request(code, parameters)` to get the key and
the frame together. The two legacy registration fields contain fixed-size
zero vectors. Current nodes discard those fields.

Use `wire.decode(frame)` on a complete response. A `DelegateResponse`
has a raw instance ID in `key`, a `code_hash`, and a tuple of messages
in `values`. An unregister request can also return an `ok` response.

Use a dedicated stream for a message request. The node can send later
events on the same connection. The decoder counts the bytes and table
costs in each reply. It raises `ProtocolError` if repeated references
expand the total cost beyond twice the frame size.

## Write the delegate in Python

Use [delegate host operations](delegate-host.md) for context, secrets,
local contract state and child delegates in both Python backends.
