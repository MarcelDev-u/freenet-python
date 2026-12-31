# Exchange typed data with Rust

Use `BincodeEncoder` to encode a complete state, parameter or message
with the same layout as `freenet_stdlib::BincodeEncoder<T>`. The Python
client reads the schema once when you create the codec. The bytes contain
no field names or schema. Both sides must agree on field order and types.

```python
from dataclasses import dataclass
from typing import Annotated

from freenet import BincodeEncoder
from freenet.serde import Fixed, U16, U64


@dataclass
class Profile:
    id: Annotated[bytes, Fixed(32)]
    score: U64
    flags: list[U16]
    alias: str | None


codec = BincodeEncoder(Profile)
```

With a connected client and a matching Rust contract, use
`profile = client.contract(key, codec)` and `await profile.read()`.
The Rust type for the example is the following.

```rust
#[derive(serde::Serialize, serde::Deserialize)]
struct Profile {
    id: [u8; 32],
    score: u64,
    flags: Vec<u16>,
    alias: Option<String>,
}
```

## Select a schema

Import the width annotations from `freenet.serde`. Numbers use fixed
widths and little-endian byte order. Plain `int` and `float` are ambiguous
and cause a schema error.

| Python | Rust |
| --- | --- |
| `U8`, `U16`, `U32`, `U64`, `U128` | Unsigned integers |
| `I8`, `I16`, `I32`, `I64`, `I128` | Signed integers |
| `F32`, `F64` | `f32`, `f64` |
| `str`, `Char`, `bool`, `type(None)` | `String`, `char`, `bool`, `()` |
| `bytes`, `list[T]` | `Vec<u8>`, `Vec<T>` |
| `Annotated[list[T], Fixed(n)]` | `[T; n]` |
| `tuple[T, U]` | `(T, U)` |
| `dict[K, V]` | A map with unique keys |
| `T \| None` | `Option<T>` for a single optional value |
| `Option[T]` | `Option<T>` with an explicit `Some` wrapper |
| `enum.Enum` | An enum with unit variants in declaration order |
| `Annotated[Base, Variants(A, B)]` | An enum with payload variants in that order |

For payload variants, define each variant as a dataclass that extends
`Base`. A dataclass without fields represents a unit variant. Enum tags
are zero-based indices. Do not use aliases. The map encoder preserves
insertion order. Insert keys in Rust sort order to reproduce the exact
bytes of a `BTreeMap`. Use hashable keys.

## Preserve nested options

Use `Option` at each level and wrap each present value in `Some`.
Read its `.value` attribute after you check for `None`. This schema
matches Rust `Option<Option<u8>>` on the desktop and in PocketPy.

```python
from freenet.serde import BincodeEncoder, Option, Some, U8

codec = BincodeEncoder(Option[Option[U8]])
assert codec.encode(None) == bytes([0])
assert codec.encode(Some(None)) == bytes([1, 0])
assert codec.decode(bytes([1, 1, 7])) == Some(Some(7))
```

For Rust `Option<()>`, use `Option[type(None)]` and supply `None` or
`Some(None)`. For a single `U8 | None`, continue to supply an integer
or `None`.

Python reduces `Optional[Optional[U8]]` to `Optional[U8]` before the
desktop codec sees it. The codec cannot recover the missing tag.
The guest compiler rejects this spelling and nested `| None` expressions.
Use the names `Option` and `Optional` without import aliases.
For mypy, put the option in a dataclass field and give the record
class to the codec. A single-field record adds no bytes. Mypy can
reject a generic union alias as a direct constructor argument.

## Share a schema with a contract or delegate

Save the first Python example with `Profile` in `profile_data.py`. Import the same
codec on the client and in the guest. Build this delegate with
`freenet-async build delegate.py --backend pocketpy`.

```python
from profile_data import codec


def process(message):
    profile = codec.decode(message)
    profile.score += 1
    return codec.encode(profile)
```

The compiler reads the annotations without executing the modules.
It supplies field and variant order to the guest. Use the same
`codec.decode(state)` and `codec.encode(value)` in contract hooks.
For the compiled example and Rust comparison, see
[the shared schema](../tests/serde_record.py) and
[the guest tests](../tests/test_guest_serde.py).

- Use plain `@dataclass` with positional fields and no dataclass base.
  Use plain field names without parentheses. The guest reserves the
  name `_sdk_schema` for record metadata.
  Declare each type before you use it. A quoted reference to the same
  record is valid. You can use `from __future__ import annotations`.
  Omit other future imports. Use direct `BincodeEncoder(T)`
  calls and write collection types in the call or field annotation.
- Use public names for `Enum` members. Assign each member separately.
  Define variants in the same
  order on each side. Avoid custom constructors and enum aliases.
- PocketPy uses signed 64-bit integers. For larger magnitudes the guest
  decoder returns a PocketPy `long_v1.long` value to preserve the bits.
  Re-encoding this value is lossless. The guest has different arithmetic
  and literal limits from CPython.
- Select PocketPy for guest codecs. Static and embedded builds do not
  provide this interpreter. Keep individual messages small enough for
  the node's execution and memory limits.

Run the compiled comparison with Cargo, Zig and Node.js installed.

```sh
FREENET_TEST_RUST=1 FREENET_TEST_POCKETPY=1 python -m unittest tests.test_guest_serde
```

## Limits

- Use trusted schema definitions. Python evaluates annotations and runs
  dataclass constructors on the desktop.
- The defaults are `max_bytes=67108864`, `max_items=1000000` and
  `max_depth=64`. The item budget counts list elements and map entries
  across the whole value. The maximum supported depth is 128.
- The default `compatibility="strict"` rejects trailing bytes and
  duplicate map keys.
  Use `BincodeEncoder(U8, compatibility="rust")` to read the first
  value and ignore trailing bytes, as in Rust bincode 1. The input
  byte limit includes those bytes. In Rust mode the last value for
  each map key wins. Each entry counts toward the item limit.
  Both modes reject incomplete values and invalid tags.
- Use default Serde field layouts and bincode 1.
  Custom Serde implementations and variable integer encoding require
  a separate codec.

Run `FREENET_TEST_RUST=1 python -m unittest tests.test_serde` to exchange
a record with [the Rust fixture](../tests/schema.rs).
