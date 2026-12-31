# Rust compatibility inventory

These checks target `freenet-stdlib 0.12.4`, bincode 1 and the default
Serde layouts. The compatibility option applies to typed values on
desktop Python and PocketPy. It does not relax native frame validation.

| Input | Default strict mode | `compatibility="rust"` |
| --- | --- | --- |
| Bytes after a typed bincode value | Reject | Read the first value |
| Repeated bincode or JSON map key | Reject | Check each value and keep the last |
| Repeated declared JSON record field | Reject | Reject |
| Repeated unknown JSON record field | Reject | Ignore |
| JSON `-0` as an `I128` value or map key | Reject | Read zero |
| Escapes in integer or Boolean keys, such as `"\u0031"` | Decode, then check the key | Reject |
| Valid number outside the float range in an unknown field | Reject | Ignore |
| Number outside the range of a declared numeric field | Reject | Reject |
| JSON `-0.0` for an integer | Reject | Reject |
| Encode a present unit value as JSON | Reject | Write `null` |

When writing a map, both modes reject distinct keys that produce the
same encoded key. For example, two Python floats can round to the same
`F32` key. Both signs of floating-point zero count as the same key.
When reading a map, both modes reject distinct keys that compare equal
only because of custom equality rules. Rust mode still accepts repeated
wire keys and keeps the last value.

Both modes reject unpaired Unicode surrogate escapes, even in fields
that the schema ignores. Rust can skip these escapes in ignored values.
This difference is intentional. See [JSON validation](json.md#unicode-validation).

Both modes enforce byte, depth and collection limits. The JSON decoder
cannot recover the difference between an absent option and a present
unit from `null`. Use [bincode](bincode.md) if you need that distinction.
JSON float rounding can differ across languages in both modes. See
[exact values and their source](json.md#preserve-exact-values-and-their-source).

## Delegate manifests

CPython 3.10 and 3.11 can reject deeply nested unknown fields that
Rust skips. See [manifest nesting limits](manifest.md#nesting-limits).

## Native frames

Use [decode_request and encode_request](native-requests.md) to read
and rebuild a client frame. The tests compare the rebuilt bytes with
the received bytes. An independent serializer can change map order.
Use [encode_response](native-responses.md) for a successful reply and
[encode_error](errors.md) for a failure.

## Run the regression tests

From the repository root, use a Python environment with the SDK
dependencies installed. The default tests include 256 seeded PUT and
GET pairs. Set `FREENET_HOST_SEED` to an integer to replay a different
sequence. Set `FREENET_TEST_RUST=1` to run the Rust comparisons with Cargo.

```sh
FREENET_TEST_RUST=1 FREENET_HOST_SEED=7685946080881008110 \
  python -m unittest tests.test_native_requests tests.test_native_responses \
  tests.test_serde_compat
```
