# Build a contract or delegate

Install Rust with Cargo. Add the target with
`rustup target add wasm32-unknown-unknown`. Build only trusted projects.
Cargo can run build scripts and procedural macros on your machine.

```python
from freenet import wasm

project = wasm.create("flags")
code = wasm.build(project)
echo = wasm.build(wasm.create("echo", "delegate"))
```

Each new directory contains an independent Rust crate. Edit `src/lib.rs`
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

The Python functions generate and compile Rust. They do not translate
Python code into WASM.
