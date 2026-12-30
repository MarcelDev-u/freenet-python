# Access WASM memory from Python

Use `freenet.memory` to test a guest or to implement a host for the
Freenet 0.12.4 WASM32 interface. A normal node client does not need it.

Supply a function that returns a contiguous buffer for the current
linear memory. Use a writable buffer for cursor changes. Stop the
guest before each operation. Do not let another thread change or grow
memory during the operation. The SDK checks ranges and cursor positions.
It cannot verify ownership of guest allocations.

This example uses the optional Wasmtime Python package. Here `api` is
the export table of a contract instance in `store`.

```python
from freenet.memory import Memory, contract_input

memory = Memory(lambda: api["memory"].get_buffer_ptr(store))


def send(data):
    frame = contract_input(data)
    pointer = api["__frnt__initiate_buffer"](store, len(frame))
    memory.buffer(pointer).write(frame)
    return pointer


result = api["summarize_state"](store, send(b""), send(b"abc"))
kind, payload = memory.contract_result(result)
```

The example supplies each complete input in one buffer. For a delegate,
write the raw message without the contract length header. Use
`memory.delegate_result(pointer)` to read the reply. Both result methods
return a copy of the encoded payload. Result kinds 0 through 4 identify
state validation, delta validation, update, summary and state delta.

Use `memory.read(offset, size)` and `memory.write(offset, data)` for raw
bytes. On a guest buffer, `write(data)` appends bytes and `read(size)`
consumes bytes. Omit the size to consume all unread bytes. Check
`buffer.info` for capacity and positions. Use `reset()` to reset both
positions. It does not erase the bytes. Invalid ranges raise
`ValueError`. Discard pointers when the guest takes back the allocation.
