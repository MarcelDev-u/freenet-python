"""Use the schema that the compiler supplies to PocketPy."""

from long_v1 import long


U8 = ("int", 1, False)
U16 = ("int", 2, False)
U32 = ("int", 4, False)
U64 = ("int", 8, False)
U128 = ("int", 16, False)
I8 = ("int", 1, True)
I16 = ("int", 2, True)
I32 = ("int", 4, True)
I64 = ("int", 8, True)
I128 = ("int", 16, True)
F32 = ("float", 4)
F64 = ("float", 8)
Char = ("char",)
Fixed = Variants = None
Option = None


class Some:
    def __init__(self, value):
        self.value = value

    def __eq__(self, other):
        return type(other) is Some and self.value == other.value

    def __ne__(self, other):
        return not self == other

    def __hash__(self):
        return hash(self.value)


def _check(condition):
    if not condition:
        raise ValueError("Invalid bincode value or limit")


def _long_hash(value):
    # A small long and the equivalent int must have the same hash.
    text = str(value)[:-1]
    if len(text) <= 20:
        try:
            number = int(text)
            if str(number) == text:
                return hash(number)
        except ValueError:
            pass
    return hash(text)


# PocketPy long values need a hash for JSON and bincode map keys.
long.__hash__ = _long_hash


def _number(raw, signed):
    negative = signed and raw[-1] >= 128
    sign = 255 if negative else 0
    size = len(raw)
    while size > 1 and raw[size - 1] == sign:
        size -= 1
    n = 0
    wide = size > 8 or (size == 8 and (raw[7] ^ sign) >= 128)
    if wide:
        n = long(0)
    for i in range(size - 1, -1, -1):
        n = n * 256 + (raw[i] ^ sign)
    return -n - 1 if negative else n


def _integer(value, width, signed):
    wide = type(value) is not int
    if wide:
        _check(type(value) is long)
    negative = value < 0
    _check(signed or not negative)
    if negative:
        value = -(value + 1)
    result = []
    for i in range(width):
        digit = value % 256
        result.append(255 - digit if negative else digit)
        value = value // 256
    _check(value == 0 and (not signed or digit < 128))
    return bytes(result)


def _plan(schema):
    if type(schema) is tuple:
        if schema[0] == "variants":
            # Two names can refer to the same class after import.
            choices = schema[1]
            if len(set(choices)) != len(choices):
                raise ValueError("Supply distinct variants")
        return schema
    if schema is bytes:
        return ("bytes", None)
    if schema is str:
        return ("str", None)
    if schema is bool:
        return ("bool",)
    if schema is type(None):
        return ("unit",)
    return schema._sdk_schema


class _Buffer:
    def __init__(self, codec, data):
        self.data = data
        self.pos = 0
        self.rust = codec.rust
        self.items = codec.max_items
        self.limit = codec.max_bytes
        self.parts = []
        self.key_parts = None

    def capture(self, raw, floating):
        if floating and raw[-1] == 128:
            if raw[:-1] == bytes([0] * (len(raw) - 1)):
                raw = bytes([0] * len(raw))
        self.key_parts.append(raw)

    def take(self, n, floating=False):
        _check(0 <= n <= len(self.data) - self.pos)
        start = self.pos
        self.pos += n
        raw = self.data[start:self.pos]
        if self.key_parts is not None:
            self.capture(raw, floating)
        return raw

    def emit(self, raw, floating=False):
        _check(len(raw) <= self.limit)
        self.limit -= len(raw)
        self.parts.append(raw)
        if self.key_parts is not None:
            self.capture(raw, floating)

    def number(self, width, value):
        if self.data is None:
            self.emit(_integer(value, width, False))
            return value
        raw = self.take(width)
        if width == 8:
            _check(raw[4:] == b"\0\0\0\0")
        return _number(raw, False)

    def transfer(self, schema, value, depth):
        _check(depth > 0)
        plan = _plan(schema)
        kind = plan[0]
        write = self.data is None
        if kind == "unit":
            _check(value is None)
            return None
        if kind == "int":
            if write:
                self.emit(_integer(value, plan[1], plan[2]))
                return value
            return _number(self.take(plan[1]), plan[2])
        if kind == "float":
            from _sdk_bincode import convert
            if write:
                _check(type(value) is float)
                self.emit(convert(value, plan[1]), True)
                return value
            return convert(self.take(plan[1], True), plan[1])
        if kind in ("bool", "option", "wrapped"):
            if kind == "option":
                _check(plan[1] is not type(None))
            if kind == "bool":
                _check(not write or type(value) is bool)
                bit = 1 if value else 0
            else:
                bit = 0 if value is None else 1
            tag = self.number(1, bit)
            _check(tag <= 1)
            if kind == "bool":
                return tag == 1
            if not tag:
                return None
            if write and kind == "wrapped":
                _check(type(value) is Some)
                value = value.value
            item = self.transfer(plan[1], value, depth - 1)
            return Some(item) if not write and kind == "wrapped" else item
        if kind in ("bytes", "str", "char"):
            if write:
                _check(type(value) is (bytes if kind == "bytes" else str))
                raw = value if kind == "bytes" else value.encode()
                if kind == "char":
                    _check(len(value) == 1)
                elif plan[1] is None:
                    self.number(8, len(raw))
                else:
                    _check(len(raw) == plan[1])
                self.emit(raw)
                return value
            if kind == "char":
                raw = self.take(1)
                for mark in (192, 224, 240):
                    if raw[0] >= mark:
                        raw += self.take(1)
            else:
                n = plan[1] if plan[1] is not None else self.number(8, 0)
                raw = self.take(n)
            if kind == "bytes":
                return raw
            from _sdk_bincode import text
            return text(raw)
        if kind in ("enum", "variants"):
            choices = plan[1]
            tag = 0
            if write:
                member = value if kind == "enum" else type(value)
                while tag < len(choices) and choices[tag] is not member:
                    tag += 1
                _check(tag < len(choices))
            tag = self.number(4, tag)
            _check(tag < len(choices))
            if kind == "enum":
                return choices[tag]
            return self.transfer(choices[tag], value, depth - 1)
        if kind == "record":
            _check(not write or type(value) is schema)
            fields = []
            for name, child in plan[1]:
                item = getattr(value, name) if write else None
                fields.append(self.transfer(child, item, depth - 1))
            return value if write else schema(*fields)
        if kind == "tuple":
            if write:
                _check(type(value) is tuple and len(value) == len(plan[1]))
            fields = []
            for i, child in enumerate(plan[1]):
                item = value[i] if write else None
                fields.append(self.transfer(child, item, depth - 1))
            return tuple(fields)
        if write:
            _check(type(value) is (dict if kind == "map" else list))
        if kind == "list" and plan[2] is not None:
            count = plan[2]
            _check(not write or len(value) == count)
        else:
            count = self.number(8, len(value) if write else 0)
        _check(count <= self.items)
        self.items -= count
        if kind == "map":
            parent = self.key_parts
            tag = _plan(plan[1])[0]
            check = tag not in ("int", "str", "char", "bytes", "bool")
            seen = {}
            result = {}
            entries = value.items() if write else range(count)
            for entry in entries:
                if check:
                    self.key_parts = []
                key = self.transfer(plan[1], entry[0] if write else None,
                                    depth - 1)
                if check:
                    raw_key = _join(self.key_parts)
                    self.key_parts = parent
                    if parent is not None:
                        parent.append(raw_key)
                    if raw_key in seen:
                        _check(self.rust and not write)
                        key = seen[raw_key]
                    else:
                        _check(key not in result)
                        seen[raw_key] = key
                if write:
                    self.transfer(plan[2], entry[1], depth - 1)
                else:
                    _check(self.rust or key not in result)
                    result[key] = self.transfer(plan[2], None, depth - 1)
            return value if write else result
        if write:
            for item in value:
                self.transfer(plan[1], item, depth - 1)
            return value
        return [self.transfer(plan[1], None, depth - 1) for i in range(count)]


class BincodeEncoder:
    def __init__(self, schema, max_bytes=67108864, max_items=1000000,
                 max_depth=64, compatibility="strict"):
        for limit in (max_bytes, max_items, max_depth):
            _check(type(limit) is int and limit >= 0)
        _check(1 <= max_depth <= 128)
        _check(compatibility in ("strict", "rust"))
        self.rust = compatibility == "rust"
        self.schema = schema
        self.max_depth = max_depth
        self.max_bytes = max_bytes
        self.max_items = max_items

    def decode(self, data):
        _check(type(data) is bytes and len(data) <= self.max_bytes)
        reader = _Buffer(self, data)
        result = reader.transfer(self.schema, None, self.max_depth)
        _check(self.rust or reader.pos == len(data))
        return result

    def encode(self, value):
        writer = _Buffer(self, None)
        writer.transfer(self.schema, value, self.max_depth)
        return _join(writer.parts)


def _join(parts):
    while len(parts) > 1:
        next_parts = []
        for i in range(0, len(parts), 2):
            block = parts[i]
            if i + 1 < len(parts):
                block += parts[i + 1]
            next_parts.append(block)
        parts = next_parts
    return parts[0] if parts else b""


def positional(record):
    """Use Rust positional fields for a JSON record or enum payload."""
    setattr(record, "@sdk.positional", True)
    return record


def _json_plan(schema):
    plan = _plan(schema)
    if plan[0] == "enum":
        return "enum", zip(plan[2], plan[1])
    if plan[0] == "record":
        fields = plan[1]
        aliases = plan[2]
        if aliases and not getattr(schema, "@sdk.positional", False):
            fields = [(aliases.get(k, k), t) for k, t in fields]
            attrs = {v: k for k, v in aliases.items()}
        else:
            attrs = {}

        def record(items):
            return schema(*[items[k] for k, spec in fields])
        return ("record", fields, schema, record, attrs)
    return plan


def _json_int_key(value, write):
    from freenet._guest_json import dump
    from _sdk_bincode import atom
    if write:
        return dump(value)
    signed = value.startswith("-")
    number = _number(atom(value.encode(), 3 if signed else 2), signed)
    _check(dump(number) == value)
    return number


def _json_int(value, size, signed):
    _integer(value, size, signed)
    return value


def _json_float(value, size, write):
    from _sdk_bincode import atom, convert
    if not write and type(value) is int:
        value = float(value)
    if not write and type(value) is long:
        value = convert(atom(str(value)[:-1].encode(), 4), 8)
    _check(type(value) is float)
    return convert(convert(value, size), size)


class JsonEncoder(BincodeEncoder):
    def decode(self, data):
        from freenet._json_codec import Transfer
        from freenet._guest_json import Reader
        _check(type(data) is bytes and len(data) <= self.max_bytes)
        reader = Reader(data, self.rust)
        tree = reader.read(128)
        _check(reader.peek() == -1)
        return Transfer(False, self.max_items, self.rust).visit(
            self.schema, tree, self.max_depth)

    def encode(self, value):
        from freenet._json_codec import Transfer
        from freenet._guest_json import dump
        tree = Transfer(True, self.max_items, self.rust).visit(
            self.schema, value, self.max_depth)
        data = dump(tree).encode()
        _check(len(data) <= self.max_bytes)
        return data
