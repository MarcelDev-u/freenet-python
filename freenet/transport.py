"""Asynchronous WebSocket transport for Freenet node requests."""

import asyncio
import sys
from collections.abc import AsyncGenerator, Callable
from contextlib import contextmanager
from math import isfinite
from typing import TYPE_CHECKING, TypeVar

from . import wire

if sys.version_info >= (3, 11):
    from asyncio import timeout as deadline
else:
    from async_timeout import timeout as deadline


DEFAULT_URL = (
    "ws://127.0.0.1:7509/v1/contract/command?encodingProtocol=flatbuffers"
)
_T = TypeVar("_T", bound="Transport")


class TransportError(Exception):
    """The connection failed or the transport is closed."""


if sys.platform == "emscripten" and not TYPE_CHECKING:
    from ._browser import ClientConnection, State, connect as _DirectConnect
    WebSocketException = OSError
else:
    from websockets.asyncio.client import ClientConnection, connect
    from websockets.exceptions import WebSocketException
    from websockets.protocol import State

    class _DirectConnect(connect):
        def process_redirect(self, exc: Exception) -> Exception:
            # Send credentials only to the configured endpoint.
            return exc


@contextmanager
def _network():
    try:
        yield
    except asyncio.TimeoutError:
        raise
    except (OSError, WebSocketException, EOFError) as exc:
        raise TransportError("WebSocket operation failed") from exc


async def _send(ws: ClientConnection, payload: bytes) -> None:
    with _network():
        for frame in wire.frames(payload):
            await ws.send(frame)


async def _receive(ws: ClientConnection,
                   decoder: wire.Decoder) -> wire.Response:
    while True:
        with _network():
            frame = await ws.recv()
        if not isinstance(frame, bytes):
            raise wire.ProtocolError("Expected a binary frame")
        response = decoder.feed(frame)
        if response is not None:
            return response


def _requires_stream(frame: bytes) -> bool:
    # Combined GET and PUT replies have no flag for the new subscription.
    try:
        tag, request = wire._envelope(frame)
        if tag == 2:
            # Delegate messages can cause later replies on this socket.
            return request.scalar(0) == 1
        if tag != 1:
            return False
        kind = request.scalar(0)
        if kind in (1, 3):
            slot = 3 if kind == 1 else 2
            return bool(request.table(1).scalar(slot))
        return kind in (4, 5)
    except wire.ProtocolError:
        return False


class Transport:
    """Use one event loop per transport. Open connections on demand.

    The pool limits concurrent requests. Each stream has its own connection.
    The timeout includes the wait for a pool slot. For a stream, it applies
    only until the first response. Do not retry a write after a timeout
    without a check of the contract state.
    """

    def __init__(self, url: str = DEFAULT_URL, *, token: str | None = None,
                 timeout: float = 30, pool_size: int = 4,
                 max_size: int = 64 * 1024 * 1024):
        if not isinstance(pool_size, int) or pool_size < 1:
            raise ValueError("pool_size must be a positive integer")
        if not isinstance(max_size, int) or max_size < 1:
            raise ValueError("max_size must be a positive integer")
        if not isfinite(timeout) or timeout <= 0:
            raise ValueError("timeout must be positive and finite")
        self._headers = {"encoding-protocol": "flatbuffers"}
        if token is not None:
            if not token or not all("!" <= c <= "~" for c in token):
                raise ValueError("Invalid bearer token")
            self._headers["Authorization"] = f"Bearer {token}"
        self._url = url
        self._timeout = timeout
        self._max_size = max_size
        self._slots = asyncio.Semaphore(pool_size)
        self._idle: list[ClientConnection] = []
        self._sockets: set[ClientConnection] = set()
        self._closed = False

    def _ensure_open(self) -> None:
        if self._closed:
            raise TransportError("Transport is closed")

    async def __aenter__(self: _T) -> _T:
        self._ensure_open()
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.aclose()

    async def _open(self) -> ClientConnection:
        self._ensure_open()
        with _network():
            ws = await _DirectConnect(
                self._url, additional_headers=self._headers,
                max_size=self._max_size, compression=None,
                open_timeout=self._timeout, close_timeout=1,
            )
        if self._closed:
            await ws.close()
            raise TransportError("Transport closed during connection")
        self._sockets.add(ws)
        return ws

    async def _discard(self, ws: ClientConnection) -> None:
        await ws.close()
        self._sockets.discard(ws)

    async def aclose(self) -> None:
        """Close all connections, including active streams."""
        self._closed = True
        self._idle.clear()
        await asyncio.gather(*(self._discard(ws) for ws in self._sockets))

    async def _borrow(self) -> ClientConnection:
        self._ensure_open()
        while self._idle:
            ws = self._idle.pop()
            if ws.state == State.OPEN:
                return ws
            await self._discard(ws)
        return await self._open()

    async def request(
        self, frame: bytes, *,
        check: Callable[[wire.Response], None] | None = None,
    ) -> wire.Response:
        """Send a single request. Discard the socket if validation fails."""
        if _requires_stream(frame):
            raise wire.ProtocolError("Use stream for this request")
        async with deadline(self._timeout), self._slots:
            ws = await self._borrow()
            try:
                await _send(ws, frame)
                decoder = wire.Decoder(max_size=self._max_size)
                response = await _receive(ws, decoder)
                if response.kind in ("subscribe", "notification"):
                    raise wire.ProtocolError("Use stream for subscriptions")
                if check is not None:
                    check(response)
            except BaseException:
                await self._discard(ws)
                raise
            if not self._closed:
                self._idle.append(ws)
            return response

    async def stream(
        self, frame: bytes,
    ) -> AsyncGenerator[wire.Response, None]:
        """Yield the first reply and all subsequent updates.

        Use contextlib.aclosing to close the stream on early exit.
        """
        decoder = wire.Decoder(max_size=self._max_size)
        ws = None
        try:
            async with deadline(self._timeout):
                ws = await self._open()
                await _send(ws, frame)
                first = await _receive(ws, decoder)
            yield first
            while True:
                yield await _receive(ws, decoder)
        finally:
            if ws is not None:
                await self._discard(ws)
