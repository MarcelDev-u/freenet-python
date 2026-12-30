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
