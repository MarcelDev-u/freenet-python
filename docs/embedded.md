# Run Python expressions inside a Freenet module

Use the `embedded` backend for a small, deterministic subset of Python.
Python on the build machine reads the syntax tree and writes bytecode.
A Rust interpreter inside the WASM module evaluates that bytecode on the
node. The interpreter does not load CPython or the Python standard library.
The build needs Cargo and the `wasm32-unknown-unknown` target. Use a
trusted project directory. Cargo can run build scripts.

## Create a maximum register

The state is one byte. Every update keeps the greater value. The result
does not depend on the order of valid updates.

```python
from freenet import embedded, wasm

source = """
def validate(state: bytes) -> bool:
    return len(state) == 1


def update(state, data, delta):
    return max(state, data)


def summarize(state):
    return state


def get_delta(state, summary):
    return b"" if summary == state else state
"""
project = embedded.create("maximum", source)
code = wasm.build(project)
```

With an open client, use `item = await client.deploy(code, b"a")` and
`await item.delta(b"c")`. A later write of `b"b"` keeps the state
at `b"c"`.

The update hook gets the current state, the incoming bytes and a Boolean
that identifies a delta. A complete state must pass validation. For a
combined state and delta, the wrapper uses the state. An empty delta
makes no change. The wrapper validates each result. Define
[related hooks](related.md#write-related-hooks-in-python) to check
dependencies and accept related updates.

## Create a delegate

```python
from freenet import embedded, wasm

source = """
def process(message, parameters):
    return parameters + message
"""
project = embedded.create("prefix", source, kind="delegate")
code = wasm.build(project)
```

Register with `await client.register_delegate(code, b"echo:")`. Each
application message produces one processed reply with that prefix.
Other message types produce no reply. Add a third argument to access
[delegate host calls](delegate-host.md), including secrets, the caller
and the delegate context.

## Edit and build

Edit `contract.py` or `delegate.py`. Use `wasm.build(project)` after an
edit. The build refreshes the bytecode in `src/*.bin` and the generated
Rust entry points in `src/lib.rs`. A direct Cargo build skips this step.
If you use Cargo directly, call `embedded.prepare(project)` first.

## Supported syntax

The following rules apply to ordinary expressions. A three-argument
delegate can also use local assignments, host calls and early returns.

Use the hook signatures above. Each hook can take a final positional
argument for parameter bytes. Argument names can differ. The return
type is `bool` for validation and `bytes` for all other hooks.

- Each hook has one return expression. Use positional arguments.
  Optional annotations are `bytes` and `bool`.
- Use byte strings, Booleans and signed 64-bit integer expressions.
  Use `len`, integer indexing, byte concatenation, and `bytes([a, b])`.
- Use integer `+`, `-`, `*`, `&`, `|`, and `^`. Use a single comparison,
  or call `min` or `max` with two values of the same type.
- Use `x if condition else y` with matching result types. The condition
  must be Boolean. Use `not` or a two-operand `and` or `or`. The interpreter
  evaluates only the selected branch.

The build can resolve [simple imports](imports.md). Assignments in
ordinary expressions, loops, arbitrary calls, classes, slices, floats
and text strings are unsupported. The compiler rejects programs above
65536 UTF-8 bytes, 512 syntax nodes or 32 nested expression levels.
Each call permits up to 4 MiB of cumulative concatenation and byte-list
results. Invalid indexes, integer overflow, out-of-range bytes and
excess allocation requests fail the hook. The node can impose lower
execution limits.

Run `FREENET_TEST_RUST=1 python -m unittest tests.test_embedded` with
`rustc` available to include the interpreter tests.
