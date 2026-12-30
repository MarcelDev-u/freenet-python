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
value = Profile(bytes(32), 7, [1, 3], None)
assert codec.decode(codec.encode(value)) == value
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
| `T \| None` | `Option<T>` |
| `enum.Enum` | An enum with unit variants in declaration order |
| `Annotated[Base, Variants(A, B)]` | An enum with payload variants in that order |

For payload variants, define each variant as a dataclass that extends
`Base`. A dataclass without fields represents a unit variant. Enum tags
are zero-based indices. Do not use aliases. The map encoder preserves
insertion order. Insert keys in Rust sort order to reproduce the exact
bytes of a `BTreeMap`. Use hashable keys. Python collapses nested
`Optional` annotations, so use a wrapper record for nested options.

## Limits

- Use trusted schema definitions. Python evaluates annotations and runs
  dataclass constructors. The client codec requires Python reflection.
  It cannot run inside a PocketPy contract.
- The defaults are `max_bytes=67108864`, `max_items=1000000` and
  `max_depth=64`. The item budget counts list elements and map entries
  across the whole value. The maximum supported depth is 128.
- The decoder rejects trailing bytes, incomplete values, duplicate map
  keys and invalid tags. Use default Serde field layouts and bincode 1.
  Custom Serde implementations and variable integer encoding require
  a separate codec.

Run `FREENET_TEST_RUST=1 python -m unittest tests.test_serde` to exchange
a record with [the Rust fixture](../tests/schema.rs).
