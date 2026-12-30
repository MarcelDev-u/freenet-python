# Share JSON records with Rust

Use `JsonEncoder` to check a record on the desktop and in PocketPy.
Use `JSON` for a desktop application that reads untyped JSON values.
Set up the [PocketPy build tools](pocketpy.md) before you compile a guest.

Save the following schema in `reading.py`.

```python
from dataclasses import dataclass
from enum import Enum

from freenet import JsonEncoder
from freenet.serde import I16


class Status(Enum):
    Ready = 1
    Offline = 2


@dataclass
class Reading:
    status: Status
    temperatures: list[I16]
    label: str | None


codec = JsonEncoder(Reading)
```

This schema matches the following Rust types with the default Serde
representation.

```rust
use serde::{Deserialize, Serialize};

#[derive(Serialize, Deserialize)]
enum Status { Ready, Offline }

#[derive(Serialize, Deserialize)]
struct Reading {
    status: Status,
    temperatures: Vec<i16>,
    label: Option<String>,
}
```

Import the codec in your desktop application. Use
`client.contract(key, codec)` to read and update typed records.
You can also use the codec directly.

```python
from reading import codec

value = codec.decode(b'{"status":"Ready","temperatures":[-7,1]}')
assert value.label is None
assert codec.encode(value) == (
    b'{"status":"Ready","temperatures":[-7,1],"label":null}'
)
```

A delegate can use the same schema. Save this code in `delegate.py`
beside `reading.py`. Run `freenet-async build delegate.py --backend pocketpy`.

```python
from reading import codec


def process(message):
    value = codec.decode(message)
    value.label = "measured"
    return codec.encode(value)
```

Use the same methods in your contract hooks. See the [complete shared
record](../tests/json_record.py), [Rust definition](../tests/json_record.rs)
and [compiled checks](../tests/test_json_record.py).

## Select compatible types

Follow the [schema rules](bincode.md) for field types, integer widths,
fixed arrays and guest declarations. JSON has these additional rules.

- A record is an object. Its field names are case-sensitive. Extra
  fields are ignored. Missing optional fields become `None`. Other
  fields are required. Duplicate keys cause an error by default. You can also read a
  record from an array in field order. Include all fields in the array.
  Use `null` for an absent optional field.
- An enum member uses its name. For `Variants`, use an empty record for
  a unit variant or a record with named fields for a struct variant.
  Give each variant a unique class name. JSON uses this name as the tag.
  A struct variant has one outer
  object key, such as `{"Changed":{"data":[0,255]}}`.
- To use a Rust tuple struct or tuple variant, add `@positional` above
  `@dataclass`. With two or more fields the encoder writes an array.
  One field gives the inner value, as for a Rust newtype. A standalone
  record with no fields gives `null`, as for a Rust unit struct. An enum
  variant with no fields keeps its name. Bincode uses the same field
  order with or without the decorator.

  ```python
  from dataclasses import dataclass
  from freenet import JsonEncoder
  from freenet.serde import U8, positional


  @positional
  @dataclass
  class Pair:
      left: U8
      right: U8


  assert JsonEncoder(Pair).encode(Pair(3, 5)) == b"[3,5]"
  ```

- Use string, `Char`, integer, Boolean or enum map keys. For example,
  `JsonEncoder(dict[I16, U8])` reads `{"-1":7}` as `{-1: 7}`. Use
  decimal integers without a plus sign or leading zeros. Use `"true"`
  and `"false"` for Boolean keys. Use the member name for an enum key.
  A hashable newtype can wrap a supported key. Set `__hash__` to return
  the hash of its field. Keep that field constant while it is a key.
  An optional key must have a value.
- Bytes use an array of unsigned integers
  from 0 to 255. Tuples and lists use arrays. The empty Python tuple
  schema `tuple[()]` uses `[]`. Use `type(None)` and the value `None`
  for Rust unit `()`, which uses `null`.
- JSON uses `null` for an absent option and for the unit value.
  By default the encoder rejects `Some(None)` because the decoder cannot recover
  the distinction. Use Bincode to preserve both states.
- Use finite floats and integers in range. A decimal fraction or exponent
  is invalid in an integer field. Floating-point text and rounding can
  differ between Python and Rust. Do not compare encoded floats by bytes.
- Custom Serde attributes, serializers and alternate enum layouts need
  a custom codec. Use the PocketPy backend for these Python record hooks.

The default byte limit is 64 MiB per JSON document. The codec checks
input size before parsing and output size after serialization. The
default schema limits are 64 levels and one million collection items.
The codec checks those limits when it converts the parsed tree. The
parser can allocate the tree before the checks. The guest parser also
limits JSON nesting to 128 levels. Set `max_bytes`, `max_items` and
`max_depth` on the codec to fit your application and WASM memory.


## Preserve exact values and their source

Python and Rust clients can round the same JSON number to different
binary floats. Even with `compatibility="rust"`, a comparison near a
limit can give different results. This matters when clients calculate
a value independently. Nodes that run the same WASM contract use the
parser in that contract.

For a fixed unit, store an integer count of the smallest unit you need.
For example, store PLN 12.30 as 1230 groszy. Specify the currency, scale,
integer range and rounding rule in the schema.

```python
from freenet import JsonEncoder
from freenet.serde import I64

amount = JsonEncoder(I64)
assert amount.encode(1230) == b"1230"
```

For decimal calculations in a Python client, construct `Decimal` from
the original text. Set the precision and rounding rule for the calculation.
To send the result, use a scaled integer or a string with a format that
both sides enforce. For example, require exactly two fractional digits
for PLN. The string codec alone does not enforce that rule.

```python
from decimal import Decimal
from freenet import JsonEncoder

value = Decimal("12.30")
assert JsonEncoder(str).encode(format(value, "f")) == b'"12.30"'
```

If you need to trace a value to its source, keep the original input bytes,
the source ID and the version of the conversion rules. For signed data,
keep the signature and verify it against the original signed bytes.
A rounded value alone cannot show how you got it.


## Migrate data from Rust

The default is `compatibility="strict"`. Set `compatibility="rust"`
on a typed codec to match these Rust behaviors on the desktop
and in PocketPy.

```python
from freenet import JsonEncoder
from freenet.serde import Option, Some, U8

counts = JsonEncoder(dict[str, U8], compatibility="rust")
assert counts.decode(b'{"x":1,"x":2}') == {"x": 2}

choice = JsonEncoder(Option[Option[U8]], compatibility="rust")
assert choice.encode(Some(None)) == b"null"
assert choice.decode(b"null") is None
```

All map entries count toward the item limit. The decoder checks each
value and keeps the last value for a repeated key. Duplicate record
fields still cause an error if the schema declares them. In Rust mode,
the decoder ignores repeated unknown record fields. It also skips valid
numbers such as `1e400` in unknown fields. Invalid JSON syntax still
causes an error. Declared numeric fields retain their range checks.

Rust mode reads `-0` as zero for `I128` values and map keys. The token
`-0.0` is invalid for all integer fields. Write integer and Boolean
map keys without escapes. For example, use `"1"` instead of `"\u0031"`.
String keys and record field names can still use escapes.

JSON cannot distinguish `Some(None)` from `None` on input.
Use bincode if you must keep that distinction.

## Unicode validation

Both Python modes check all strings and keys before they skip unknown
fields. For example, a record with only a declared `value` field rejects
`{"value":7,"extra":"\ud800"}`. The escape needs a second surrogate to
form a Unicode character. A valid pair such as `"\ud83d\ude00"` passes.

Rust can skip an unpaired surrogate inside an ignored value. Python
keeps the same Unicode check across schema versions, including when a
later version starts to read that field.
