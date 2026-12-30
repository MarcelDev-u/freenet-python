"""Compose a fixed-width contract and its Python codec from one model."""

from __future__ import annotations

from dataclasses import dataclass, fields, is_dataclass
from typing import Generic, Literal, TypeVar, get_type_hints

from .api import Codec


T = TypeVar("T")
Rule = Literal["max", "min", "union", "intersection"]


@dataclass(frozen=True)
class Component:
    """Store an unsigned integer or a fixed number of bytes."""

    width: int
    rule: Rule = "max"

    def __post_init__(self):
        if type(self.width) is not int or self.width < 1:
            raise ValueError("Use a positive byte width")
        if self.rule not in ("max", "min", "union", "intersection"):
            raise ValueError("Unknown merge rule")

    def expression(self, start: int) -> str:
        offsets = range(start, start + self.width)

        def part(name):
            items = ", ".join(f"{name}[{i}]" for i in offsets)
            return f"bytes([{items}])"

        if self.rule in ("min", "max"):
            return f"{self.rule}({part('state')}, {part('data')})"
        op = "|" if self.rule == "union" else "&"
        items = ", ".join(f"state[{i}] {op} data[{i}]" for i in offsets)
        return f"bytes([{items}])"


class Model(Generic[T]):
    """Use dataclass field order for the wire format."""

    def __init__(self, record: type[T], **components: Component):
        if not isinstance(record, type) or not is_dataclass(record):
            raise TypeError("Supply a dataclass type")
        names = [f.name for f in fields(record)]
        hints = get_type_hints(record)
        if not names or set(names) != components.keys():
            raise ValueError("Supply one component per field")
        if any(not f.init for f in fields(record)):
            raise ValueError("All fields must be constructor arguments")
        if any(hints[name] not in (int, bytes) for name in names):
            raise TypeError("Use int or bytes fields")
        self.record = record
        self._layout = tuple((n, hints[n], components[n]) for n in names)
        self.width = sum(c.width for _, _, c in self._layout)
        if self.width > 28 or len(names) > 8:
            raise ValueError("Use at most 8 fields and 28 bytes")
        self.codec = Codec(self.encode, self.decode)

    def encode(self, value: T) -> bytes:
        if not isinstance(value, self.record):
            raise TypeError("Incorrect record type")
        data = bytearray()
        for name, kind, component in self._layout:
            item = getattr(value, name)
            if type(item) is not kind:
                raise TypeError(f"Incorrect type for {name}")
            if kind is int:
                item = item.to_bytes(component.width, "big")
            if len(item) != component.width:
                raise ValueError(f"Incorrect width for {name}")
            data.extend(item)
        return bytes(data)

    def decode(self, data: bytes) -> T:
        if not isinstance(data, bytes) or len(data) != self.width:
            raise ValueError("Incorrect record size or format")
        values = {}
        start = 0
        for name, kind, component in self._layout:
            part = data[start:start + component.width]
            values[name] = int.from_bytes(part, "big") if kind is int else part
            start += component.width
        return self.record(**values)

    def source(self) -> str:
        """Generate contract hooks for the static or embedded compiler."""
        start = 0
        parts = []
        for _, _, component in self._layout:
            parts.append(component.expression(start))
            start += component.width
        merge = " + ".join(parts)
        return f'''def validate(state):
    return len(state) == {self.width}


def update(state, data, delta):
    return {merge} if len(data) == {self.width} else b""


def summarize(state):
    return state


def get_delta(state, summary):
    return b"" if state == summary else state
'''
