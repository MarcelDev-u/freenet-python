"""Check the same JSON values on CPython and PocketPy."""

from freenet.serde import Some, _json_float, _json_int, _json_plan
from freenet.serde import _json_int_key


def _check(ok):
    if not ok:
        raise ValueError("Invalid typed JSON value or limit")


def _key_tag(schema):
    # Check the schema even for an empty map. Only actual keys use depth.
    # Both codecs limit schemas to 128 levels. Stop on recursive newtypes.
    for _ in range(128):
        plan = _json_plan(schema)
        if plan[0] in ("option", "wrapped"):
            schema = plan[1]
        elif plan[0] == "record":
            _check(len(plan[1]) == 1 and getattr(
                plan[2], "@sdk.positional", False))
            schema = plan[1][0][1]
        else:
            _check(plan[0] in ("str", "char", "enum", "int", "bool"))
            return plan[0]
    raise ValueError("Invalid or recursive JSON key schema")


class NegativeZero:
    """Keep the integer token -0 distinct from -0.0 until the type is known."""


class _ObjectPairs:
    def __init__(self, pairs, escaped):
        self.escaped = escaped
        self.pairs = pairs


def map_or_record(pairs, escaped=False):
    # Check each value before a later key can replace it.
    result = dict(pairs)
    if escaped or len(result) != len(pairs):
        return _ObjectPairs(pairs, escaped)
    return result


class Transfer:
    def __init__(self, write, items, rust):
        self.write = write
        self.rust = rust
        self.remaining = items

    def reserve(self, count):
        self.remaining -= count
        _check(self.remaining >= 0)

    def visit(self, schema, value, depth):
        _check(depth > 0)
        plan = _json_plan(schema)
        kind = plan[0]
        write = self.write

        def child(spec, data):
            return self.visit(spec, data, depth - 1)

        if kind in ("option", "wrapped"):
            if value is None:
                return None
            if write and kind == "wrapped":
                _check(type(value) is Some)
                value = value.value
            item = child(plan[1], value)
            _check(item is not None or (self.rust and write))
            if not write and kind == "wrapped":
                return Some(item)
            return item
        if kind == "unit":
            _check(value is None)
            return None
        if kind == "bool":
            _check(type(value) is bool)
            return value
        if not write and value is NegativeZero:
            if kind == "int" and self.rust and plan[1] == 16 and plan[2]:
                return 0
            if kind == "float":
                value = -0.0
        if kind == "int":
            return _json_int(value, plan[1], plan[2])
        if kind == "float":
            return _json_float(value, plan[1], write)
        if kind in ("str", "char"):
            _check(type(value) is str)
            _check(kind == "str" or len(value) == 1)
            return value
        if kind in ("enum", "variants") and type(value) is _ObjectPairs:
            _check(len(value.pairs) == 1)
            value = dict(value.pairs)
        if kind == "enum":
            for name, member in plan[1]:
                if write and member is value:
                    return name
                if not write:
                    if value == name or value == {name: None}:
                        return member
            raise ValueError("Unknown JSON enum member")
        if kind == "variants":
            # JSON uses the class name as the tag. Bincode uses an index.
            tags = {}
            for variant in plan[1]:
                tag = _json_plan(variant)[2].__name__
                if tag in tags:
                    raise ValueError("Duplicate JSON variant name")
                tags[tag] = variant
            for name, variant in tags.items():
                record = _json_plan(variant)
                if write and type(value) is record[2]:
                    if not record[1]:
                        return name
                    return {name: child(variant, value)}
                if not write and not record[1]:
                    if value == name or value == {name: None}:
                        return record[2]()
                if (not write and record[1] and type(value) is dict
                        and len(value) == 1 and name in value):
                    return child(variant, value[name])
            raise ValueError("Unknown JSON variant")
        if kind == "record":
            fields, cls = plan[1], plan[2]
            positional = getattr(cls, "@sdk.positional", False)
            if write:
                _check(type(value) is cls)
                if positional:
                    if not fields:
                        return None
                    items = [child(t, getattr(value, k)) for k, t in fields]
                    return items[0] if len(fields) == 1 else items
            else:
                if positional and not fields:
                    _check(value is None)
                    return cls()
                if positional and len(fields) == 1:
                    value = [value]
                if positional or type(value) is list:
                    _check(type(value) is list and len(value) == len(fields))
                    mapped = {}
                    for i, entry in enumerate(fields):
                        mapped[entry[0]] = value[i]
                    value = mapped
                if self.rust and type(value) is _ObjectPairs:
                    known = dict(fields)
                    mapped = {}
                    for name, item in value.pairs:
                        if name in known:
                            _check(name not in mapped)
                            mapped[name] = item
                    value = mapped
                _check(type(value) is dict)
            result = {}
            for name, spec in fields:
                if write:
                    attr = plan[4].get(name, name) if len(plan) > 4 else name
                    item = getattr(value, attr)
                elif name in value:
                    item = value[name]
                else:
                    _check(_json_plan(spec)[0] in ("option", "wrapped"))
                    item = None
                result[name] = child(spec, item)
            if write:
                return result
            return plan[3](result)
        if kind == "map":
            tag = _key_tag(plan[1])
            if not write and self.rust and type(value) is _ObjectPairs:
                if tag in ("int", "bool"):
                    _check(not value.escaped)
                entries = value.pairs
                self.reserve(len(entries))
            else:
                _check(type(value) is dict)
                self.reserve(len(value))
                entries = value.items()
            result = {}
            decoded = {}
            track = not write and self.rust and (
                type(value) is _ObjectPairs or tag == "int")
            for key, item in entries:
                name = key
                if not write and tag == "int":
                    _check(0 < len(key) <= 40)
                    if self.rust and key == "-0":
                        name = "0"
                        key = NegativeZero
                    else:
                        key = _json_int_key(key, False)
                elif not write and tag == "bool":
                    _check(key in ("true", "false"))
                    key = key == "true"
                key = child(plan[1], key)
                _check(key is not None)
                if write and tag == "int":
                    key = _json_int_key(key, True)
                elif write and tag == "bool":
                    key = "true" if key else "false"
                if track and name in decoded:
                    key = decoded[name]
                else:
                    if key in result:
                        raise ValueError("Map keys compare equal")
                    if track:
                        decoded[name] = key
                result[key] = child(plan[2], item)
            return result
        if kind == "bytes":
            _check(type(value) is (bytes if write else list))
            self.reserve(len(value))
            _check(plan[1] is None or len(value) == plan[1])
            if write:
                return list(value)
            return bytes([_json_int(x, 1, False) for x in value])
        if kind == "tuple":
            _check(type(value) is (tuple if write else list))
            _check(len(value) == len(plan[1]))
            items = [child(t, value[i]) for i, t in enumerate(plan[1])]
            return items if write else tuple(items)
        _check(kind == "list" and type(value) is list)
        self.reserve(len(value))
        _check(plan[2] is None or len(value) == plan[2])
        return [child(plan[1], item) for item in value]
