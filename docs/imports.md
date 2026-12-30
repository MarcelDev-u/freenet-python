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

## Check compatibility

- Use direct calls such as `rules.fits(state)` or `fits(state)`.
  Pass names or literals as positional arguments. Use a simple function
  with one return expression. A docstring is optional. The expression
  must fit the syntax of the selected backend.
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
