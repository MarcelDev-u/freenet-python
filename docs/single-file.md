# Build a Python file

Install the SDK and Rust with Cargo. Add the WebAssembly target once.

```sh
rustup target add wasm32-unknown-unknown
```

Save the following code as `contract.py`. The contract keeps the larger
of two one-byte values.

```python
def validate(state):
    return len(state) == 1

def update(state, data, delta):
    return max(state, data) if len(data) == 1 else b""

def summarize(state):
    return state

def get_delta(state, summary):
    return b"" if summary == state else state
```

Compile it with one command.

```sh
freenet-async build contract.py
```

The command creates `contract.wasm` next to the source file. It prints
the path and the size in bytes. No running node is necessary.

Use `--backend embedded` for the [interpreter](embedded.md). The default
is [static compilation](static.md). Both backends accept a subset of
Python. Choose an output path with `-o`.

```sh
freenet-async build contract.py --backend embedded -o alternative.wasm
```

## Build a delegate

Save this example as `delegate.py`.

```python
def process(message):
    return b"echo:" + message
```

The CLI recognizes the name `delegate.py`. It treats other Python files
as contracts unless you specify `--kind delegate`. To compile the same
code from a file named `echo.py`, use the second command.

```sh
freenet-async build delegate.py
freenet-async build echo.py --kind delegate
```

## Rebuild or change the output path

The CLI leaves an existing output file in place by default. Use `--force`
to replace a regular file with a `.wasm` extension after a successful
build. The CLI refuses to replace a symbolic link or the input file.
For a different destination, create its parent directory before the build.

```sh
freenet-async build contract.py --profile size --force
```

Changing the profile or backend can change the module bytes and its key.

## Build a project directory

Use a [project](wasm.md) for a persistent Cargo manifest, a lockfile or
[custom Rust hooks](hybrid.md). The project selects its own kind and
backend. Use `--kind` and `--backend` only with Python file inputs.

```sh
freenet-async init maximum --backend static
freenet-async build maximum
freenet-async build maximum --locked -o locked.wasm
```

The first build creates `maximum.wasm` beside the directory. A directory
named `example.v2` produces `example.v2.wasm`. The `--locked` option
requires a project with an up-to-date `Cargo.lock`.
