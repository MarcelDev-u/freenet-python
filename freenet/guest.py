"""Compose byte-oriented contracts in CPython or a PocketPy guest."""


# Keep the signed values from freenet_stdlib::delegate_host::error_codes.
SUCCESS = 0
ERR_NOT_IN_PROCESS = -1
ERR_SECRET_NOT_FOUND = -2
ERR_STORAGE_FAILED = -3
ERR_INVALID_PARAM = -4
ERR_CONTEXT_TOO_LARGE = -5
ERR_BUFFER_TOO_SMALL = -6
ERR_CONTRACT_NOT_FOUND = -7
ERR_STORE_ERROR = -8
ERR_MEMORY_BOUNDS = -9
ERR_CONTRACT_CODE_NOT_REGISTERED = -10
ERR_DEPTH_EXCEEDED = -20
ERR_CREATIONS_EXCEEDED = -21
ERR_INVALID_WASM = -23
ERR_STORE_FAILED = -24


def update_validates(hook):
    """Tell the compiler that successful updates always yield valid states."""
    return hook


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
    return tuple(_fields(data, count, False))


def encode_secret_key_list(keys):
    """Write each binary key with its four-byte length."""
    return pack(*keys)


def decode_secret_key_list(data):
    """Return all complete keys. Ignore a truncated final record."""
    return _fields(data, None, True)


def _fields(data, count, allow_partial):
    if not isinstance(data, bytes):
        raise TypeError("Supply the packed bytes")
    parts = []
    i = 0
    while i < len(data):
        if i + 4 > len(data) or len(parts) == count:
            if allow_partial:
                break
            raise ValueError("Unexpected component data")
        size = (data[i] + (data[i + 1] << 8) + (data[i + 2] << 16)
                + (data[i + 3] << 24))
        i += 4
        if size > len(data) - i:
            if allow_partial:
                break
            raise ValueError("Incomplete component data")
        parts.append(data[i:i + size])
        i += size
    if count is not None and len(parts) != count:
        raise ValueError("Missing component data")
    return parts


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


def _check_key(key):
    if not isinstance(key, bytes) or len(key) != 32:
        raise ValueError("Supply a 32-byte contract instance ID")


class Update:
    """One local or related update. None means the field is absent."""

    def __init__(self, related_to=None, state=None, delta=None):
        if related_to is not None:
            _check_key(related_to)
        if state is None and delta is None:
            raise ValueError("Supply a state or delta")
        for value in (state, delta):
            if value is not None and not isinstance(value, bytes):
                raise TypeError("Use bytes for state and delta")
        self.related_to = related_to
        self.state = state
        self.delta = delta

    def size(self):
        """Count payload bytes including any related contract ID."""
        total = 0
        for field in (self.related_to, self.state, self.delta):
            if field is not None:
                total += len(field)
        return total

    def unwrap_delta(self):
        """Return a local delta or reject any other update variant."""
        if self.related_to is not None or self.state is not None:
            raise InvalidUpdate()
        return self.delta


class Requirements:
    """A request for related states before the update can finish."""

    def __init__(self, requests):
        modes = {}
        for key, mode in requests:
            _check_key(key)
            if not isinstance(mode, bool):
                raise TypeError("Use a boolean subscription flag")
            modes[key] = mode or modes.get(key, False)
        if not modes:
            raise ValueError("Supply at least one contract ID")
        self.requests = tuple(modes.items())


def requires(*keys, subscribe=False):
    """Request each ID once or use (ID, subscribe) to set its mode."""
    requests = []
    for item in keys:
        if isinstance(item, tuple):
            key, mode = item
        else:
            key, mode = item, subscribe
        requests.append((key, mode))
    return Requirements(requests)


class _BatchReader:
    """Read bincode 1 fixed-width UpdateData from freenet-stdlib."""

    def __init__(self, raw):
        self.raw = raw
        self.pos = 0

    def take(self, n):
        if n < 0 or n > len(self.raw) - self.pos:
            raise ValueError("Incomplete batch")
        start = self.pos
        self.pos += n
        return self.raw[start:self.pos]

    def number(self, size):
        value = 0
        data = self.take(size)
        for i in range(size):
            value += data[i] << (8 * i)
        return value

    def read(self):
        updates = []
        count = self.number(8)
        if count < 0 or count > (len(self.raw) - self.pos) // 12:
            raise ValueError("Invalid batch size")
        for i in range(count):
            tag = self.number(4)
            if tag > 5:
                raise ValueError("Unknown update type")
            key = self.take(32) if tag >= 3 else None
            state = self.take(self.number(8)) if tag % 3 != 1 else None
            delta = self.take(self.number(8)) if tag % 3 != 0 else None
            updates.append(Update(key, state, delta))
        if self.pos != len(self.raw):
            raise ValueError("Unexpected batch data")
        return tuple(updates)


def _run_batch(hook, state, raw, *args):
    result = hook(state, _BatchReader(raw).read(), *args)
    if isinstance(result, bytes):
        return b"\x00" + result
    if isinstance(result, Requirements):
        encoded = b"\x01"
        for key, mode in result.requests:
            encoded += key + (b"\x01" if mode else b"\x00")
        return encoded
    raise TypeError("Return state bytes or requires(...)")


def _run_validation(hook, state, raw, parameters):
    """Read the sorted related state map and encode a validation result."""
    reader = _BatchReader(raw)
    related = {}
    count = reader.number(8)
    if count < 0 or count > (len(raw) - 8) // 33:
        raise ValueError("Invalid related state count")
    for i in range(count):
        key = reader.take(32)
        present = reader.number(1)
        if present > 1 or key in related:
            raise ValueError("Invalid related state entry")
        related[key] = reader.take(reader.number(8)) if present else None
    if reader.pos != len(raw):
        raise ValueError("Unexpected related state data")
    result = hook(state, parameters, related)
    if isinstance(result, Requirements):
        encoded = b"\x02"
        for key, subscribe in result.requests:
            if subscribe or related.get(key) is not None:
                raise ValueError("Request missing states only")
            encoded += key
        return encoded
    return b"\x00" if result is True else b"\x01"


class ContractError(Exception):
    """Reject the current operation with a Freenet error."""


class Deser(ContractError):
    tag = 0


class InvalidUpdate(ContractError):
    tag = 1


class InvalidUpdateWithInfo(InvalidUpdate):
    """Preserve the reason field even when the reason is empty."""

    tag = 2


class InvalidState(ContractError):
    tag = 3


class InvalidDelta(ContractError):
    tag = 4


class Other(ContractError):
    tag = 5


def _protect(hook):
    def call(*args):
        try:
            return hook(*args)
        except ContractError as error:
            message = str(error)
            tag = error.tag
            if tag == 1 and message:
                tag = 2
            return (bytes([tag]) + message.encode(),)
    return call


class DelegateError(Exception):
    """Reject a delegate message with a public reason."""

    tag = 1


class DelegateDeser(DelegateError):
    """Reject a message that the delegate cannot decode."""

    tag = 0


def _delegate_call(process, *args):
    try:
        return process(*args)
    except DelegateError as error:
        return (bytes([error.tag]) + str(error).encode(),)
