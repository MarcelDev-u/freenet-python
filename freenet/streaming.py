"""Route native responses by stream ID on one WebSocket."""

from __future__ import annotations

import asyncio
from collections import deque
from collections.abc import AsyncGenerator
from contextlib import aclosing
from dataclasses import dataclass, field
from struct import unpack_from
from typing import Literal
from weakref import finalize

from .wire import CHUNK_SIZE, MAX_CHUNKS, ProtocolError, StreamError


@dataclass(frozen=True)
class StreamHeader:
    """Describe the serialized result that follows a native header."""

    stream_id: int
    total_bytes: int
    content: Literal["get", "raw"]
    key: bytes | None = None
    code_hash: bytes | None = None
    includes_contract: bool | None = None


class _Channel:
    def __init__(self) -> None:
        self.queue: asyncio.Queue[bytes | None] = asyncio.Queue()
        self.closed = False

    def close(self, discard: bool = False) -> None:
        if discard:
            while not self.queue.empty():
                self.queue.get_nowait()
        if discard or not self.closed:
            self.closed = True
            self.queue.put_nowait(None)


class WsStreamSender:
    """Supply ordered bytes on the reader's event loop."""

    def __init__(self, channel: _Channel):
        self._channel = channel

    def send_chunk(self, data: bytes) -> None:
        if self._channel.closed:
            raise StreamError("channel_closed", "Stream channel closed")
        if not isinstance(data, bytes):
            raise TypeError("Expected bytes")
        self._channel.queue.put_nowait(data)

    def close(self) -> None:
        """End the stream after the last queued chunk."""
        self._channel.close()

    def __enter__(self) -> WsStreamSender:
        return self

    def __exit__(self, *args) -> None:
        self.close()


class _ChunkReader(AsyncGenerator[bytes, None]):
    """Own the receiver even before the first read."""

    def __init__(self, handle: WsStreamHandle):
        self._parts = handle._read()
        # A generator closed before its first read skips its finally block.
        self._discard = finalize(self, handle._channel.close, discard=True)
        self._discard.atexit = False

    async def asend(self, value: None) -> bytes:
        return await self._parts.asend(value)

    async def athrow(self, *args) -> bytes:
        try:
            return await self._parts.athrow(*args)
        finally:
            # A rejected throw leaves the active reader in control.
            if getattr(self._parts, "ag_frame", None) is None:
                self._discard()

    async def aclose(self) -> None:
        await self._parts.aclose()
        self._discard()


class WsStreamHandle:
    """Consume ordered chunks incrementally or assemble one complete reply."""

    def __init__(self, header: StreamHeader, channel: _Channel):
        self.header = header
        self._channel = channel
        self._claimed = False

    @property
    def content(self) -> Literal["get", "raw"]:
        return self.header.content

    @property
    def total_bytes(self) -> int:
        return self.header.total_bytes

    def close(self) -> None:
        """Discard unread chunks and wake a waiting reader."""
        self._channel.close(discard=True)

    def into_stream(self) -> AsyncGenerator[bytes, None]:
        """Claim this handle once. Incremental reads do not check the size."""
        if self._claimed:
            raise RuntimeError("Stream already claimed")
        self._claimed = True
        return _ChunkReader(self)

    def __aiter__(self) -> AsyncGenerator[bytes, None]:
        return self.into_stream()

    async def _read(self) -> AsyncGenerator[bytes, None]:
        try:
            while True:
                data = await self._channel.queue.get()
                if data is None:
                    return
                yield data
        finally:
            self.close()

    async def assemble(self) -> bytes:
        stream = self.into_stream()
        expected = self.total_bytes
        if expected > CHUNK_SIZE * MAX_CHUNKS:
            self.close()
            raise StreamError("overflow", "Stream exceeds protocol maximum",
                              received=0, expected=CHUNK_SIZE * MAX_CHUNKS)
        result = bytearray()
        async with aclosing(stream):
            async for data in stream:
                size = len(result) + len(data)
                if size > expected + CHUNK_SIZE:
                    raise StreamError("overflow",
                                      f"Received {size}, expected {expected}",
                                      received=size, expected=expected)
                result.extend(data)
        if len(result) < expected:
            raise StreamError("truncated",
                              f"Received {len(result)}, expected {expected}",
                              received=len(result), expected=expected)
        return bytes(result)


def ws_stream_pair(header: StreamHeader) -> tuple[WsStreamHandle,
                                                  WsStreamSender]:
    """Pair a local sender and reader. Close the sender to signal EOF."""
    size = header.total_bytes
    if type(size) is not int or not 0 <= size < 2**64:
        raise ValueError("Expected an unsigned 64-bit length")
    channel = _Channel()
    handle = WsStreamHandle(header, channel)
    sender = WsStreamSender(channel)
    finalize(sender, channel.close).atexit = False
    finalize(handle, channel.close, discard=True).atexit = False
    return handle, sender


def _header(frame: bytes, limit: int) -> StreamHeader:
    if len(frame) < 24:
        raise ProtocolError("Incomplete native stream header")
    number, size, kind = unpack_from("<IQI", frame, 8)
    if not 8 <= size <= limit:
        raise ProtocolError("Invalid native stream size")
    if kind == 1 and len(frame) == 24:
        return StreamHeader(number, size, "raw")
    if kind or len(frame) != 89 or frame[88] > 1 or size < 85:
        raise ProtocolError("Invalid GET stream header")
    return StreamHeader(number, size, "get", frame[24:56], frame[56:88],
                        bool(frame[88]))


class _Full(ProtocolError):
    """Retry the current frame when a reader frees space."""


@dataclass(eq=False)
class _Reply:
    stream_id: int | None
    header: StreamHeader | None = None
    parts: deque[bytes] = field(default_factory=deque)
    pending: dict[int, bytes] = field(default_factory=dict)
    prefix: int = 0
    index: int = 0
    count: int | None = None
    received: int = 0
    cancelled: bool = False

    @property
    def complete(self) -> bool:
        return self.stream_id is None or self.index == self.count

    def append(self, index: int, total: int, data: bytes, limit: int,
               available: int) -> None:
        if (index < self.index or index in self.pending
                or not index < total <= MAX_CHUNKS
                or self.count not in (None, total)
                or not 0 < len(data) <= CHUNK_SIZE):
            raise ProtocolError("Invalid native chunk")
        end = self.received + len(data)
        if end > limit:
            raise ProtocolError("Native response exceeds the limit")
        if self.header:
            size = self.header.total_bytes
            remaining = total - self.index - len(self.pending) - 1
            if not remaining <= size - end <= remaining * CHUNK_SIZE:
                raise ProtocolError("Incorrect stream length")
        if not self.cancelled and len(data) > available:
            raise _Full("Native receive buffer is full")
        self.count = total
        self.received = end
        self.pending[index] = data if not self.cancelled else data[:77]
        while self.index in self.pending:
            part = self.pending.pop(self.index)
            self._check_prefix(part)
            self.index += 1
            if not self.cancelled:
                self.parts.append(part)

    def _check_prefix(self, data: bytes) -> None:
        if not self.header or self.header.content != "get":
            return
        if self.prefix < 77:
            # Compare the tags and key in payload order.
            expected = (bytes(12) + (self.header.key or b"")
                        + (self.header.code_hash or b"")
                        + bytes([bool(self.header.includes_contract)]))
            end = self.prefix + len(data)
            if not data.startswith(expected[self.prefix:end]):
                raise ProtocolError("GET metadata differs from response")
            self.prefix = end


class _Inbox:
    """Keep replies in arrival order. Only one task can add frames."""

    def __init__(self, limit: int, capacity: int = 8):
        self.limit = limit
        self.capacity = capacity
        self.space = asyncio.Event()
        self.waiting: deque[_Reply] = deque()
        self.active: set[_Reply] = set()
        self.buffered = 0

    def clear(self) -> None:
        for reply in self.active:
            reply.parts.clear()
            reply.pending.clear()
        self.space.set()
        self.active.clear()
        self.waiting.clear()
        self.buffered = 0

    def cancel(self, reply: _Reply) -> None:
        if reply not in self.active or reply.cancelled:
            return
        reply.cancelled = True
        self.space.set()
        while reply.parts:
            self.pop(reply)
        # Only a GET prefix can affect metadata after cancellation.
        for index, data in reply.pending.items():
            self.buffered -= len(data)
            reply.pending[index] = data[:77]
        if reply.complete:
            self.release(reply)

    def release(self, reply: _Reply) -> None:
        self.active.discard(reply)
        self.space.set()

    def _new(self, reply: _Reply) -> None:
        if len(self.active) >= self.capacity:
            raise _Full("Too many pending native responses")
        self.active.add(reply)
        self.waiting.append(reply)

    def push(self, frame: bytes | str) -> None:
        if not isinstance(frame, bytes) or len(frame) < 8:
            raise ProtocolError("Invalid native frame")
        result, tag = unpack_from("<II", frame)
        if result or tag not in (4, 5):
            if len(frame) > self.limit:
                raise ProtocolError("Native response exceeds the limit")
            if self.buffered + len(frame) > self.limit:
                raise _Full("Native receive buffer is full")
            self._new(_Reply(None, parts=deque([frame])))
            self.buffered += len(frame)
        else:
            if len(frame) < 12:
                raise ProtocolError("Missing native stream ID")
            number, = unpack_from("<I", frame, 8)
            reply = next((r for r in self.active if r.stream_id == number),
                         None)
            limit = min(self.limit, CHUNK_SIZE * MAX_CHUNKS)
            if tag == 5:
                if reply is not None:
                    raise ProtocolError("Duplicate stream header")
                self._new(_Reply(number, _header(frame, limit)))
                return
            if len(frame) < 28:
                raise ProtocolError("Incomplete chunk")
            index, count, size = unpack_from("<IIQ", frame, 12)
            if size != len(frame) - 28:
                raise ProtocolError("Incorrect native chunk size")
            fresh = reply is None
            if reply is None:
                reply = _Reply(number)
            reply.append(index, count, frame[28:], limit,
                         self.limit - self.buffered)
            if fresh:
                self._new(reply)
            if reply.cancelled:
                if reply.complete:
                    self.release(reply)
                return
            self.buffered += size

    def pop(self, reply: _Reply) -> bytes:
        part = reply.parts.popleft()
        self.buffered -= len(part)
        self.space.set()
        return part


async def payloads(receive, limit, key=None, *, raw=False):
    """Read one response from a dedicated socket."""
    inbox = _Inbox(limit, capacity=1)
    inbox.push(await receive())
    reply = inbox.waiting.popleft()
    header = reply.header
    if not raw and header and header.content == "get":
        if header.key != key or header.includes_contract:
            raise ProtocolError("Unexpected GET stream metadata")
    while True:
        if reply.parts:
            yield inbox.pop(reply)
        elif reply.complete:
            return
        else:
            inbox.push(await receive())
