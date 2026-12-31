# Bundle Python code in a Freenet module

Use PocketPy for loops, lists, helper functions and Python packages.
The module contains a Python interpreter and the source it needs.
The node needs no Python installation. Anyone with the module can read
the source. Keep credentials and private data out of the source tree.

Install Rust, Cargo and the WASM target. Install the SDK with Zig.

```sh
rustup target add wasm32-unknown-unknown
python -m pip install '.[wasm]'
python -m freenet build contract.py --backend pocketpy
```

The first build downloads the two PocketPy 2.2.1 release files and checks
their SHA-256 digests. To build offline, set FREENET_POCKETPY_DIR to
a directory that contains pocketpy.c and pocketpy.h from that release.
Cache the Cargo dependencies first. Set FREENET_ZIG to use an existing
Zig 0.14.1 executable. The SDK keeps the runtime under the freenet-async
directory in the user cache.

## Share modules with a desktop application

Keep helper modules beside the entry file. Build that file directly
with `--backend auto` or `--backend pocketpy`. The `init --source`
command copies only the entry file. If you use it, copy the helpers
into the new project.

Use `from __future__ import annotations` for postponed annotations.
Put imports for desktop type checks inside a module-level
`if TYPE_CHECKING:` block after `from typing import TYPE_CHECKING`.
The compiler also recognizes `import typing` and
`if typing.TYPE_CHECKING:`. It keeps the runtime branch.
Import actual codec schemas at runtime. Use explicit numeric widths
for record fields that cross the codec boundary. A helper dataclass
that you use only for calculations can use plain `int` fields.

## Example

Save this function in rules.py.

```python
def greater(left, right):
    return left[0] > right[0]
```

Save the hooks in contract.py next to rules.py.

```python
from rules import greater


def validate(state):
    return len(state) == 1


def update(state, data, delta):
    if len(data) != 1:
        return b""
    for candidate in [state, data]:
        if greater(candidate, state):
            state = candidate
    return state


def summarize(state):
    return state


def get_delta(state, summary):
    return b"" if summary == state else state
```

The builder follows import statements through local and installed Python
source. It includes whole modules, including imports inside branches.
The limit is 64 modules and 1 MiB of dependencies. Use normal packages
with a `__init__.py` file. Dynamic imports can only find bundled modules
and built-ins. Check the licenses before you distribute a dependency.

Each hook starts with a fresh VM. Keep persistent state in the result.
Use bytes for state, data and parameters. Compare individual bytes for
ordering. PocketPy differs from CPython in syntax and built-in operations.
Use ASCII names for portability. Outside ASCII, the PocketPy parser
accepts only Unicode letters in category `Lo` in names. This restriction
does not apply to string values or comments.
A build checks the Python syntax and hook signatures. Test the WASM on a
local node to find guest errors. An exception or an incorrect result type
can cause Core to reject the operation.

Use process(message) or process(message, parameters) for a delegate.
Add a third argument for [host calls](delegate-host.md). Add a fourth
argument for node events, message batches and background tasks.
Use [native hooks](native-hooks.md) for compatible C or C++ code. A desktop
Python extension cannot load in the guest. The SDK disables the OS,
clock, random and raw memory modules. The guest has no WASI host.

## Runtime selection

In local tests the RustPython 0.6.0 guest needed 5,801 function table
entries. The tested Core build allowed 2,500. A stock CPython 3.15.3
WASI executable exceeded 32 MB and needed WASI services. PocketPy
passed the same local contract update test without a Core change.
