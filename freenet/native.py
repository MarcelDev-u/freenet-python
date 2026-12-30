"""Send and receive bincode 1 messages on one native WebSocket."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator, Callable, Iterator
from contextlib import aclosing
from struct import pack, unpack_from
from typing import TypeVar

from .transport import ClientConnection
from .transport import State

from .node import Node
from .streaming import StreamHeader, _Full, _Inbox, _Reply
from .transport import DEFAULT_URL, TransportError, _network, deadline
from .wire import CHUNK_SIZE, CHUNK_THRESHOLD, MAX_CHUNKS, ProtocolError

T = TypeVar("T")


def _frames(data: bytes, stream_id: int) -> Iterator[bytes]:
    if len(data) <= CHUNK_THRESHOLD:
        yield data
        return
    total = (len(data) + CHUNK_SIZE - 1) // CHUNK_SIZE
    if total > MAX_CHUNKS:
        raise ProtocolError("Native request exceeds the stream limit")
    view = memoryview(data)
    for index in range(total):
        start = index * CHUNK_SIZE
        part = view[start:start + CHUNK_SIZE]
        yield pack("<IIIIQ", 6, stream_id, index, total, len(part)) + part


class NativeStream:
    """Read one reply. Use a separate handle for each concurrent reader."""

    def __init__(self, session: NativeSession, reply: _Reply):
        self._session = session
        self._reply = reply
        self._parts = session._consume(reply)
        self._reader: asyncio.Task | None = None

    @property
    def header(self) -> StreamHeader | None:
        return self._reply.header

    @property
    def stream_id(self) -> int | None:
        return self._reply.stream_id

    @property
    def total_bytes(self) -> int | None:
        return self.header.total_bytes if self.header else None

    def __aiter__(self) -> NativeStream:
        return self

    async def __anext__(self) -> bytes:
        if self._reader is not None:
            raise RuntimeError("The handle already has a reader")
        self._reader = asyncio.current_task()
        try:
            return await anext(self._parts)
        finally:
            self._reader = None

    async def assemble(self) -> bytes:
        """Read all remaining bytes from this reply."""
        return b"".join([part async for part in self])

    async def aclose(self) -> None:
        """Discard the rest of this reply and keep the session open."""
        self._session._inbox.cancel(self._reply)
        if self._reader is not None:
            self._reader.cancel()
        else:
            await self._parts.aclose()


class NativeSession:
    """Claim one reply at a time. Match each reply to its request."""

    def __init__(self, url: str = DEFAULT_URL, *, token: str | None = None,
                 timeout: float = 30, max_size: int = 64 * 1024 * 1024):
        self._node = Node(url, token=token, timeout=timeout, max_size=max_size)
        # Account for the native header or chunk envelope on the socket.
        self._node._max_size = max(89, max_size + 28)
        self._ws: ClientConnection | None = None
        self._started = False
        self._lock = asyncio.Lock()
        self._reading = False
        self._read_lock = asyncio.Lock()
        self._inbox = _Inbox(max_size)
        self._pending: bytes | str | None = None
        self._next_id = 0

    async def __aenter__(self) -> NativeSession:
        if self._started:
            raise RuntimeError("Use a new session for each connection")
        self._started = True
        async with deadline(self._node._timeout):
            self._ws = await self._node._open()
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        if exc_type is None:
            await self.close()
        else:
            await self._abort()

    def _socket(self) -> ClientConnection:
        if self._ws is None:
            raise TransportError("Native session is not open")
        return self._ws

    async def _abort(self) -> None:
        self._ws = None
        self._pending = None
        self._inbox.clear()
        await self._node.aclose()

    async def send(self, request: T, *,
                   encode: Callable[[T], bytes] | None = None) -> None:
        """Send one serialized ClientRequest or use the supplied encoder."""
        data = encode(request) if encode else request
        if not isinstance(data, bytes):
            raise TypeError("Expected a bincode request as bytes")
        if len(data) < 4:
            raise ProtocolError("Missing request tag")
        async with self._lock:
            ws = self._socket()
            stream_id = self._next_id
            if len(data) > CHUNK_THRESHOLD:
                self._next_id = (stream_id + 1) % 2**32
            try:
                async with deadline(self._node._timeout):
                    with _network():
                        for frame in _frames(data, stream_id):
                            await ws.send(frame)
            except BaseException:
                await self._abort()
                raise

    async def _receive(self) -> bytes | str:
        async with deadline(self._node._timeout):
            with _network():
                return await self._socket().recv()

    async def _wait(self, reply: _Reply | None = None, *,
                    select: Callable[[_Reply], bool] | None = None) -> None:
        def ready() -> bool:
            self._socket()
            if reply is None:
                assert select is not None
                return any(map(select, self._inbox.waiting))
            return bool(reply.parts) or reply.complete

        queue = self._inbox
        while not ready():
            async with self._read_lock:
                # A different reader can receive this reply before the lock.
                if ready():
                    return
                if self._pending is None:
                    self._pending = await self._receive()
                    self._socket()
                try:
                    queue.push(self._pending)
                except _Full:
                    # recv() holds the only claim. It cannot consume a
                    # second reply to make space for the first one.
                    if self._reading and not any(
                            r is not reply and r not in queue.waiting
                            and not r.cancelled for r in queue.active):
                        raise
                    queue.space.clear()
                else:
                    self._pending = None
                    continue
            # Release the read lock so other handles can drain their data.
            async with deadline(self._node._timeout):
                await queue.space.wait()

    async def _claim(self, select: Callable[[_Reply], bool]) -> NativeStream:
        self._socket()
        try:
            await self._wait(select=select)
            queue = self._inbox.waiting
            reply = next(filter(select, queue))
            queue.remove(reply)
            return NativeStream(self, reply)
        except BaseException:
            await self._abort()
            raise

    async def next_stream(self, *, header_only: bool = False) -> NativeStream:
        """Claim the next reply, optionally waiting for a stream header."""
        if self._reading:
            raise RuntimeError("A native read is in progress")
        self._reading = True
        try:
            return await self._claim(
                lambda r: not header_only or r.header is not None)
        finally:
            self._reading = False

    async def recv_stream(
        self, *, first_complete: bool = False,
    ) -> AsyncGenerator[bytes, None]:
        """Yield one serialized success result. Buffer errors for decoding."""
        if self._reading:
            raise RuntimeError("A native read is in progress")
        self._reading = True
        try:
            handle = await self._claim(
                lambda r: not first_complete or r.complete)
            async with aclosing(handle) as stream:
                async for part in stream:
                    yield part
        finally:
            self._reading = False

    async def _consume(self, reply: _Reply) -> AsyncGenerator[bytes, None]:
        complete = False
        try:
            prefix = bytearray()
            result = None
            while True:
                await self._wait(reply)
                if not reply.parts:
                    break
                part = self._inbox.pop(reply)
                if result == 0:
                    yield part
                    continue
                if result == 1 or len(prefix) + len(part) < 8:
                    prefix.extend(part)
                    continue
                if prefix:
                    part = bytes(prefix) + part
                    prefix.clear()
                result, tag = unpack_from("<II", part)
                if result > 1 or (result == 0 and tag > 3):
                    raise ProtocolError("Invalid native response tag")
                if result == 0:
                    yield part
                else:
                    prefix.extend(part)
            if result is None:
                raise ProtocolError("Incomplete native response")
            if result == 1:
                from .errors import decode_error
                error = decode_error(bytes(prefix))
                complete = True
                raise error
            complete = True
        except (GeneratorExit, asyncio.CancelledError):
            self._inbox.cancel(reply)
            raise
        except BaseException:
            if not complete:
                await self._abort()
            raise
        finally:
            if complete:
                self._inbox.release(reply)

    async def recv(self, *, first_complete: bool = False,
                   decode: Callable[[bytes], T] | None = None) -> bytes | T:
        """Read one complete result. Optionally decode the success bytes."""
        parts = self.recv_stream(first_complete=first_complete)
        async with aclosing(parts) as stream:
            data = b"".join([part async for part in stream])
        return decode(data) if decode else data

    async def _finish(self, data: bytes, reason: str) -> None:
        async with self._lock:
            ws = self._ws
            if ws is None:
                return
            try:
                if ws.state == State.OPEN:
                    async with deadline(self._node._timeout):
                        with _network():
                            await ws.send(data)
                            await ws.close(reason=reason)
            finally:
                await self._abort()

    async def disconnect(self, cause: str | None = None) -> None:
        """Send Disconnect and close the WebSocket with an optional reason."""
        data = pack("<I?", 2, cause is not None)
        if cause is not None:
            text = cause.encode()
            if len(text) > 123:
                raise ValueError("The close reason exceeds 123 UTF-8 bytes")
            data += pack("<Q", len(text)) + text
        await self._finish(data, cause or "")

    async def close(self) -> None:
        """Send Close and release the connection."""
        await self._finish(pack("<I", 5), "")

    aclose = close
