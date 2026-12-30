# Log from a PocketPy contract

Use named imports at the top of the contract entry file. The SDK
creates `freenet_contract` inside PocketPy when you build the module.
The module is unavailable in desktop Python and in imported helpers.
Build with `--backend pocketpy`.

```python
from freenet_contract import log


def update(state, data, delta):
    log("Received an update")
    if len(data) == 1 and len(state) == 1 and data[0] > state[0]:
        return data
    return state
```

The example shows one hook. Include the other required contract hooks.
Use `log(text)` with a string. It returns `None`. Each node can limit
or truncate messages. Keep private data out of the log.

## Local diagnostics only

The following imports enable nondeterministic node functions. The SDK
issues a build warning. A contract that imports only `log` has no clock
or random number import.

```python
from freenet_contract import unsafe_utc_millis, unsafe_random_bytes
```

- `unsafe_utc_millis()` returns the node's UTC time in milliseconds
  since the Unix epoch. Core deprecates the contract clock and can
  reject this call in a future release.
- `unsafe_utc_nanos()` reads the same clock in nanoseconds. It raises
  `ValueError` outside the signed 64-bit range. Precision depends on
  the host clock.
- `unsafe_random_bytes(n)` returns bytes from the node's random number
  generator. Supply a nonnegative integer. PocketPy fills the result
  in blocks of up to 64 KiB. The result and its 12-byte header must
  fit a signed 32-bit size. Leave room in guest memory for the result,
  temporary blocks and any copies your contract makes.

Use these calls only for diagnostics on a disposable local node.
Different peers can return different values. Never use these values
to select a state, accept an update, validate data or calculate a
summary or delta. For replicated data, pass the values as explicit
inputs and check them with deterministic rules.

To test both paths, set `FREENET_TEST_URL` to a disposable local node
and run `python -m tests.live_contract_host`.
