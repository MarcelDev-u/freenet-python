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
