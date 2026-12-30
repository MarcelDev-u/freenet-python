"""Access Freenet WASM32 memory while the guest is idle."""

from collections.abc import Callable
from dataclasses import dataclass
from struct import Struct, pack
from typing import Any, BinaryIO


_BUILDER = Struct("<qI4xqq")
_CURSOR = Struct("<I")
_DELEGATE = Struct("<qI4x")
_CONTRACT = Struct("<qiI")


def _span(size: int, start: int, count: int) -> slice:
    if type(start) is not int or type(count) is not int:
        raise TypeError("Expected integer offset and size")
    if start < 0 or count < 0 or start + count > min(size, 1 << 32):
        raise ValueError("Range outside WASM memory")
    return slice(start, start + count)


@dataclass(frozen=True)
class BufferInfo:
    start: int
    capacity: int
    consumed: int
    written: int


class Memory:
    """Get a fresh view for each operation. Guest memory can move."""

    def __init__(self, view: Callable[[], Any]):
        self._view = view

    def _bytes(self) -> memoryview:
        return memoryview(self._view()).cast("B")

    def read(self, offset: int, size: int) -> bytes:
        with self._bytes() as mem:
            return bytes(mem[_span(len(mem), offset, size)])

    def write(self, offset: int, data: bytes) -> None:
        with self._bytes() as mem:
            mem[_span(len(mem), offset, len(data))] = data

    def buffer(self, pointer: int) -> "Buffer":
        return Buffer(self, pointer)

    def _result(self, pointer: int, layout: Struct) -> tuple[Any, ...]:
        if not pointer or pointer % 8:
            raise ValueError("Invalid result pointer")
        values = layout.unpack(self.read(pointer, layout.size))
        start, size = values[0], values[-1]
        if not start or (size and start < pointer + layout.size and
                         start + size > pointer):
            raise ValueError("Invalid result data")
        return values

    def delegate_result(self, pointer: int) -> bytes:
        start, size = self._result(pointer, _DELEGATE)
        return self.read(start, size)

    def contract_result(self, pointer: int) -> tuple[int, bytes]:
        start, kind, size = self._result(pointer, _CONTRACT)
        if kind not in range(5):
            raise ValueError("Unknown contract result kind")
        return kind, self.read(start, size)


class InsufficientMemory(ValueError):
    """A complete write cannot fit in the guest buffer."""

    def __init__(self, req: int, free: int):
        super().__init__(req, free)
        self.req = req
        self.free = free

    def __str__(self) -> str:
        return (f"insufficient memory, needed {self.req} bytes "
                f"but had {self.free} bytes")


class Buffer:
    """Read or append bytes through a guest BufferBuilder."""

    def __init__(self, memory: Memory, pointer: int):
        self._memory = memory
        self._pointer = pointer

    def _layout(self, mem: memoryview) -> tuple[BufferInfo, int, int]:
        header = _span(len(mem), self._pointer, _BUILDER.size)
        start, capacity, reader, writer = _BUILDER.unpack(mem[header])
        if (not self._pointer or self._pointer % 8 or not start or
                not reader or not writer or reader % 4 or writer % 4):
            raise ValueError("Invalid buffer pointer")
        regions = [header, _span(len(mem), reader, 4),
                   _span(len(mem), writer, 4)]
        data = _span(len(mem), start, capacity)
        if capacity:
            regions.append(data)
        regions.sort(key=lambda area: area.start)
        for left, right in zip(regions, regions[1:]):
            if left.stop > right.start:
                raise ValueError("Buffer regions overlap")
        consumed, = _CURSOR.unpack_from(mem, reader)
        written, = _CURSOR.unpack_from(mem, writer)
        if not consumed <= written <= capacity:
            raise ValueError("Invalid buffer position")
        return BufferInfo(start, capacity, consumed, written), reader, writer

    def _checked_layout(self) -> tuple[BufferInfo, int, int]:
        with self._memory._bytes() as mem:
            return self._layout(mem)

    @property
    def info(self) -> BufferInfo:
        return self._checked_layout()[0]

    @property
    def pointer(self) -> int:
        """Byte offset of the buffer builder in guest memory."""
        self._checked_layout()
        return self._pointer

    @property
    def read_pointer(self) -> int:
        """Byte offset of the guest's four-byte read cursor."""
        return self._checked_layout()[1]

    @property
    def write_pointer(self) -> int:
        """Byte offset of the guest's four-byte write cursor."""
        return self._checked_layout()[2]

    def write(self, data: bytes) -> None:
        self._append(data, partial=False)

    def write_some(self, data: bytes) -> int:
        """Append as much as fits. A full buffer rejects nonempty input."""
        return self._append(data, partial=True)

    def _append(self, data: bytes, partial: bool) -> int:
        with self._memory._bytes() as mem:
            info, _, writer = self._layout(mem)
            n = len(data)
            free = info.capacity - info.written
            if partial and n:
                n = min(n, free)
                if not n:
                    raise BufferError("Buffer full")
            elif n > free:
                # Rust checks the whole allocation before the write cursor.
                limit = info.capacity if n > info.capacity else free
                raise InsufficientMemory(n, limit)
            area = _span(info.capacity, info.written, n)
            mem[info.start + area.start:info.start + area.stop] = data[:n]
            _CURSOR.pack_into(mem, writer, area.stop)
            return n

    def peek(self, size: int) -> bytes:
        """Read without advancing the cursor."""
        with self._memory._bytes() as mem:
            info, _, _ = self._layout(mem)
            area = _span(info.written, info.consumed, size)
            return bytes(mem[info.start + area.start:info.start + area.stop])

    def read(self, size: int | None = None) -> bytes:
        """Consume up to the write position. Reject short reads."""
        with self._memory._bytes() as mem:
            info, reader, _ = self._layout(mem)
            if size is None:
                size = info.written - info.consumed
            area = _span(info.written, info.consumed, size)
            data = bytes(mem[info.start + area.start:info.start + area.stop])
            _CURSOR.pack_into(mem, reader, area.stop)
            return data

    def reset(self) -> None:
        """Reset both positions. The data remains in memory."""
        with self._memory._bytes() as mem:
            _, reader, writer = self._layout(mem)
            _CURSOR.pack_into(mem, reader, 0)
            _CURSOR.pack_into(mem, writer, 0)


def contract_input(data: bytes) -> bytes:
    """Add the length header for a complete contract input."""
    return pack("<I", len(data)) + data


class ContractInput:
    """Feed a known number of bytes to a contract through one guest buffer."""

    def __init__(self, buffer: Buffer, source: BinaryIO, size: int):
        if type(size) is not int or not 0 <= size < 2**32:
            raise ValueError("Expected a u32 payload size")
        info = buffer.info
        if info.written or info.capacity < 4:
            raise ValueError("Expected an empty buffer of at least four bytes")
        self._buffer = buffer
        self._source = source
        self._remaining = size
        first = self._chunk(info.capacity - 4)
        buffer.write(pack("<I", size) + first)
        self._remaining -= len(first)

    def _chunk(self, capacity: int) -> bytes:
        size = min(self._remaining, capacity)
        if not size:
            return b""
        chunk = self._source.read(size)
        if not isinstance(chunk, bytes) or len(chunk) > size:
            raise ValueError("Expected a bounded binary read")
        if not chunk:
            raise EOFError("Contract input ended before its declared length")
        return chunk

    @property
    def remaining(self) -> int:
        """Payload bytes still to copy from the host."""
        return self._remaining

    def refill(self) -> int:
        """Handle __frnt__fill_buffer after the guest consumes this block."""
        info = self._buffer.info
        if info.consumed != info.written:
            raise ValueError("Guest has unread input")
        if not self._remaining:
            return 0
        if not info.capacity:
            raise ValueError("Empty buffer cannot accept a refill")
        chunk = self._chunk(info.capacity)
        self._buffer.reset()
        self._buffer.write(chunk)
        self._remaining -= len(chunk)
        return len(chunk)
