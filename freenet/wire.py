"""Encode client requests and read host responses.

Field positions follow freenet/freenet-stdlib schemas/flatbuffers
at 7c313830. Union tags start at one. Zero means no value.
"""

from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from secrets import randbits
from struct import Struct, pack, unpack_from
from time import monotonic

import base58
from sys import platform
from flatbuffers import Builder

if platform == "emscripten":
    from ._browser import digest as _digest
else:
    from blake3 import blake3

    def _digest(data: bytes) -> bytes:
        return blake3(data).digest()


@dataclass(frozen=True, slots=True)
class ContractKey:
    """Identify a contract by its instance ID. Keep the hash for updates."""

    instance: bytes
    code_hash: bytes = field(compare=False)

    def __post_init__(self) -> None:
        for value in (self.instance, self.code_hash):
            if not isinstance(value, bytes) or len(value) != 32:
                raise ValueError("A contract key needs two 32-byte values")

    @classmethod
    def from_hash(cls, digest: bytes | str,
                  parameters: bytes = b"") -> "ContractKey":
        raw = decode_key(digest)
        return cls(_instance(raw, parameters), raw)

    @classmethod
    def from_code(cls, code: bytes,
                  parameters: bytes = b"") -> "ContractKey":
        return cls.from_hash(code_hash(code), parameters)

    @property
    def address(self) -> str:
        return encode_key(self.instance)


Key = bytes | str | ContractKey
Related = Mapping[Key, bytes] | Mapping[bytes, bytes] | Mapping[str, bytes]
CHUNK_SIZE = 256 * 1024
CHUNK_THRESHOLD = 2 * CHUNK_SIZE
MAX_CHUNKS = 256
MAX_CONCURRENT_STREAMS = 8


class ProtocolError(Exception):
    """The message does not follow the protocol."""


class NodeError(Exception):
    """The node rejected the request."""


class ContractNotFound(NodeError):
    """The node could not find the contract."""

    def __init__(self, key: bytes):
        self.key = key
        super().__init__(encode_key(key))


@dataclass(frozen=True, slots=True)
class Response:
    """Data contains a state, a delta, a summary, or a message."""

    kind: str
    key: bytes | None = None
    data: bytes = b""
    delta: bool = False
    code: bytes | None = None
    parameters: bytes | None = None
    extra_delta: bytes | None = None
    related_to: bytes | None = None
    was_subscribed: bool | None = None
    code_hash: bytes | None = None

    def _matches_kind(self, expected: str) -> bool:
        # Core can apply a repeat PUT as an update.
        return self.kind == expected or (
            expected == "put" and self.kind == "update"
        )


def decode_key(key: Key) -> bytes:
    """Accept a raw instance ID or its Base58 form."""
    if isinstance(key, ContractKey):
        return key.instance
    if isinstance(key, str):
        if not 32 <= len(key) <= 44 or key.strip() != key:
            raise ValueError("Invalid Base58 key")
        key = base58.b58decode(key)
    if not isinstance(key, bytes) or len(key) != 32:
        raise ValueError("Expected a 32-byte instance ID")
    return key


def encode_key(key: bytes) -> str:
    return base58.b58encode(decode_key(key)).decode("ascii")


def _instance(code_hash: bytes, parameters: bytes) -> bytes:
    return _digest(code_hash + parameters)


def code_hash(code: bytes) -> bytes:
    """Return the raw 32-byte BLAKE3 hash of the WASM code."""
    return _digest(code)


def contract_id(code: bytes, parameters: bytes = b"") -> bytes:
    """Calculate the instance ID from the WASM bytes and parameters."""
    return _instance(_digest(code), parameters)


class _Request(Builder):
    def tables(self, offsets: list[int]) -> int:
        self.StartVector(4, len(offsets), 4)
        for offset in reversed(offsets):
            self.PrependUOffsetTRelative(offset)
        return self.EndVector()

    def table(self, *offsets: int, flags: tuple[bool, ...] = ()) -> int:
        self.StartObject(len(offsets) + len(flags))
        for index, offset in enumerate(offsets):
            if offset:
                self.PrependUOffsetTRelativeSlot(index, offset, 0)
        for index, flag in enumerate(flags, start=len(offsets)):
            self.PrependBoolSlot(index, flag, False)
        return self.EndObject()

    def union(self, tag: int, value: int) -> int:
        self.StartObject(2)
        self.PrependUint8Slot(0, tag, 0)
        self.PrependUOffsetTRelativeSlot(1, value, 0)
        return self.EndObject()

    def key(self, key: Key, code_hash: int = 0) -> int:
        instance = self.table(self.CreateByteVector(decode_key(key)))
        return self.table(instance, code_hash)

    def finish(self, tag: int, value: int) -> bytes:
        self.Finish(self.union(tag, value))
        return bytes(memoryview(self.Bytes)[self.Head():])

    def contract(self, tag: int, value: int) -> bytes:
        return self.finish(1, self.union(tag, value))


def _flags(subscribe: bool, blocking: bool) -> tuple[bool, bool]:
    if blocking and not subscribe:
        raise ValueError("A blocking subscription requires subscribe=True")
    return subscribe, blocking


def get(key: Key, *, fetch_contract: bool = False, subscribe: bool = False,
        blocking_subscribe: bool = False) -> bytes:
    flags = (fetch_contract, *_flags(subscribe, blocking_subscribe))
    b = _Request(256)
    return b.contract(3, b.table(b.key(key), flags=flags))


def put(code: bytes, state: bytes, parameters: bytes = b"", *,
        related: Related | None = None, subscribe: bool = False,
        blocking_subscribe: bool = False) -> bytes:
    return put_request(code, state, parameters, related=related,
                       subscribe=subscribe,
                       blocking_subscribe=blocking_subscribe)[1]


def _states(related: Related | None) -> dict[bytes, bytes]:
    states: dict[bytes, bytes] = {}
    if related is None:
        return states
    for key, state in related.items():
        instance = decode_key(key)
        if instance in states:
            raise ValueError("Duplicate related contract ID")
        if not isinstance(state, bytes):
            raise TypeError("Related state must be bytes")
        states[instance] = state
    return states


def put_request(code: bytes, state: bytes, parameters: bytes = b"", *,
                related: Related | None = None, subscribe: bool = False,
                blocking_subscribe: bool = False) -> tuple[bytes, bytes]:
    """Return the instance ID and the request. Hash the code once."""
    key, _, frame = _prepare_put(code, state, parameters, related,
                                 subscribe, blocking_subscribe)
    return key, frame


def _prepare_put(code: bytes, state: bytes, parameters: bytes,
                 related: Related | None, subscribe: bool = False,
                 blocking_subscribe: bool = False
                 ) -> tuple[bytes, bytes, bytes]:
    flags = _flags(subscribe, blocking_subscribe)
    states = _states(related)
    size = sum(len(data) + 96 for data in states.values())
    b = _Request(len(code) + len(state) + len(parameters) + size + 512)
    digest = _digest(code)
    code_hash = b.CreateByteVector(digest)
    data = b.table(b.CreateByteVector(code), code_hash)
    instance = _instance(digest, parameters)
    key = b.key(instance, code_hash)
    wasm = b.table(data, b.CreateByteVector(parameters), key)
    container = b.union(1, wasm)
    offsets = []
    for address, raw in states.items():
        ident = b.table(b.CreateByteVector(address))
        offsets.append(b.table(ident, b.CreateByteVector(raw)))
    contracts = b.table(b.tables(offsets))
    body = b.table(container, b.CreateByteVector(state), contracts,
                   flags=flags)
    return instance, digest, b.contract(1, body)


def _update_hash(key: Key, digest: bytes | None) -> bytes | None:
    if isinstance(key, ContractKey):
        if digest is not None and digest != key.code_hash:
            raise ValueError("Code hash does not match the contract key")
        return key.code_hash
    return digest


def update(key: Key, data: bytes, *, code_hash: bytes | None = None,
           delta: bool = False,
           extra_delta: bytes | None = None,
           related_to: Key | None = None) -> bytes:
    """Encode a state, a delta, or both for a contract or a dependency."""
    code_hash = _update_hash(key, code_hash)
    if not isinstance(code_hash, bytes) or len(code_hash) != 32:
        raise ValueError("Expected a 32-byte code hash")
    size = len(data) + (len(extra_delta) if extra_delta is not None else 0)
    b = _Request(size + 256)
    change = _change(b, data, delta, extra_delta, related_to)
    target = b.key(key, b.CreateByteVector(code_hash))
    return b.contract(2, b.table(target, change))


def _change(b: _Request, data: bytes, delta: bool,
            extra_delta: bytes | None, related_to: Key | None) -> int:
    if delta and extra_delta is not None:
        raise ValueError("A delta cannot have an extra delta")
    offsets = []
    tag = 2 if delta else 1
    if extra_delta is not None:
        tag = 3
    if related_to is not None:
        offsets.append(b.table(b.CreateByteVector(decode_key(related_to))))
        tag += 3
    offsets.append(b.CreateByteVector(data))
    if extra_delta is not None:
        offsets.append(b.CreateByteVector(extra_delta))
    return b.union(tag, b.table(*offsets))


def subscribe(key: Key, summary: bytes | None = b"") -> bytes:
    b = _Request(len(summary or b"") + 256)
    target = b.key(key)
    value = b.CreateByteVector(summary) if summary is not None else 0
    return b.contract(4, b.table(target, value))


def unsubscribe(key: Key) -> bytes:
    b = _Request(256)
    return b.contract(5, b.table(b.key(key)))


def disconnect(cause: str | None = None) -> bytes:
    b = _Request(256)
    return b.finish(3, b.table(b.CreateString(cause) if cause is not None
                               else 0))


def authenticate(token: str) -> bytes:
    b = _Request(256)
    return b.finish(4, b.table(b.CreateString(token)))


class StreamError(ProtocolError):
    """The stream cannot accept a chunk."""

    def __init__(self, kind: str, message: str, **details: int):
        super().__init__(message)
        self.kind = kind
        self.details = details


def ensure_chunkable(size: int) -> None:
    """Check a serialized message size before sending any bytes."""
    if type(size) is not int or size < 0:
        raise ValueError("Expected a nonnegative byte count")
    if size > CHUNK_SIZE * MAX_CHUNKS:
        total = (size + CHUNK_SIZE - 1) // CHUNK_SIZE
        raise StreamError("total_chunks_too_large",
                          "Message exceeds the stream limit",
                          total=min(total, 2**32 - 1), max=MAX_CHUNKS)


def _number(value: int) -> None:
    if type(value) is not int or not 0 <= value < 2**32:
        raise ValueError("Expected an unsigned 32-bit integer")


def _chunks(data: bytes, stream_id: int, native: bool,
            response: bool) -> Iterator[bytes]:
    _number(stream_id)
    if not isinstance(data, bytes):
        raise TypeError("Expected serialized bytes")
    ensure_chunkable(len(data))
    total = max(1, (len(data) + CHUNK_SIZE - 1) // CHUNK_SIZE)
    view = memoryview(data)
    for index in range(total):
        start = index * CHUNK_SIZE
        block = view[start:start + CHUNK_SIZE]
        if native:
            tag = pack("<II", 0, 4) if response else pack("<I", 6)
            info = pack("<IIIQ", stream_id, index, total, len(block))
            yield tag + info + block
            continue
        b = _Request(len(block) + 128)
        offset = b.CreateByteVector(bytes(block))
        b.StartObject(4)
        b.PrependUint32Slot(0, stream_id, 0)
        b.PrependUint32Slot(1, index, 0)
        b.PrependUint32Slot(2, total, 0)
        b.PrependUOffsetTRelativeSlot(3, offset, 0)
        yield b.finish(6 if response else 5, b.EndObject())


def chunk_request(data: bytes, stream_id: int, *,
                  native: bool = False) -> Iterator[bytes]:
    """Wrap serialized request bytes in one or more WebSocket frames."""
    return _chunks(data, stream_id, native, False)


def chunk_response(data: bytes, stream_id: int, *,
                   native: bool = False) -> Iterator[bytes]:
    """Wrap a serialized host reply. Native frames include the Ok tag."""
    return _chunks(data, stream_id, native, True)


def _native_frames(data: bytes, stream_id: int) -> Iterator[bytes]:
    if len(data) <= CHUNK_THRESHOLD:
        yield data
        return
    yield from chunk_request(data, stream_id, native=True)


def frames(payload: bytes) -> Iterator[bytes]:
    """Split a large request into stream chunks."""
    if len(payload) <= CHUNK_THRESHOLD:
        yield payload
    else:
        yield from chunk_request(payload, randbits(32))


_U16 = Struct("<H")
_U32 = Struct("<I")
_I32 = Struct("<i")
_BYTE = Struct("<B")


def _read(buf: bytes, pos: int, fmt: Struct = _U32) -> int:
    if pos < 0 or pos + fmt.size > len(buf):
        raise ProtocolError("Invalid buffer offset")
    return fmt.unpack_from(buf, pos)[0]


class _Table:
    """Check each offset before a read. Slices can hide truncated data."""

    def __init__(self, buf: bytes, pos: int):
        self.buf = buf
        self.pos = pos
        self.vtable = pos - _read(buf, pos, _I32)
        self.length = _read(buf, self.vtable, _U16)
        self.size = _read(buf, self.vtable + 2, _U16)
        if (self.length < 4 or self.length % 2 or self.size < 4
                or self.vtable + self.length > len(buf)
                or pos + self.size > len(buf)):
            raise ProtocolError("Invalid table size")

    def field(self, slot: int, size: int = 4) -> int:
        index = 4 + 2 * slot
        if index >= self.length:
            return 0
        offset = _read(self.buf, self.vtable + index, _U16)
        if not offset:
            return 0
        if offset < 4 or offset + size > self.size:
            raise ProtocolError("Invalid field position")
        return self.pos + offset

    def scalar(self, slot: int, fmt: Struct = _BYTE) -> int:
        pos = self.field(slot, fmt.size)
        return _read(self.buf, pos, fmt) if pos else 0

    def target(self, slot: int) -> int:
        pos = self.field(slot)
        if not pos or _read(self.buf, pos) < 4:
            raise ProtocolError("Missing or invalid field")
        return pos + _read(self.buf, pos)

    def table(self, slot: int) -> "_Table":
        return _Table(self.buf, self.target(slot))

    def tables(self, slot: int) -> Iterator["_Table"]:
        """Read a vector of offsets to tables."""
        start = self.target(slot)
        count = _read(self.buf, start)
        end = start + 4 + 4 * count
        if end > len(self.buf):
            raise ProtocolError("Incomplete table vector")
        for pos in range(start + 4, end, 4):
            target = pos + _read(self.buf, pos)
            if target < end:
                raise ProtocolError("Offset points inside the vector")
            yield _Table(self.buf, target)

    def vector(self, slot: int) -> bytes:
        pos = self.target(slot)
        end = pos + 4 + _read(self.buf, pos)
        if end > len(self.buf):
            raise ProtocolError("Incomplete vector")
        return self.buf[pos + 4:end]

    def instance(self) -> bytes:
        key = self.vector(0)
        if len(key) != 32:
            raise ProtocolError("Invalid instance ID")
        return key


def _contract(wrapper: _Table) -> Response:
    kind = wrapper.scalar(0)
    value = wrapper.table(1)
    if kind == 7:
        return Response("unsubscribe", value.table(0).instance(),
                        was_subscribed=bool(value.scalar(1)))
    if kind == 5:
        raise ContractNotFound(value.table(0).instance())
    key = value.table(0).table(0).instance()
    if kind == 1:
        state = value.vector(2)
        if not value.field(1):
            return Response("get", key, state)
        container = value.table(1)
        if container.scalar(0) != 1:
            raise ProtocolError("Unknown contract type")
        wasm = container.table(1)
        data = wasm.table(0)
        code = data.vector(0)
        digest = _digest(code)
        params = wasm.vector(1)
        inner = wasm.table(2)
        if (inner.table(0).instance() != key
                or _instance(digest, params) != key):
            raise ProtocolError("Contract ID does not match the code")
        if data.vector(1) != digest:
            raise ProtocolError("Invalid contract code hash")
        for contract_key in (inner, value.table(0)):
            if contract_key.field(1) and contract_key.vector(1) != digest:
                raise ProtocolError("Invalid key code hash")
        return Response("get", key, state, code=code, parameters=params,
                        code_hash=digest)
    if kind == 2:
        return Response("put", key)
    if kind == 3:
        update = value.table(1)
        tag = update.scalar(0)
        if not 1 <= tag <= 6:
            raise ProtocolError("Unsupported update type")
        change = update.table(1)
        # A related update has an instance ID before the data.
        slot = 1 if tag > 3 else 0
        related = change.table(0).instance() if slot else None
        extra = change.vector(slot + 1) if tag in (3, 6) else None
        return Response("notification", key, change.vector(slot),
                        delta=tag in (2, 5), extra_delta=extra,
                        related_to=related)
    if kind == 4:
        return Response("update", key, value.vector(1))
    if kind == 6:
        if not value.scalar(1):
            raise NodeError("Subscription rejected")
        return Response("subscribe", key)
    raise ProtocolError("Unsupported contract response")


def _envelope(frame: bytes) -> tuple[int, _Table]:
    if not isinstance(frame, bytes):
        raise ProtocolError("Expected a binary frame")
    root = _read(frame, 0)
    if root < 4:
        raise ProtocolError("Invalid root offset")
    host = _Table(frame, root)
    return host.scalar(0), host.table(1)


def _response(kind: int, body: _Table) -> Response:
    if kind == 1:
        return _contract(body)
    if kind == 2:
        from .delegates import _decode
        return _decode(body)
    if kind == 4:
        return Response("ok", data=body.vector(0))
    if kind == 5:
        raise NodeError(body.vector(0).decode("utf-8", "replace"))
    raise ProtocolError("Expected a complete host response")


def decode(frame: bytes) -> Response:
    """Read one complete message. Use Decoder for a stream."""
    return _response(*_envelope(frame))


@dataclass
class _Stream:
    start: float
    total: int
    parts: dict[int, bytes]


class ReassemblyBuffer:
    """Collect out-of-order chunks for up to 60 seconds per message."""

    def __init__(self, max_size: int = CHUNK_SIZE * MAX_CHUNKS):
        if max_size < 1:
            raise ValueError("Expected a positive size limit")
        self.max_size = max_size
        self._streams: dict[int, _Stream] = {}
        self._pending = 0

    def remove_stream(self, stream_id: int) -> bool:
        """Discard a partial message and return whether it existed."""
        _number(stream_id)
        stream = self._streams.pop(stream_id, None)
        if stream is None:
            return False
        self._pending -= sum(map(len, stream.parts.values()))
        return True

    def receive_frame(self, frame: bytes, *, native: bool = False,
                      response: bool = False) -> bytes | None:
        """Accept a frame produced by chunk_request or chunk_response."""
        if native:
            tag = pack("<II", 0, 4) if response else pack("<I", 6)
            start = len(tag) + 20
            if len(frame) < start or not frame.startswith(tag):
                raise ProtocolError("Invalid native stream chunk")
            key, index, total, size = unpack_from("<IIIQ", frame, len(tag))
            if size != len(frame) - start:
                raise ProtocolError("Incorrect native chunk size")
            return self.receive_chunk(key, index, total, frame[start:])
        tag_id, table = _envelope(frame)
        if tag_id != (6 if response else 5):
            raise ProtocolError("Expected a stream chunk")
        return self.receive_chunk(table.scalar(0, _U32),
                                  table.scalar(1, _U32),
                                  table.scalar(2, _U32), table.vector(3))

    def receive_chunk(self, stream_id: int, index: int, total: int,
                      data: bytes) -> bytes | None:
        """Return the payload once every index has arrived."""
        return self._receive(stream_id, index, total, data, monotonic())

    def _receive(self, stream_id: int, index: int, total: int,
                 data: bytes, now: float) -> bytes | None:
        for value in (stream_id, index, total):
            _number(value)
        if not isinstance(data, bytes):
            raise TypeError("Expected chunk bytes")
        if not total:
            raise StreamError("zero_total_chunks", "Missing chunks")
        if total > MAX_CHUNKS:
            raise StreamError("total_chunks_too_large", "Too many chunks",
                              total=total, max=MAX_CHUNKS)
        if index >= total:
            raise StreamError("index_out_of_range", "Invalid chunk index",
                              stream_id=stream_id, index=index, total=total)
        for key, state in list(self._streams.items()):
            if now - state.start >= 60:
                self.remove_stream(key)
        stream = self._streams.get(stream_id)
        if stream is None:
            if len(self._streams) >= MAX_CONCURRENT_STREAMS:
                raise StreamError("too_many_concurrent_streams",
                                  "Too many streams",
                                  count=len(self._streams),
                                  max=MAX_CONCURRENT_STREAMS)
            stream = _Stream(now, total, {})
        if total != stream.total:
            raise StreamError("total_chunks_mismatch", "Chunk count changed",
                              stream_id=stream_id, expected=stream.total,
                              actual=total)
        if index in stream.parts:
            raise StreamError("duplicate_chunk", "Duplicate chunk",
                              stream_id=stream_id, index=index)
        if self._pending + len(data) > self.max_size:
            raise StreamError("overflow", "Streams exceed the size limit",
                              received=self._pending + len(data),
                              expected=self.max_size)
        self._streams[stream_id] = stream
        self._pending += len(data)
        stream.parts[index] = data
        if len(stream.parts) < total:
            return None
        payload = b"".join(stream.parts[i] for i in range(total))
        self.remove_stream(stream_id)
        return payload


class Decoder:
    """Use one decoder for each socket. Discard it on a protocol error."""

    def __init__(self, max_size: int = CHUNK_SIZE * MAX_CHUNKS):
        self.max_size = max_size
        self._buffer = ReassemblyBuffer(max_size)

    def feed(self, frame: bytes) -> Response | None:
        """Return None if the stream needs more chunks."""
        now = monotonic()
        if any(now - s.start >= 60 for s in self._buffer._streams.values()):
            raise ProtocolError("Stream expired")
        if len(frame) > self.max_size:
            raise ProtocolError("Frame exceeds the size limit")
        kind, body = _envelope(frame)
        if kind != 6:
            return _response(kind, body)
        payload = self._buffer._receive(
            body.scalar(0, _U32), body.scalar(1, _U32),
            body.scalar(2, _U32), body.vector(3), now)
        return None if payload is None else decode(payload)
