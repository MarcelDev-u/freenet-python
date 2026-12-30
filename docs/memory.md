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

Use `buffer.pointer` for the builder offset and `buffer.read_pointer` or
`buffer.write_pointer` for the offset of each four-byte cursor. These
read-only properties check the current layout on every access. They give
byte offsets within guest memory. Use `buffer.info.consumed` and
`buffer.info.written` for the cursor values.

If a complete write cannot fit, `buffer.write(data)` raises
`freenet.memory.InsufficientMemory`, a subclass of `ValueError`. The
buffer stays unchanged. Check `error.req` for the number of bytes
requested. Like Rust, `error.free` reports the full capacity when the
request exceeds it. Otherwise it reports the space after the write cursor.

## Stream a contract input

Use `ContractInput` to send a known number of bytes from a binary file
through a smaller guest buffer. Bind the callback when instantiating the
contract. Keep one map per instance. Accept only pointers you registered
for the current call.

```python
from freenet.memory import ContractInput, Memory

inputs = {}


def refill(instance_id, pointer):
    return inputs[pointer].refill()


# Bind refill to freenet_contract_io.__frnt__fill_buffer.
# After instantiation, use the same store and exports as above.
memory = Memory(lambda: api["memory"].get_buffer_ptr(store))


def send_file(source, size):
    ptr = api["__frnt__initiate_buffer"](store, 65536)
    inputs[ptr] = ContractInput(memory.buffer(ptr), source, size)
    return ptr
```

Pass a fresh empty buffer with at least four bytes of capacity.
The first block starts with the unsigned 32-bit payload length.
The guest requests another block after consuming all available bytes.
Keep the source open until the export returns and discard the map entries
afterward. The Rust guest still assembles the complete input in memory.

A short read is valid. An early end of file raises `EOFError`. Let the
exception abort the call. Returning zero instead can truncate the input.
The `remaining` property counts bytes still to copy from the source.

For manual transfers, `buffer.peek(n)` reads without advancing the cursor.
`buffer.write_some(data)` appends as much as fits and returns the count.
It raises `BufferError` on nonempty input when the buffer is full.
`buffer.write(data)` still requires room for the entire input.

## Inspect contract payloads

Use `freenet.contract_abi` with the contract exports. Encode the related
map for validation and the complete update list for an update. The
`send` function above adds the length header to each input.

```python
from freenet import contract_abi as abi
from freenet.guest import Update

related = abi.encode_related({bytes(32): None})
updates = abi.encode_updates([Update(state=b"A"), Update(delta=b"B")])
result = api["update_state"](store, send(b""), send(b"C"), send(updates))
value = abi.decode_result(*memory.contract_result(result))
```

A successful validation returns a Boolean or `RequestRelated(ids)`.
An update returns `UpdateModification(new_state, related)`. Each item in
`related` is an ID and a Boolean subscription flag. The order and repeated
IDs survive a round trip. A summary or delta returns bytes. Result kind
1 carries the legacy Boolean validation result.

All result kinds can return `abi.ContractError(kind, message)`. An absent
message is distinct from an empty reason. Malformed results raise
`ProtocolError`. Use `encode_result(kind, value)` to recreate a result
payload and `decode_updates` or `decode_related` to inspect input payloads.
These functions work on payloads without the four-byte streaming header.
