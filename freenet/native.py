"""Send and receive bincode 1 messages on one native WebSocket."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator, Callable, Iterator
from contextlib import aclosing
from struct import pack, unpack_from
from typing import TypeVar

from websockets.asyncio.client import ClientConnection
from websockets.protocol import State

from .node import Node
from .streaming import payloads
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


class NativeSession:
    """Use one reader. The caller must match replies with requests."""

    def __init__(self, url: str = DEFAULT_URL, *, token: str | None = None,
                 timeout: float = 30, max_size: int = 64 * 1024 * 1024):
        self._node = Node(url, token=token, timeout=timeout, max_size=max_size)
        self._ws: ClientConnection | None = None
        self._started = False
        self._lock = asyncio.Lock()
        self._reading = False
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

    async def recv_stream(self) -> AsyncGenerator[bytes, None]:
        """Yield one serialized success result. Buffer errors for decoding."""
        if self._reading:
            raise RuntimeError("A native read is in progress")
        self._socket()
        self._reading = True
        complete = False
        try:
            prefix = bytearray()
            result = None
            parts = payloads(self._receive, self._node._max_size, raw=True)
            async with aclosing(parts):
                async for part in parts:
                    if result == 0:
                        yield part
                        continue
                    prefix.extend(part)
                    if len(prefix) < 8:
                        continue
                    result, tag = unpack_from("<II", prefix)
                    if result > 1 or (result == 0 and tag > 3):
                        raise ProtocolError("Invalid native response tag")
                    if result == 0:
                        yield bytes(prefix)
                        prefix.clear()
            if result is None:
                raise ProtocolError("Incomplete native response")
            if result == 1:
                from .errors import decode_error
                error = decode_error(bytes(prefix))
                complete = True
                raise error
            complete = True
        finally:
            self._reading = False
            if not complete:
                await self._abort()

    async def recv(self, *,
                   decode: Callable[[bytes], T] | None = None) -> bytes | T:
        """Read one complete result. Optionally decode the success bytes."""
        async with aclosing(self.recv_stream()) as stream:
            data = b"".join([part async for part in stream])
        return decode(data) if decode else data

    async def _finish(self, data: bytes, reason: str) -> None:
        async with self._lock:
            ws = self._ws
            if ws is None:
                return
            try:
                if ws.state is State.OPEN:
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
