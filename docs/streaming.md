# Read a large state

Use the native endpoint for ordered reads. For a small state the iterator
yields at most one block. For a streamed reply the iterator checks the
key, order, count and size. It removes the native protocol fields.

```python
from contextlib import aclosing
from freenet.node import Node

async def copy_state(url, key, output):
    async with Node(url) as node:
        async with aclosing(node.state_chunks(key)) as parts:
            async for block in parts:
                output.write(block)
```

Use a temporary output file. Keep the file only after the iterator ends
without an error. A timeout applies to each receive. The default total
limit is 64 MiB with at most 256 chunks. Use the same protocol version as
for diagnostics. The iterator requires a GET response without WASM code.

## Split and collect serialized messages

Use the low-level helpers in a proxy, test or host. The high-level client
already splits large requests. The explicit helpers always emit at least
one frame, even for an empty byte string.

```python
from freenet import wire

data = b"abc" * 100000
frames = list(wire.chunk_request(data, stream_id=7))
buffer = wire.ReassemblyBuffer()
assert buffer.receive_frame(frames[1]) is None
assert buffer.receive_frame(frames[0]) == data
```

For host replies use `chunk_response` and pass `response=True` to
`receive_frame`. The default is FlatBuffers. For native WebSockets pass
`native=True` to both functions. Each native response frame includes
the outer success tag. Supply a complete serialized message as the input.
Splitting bytes does not check the message inside them.

Call `ensure_chunkable(size)` to check the 64 MiB limit in advance.
The helpers check it again on iteration. For decoded fields use
`receive_chunk(stream_id, index, total, data)`. The buffer accepts
eight simultaneous streams of up to 256 chunks each. The combined
byte limit defaults to 64 MiB. Set `max_size` to change it. A valid
incoming chunk discards incomplete streams that started at least 60
seconds ago. Use `remove_stream(stream_id)` to discard one earlier.
A `StreamError` carries a `kind` such as `duplicate_chunk` or
`total_chunks_mismatch`. The socket decoder still treats expired
streams as protocol errors.
