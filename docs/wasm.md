# Build a contract or delegate

To compile a module, install Rust with Cargo. Add the target with
`rustup target add wasm32-unknown-unknown`. Build only trusted projects.
Cargo can run build scripts and procedural macros on your machine.

```python
from freenet import wasm

project = wasm.create("flags")
code = wasm.build(project)
echo = wasm.build(wasm.create("echo", "delegate"))
```

The default backend is `rust`. Each directory contains a Rust crate. Edit `src/lib.rs`
to change its behavior. Use the Freenet standard library for typed state,
composition, host calls and delegate capabilities. The templates use
freenet-stdlib 0.12.4. Keep Cargo.lock after the first build. Use
`wasm.build(project, locked=True)` to enforce it. Build before the event
loop starts or use `await asyncio.to_thread(wasm.build, project)`.

The contract stores 256 flags. Each byte must be zero or one. A state
update sets the union of the flags. A delta lists the indices to set.
A 32-byte summary packs the flags into bits, low bit first. The delegate
returns application messages to the caller. These examples have no
application access controls. Use a test node.

```python
async def exercise(client, code):
    flags = await client.deploy(code, bytes(256))
    await flags.delta(bytes([7, 42]))
    return (await flags.read())[42]
```

## Choose a Python backend

Supply Python source text to create a project with a Python entry point.
The `static` backend translates a supported subset of Python to Rust.
The `embedded` backend runs an expression interpreter in the WASM module.
The [PocketPy backend](pocketpy.md) bundles an interpreter and imports
Python modules inside WASM. All three use Cargo. Each backend supports
a subset of Python. The available libraries differ.
The Python SDK can use an existing module without a Rust installation.

```python
from freenet import wasm

source = 'def process(message): return b"echo:" + message'
project = wasm.create("python-echo", "delegate", backend="static",
                      source=source)
code = wasm.build(project, profile="size")
```

Use a new directory and `backend="embedded"` for the interpreter.
Edit `contract.py` or `delegate.py` in the project directory.
Keep the `.freenet-backend` file with the source. It selects the backend
on subsequent builds. Each build regenerates the module from the Python
source. A source error stops the build before Cargo starts.

## Choose a build profile

Use the same profile names for all backends. The SDK supplies Cargo
options for each build. It does not edit `Cargo.toml`.

| Profile | Use | Cargo settings |
| --- | --- | --- |
| `release` | Default build | Standard `--release` |
| `dev` | Short edit and test cycles | Development profile without debug information |
| `size` | Small modules | Optimization level `z` |
| `speed` | Throughput | Optimization level `3` |

The `dev`, `size` and `speed` profiles strip symbols. Both `size` and
`speed` use link-time optimization and one code generation unit. These
settings can increase build time. Measure size and runtime for your
project. Development builds can have different overflow checks.

```python
from freenet import wasm

for profile in ("dev", "release", "size", "speed"):
    module = wasm.build("flags", profile=profile, locked=True)
    print(profile, len(module))
```

Build once to create `Cargo.lock` before you use `locked=True`.
A change to the compiled bytes changes the contract key for the same
parameters. Select the profile before you publish the contract.

## Start from the command line

Use `freenet-async` or `python -m freenet` in the SDK environment.
Use `freenet` to run the node.

| Goal | Backend | What runs on the node |
| --- | --- | --- |
| Compile typed expressions and local variables | [static](static.md) | The compiled hook code |
| Limit expression depth and track byte allocations | [embedded](embedded.md) | A small interpreter with fixed bytecode |
| Run loops and package imports | [pocketpy](pocketpy.md) | PocketPy and bundled source |
| Link [C or C++](native-hooks.md) | static or embedded | Native hooks compiled to WASM |
| Check [related states](related.md#write-related-hooks-in-python) | static, embedded or pocketpy | Contract hooks |
| Use [delegate host calls](delegate-host.md) | static, embedded or pocketpy | A delegate with access to the host |
| Compose [typed records](models.md) | static or embedded | Field merge rules |
| Handle [update batches](related.md#process-a-complete-update-batch) | static, embedded or pocketpy | All changes in one call |
| Use [typed components](typed.md) | pocketpy | State, summary and delta codecs |
| Compose [custom components](components.md) | pocketpy | Nested contract hooks |
| Use [a Rust hook](hybrid.md) | static or embedded | Compiled Rust for the selected hook |
| Use the full Rust interface | rust (default) | Your Rust implementation |

Use the same Python source for both routes if each hook has one return
expression and uses only syntax common to both. Both routes support
[simple Python imports](imports.md). The interpreter cannot load new
code after deployment.

Create a one-byte register. An update keeps the greater of the two bytes.
Use a new directory for each project and a new file for each output.

```sh
freenet-async init maximum --backend static
freenet-async build maximum --profile size -o maximum.wasm
freenet-async init other --backend embedded --source maximum/contract.py
freenet-async build other --profile size -o other.wasm
```

The second project has its own copy of the source. Edit
`other/contract.py` and use `--locked` to keep the Cargo dependencies fixed.
Use the following commands to create a delegate that adds the prefix
`echo:` to each application message.

```sh
freenet-async build other --locked --profile size -o next.wasm
freenet-async init echo --kind delegate --backend embedded
freenet-async build echo -o echo.wasm
```

To test static and embedded builds, start a disposable local node. From the
repository root, run `python -m tests.live_builds --port 18759`. Replace
18759 with the WebSocket port of the node. The test publishes two
contracts and checks updates and delegate replies. It removes the
delegates. The contracts stay in the local data store.

## Share a Cargo target directory

Independent projects can use the same `CARGO_TARGET_DIR` even when
their crates have the same name. The SDK asks Cargo for the library
name. It compiles the final crate with `cargo rustc` and reads the
linked module from a private temporary directory. The file keeps the
original library name because that name can affect the module bytes.

Cargo can reuse compiled dependencies. The final crate builds on each
call. Use the bytes returned by `wasm.build` or `wasm.build_file`, or
the file written by the CLI. A shared target directory can contain
older modules. Keep each project's sources unchanged during a build.

## Exchange versioned modules

Use `wasm.pack_versioned(code)` for a contract or delegate that uses
API 0.0.1. Use `code, version = wasm.load_versioned(path)` with a
`pathlib.Path` or the file bytes. The SDK checks the version and the
stored BLAKE3 hash. This check detects damaged data. It cannot verify
the publisher or validate the instructions. Use raw code for deployment.

## Check host imports

Use `freenet.host_imports.DECLARED_HOST_IMPORTS` for the names declared
by freenet-stdlib 0.12.4. Each entry has a `module` and a `name`.
Use `inspect_imports(code)` in the same module to list actual imports
before loading a guest. Supply raw WASM bytes with function imports
only. Other import kinds raise `ValueError`. This check reads names.
It does not validate function signatures or check a running node.

```python
from freenet.host_imports import DECLARED_HOST_IMPORTS, inspect_imports

unknown = set(inspect_imports(code)).difference(DECLARED_HOST_IMPORTS)
```

## Load code with its contract parameters

Use `wasm.WrappedContract(code, parameters)` with raw module bytes.
The `key` attribute holds the instance ID and code hash. To read a
versioned WASM file, use `wasm.WrappedContract.from_versioned(path,
parameters)`. It verifies the stored code hash.

Rust's `Contract::try_from` expects two sections, parameters followed by
code. Each starts with an unsigned little-endian 64-bit length.
`from_raw` accepts this format as bytes or a file path. Like Rust, it
ignores any bytes after the second section. Truncated sections raise
`ProtocolError`.

```python
from freenet import wasm

spec = wasm.WrappedContract(code, b"example")
saved = spec.to_raw()
assert wasm.WrappedContract.from_raw(saved).key == spec.key
```

## Load a delegate module

Use `WrappedDelegate` to keep the code, parameters and key together.
Use `from_raw` for a plain WASM file and `from_versioned` for a file
with a Freenet header. Both methods accept bytes or a path.

```python
from pathlib import Path
from freenet.wasm import WrappedDelegate

module = WrappedDelegate.from_raw(Path("delegate.wasm"), b"settings")
address = module.key.address
packet = module.to_versioned()
copy = WrappedDelegate.from_versioned(packet, module.parameters)
assert copy.key == module.key
```

The versioned file contains the code and its hash. Save the parameters
separately. Changing them gives the delegate a different instance ID.
The Python loader rejects a hash mismatch. Rust 0.12.4 reads the stored
hash and calculates the identity from the code.
