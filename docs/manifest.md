# Inspect a delegate

Read the raw WASM before registration. The SDK reads the custom section
without executing the delegate. An absent section returns None. Invalid
section boundaries, duplicate manifests and invalid JSON raise ValueError.

```python
from pathlib import Path
from freenet import wasm

info = wasm.inspect_manifest(Path("delegate.wasm").read_bytes())
if info is not None:
    print(info.manifest_version, info.lifecycle)
    print(info.known_capabilities())
    print(info.effective_wakeups())
```

The schedule maps tags to seconds. It keeps the first four different
valid tags and limits intervals to 60 through 604800 seconds. Check
`info.wakeups` for the declared entries before these limits. A request
for background access does not prove that the user granted access.

## Create a manifest

```python
spec = wasm.DelegateManifest(
    lifecycle=("installed",),
    capabilities=("background",),
    wakeups=(("refresh", 120),),
)
payload = spec.to_bytes()
assert wasm.DelegateManifest.from_bytes(payload) == spec
module = spec.attach(Path("plain.wasm").read_bytes())
```

Attach the manifest before you calculate the delegate key. The module
bytes change. A second manifest raises ValueError. Use raw WASM as input.
The node still controls grants. The 4096-byte limit applies to the JSON.
A reader maps future enum names to unknown. Keep the original payload
when you need to preserve unknown fields.

## Nesting limits

Keep unknown top-level fields shallow. Python parses the entire JSON
document before the SDK discards unknown fields. A deeply nested value
can cause a `ManifestError` with `error.kind == "decode"` even if the manifest fits
within 4096 bytes.

In a test, an unknown field contained 1,100 nested arrays. CPython 3.10
and 3.11 rejected the 2,232-byte manifest. CPython 3.12 and the Rust SDK
0.12.4 accepted it. The exact parser limit depends on the runtime.

Declared fields have a separate limit. All four readers rejected 127
nested arrays in `lifecycle`.

## Check manifest failures

Catch `freenet.manifest.ManifestError` to distinguish `not_wasm`,
`malformed`, `duplicate`, `too_large`, `decode` and `bad_version`.
For `too_large`, `error.size` gives the payload size in bytes.
Existing handlers for `ValueError` still work.

Use `updated = spec.with_wakeup("refresh", 120)` to add a schedule
without changing the original manifest. Use `spec.to_bytes(check_size=False)`
to inspect the full serialized payload before you reduce its size.
The default encoder, the reader and `attach` enforce the 4096-byte limit.
