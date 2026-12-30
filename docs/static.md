# Compile Python expressions into a Freenet module

Use the static backend for small contracts and delegates. It reads a
Python syntax tree and generates Rust. Cargo builds a WebAssembly module.
The node runs the compiled functions without a Python interpreter.

Install Cargo and the `wasm32-unknown-unknown` target. Use a new directory.
Build only trusted projects. Cargo can run build scripts on your computer.

## Write a contract

This contract keeps the largest one-byte value that it receives. The same
update can arrive twice or in a different order without changing the result.

```python
from freenet import wasm

source = """
def validate(state: bytes) -> bool:
    return len(state) == 1

def update(state, data, delta):
    return max(state, data)

def summarize(state):
    return state

def get_delta(state, summary):
    return b"" if state == summary else state
"""
project = wasm.create("maximum", backend="static", source=source)
code = wasm.build(project)
```

With an open client, use `item = await client.deploy(code, b"a")`. Send
`await item.delta(b"c")` and then `await item.write(b"b")`. The value
of `await item.read()` is `b"c"`.

The update function receives the current state, the input bytes and a
Boolean. The Boolean is true for a delta. The wrapper skips empty deltas.
If a message contains a state and a delta, the wrapper uses the state.
It checks full states and each merge result with `validate`. Define
[related hooks](related.md#write-related-hooks-in-python) to check
dependencies and accept related updates.

## Write a delegate

```python
from freenet import wasm

source = """
def process(message, parameters):
    return parameters + message
"""
project = wasm.create("reply", "delegate", backend="static", source=source)
code = wasm.build(project)
```

Register with `agent = await client.register_delegate(code, b"echo:")`.
The first reply in `await agent.send(b"hello")` has the payload
`b"echo:hello"`. This wrapper processes application messages only.

Use a third argument for [delegate host calls](delegate-host.md).
This form also supports early returns.

## Edit and rebuild

Edit `contract.py` or `delegate.py`. Keep the `.freenet-backend` file.
Run `wasm.build(project, locked=True)` after the first build. The build
regenerates `src/lib.rs`. Review the generated code with
`freenet.static.translate(source, kind)` before you use Cargo.

## Supported syntax

Use the functions shown above. Argument names are local. Each function
can take one extra final argument for the parameter bytes. Annotations
are optional. Use only `bytes` or `bool` where the signature requires it.

- Assign each local name once. End each function with one return statement.
- Use byte strings, Booleans and signed 64-bit integers.
- Use `len(data)`, indexes including negative indexes, byte concatenation,
  and `bytes([a, b])` or `bytes((a, b))` with integer elements.
- Use integer `+`, `-`, `*`, `&`, `|`, `^` and unary minus.
- Use comparisons of like types and two-argument `min` or `max`.
  Byte strings use lexicographic order.
- Use Boolean `and`, `or`, `not` and conditional expressions such as
  `data if delta else state`. Both result types must match.

Use [simple imports](imports.md) for Python helpers. Decorators,
loops, arbitrary calls and general attribute access are unsupported. Keep source within 65536 characters and 1024 syntax nodes.
The compiler reports invalid syntax or unsupported forms before it
creates a project. At runtime, invalid indexes, integer overflow, values
outside 0 through 255 in a byte constructor and concatenation above
50 MiB cause the operation to fail. The node can impose lower limits.
