# Use the delegate host from Python

Add a third argument to `process` to access the host. The first two
arguments contain the application message and delegate parameters as
bytes. One- and two-argument hooks still work.

This example stores a value for one web app. Register the delegate with
the trusted app's raw 32-byte contract ID as its parameters. A native
client without an app origin receives `b"denied"`.

```python
def process(message, parameters, ctx):
    app = ctx.web_app()
    if len(parameters) != 32 or app != parameters:
        return b"denied"
    if message == b"read":
        if ctx.has_secret(b"value"):
            return ctx.get_secret(b"value")
        return b"missing"
    ctx.set_secret(b"value", message)
    return b"saved"
```

Save the code in `delegate.py`. Choose `static` or `embedded`.

```sh
freenet-async init store --kind delegate --backend static --source delegate.py
freenet-async build store -o store.wasm
```

Use [the client](delegates.md) to register the module. Each invocation
returns one processed application message. Other inbound message types
produce no reply from this wrapper.

## Write host calls

Use one host call per statement. Assign the result to a new name, test
a Boolean result with `if`, or return a byte result. Use local variables
to combine results. End each block with a return. Use early returns
instead of `else`. The embedded backend runs each ordinary expression
in its bytecode interpreter. Both backends call the Rust host directly.

All method arguments are positional bytes.

| Call | Result |
| --- | --- |
| `ctx.web_app()` | Raw contract ID of the calling web app, or empty bytes |
| `ctx.caller_delegate()` | Raw instance ID of the calling delegate, or empty bytes |
| `ctx.read()` | Current context bytes |
| `ctx.len()`, `ctx.is_empty()` | Byte count or Boolean |
| `ctx.write(data)`, `ctx.clear()` | True if the host replaced or cleared the context |
| `ctx.has_secret(key)` | True if the secret exists |
| `ctx.get_secret(key)`, `ctx.get_secret_len(key)` | Secret bytes or byte count |
| `ctx.set_secret(key, data)` | True if the host stored the value |
| `ctx.remove_secret(key)` | True if the host removed the value |
| `ctx.list_secrets(prefix)` | Encoded keys with the specified prefix |
| `ctx.get_contract_state(id)` | Local state for a raw 32-byte contract ID |
| `ctx.create_delegate(code, params, cipher, nonce)` | Child instance ID followed by its code hash, 32 bytes each |

The node supplies the origin. A delegate caller replaces the web app
origin. Do not treat an empty origin as proof of ownership. Context is
temporary. Use secrets for persistent values.

An unassigned write, clear, set or remove call stops processing if it
returns false. Assign the Boolean if you need to handle failure yourself.
Missing secret and contract reads, invalid ID lengths and failed child
creation stop processing with a delegate error. Contract lookup reads
local storage only.

The key list uses a four-byte unsigned little-endian length before each
raw key. The host can limit the results. Use a narrower prefix for large
lists. Order can change. An empty result can also indicate a host error.

Use only trusted child WASM. Supply a 32-byte cipher key and a 24-byte
nonce from a secure source. Keep keys out of program text and public
parameters. The node enforces creation limits.

## Run the integration test

Use a disposable local node. The test creates a contract, registers test
delegates, writes test secrets and removes the delegates. Its temporary
test modules contain disposable key material. Do not reuse them.

```sh
FREENET_TEST_URL=ws://127.0.0.1:7509/v1/contract/command \
  python -m tests.live_delegate_host
```
