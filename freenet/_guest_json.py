"""Read JSON containers. Use Rust for numbers and escaped strings."""

from _sdk_bincode import atom, convert, text
from long_v1 import long

from freenet import serde
from freenet._json_codec import NegativeZero, map_or_record


class Reader:
    def __init__(self, data, rust):
        self.rust = rust
        self.data = data
        self.pos = 0

    def peek(self):
        while self.pos < len(self.data):
            c = self.data[self.pos]
            if c not in (9, 10, 13, 32):
                return c
            self.pos += 1
        return -1

    def string(self):
        serde._check(self.peek() == 34)
        self.escaped = False
        start = self.pos
        self.pos += 1
        while self.pos < len(self.data):
            c = self.data[self.pos]
            self.pos += 1
            if c == 34:
                return text(atom(self.data[start:self.pos], 0))
            if c == 92:
                self.escaped = True
                self.pos += 1
        raise ValueError("Unclosed JSON string")

    def read(self, depth):
        serde._check(depth > 0)
        c = self.peek()
        if c == 34:
            return self.string()
        if c == 91 or c == 123:
            self.pos += 1
            escaped = False
            result = [] if c == 91 or self.rust else {}
            if self.peek() != c + 2:
                while True:
                    if c == 91:
                        result.append(self.read(depth - 1))
                    else:
                        key = self.string()
                        escaped = escaped or self.escaped
                        serde._check(self.peek() == 58)
                        self.pos += 1
                        if self.rust:
                            result.append((key, self.read(depth - 1)))
                        else:
                            serde._check(key not in result)
                            result[key] = self.read(depth - 1)
                    if self.peek() != 44:
                        break
                    self.pos += 1
            serde._check(self.peek() == c + 2)
            self.pos += 1
            if c == 123 and self.rust:
                return map_or_record(result, escaped)
            return result
        start = self.pos
        fractional = False
        while self.pos < len(self.data):
            ch = self.data[self.pos]
            if ch in (9, 10, 13, 32, 44, 93, 125):
                break
            if ch in (46, 69, 101):
                fractional = True
            self.pos += 1
        token = self.data[start:self.pos]
        if token == b"true":
            return True
        if token == b"false":
            return False
        if token == b"null":
            return None
        if token == b"-0":
            return NegativeZero
        if not fractional:
            try:
                raw = atom(token, 3 if c == 45 else 2)
                return serde._number(raw, c == 45)
            except ValueError:
                # A large integer literal can still fit a float.
                pass
        try:
            return convert(atom(token, 4), 8)
        except ValueError:
            if not self.rust:
                raise
            # Ignore overflow only if the schema skips this value.
            atom(token, 6)
            return _Overflow


class _Overflow:
    pass


def dump(value):
    if value is None:
        return "null"
    if type(value) is str:
        return text(atom(value.encode(), 1))
    if type(value) is bool:
        return "true" if value else "false"
    if type(value) is float:
        return text(atom(convert(value, 8), 5))
    if type(value) is int:
        return str(value)
    if type(value) is long:
        return str(value)[:-1]
    if type(value) is list:
        return "[" + ",".join([dump(item) for item in value]) + "]"
    items = [dump(k) + ":" + dump(v) for k, v in value.items()]
    return "{" + ",".join(items) + "}"
