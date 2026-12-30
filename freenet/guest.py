"""Compose byte-oriented contracts in CPython or a PocketPy guest."""


def pack(*values):
    """Prefix each byte string with a four-byte little-endian length."""
    chunks = []
    for value in values:
        if not isinstance(value, bytes):
            raise TypeError("Each component must produce bytes")
        n = len(value)
        if n > 0xffffffff:
            raise ValueError("Component exceeds the four-byte length field")
        size = bytes([n & 255, (n >> 8) & 255, (n >> 16) & 255, n >> 24])
        chunks.append(size + value)
    # PocketPy has no bytes.join. Combine pairs to limit repeated copies.
    while len(chunks) > 1:
        parts = []
        for i in range(0, len(chunks), 2):
            part = chunks[i]
            if i + 1 < len(chunks):
                part = part + chunks[i + 1]
            parts.append(part)
        chunks = parts
    return chunks[0] if chunks else b""


def unpack(data, count=None):
    """Read each field and optionally check the component count."""
    if not isinstance(data, bytes):
        raise TypeError("Supply the packed bytes")
    parts = []
    i = 0
    while i < len(data):
        if i + 4 > len(data) or len(parts) == count:
            raise ValueError("Unexpected component data")
        size = (data[i] + (data[i + 1] << 8) + (data[i + 2] << 16)
                + (data[i + 3] << 24))
        i += 4
        if size > len(data) - i:
            raise ValueError("Incomplete component data")
        parts.append(data[i:i + size])
        i += size
    if count is not None and len(parts) != count:
        raise ValueError("Missing component data")
    return tuple(parts)


class _Composite:
    def __init__(self, components):
        self.parts = components

    def _states(self, data):
        values = unpack(data, len(self.parts))
        for component, value in zip(self.parts, values):
            if component.validate(value) is not True:
                raise ValueError("Invalid component state")
        return values

    def validate(self, state):
        try:
            self._states(state)
        except ValueError:
            return False
        return True

    def update(self, state, data, delta):
        current = self._states(state)
        if delta and data == b"":
            return state
        if delta:
            changes = unpack(data, len(self.parts))
        else:
            changes = self._states(data)
        merged = []
        for i, part in enumerate(self.parts):
            value = current[i]
            if not delta or changes[i] != b"":
                value = part.update(value, changes[i], delta)
                if part.validate(value) is not True:
                    raise ValueError("Invalid component update")
            merged.append(value)
        return pack(*merged)

    def summarize(self, state):
        values = self._states(state)
        return pack(*[p.summarize(v) for p, v in zip(self.parts, values)])

    def get_delta(self, state, summary):
        values = self._states(state)
        if summary == b"":
            known = [b""] * len(self.parts)
        else:
            known = unpack(summary, len(self.parts))
        changes = []
        changed = False
        for i, part in enumerate(self.parts):
            change = part.get_delta(values[i], known[i])
            if not isinstance(change, bytes):
                raise TypeError("Each component must produce a byte delta")
            if change != b"":
                changed = True
            changes.append(change)
        return pack(*changes) if changed else b""


def compose(*components):
    """Combine independent contract hooks in a fixed component order."""
    if not components:
        raise ValueError("Supply at least one component")
    for part in components:
        for name in ("validate", "update", "summarize", "get_delta"):
            if not callable(getattr(part, name, None)):
                raise TypeError("Missing component hook: " + name)
    return _Composite(components)
