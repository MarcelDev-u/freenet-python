# Use a Python dependency in a contract

Install the dependency in the environment that runs the SDK.
The following example uses the length check from the idna package.

```sh
python -m pip install idna
```

Save this file as `contract.py`.

```python
from idna import valid_label_length


def validate(state):
    return valid_label_length(state)


def update(state, data, delta):
    return max(state, data) if valid_label_length(data) else b""


def summarize(state):
    return state


def get_delta(state, summary):
    return b"" if summary == state else state
```

Run `python -m freenet build contract.py` or call
`wasm.build_file("contract.py")` from Python. The result accepts states
up to 63 bytes. It checks length only. It does not validate domain names.

The build reads Python source and inserts the selected expressions.
The node needs only the resulting WASM. The static backend compiles
the expressions. The embedded backend stores them as bytecode.

## Use your own module

Place a helper file beside your contract or delegate. In a project
directory, place it beside the Python file in that project. For example,
save the following as `rules.py`.

```python
LIMIT = 63


def fits(value):
    return len(value) <= LIMIT
```

Replace the example import with `from rules import fits as valid_label_length`.
The compiler searches the source directory first, then the active
Python search path. It reads the files again for each build. Keep the
dependency versions fixed in your build environment. The Cargo lock
file covers Rust dependencies only.

## Use assignments and early returns

Both Python compilers accept helper functions with local assignments
and early returns. This example guards an index operation. An empty
message returns the fallback. Other messages return one byte with a
maximum value of nine.

Save the following helpers in `rules.py`.

```python
def clamp(number, limit=9):
    return min(number, limit)


def first(data, fallback=b"?"):
    size = len(data)
    if size == 0:
        return fallback
    head = data[0]
    value = clamp(head)
    return bytes([value])


def echo(data):
    return b"!" + data
```

Save the delegate in the same directory as `delegate.py`.

```python
from rules import echo, first


def process(message):
    return echo(first(message))
```

Compile with `python -m freenet build delegate.py`. Use a second
positional argument to change a default, for example `first(message, b"-")`.

## Check compatibility

- Use positional arguments. Defaults must be literal bytes, Booleans or
  integers from 0 through `2**63 - 1`. Each local assignment needs a new
  name. Every branch must return a value. End a guard clause with a
  return before you continue with the rest of the function.
- The compiler inserts expressions at their points of use. It rejects
  a substitution that can skip, repeat or reorder a computation. For
  example, moving `head = data[0]` above the empty input check would
  make the lookup run before the guard in Python. The compiler rejects
  that version. Use a name or literal for an argument you use twice.
- These rules apply to imported helpers. The entry hooks still follow
  the syntax of the selected backend.
- The compiler follows other simple helper calls, re-exports and local
  literal constants. It does not execute module setup code, decorators,
  dynamic imports or Python extension binaries. Use functions that
  do not rely on module initialization or changes to global variables.
- The compiler reads up to 64 dependency modules of 1 MiB each. The
  expanded hooks must fit the existing compiler limits. A dependency
  can contain unsupported functions if the hooks do not use them.
- Use a project with a [Rust hook](hybrid.md) for a WASM-compatible
  native library. Single-file builds do not copy extra Rust source.

The file builder caches Cargo artifacts in the directory specified by
`CARGO_TARGET_DIR` or under `~/.cache/freenet-async` by default.
