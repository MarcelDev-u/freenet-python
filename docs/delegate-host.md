# Use the delegate host from Python

Add a third argument to `process` to access the host. The first two
arguments contain the application message and delegate parameters as
bytes. One- and two-argument hooks still work. Generated delegates
reject incoming contexts of 409600 bytes or more before the hook
can read secrets, write data or send a reply.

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

Save the code in `delegate.py`. Choose `static`, `embedded` or `pocketpy`.

```sh
freenet-async init store --kind delegate --backend static --source delegate.py
freenet-async build store -o store.wasm
```

Use [the client](delegates.md) to register the module. This example
replies to each application message. Add a [fourth argument](#process-node-events)
to process other events.

## Write host calls

With static or embedded, use one host call per statement.
Assign the result to a new name, test
a Boolean result with `if`, or return a byte result. Use local variables
to combine results. End each block with a return. Use early returns
instead of `else`. The embedded backend runs each ordinary expression
in its bytecode interpreter. Both backends call the Rust host directly.

The node clock can have less than nanosecond precision. A time outside
the signed 64-bit nanosecond range causes `now_ns()` to fail.

With PocketPy, you can pass the context to a helper and use host calls
in loops or expressions. The context is valid only for this event.
Check the Boolean result of each write. Use a fourth argument to send
requests or return `None` without a reply.

Use positional arguments. Supply bytes unless the table specifies a number.

| Call | Result |
| --- | --- |
| `ctx.web_app()` | Raw contract ID of the calling web app, or empty bytes |
| `ctx.caller_delegate()` | Raw instance ID of the calling delegate, or empty bytes |
| `ctx.log(text)` | Send UTF-8 bytes to the node log. Return True. |
| `ctx.now_ns()` | Node time in nanoseconds since the Unix epoch |
| `ctx.now_ms()` | Node time in milliseconds since the Unix epoch |
| `ctx.random_bytes(count)` | Random bytes from the node. Use a nonnegative integer. |
| `ctx.read()` | Current context bytes |
| `ctx.read_prefix(n)` | At most the first `n` bytes of the context |
| `ctx.len()`, `ctx.is_empty()` | Byte count or Boolean |
| `ctx.write(data)`, `ctx.clear()` | True if the host replaced or cleared the context |
| `ctx.has_secret(key)` | True if the secret exists |
| `ctx.get_secret(key)`, `ctx.get_secret_len(key)` | Secret bytes, byte count or `None` |
| `ctx.set_secret(key, data)` | True if the host stored the value |
| `ctx.remove_secret(key)` | True if the host removed the value |
| `ctx.list_secrets(prefix)` | Encoded keys with the specified prefix |
| `ctx.get_contract_state(id)` | Local state for a raw 32-byte contract ID or `None` |
| `ctx.create_delegate(code, params, cipher, nonce)` | Child instance ID followed by its code hash, 32 bytes each |

The node supplies the origin. A delegate caller replaces the web app
origin. Do not treat an empty origin as proof of ownership. Context is
temporary. Use secrets for persistent values.

Keep secrets out of logs. The delegate reserves space for the result.
It requests random bytes in blocks of up to 64 KiB to limit temporary
storage. The result must fit a WASM32 allocation and the available
guest memory. Leave room for copies when you return a large message.
Contracts have separate [diagnostic imports](contract-host.md).
Never use clock or random output to determine replicated state.

With static or embedded, a write, clear, set or remove call with no
assignment stops processing if it returns false. Assign the Boolean to
handle failure yourself. Invalid ID lengths and failed child creation
still cause a delegate error.

Check `get_contract_state`, `get_secret` and `get_secret_len` with
`is None` or `is not None`. An empty value is `b""` with length zero.
The node can also return `None` for a failed read. The synchronous
`get_contract_state` method reads only the local store. To request a
state from the network on a miss, use the four-argument hook.

```python
def process(data, key, ctx, event):
    if event == b"get":
        if ctx.succeeded():
            return data
        return b"missing"
    if event != b"application":
        return None
    state = ctx.get_contract_state(key)
    if state is None:
        ctx.get_contract(key)
        return None
    return state
```

With static or embedded, use the check in an early return. A missing
value used as bytes or an integer still stops processing. With PocketPy,
returning `None` from a four-argument hook sends no extra reply.

Use `ctx.read_prefix(n)` to read a header on any Python backend.
Supply a nonnegative integer. The delegate asks the node for at most
that many bytes. It caps the buffer at the Rust context limit of 409600
bytes. A short read returns only the available bytes. A read error
returns empty bytes, as in Rust when `read_into` returns zero.

With PocketPy, `n = ctx.read_into(buffer)` fills a list of byte values.
The method reads up to the list length and returns the count. It uses
a temporary prefix and leaves the rest of the list unchanged. Static
and embedded delegates have no mutable list arguments.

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

## Process node events

Use four arguments to receive events on any Python backend.
Existing hooks with fewer arguments still receive only application data.
The fourth argument is an event name in bytes. Use the event name to
select the handler before you read the data.

This example requests the state of a public contract. Register it with
the 32-byte instance ID as its parameters. The node calls the hook
again with the result.

```python
def process(data, params, ctx, event):
    if event == b"application":
        ctx.get_contract(params)
        return None
    if event == b"get":
        if ctx.succeeded():
            return data
        return b"missing"
    return None
```

A byte return value adds a processed application message to the batch.
Use `return None` to finish without adding another message. The node
receives the batch after the hook returns. It determines which messages
reach the application. A delegate that sends a message to another
delegate must arrange its own reply path.

| Event | Contents of `data` |
| --- | --- |
| `b"application"` | Message from a client |
| `b"delegate"` | Message from another delegate |
| `b"user"` | Answer to a prompt |
| `b"get"` | Contract state, or empty bytes when unavailable |
| `b"put"`, `b"update"`, `b"subscribe"`, `b"unsubscribe"` | Empty bytes on success or UTF-8 error text |
| `b"notification"` | New contract state |
| `b"installed"`, `b"node_started"` | Empty bytes |
| `b"wakeup"` | The declared tag in bytes |

Read event details with these methods.

- `ctx.contract_id()` returns the contract ID for a contract event.
  Otherwise it returns empty bytes. Use `ctx.succeeded()` to distinguish
  an empty state from a failed GET and to check operation results.
- `ctx.caller_key()` returns the calling delegate's instance ID and code
  hash as 64 bytes. It returns empty bytes without a delegate origin.
  Check this identity before you act on a delegate message.
- `ctx.request_id()` returns a user response ID or -1.
- `ctx.down_since_ms()` returns the last known running time in milliseconds
  since the Unix epoch. It returns -1 if the time is absent or larger
  than the maximum signed 64-bit integer.
- `ctx.down_since_bytes()` returns all eight little-endian bytes of the
  unsigned time. It returns empty bytes if the time is absent. Older
  compilers skipped the event for times above the signed limit.
- `ctx.event_context()` returns the event's context or empty bytes.
  The node can replace this field. Do not use it as an identity.
- `ctx.event_processed()` reads the flag from an application message
  or a delegate message. It returns `False` for other events.
- `ctx.sender_key()` and `ctx.target_key()` read the 64-byte sender and
  target fields on a delegate message. They return empty bytes for other
  events. For authorization, use the origin from `ctx.caller_key()`.
  The fields in the message alone do not prove the sender's identity.

## Send a context with an application reply

Set the context of each reply separately. All three Python backends
accept a second positional argument or `context=`. Use bytes for both
the payload and the context. The context must contain fewer than 409600
bytes. The delegate rejects a larger context before it constructs the
message.

```python
def process(data, params, ctx, event):
    if event != b"application":
        return None
    original = ctx.event_context()
    if ctx.event_processed():
        return None
    ctx.reply(b"first", context=original)
    ctx.reply(b"second", b"second-id")
    return None
```

Application replies default to `processed=True`. Simple hooks with
one, two or three arguments keep the incoming application context in
the reply. In a four-argument hook, a byte return and a one-argument
`reply` both use an empty context. A reply context
does not change the delegate's working context. Core can replace context
when it routes the batch. The compiled guest tests check the messages
before Core processes them.

## Send requests

Use the following calls as statements. Supply raw bytes for IDs and data.
An incorrect ID length causes a delegate error.

| Statement | Effect |
| --- | --- |
| `ctx.reply(data, context)` | Add an application reply with optional context |
| `ctx.context_updated(data)` | Emit a context update |
| `ctx.send_delegate(key, data)` | Send to a 64-byte delegate key |
| `ctx.ask(12, b"Choose", b"yes", b"no")` | Request input with a 32-bit unsigned ID, UTF-8 prompt and optional answers |
| `ctx.ask_json(7, data, b"yes")` | Request input with a JSON value and optional answers |
| `ctx.get_contract(id)` | Request state through the node |
| `ctx.put_contract(code, params, state)` | Publish a contract |
| `ctx.update_contract(id, state)` | Send a complete state |
| `ctx.delta_contract(id, delta)` | Send a delta |
| `ctx.update_related(id, other, state)` | Supply a dependency's state to the contract |
| `ctx.delta_related(id, other, delta)` | Supply a dependency's delta to the contract |
| `ctx.subscribe(id)` | Request contract notifications |
| `ctx.unsubscribe(id)` | Request removal of an existing subscription |

You can supply `context=` and `processed=` on each reply, delegate
message and contract request. The context defaults to empty bytes.
Supply fewer than 409600 bytes. The flag must be a Boolean. Keep the
default `False` on new requests. A node can skip dispatch if the flag
is `True`. The node sets the sender key when it forwards a message.
Prompts and context updates do not have these fields.

```python
def process(data, params, ctx, event):
    if event == b"application":
        ctx.get_contract(params, context=b"read")
        ctx.subscribe(params, context=b"watch", processed=False)
    return None
```

Use a fourth positional argument on `put_contract` to supply a dictionary
literal such as `{other: data, missing: None}`. The two update methods
accept a final delta argument after the state. Check node permissions
before use. Keep the list of contracts and delegates that your code can
access under your control.

## Request background events

The following decorator adds a Freenet manifest to the compiled module.
The node must support background events and the user must grant access.

```python
@background(installed=True, node_started=True, wakeups={"refresh": 120})
def process(data, params, ctx, event):
    if event == b"wakeup":
        ctx.get_contract(params)
        return None
    if event == b"get":
        if ctx.succeeded():
            ctx.set_secret(b"cached", data)
            return None
        return None
    return None
```

Omit options that you do not need. Use up to four distinct wakeup tags.
Start each tag with an ASCII letter and use only letters, digits and
underscores. The maximum length is 64 bytes. Set each interval to an
integer from 60 through 604800 seconds. Avoid reading prior context for
background events. It can belong to a different conversation.

## Node compatibility

Use a disposable loopback network to test callbacks. In Core 1.0.1
local-only mode the test received no GET callback or delegate delivery.
Core 1.0.1 and 1.0.2 reject delegate unsubscribe requests. See
[Core issue 5600](https://github.com/freenet/freenet-core/issues/5600).
The client can still unsubscribe from its own subscriptions.

For a network-mode test, set `FREENET_TEST_URL` to the WebSocket URL
of a disposable node in an isolated loopback network. Run
`python -m tests.live_delegate_events`. This test publishes contracts,
updates their state and registers and removes test delegates.

## Reject a message

Import `DelegateDeser` for invalid input data and `DelegateError` for
other failures. Supply a public reason. Do not include secrets.

```python
from freenet.guest import DelegateDeser, DelegateError


def process(data, params):
    if len(data) == 0:
        raise DelegateDeser("Missing profile")
    if data == b"blocked":
        raise DelegateError("Permission denied")
    return data
```

PocketPy accepts a computed string. Static and embedded delegates accept
a string literal or an expression that returns UTF-8 bytes. Invalid UTF-8
and unexpected exceptions produce the generic error. Rejection discards
pending replies. It cannot undo host calls that already finished.

## Send a structured prompt

Use `ctx.ask_json` in a four-argument delegate on any Python backend.
Pass an unsigned 32-bit request ID, UTF-8 bytes for one JSON value
and zero or more possible answers as raw bytes.

```python
def process(data, params, ctx, event):
    if event == b"application":
        ctx.ask_json(7, b'{"title":"Approve","amount":42}', b"yes", b"no")
        return None
    if event == b"user":
        number = ctx.request_id()
        if number == 7:
            return data
        return None
    return None
```

The delegate parses objects, arrays, numbers, strings, booleans and
`null` with Rust's `serde_json`. The client can read the resulting value
with `json.loads(prompt.message)`. Spacing and key order can change.
Use `ctx.ask` to send plain text, including text that looks like JSON.

Invalid UTF-8, malformed JSON or an ID outside the allowed range causes
the call to fail. PocketPy can catch the host call's `RuntimeError`.
An unhandled error rejects the batch. Core controls prompt delivery.

## Read secret keys

Use the helpers in `freenet.guest` in PocketPy or on the client.
The key order and empty keys stay intact. Like the Rust decoder, the
decoder ignores a partial last key or length. Static and embedded
delegates can forward the encoded bytes to the client.

```python
from freenet.guest import decode_secret_key_list, encode_secret_key_list


def process(prefix, params, ctx):
    keys = decode_secret_key_list(ctx.list_secrets(prefix))
    selected = []
    for key in keys:
        if key != params:
            selected.append(key)
    return encode_secret_key_list(selected)
```

## Handle delegate creation errors

Use `status, key = ctx.try_create_delegate(code, params, cipher, nonce)`
on any Python backend. On success, the status is zero and the key
contains the 32-byte instance ID and 32-byte code hash. On failure,
the status is the signed host code and the key is empty. Check the
status before using the key.

This example takes trusted child WASM from registration parameters.
Restrict who can call the delegate before you enable child creation.

```python
from freenet.guest import SUCCESS, ERR_DEPTH_EXCEEDED


def process(message, code, ctx):
    cipher = ctx.random_bytes(32)
    nonce = ctx.random_bytes(24)
    status, key = ctx.try_create_delegate(code, b"", cipher, nonce)
    if status == SUCCESS:
        return key
    if status == ERR_DEPTH_EXCEEDED:
        return b"depth exceeded"
    return b"creation failed"
```

| Constant in `freenet.guest` | Host value |
| --- | ---: |
| `ERR_DEPTH_EXCEEDED` | -20 |
| `ERR_CREATIONS_EXCEEDED` | -21 |
| `ERR_INVALID_WASM` | -23 |
| `ERR_STORE_FAILED` | -24 |

Other codes pass through unchanged. Supply a 32-byte cipher and a
24-byte nonce. Invalid lengths fail before the host call. The original
`ctx.create_delegate` still returns the key on success. A host failure
now includes the signed code in the delegate error.
