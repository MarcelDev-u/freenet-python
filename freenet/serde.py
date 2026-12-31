"""Use Rust bincode 1 with an explicit Python schema."""

from __future__ import annotations

from dataclasses import dataclass, fields, is_dataclass
from enum import Enum
from struct import Struct
import sys
from types import NoneType, UnionType
from typing import (
    Annotated, Any, Generic, Tuple, TypeVar, Union, get_args, get_origin,
    get_type_hints,
)


U8 = Annotated[int, "u8"]
U16 = Annotated[int, "u16"]
U32 = Annotated[int, "u32"]
U64 = Annotated[int, "u64"]
U128 = Annotated[int, "u128"]
I8 = Annotated[int, "i8"]
I16 = Annotated[int, "i16"]
I32 = Annotated[int, "i32"]
I64 = Annotated[int, "i64"]
I128 = Annotated[int, "i128"]
F32 = Annotated[float, "f32"]
F64 = Annotated[float, "f64"]
Char = Annotated[str, "char"]
T = TypeVar("T")


@dataclass(frozen=True)
class Some(Generic[T]):
    """Keep the value of a present Rust option, including None."""

    value: T


Option = Union[Some[T], None]


@dataclass(frozen=True)
class Fixed:
    """Use a fixed array without a length prefix."""

    length: int

    def __post_init__(self):
        if type(self.length) is not int or self.length < 0:
            raise ValueError("Supply a nonnegative array length")


class Variants:
    """List the dataclass variants in Rust declaration order."""

    def __init__(self, *types: type):
        if not types or len(set(types)) != len(types):
            raise ValueError("Supply distinct variants")
        self.types = types


class _Plan:
    def __init__(self, kind: str, data: Any = None):
        self.kind = kind
        self.data = data


def _plan(schema: Any, records: dict[type, _Plan],
          owner: type | None = None) -> _Plan:
    # Python 3.10 can leave a quoted name inside list["Record"].
    if isinstance(schema, str) and owner is not None:
        namespace = vars(sys.modules[owner.__module__])
        schema = owner if schema == owner.__name__ else namespace.get(
            schema, schema)
    origin = get_origin(schema)
    args = get_args(schema)

    def child(t):
        return _plan(t, records, owner)

    if origin is Annotated and len(args) == 2:
        base, tag = args
        if base is int and tag in (
                "u8", "u16", "u32", "u64", "u128",
                "i8", "i16", "i32", "i64", "i128"):
            return _Plan("integer", (int(tag[1:]) // 8, tag[0] == "i"))
        if base is float and tag in ("f32", "f64"):
            return _Plan("float", Struct("<f" if tag == "f32" else "<d"))
        if base is str and tag == "char":
            return _Plan("char")
        if isinstance(tag, Fixed):
            if base is bytes:
                return _Plan("bytes", tag.length)
            if get_origin(base) is list and len(get_args(base)) == 1:
                return _Plan("list", (child(get_args(base)[0]), tag.length))
        if isinstance(tag, Variants):
            if not all(is_dataclass(t) and issubclass(t, base)
                       for t in tag.types):
                raise TypeError("Use dataclass variants of the base class")
            return _Plan("variants", (tag.types, tuple(map(child, tag.types))))
    if schema in (bool, bytes, str, NoneType):
        return _Plan(schema.__name__)
    if origin in (Union, UnionType) and len(args) == 2 and NoneType in args:
        inner = next(t for t in args if t != NoneType)
        if get_origin(inner) is Some:
            return _Plan("wrapped", child(get_args(inner)[0]))
        return _Plan("option", child(inner))
    if origin is list and len(args) == 1:
        return _Plan("list", (child(args[0]), None))
    if origin is dict and len(args) == 2:
        return _Plan("map", (child(args[0]), child(args[1])))
    if origin is tuple and schema is not Tuple and Ellipsis not in args:
        # Python 3.10 represents typing.Tuple[()] with one empty argument.
        if args == ((),):
            return _Plan("tuple", ())
        return _Plan("tuple", tuple(map(child, args)))
    if isinstance(schema, type) and issubclass(schema, Enum):
        values = tuple(schema.__members__.values())
        if not values or len(set(map(id, values))) != len(values):
            raise TypeError("Use distinct enum members")
        return _Plan("enum", (schema, values))
    if isinstance(schema, type) and is_dataclass(schema):
        if schema in records:
            return records[schema]
        plan = records[schema] = _Plan("record")
        owner = schema
        hints = get_type_hints(schema, include_extras=True)
        if not all(f.init for f in fields(schema)):
            raise TypeError("All dataclass fields must use init=True")
        plan.data = (schema, [(f.name, child(hints[f.name]))
                              for f in fields(schema)])
        return plan
    raise TypeError(f"Unsupported schema {schema!r}. Specify numeric widths.")


def _track_key(plan: _Plan) -> bool:
    return plan.kind not in ("integer", "str", "char", "bytes", "bool")


def _variant_index(choices, value) -> int:
    # Custom equality can treat distinct variants as equal.
    for index, choice in enumerate(choices):
        if choice is value:
            return index
    raise ValueError("Unknown bincode variant")


class _Budget:
    def __init__(self, items: int):
        self.remaining = items
        self.key_parts: list[bytes] | None = None

    def capture(self, raw: bytes, floating: bool) -> None:
        # Compare both signs of zero as one key. Keep the wire bytes intact.
        if floating and raw in (b"\0" * 3 + b"\x80", b"\0" * 7 + b"\x80"):
            raw = bytes(len(raw))
        assert self.key_parts is not None
        self.key_parts.append(raw)

    def finish_key(self, parent: list[bytes] | None) -> bytes:
        # A map inside a key must contribute to that key's bytes.
        assert self.key_parts is not None
        raw = b"".join(self.key_parts)
        self.key_parts = parent
        if parent is not None:
            parent.append(raw)
        return raw

    def reserve(self, count: int) -> None:
        if count > self.remaining:
            raise ValueError("Bincode item limit exceeded")
        self.remaining -= count


class _Writer(_Budget):
    def __init__(self, limit: int, items: int):
        super().__init__(items)
        self.limit = limit
        self.data = bytearray()

    def add(self, data: bytes, floating: bool = False) -> None:
        if len(data) > self.limit - len(self.data):
            raise ValueError("Bincode byte limit exceeded")
        self.data.extend(data)
        if self.key_parts is not None:
            self.capture(data, floating)

    def length(self, count: int, fixed: int | None = None) -> None:
        if fixed is None:
            self.add(count.to_bytes(8, "little"))
        elif count != fixed:
            raise ValueError("Incorrect array length")

    def write(self, plan: _Plan, value: Any, depth: int) -> None:
        if depth <= 0:
            raise ValueError("Bincode depth limit exceeded")
        kind, data = plan.kind, plan.data

        def expect(cls):
            if type(value) is not cls:
                raise TypeError(f"Expected {cls.__name__} for {kind}")

        def child(item, obj):
            self.write(item, obj, depth - 1)

        if kind == "integer":
            expect(int)
            width, signed = data
            self.add(value.to_bytes(width, "little", signed=signed))
        elif kind == "float":
            expect(float)
            self.add(data.pack(value), floating=True)
        elif kind == "bool":
            expect(bool)
            self.add(bytes([value]))
        elif kind == "NoneType":
            expect(NoneType)
        elif kind in ("option", "wrapped"):
            self.add(bytes([value is not None]))
            if value is not None:
                if kind == "wrapped":
                    expect(Some)
                    value = value.value
                child(data, value)
        elif kind == "char":
            expect(str)
            if len(value) != 1:
                raise ValueError("Supply one Unicode character")
            self.add(value.encode())
        elif kind in ("bytes", "str"):
            expect(bytes if kind == "bytes" else str)
            raw = value if kind == "bytes" else value.encode()
            self.length(len(raw), data)
            self.add(raw)
        elif kind == "list":
            expect(list)
            item, fixed = data
            self.reserve(len(value))
            self.length(len(value), fixed)
            for obj in value:
                child(item, obj)
        elif kind == "map":
            expect(dict)
            self.reserve(len(value))
            self.length(len(value))
            parent = self.key_parts
            check = _track_key(data[0])
            seen: set[bytes] = set()
            for key, obj in value.items():
                if check:
                    self.key_parts = []
                child(data[0], key)
                if check:
                    raw_key = self.finish_key(parent)
                    if raw_key in seen:
                        raise ValueError("Duplicate encoded bincode key")
                    seen.add(raw_key)
                child(data[1], obj)
        elif kind == "tuple":
            expect(tuple)
            for item, obj in zip(data, value, strict=True):
                child(item, obj)
        elif kind == "enum":
            expect(data[0])
            self.add(_variant_index(data[1], value).to_bytes(4, "little"))
        elif kind == "variants":
            index = _variant_index(data[0], type(value))
            self.add(index.to_bytes(4, "little"))
            child(data[1][index], value)
        else:
            expect(data[0])
            for name, item in data[1]:
                child(item, getattr(value, name))


class _Reader(_Budget):
    def __init__(self, data: bytes, items: int, rust: bool):
        self.rust = rust
        super().__init__(items)
        self.data = data
        self.pos = 0

    def take(self, n: int, floating: bool = False) -> bytes:
        if n > len(self.data) - self.pos:
            raise ValueError("Incomplete bincode value")
        self.pos += n
        raw = self.data[self.pos - n:self.pos]
        if self.key_parts is not None:
            self.capture(raw, floating)
        return raw

    def number(self, width: int = 8, signed: bool = False) -> int:
        return int.from_bytes(self.take(width), "little", signed=signed)

    def read(self, plan: _Plan, depth: int) -> Any:
        if depth <= 0:
            raise ValueError("Bincode depth limit exceeded")
        kind, data = plan.kind, plan.data

        def child(item):
            return self.read(item, depth - 1)

        if kind == "integer":
            return self.number(*data)
        if kind == "float":
            return data.unpack(self.take(data.size, floating=True))[0]
        if kind == "NoneType":
            return None
        if kind in ("bool", "option", "wrapped"):
            tag = self.number(1)
            if tag > 1:
                raise ValueError(f"Invalid {kind} tag")
            if kind == "bool":
                return bool(tag)
            if not tag:
                return None
            value = child(data)
            return Some(value) if kind == "wrapped" else value
        if kind == "char":
            lead = self.take(1)
            n = sum(lead[0] >= mark for mark in (0xc0, 0xe0, 0xf0))
            return (lead + self.take(n)).decode()
        if kind in ("bytes", "str"):
            raw = self.take(self.number() if data is None else data)
            return raw if kind == "bytes" else raw.decode()
        if kind == "list":
            item, fixed = data
            count = self.number() if fixed is None else fixed
            self.reserve(count)
            return [child(item) for _ in range(count)]
        if kind == "map":
            length = self.number()
            self.reserve(length)
            result = {}
            parent = self.key_parts
            check = _track_key(data[0])
            keys: dict[bytes, Any] = {}
            for _ in range(length):
                if check:
                    self.key_parts = []
                key = child(data[0])
                if check:
                    raw_key = self.finish_key(parent)
                    if raw_key in keys:
                        if not self.rust:
                            raise ValueError("Duplicate encoded bincode key")
                        key = keys[raw_key]
                    else:
                        if key in result:
                            raise ValueError("Map keys compare equal")
                        keys[raw_key] = key
                if not self.rust and key in result:
                    raise ValueError("Duplicate map key")
                result[key] = child(data[1])
            return result
        if kind == "tuple":
            return tuple(map(child, data))
        if kind in ("enum", "variants"):
            index = self.number(4)
            if index >= len(data[1]):
                raise ValueError("Invalid enum tag")
            entry = data[1][index]
            return entry if kind == "enum" else child(entry)
        return data[0](**{name: child(item) for name, item in data[1]})


class BincodeEncoder(Generic[T]):
    """Encode and decode one complete value with a trusted schema."""

    def __init__(self, schema: type[T], *, max_bytes: int = 64 * 1024**2,
                 max_items: int = 1_000_000, max_depth: int = 64,
                 compatibility: str = "strict"):
        if not all(type(n) is int and n >= 0
                   for n in (max_bytes, max_items, max_depth)):
            raise ValueError("Use nonnegative integer limits")
        if not 1 <= max_depth <= 128:
            raise ValueError("Supply a depth from 1 to 128")
        if compatibility not in ("strict", "rust"):
            raise ValueError("Use strict or rust compatibility")
        self._rust = compatibility == "rust"
        self._schema = _plan(schema, {})
        self._bytes = max_bytes
        self._items = max_items
        self._depth = max_depth

    def encode(self, value: T) -> bytes:
        writer = _Writer(self._bytes, self._items)
        writer.write(self._schema, value, self._depth)
        return bytes(writer.data)

    def decode(self, data: bytes) -> T:
        if not isinstance(data, bytes):
            raise TypeError("Supply bytes")
        if len(data) > self._bytes:
            raise ValueError("Bincode byte limit exceeded")
        reader = _Reader(data, self._items, self._rust)
        value = reader.read(self._schema, self._depth)
        if not self._rust and reader.pos != len(data):
            raise ValueError("Unexpected trailing bytes")
        return value


def positional(record: type[T]) -> type[T]:
    """Use Rust positional fields for a JSON record or enum payload."""
    setattr(record, "@sdk.positional", True)
    return record


def _json_plan(plan: _Plan):
    kind, data = plan.kind, plan.data
    if kind == "record":
        return kind, data[1], data[0], lambda obj: data[0](**obj)
    if kind == "integer":
        return ("int", *data)
    if kind == "float":
        return kind, data.size
    if kind == "NoneType":
        return ("unit",)
    if kind in ("list", "map"):
        return (kind, *data)
    if kind == "enum":
        return kind, data[0].__members__.items()
    if kind == "variants":
        return kind, data[1]
    return kind, data


def _json_int_key(value, write):
    if write:
        return str(value)
    number = int(value)
    if str(number) != value:
        raise ValueError("Invalid JSON integer key")
    return number


def _json_int(value, size, signed):
    if type(value) is not int:
        raise ValueError("Expected a JSON integer")
    try:
        value.to_bytes(size, "little", signed=signed)
    except OverflowError as exc:
        raise ValueError("Integer out of range") from exc
    return value


def _json_float(value, size, write):
    import math
    if type(value) is not float and (write or type(value) is not int):
        raise ValueError("Expected a JSON number")
    fmt = Struct("<f" if size == 4 else "<d")
    try:
        value = fmt.unpack(fmt.pack(float(value)))[0]
    except OverflowError as exc:
        raise ValueError("Float out of range") from exc
    if not math.isfinite(value):
        raise ValueError("Float out of range")
    return value


def _escaped_keys(data: bytes):
    """Report key escapes in the order that json.loads closes objects."""
    import re
    stack: list[bool] = []
    quoted = escaped = False
    for match in re.finditer(rb'\\.|["{}:]', data):
        token = match[0]
        if token == b'"':
            quoted = not quoted
            if quoted:
                escaped = False
        elif quoted:
            if token.startswith(b"\\"):
                escaped = True
        elif token == b"{":
            stack.append(False)
        elif token == b"}":
            yield stack.pop()
        elif token == b":" and escaped:
            stack[-1] = True


def _token(token: str, rust=False) -> Any:
    if token == "-0":
        from ._json_codec import NegativeZero
        return NegativeZero
    if len(token) > 40:
        if rust:
            return float(token)
        from .api import _finite_float
        return _finite_float(token)
    return int(token)


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate JSON key")
    return result


class JsonEncoder(Generic[T]):
    """Use the field names and types of a Rust JSON record."""

    def __init__(self, schema: type[T], *, max_bytes: int = 64 * 1024**2,
                 max_items: int = 1_000_000, max_depth: int = 64,
                 compatibility: str = "strict"):
        self._spec = BincodeEncoder(schema, max_bytes=max_bytes,
                                    max_items=max_items, max_depth=max_depth,
                                    compatibility=compatibility)

    def encode(self, value: T) -> bytes:
        from .api import _encode_json
        from ._json_codec import Transfer
        spec = self._spec
        transfer = Transfer(True, spec._items, spec._rust)
        tree = transfer.visit(spec._schema, value, spec._depth)
        data = _encode_json(tree)
        if len(data) > spec._bytes:
            raise ValueError("JSON byte limit exceeded")
        return data

    def decode(self, data: bytes) -> T:
        from .api import _decode_json
        from ._json_codec import Transfer, map_or_record
        spec = self._spec
        if not isinstance(data, bytes):
            raise TypeError("Supply bytes")
        if len(data) > spec._bytes:
            raise ValueError("JSON byte limit exceeded")
        try:
            if spec._rust:
                # The schema checks the range of each declared number.
                flags = _escaped_keys(data) if b"\\u" in data else None

                def hook(pairs):
                    escaped = flags is not None and next(flags)
                    return map_or_record(pairs, escaped)

                tree = _decode_json(data, object_pairs_hook=hook,
                                    parse_int=lambda s: _token(s, True),
                                    parse_float=float)
            else:
                tree = _decode_json(data, object_pairs_hook=_unique,
                                    parse_int=_token)
        except RecursionError as exc:
            raise ValueError("JSON nesting limit exceeded") from exc
        transfer = Transfer(False, spec._items, spec._rust)
        return transfer.visit(spec._schema, tree, spec._depth)
