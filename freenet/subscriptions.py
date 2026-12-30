"""Manage one subscription on a dedicated WebSocket."""

from __future__ import annotations

from collections import deque
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from functools import partial
from typing import AsyncContextManager

from .transport import ClientConnection

from . import wire
from .transport import Transport, _receive, _send, deadline


class _Pending:
    """Bound notifications until the node confirms the subscription."""

    def __init__(self, key: bytes, limit: int):
        self.key = key
        self.events: deque[wire.Response] = deque()
        self.remaining = limit
        self.count = 0

    async def read_until(
        self, read: Callable[[], Awaitable[wire.Response]], kind: str,
    ) -> wire.Response:
        while True:
            try:
                event = await read()
            except StopAsyncIteration as exc:
                raise wire.ProtocolError(f"Missing {kind} reply") from exc
            if event.key != self.key:
                raise wire.ProtocolError("Unexpected subscription key")
            if event._matches_kind(kind):
                return event
            if event.kind != "notification":
                raise wire.ProtocolError(f"Expected {kind} reply")
            self._add(event)

    def _add(self, event: wire.Response) -> None:
        self.remaining -= len(event.data) + len(event.extra_delta or b"")
        self.count += 1
        if self.remaining < 0 or self.count > 64:
            raise wire.ProtocolError("Too many early updates")
        self.events.append(event)

    def reset_base(self) -> None:
        # The new base covers only the main contract. Keep both limits.
        self.events = deque(item for item in self.events
                            if item.related_to is not None)


class Subscription:
    """Read notifications after the initial response. Use one reader."""

    def __init__(self, client: Transport, ws: ClientConnection,
                 decoder: wire.Decoder, initial: wire.Response,
                 pending: deque[wire.Response]):
        self.initial = initial
        self._pending = pending
        self._client = client
        self._ws = ws
        self._decoder = decoder
        self._reading = False
        self._closed = False

    def __aiter__(self) -> Subscription:
        return self

    def _check_reader(self) -> None:
        if self._reading:
            raise RuntimeError("A subscription read is in progress")

    async def _read(self) -> wire.Response:
        event = await _receive(self._ws, self._decoder)
        if event.key != self.initial.key:
            raise wire.ProtocolError("Unexpected subscription key")
        return event

    async def __anext__(self) -> wire.Response:
        if self._closed:
            raise StopAsyncIteration
        self._check_reader()
        if self._pending:
            return self._pending.popleft()
        self._reading = True
        try:
            event = await self._read()
            if event.kind != "notification":
                raise wire.ProtocolError("Expected a notification")
            return event
        except BaseException:
            await self.aclose()
            raise
        finally:
            self._reading = False

    async def aclose(self) -> None:
        """Drop this connection without a protocol exchange."""
        if not self._closed:
            self._closed = True
            self._pending.clear()
            await self._client._discard(self._ws)

    async def unsubscribe(self) -> bool:
        """Wait for the node to confirm removal. Always close the socket."""
        if self._closed:
            return False
        self._check_reader()
        self._reading = True
        try:
            key = self.initial.key
            assert key is not None
            async with deadline(self._client._timeout):
                await _send(self._ws, wire.unsubscribe(key))
                while True:
                    event = await self._read()
                    if event.kind == "notification":
                        continue
                    if event.kind != "unsubscribe":
                        raise wire.ProtocolError("Expected unsubscribe reply")
                    return bool(event.was_subscribed)
        finally:
            await self.aclose()


class Subscriptions(Transport):
    """Use a separate connection for each subscription."""

    @asynccontextmanager
    async def _subscription(
        self, key: bytes, kind: str, frame: bytes, confirm: bool,
        *, resume: bool = False,
    ) -> AsyncIterator[Subscription]:
        decoder = wire.Decoder(max_size=self._max_size)
        pending = _Pending(key, self._max_size)
        ws = None
        try:
            async with deadline(self._timeout):
                ws = await self._open()
                await _send(ws, frame)
                del frame
                read = partial(_receive, ws, decoder)
                first = await pending.read_until(read, kind)
                if resume:
                    pending.reset_base()
                if confirm:
                    await _send(ws, wire.subscribe(key))
                    await pending.read_until(read, "subscribe")
        except BaseException:
            if ws is not None:
                await self._discard(ws)
            raise
        sub = Subscription(self, ws, decoder, first, pending.events)
        try:
            yield sub
        finally:
            await sub.aclose()

    def subscription(
        self, key: wire.Key, *, summary: bytes = b"",
    ) -> AsyncContextManager[Subscription]:
        """Subscribe to updates without a snapshot."""
        instance = wire.decode_key(key)
        frame = wire.subscribe(instance, summary)
        return self._subscription(instance, "subscribe", frame, False)

    def _resume(self, key: bytes) -> AsyncContextManager[Subscription]:
        frame = wire.get(key, subscribe=True, blocking_subscribe=True)
        return self._subscription(key, "get", frame, True, resume=True)

    def get_and_subscribe(
        self, key: wire.Key, *, fetch_contract: bool = False,
        blocking: bool = True, confirm: bool = True,
    ) -> AsyncContextManager[Subscription]:
        """Request the current state and a subscription in one operation."""
        instance = wire.decode_key(key)
        frame = wire.get(instance, fetch_contract=fetch_contract,
                         subscribe=True, blocking_subscribe=blocking)
        return self._subscription(instance, "get", frame, confirm)

    def put_and_subscribe(
        self, code: bytes, state: bytes, *, parameters: bytes = b"",
        blocking: bool = True, confirm: bool = True,
        related: wire.Related | None = None,
    ) -> AsyncContextManager[Subscription]:
        """Publish the contract and request notifications."""
        key, frame = wire.put_request(
            code, state, parameters, related=related,
            subscribe=True, blocking_subscribe=blocking,
        )
        return self._subscription(key, "put", frame, confirm)
