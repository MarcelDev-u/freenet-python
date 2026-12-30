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

## Inspect the WASM boundary

Use `freenet.delegate_abi` in a local test harness or a WASM host.
Each function reads or writes one complete bincode buffer for
`freenet-stdlib` 0.12.4. These functions do not send a network request.
The application client accepts only application messages and user
responses. Do not trust an origin or a sender key from application data.
Only the runtime can verify the caller.

```python
from freenet import delegate_abi as abi

event = abi.NodeStarted(down_since_ms=None)
assert abi.decode_inbound(abi.encode_inbound(event)) == event

read = abi.ContractRequest("get", bytes(32), context=b"ticket")
raw = abi.encode_result((read,))
assert abi.decode_result(raw) == (read,)
```

| Buffer | Functions | Python values |
| --- | --- | --- |
| Caller | `encode_origin`, `decode_origin` | `None` for an empty buffer, a 32-byte web app ID or a `DelegateKey` |
| Event | `encode_inbound`, `decode_inbound` | `ApplicationMessage`, `UserInputResponse`, `DelegateMessage`, `GetContractResponse`, `ContractResult`, `ContractNotification`, `WakeupFired`, `Installed` or `NodeStarted` |
| Action | `encode_outbound`, `decode_outbound` | `ApplicationMessage`, `DelegateMessage`, `RequestUserInput`, `ContextUpdated`, `ContractRequest`, `PutContractRequest` or `UpdateContractRequest` |
| Return value | `encode_result`, `decode_result` | A tuple of actions or `DelegateError("deser", text)` or `DelegateError("other", text)` |

Use `"get"`, `"subscribe"` or `"unsubscribe"` for a `ContractRequest`.
For a `ContractResult`, use `"put"`, `"update"`, `"subscribe"` or
`"unsubscribe"`. An error of `None` means success. For a GET, `None`
means no state. Empty bytes indicate an available empty state.

On `UpdateContractRequest`, use `delta=True` for a delta only or
`extra_delta=` for a state and a delta. Set `related_to=` to supply
a related update. The codec preserves each message's `context` and
`processed` fields before the node handles it. Node support for an
action can vary. Core 1.0.1 rejects delegate unsubscribe requests.

Decoders raise `ProtocolError` on malformed or trailing data. They
reject contexts of 409600 bytes or more, inconsistent contract keys,
duplicate related IDs and collections above one million entries.
A valid delegate error is a return value.

### Inspect and copy message contexts

Use `abi.get_context(message)` for a routing context. Empty bytes mean
an empty context. Wakeups, lifecycle events, prompts and context updates
return `None`. A `ContextUpdated` action carries its new value in
`action.context` independently of routing.

```python
read = abi.ContractRequest("get", bytes(32))
first = abi.with_context(read, b"ticket")
second = abi.append_context(first, b"-2")
assert abi.get_context(second) == b"ticket-2"
assert abi.get_context(read) == b""
assert not abi.processed(second)
```

Both operations create a copy. They raise `ValueError` when a message
has no routing context or the new length reaches `abi.MAX_CONTEXT`
(409600 bytes). Use `abi.processed(action)` for outbound actions.
Prompts and context updates always count as processed.

## Identify a delegate secret

Use `SecretsId.from_key(name)` to compute the ID of a byte key.
Use `SecretsId.from_delegate(owner)` for a delegate namespace, where
`owner` is a `DelegateKey`. This form has an empty key and uses the
delegate instance ID as its hash. It differs from hashing an empty key.

```python
from freenet import BincodeEncoder, SecretsId

item = SecretsId.from_key(b"preferences")
codec = BincodeEncoder(SecretsId)
assert codec.decode(codec.encode(item)) == item
```

The `address` property encodes the hash as Base58.
`SecretsId.from_flatbuffers(frame)` reads a standalone `common.SecretsId`
table. Both binary forms contain the key itself. Keep them out of logs.
The ID does not grant access to the secret. Use the byte key with
`ctx.get_secret` inside the delegate.
