"""Access Freenet contracts with raw bytes or a state codec."""

from __future__ import annotations

import asyncio
import json
import math
import re
from collections.abc import Mapping
from contextlib import aclosing
from dataclasses import dataclass
from functools import cached_property
from typing import (Any, AsyncGenerator, Callable, Generic, Literal, Protocol,
                    TypeVar, overload)

from . import wire
from .subscriptions import Subscriptions, _Pending
from .transport import TransportError, deadline
from .delegates import Delegates

T = TypeVar("T")
Key = wire.Key
Related = (Mapping[Key, bytes | None] | Mapping[str, bytes | None]
           | Mapping[bytes, bytes | None])


class StateCodec(Protocol[T]):
    """Accept a client codec or a contract record with the same methods."""

    def encode(self, value: T, /) -> bytes: ...
    def decode(self, data: bytes, /) -> T: ...


@dataclass(frozen=True)
class Codec(Generic[T]):
    """Convert between a Python value and a complete contract state."""

    encode: Callable[[T], bytes]
    decode: Callable[[bytes], T]


def _encode_json(value: Any) -> bytes:
    text = json.dumps(value, ensure_ascii=False, allow_nan=False,
                      separators=(",", ":"))
    return text.encode()


def _reject_constant(token: str) -> None:
    raise ValueError(f"Invalid JSON number: {token}")


def _finite_float(token: str) -> float:
    value = float(token)
    if not math.isfinite(value):
        raise ValueError("JSON number out of range")
    return value


# Skip literal backslashes and complete pairs. Check before duplicate
# keys can hide an invalid string.
_SURROGATE = re.compile(
    rb"\\\\|\\u[dD][89aAbB]..\\u[dD][c-fC-F]..|(\\u[dD][89a-fA-F])"
)


def _decode_json(data: bytes, *, object_pairs_hook=None,
                 parse_int=int, parse_float=_finite_float) -> Any:
    if b"\\ud" in data or b"\\uD" in data:
        if any(m[1] for m in _SURROGATE.finditer(data)):
            raise ValueError("Unpaired surrogate in JSON")
    return json.loads(data.decode(), parse_constant=_reject_constant,
                      parse_float=parse_float, parse_int=parse_int,
                      object_pairs_hook=object_pairs_hook)


def _raw(data: bytes) -> bytes:
    if not isinstance(data, bytes):
        raise TypeError("The raw state must be bytes.")
    return data


RAW = Codec[bytes](_raw, _raw)
TEXT = Codec[str](str.encode, bytes.decode)
JSON = Codec[Any](_encode_json, _decode_json)


@dataclass(frozen=True)
class RelatedUpdate:
    """Raw dependency data. An absent field is None."""

    related_to: bytes
    state: bytes | None
    delta: bytes | None


class DeltaError(ValueError):
    """The application cannot apply an update to the current state."""


def _check(response: wire.Response, kind: str, key: bytes) -> None:
    if not response._matches_kind(kind):
        raise wire.ProtocolError(f"Expected {kind}. Got {response.kind}.")
    if response.key != key:
        raise wire.ProtocolError("The response has a different contract key.")


class Client(Delegates, Subscriptions):
    """Send contract operations through a Freenet node."""

    @cached_property
    def _hashes(self) -> dict[bytes, bytes]:
        return {}

    def _remember(self, key: bytes, digest: bytes) -> None:
        if len(self._hashes) >= 1024 and key not in self._hashes:
            self._hashes.pop(next(iter(self._hashes)))
        self._hashes[key] = digest

    async def get(self, key: Key, *,
                  fetch_contract: bool = False) -> wire.Response:
        """Get the full state. Optionally get the code and parameters."""
        key = wire.decode_key(key)
        frame = wire.get(key, fetch_contract=fetch_contract)
        result = await self.request(
            frame, check=lambda response: _check(response, "get", key)
        )
        if result.code_hash is not None:
            self._remember(key, result.code_hash)
        return result

    async def _put_missing(self, code: bytes, state: bytes, parameters: bytes,
                           related: Related) -> wire.Response:
        from . import bincode
        from .native import NativeSession

        # FlatBuffers reads every listed dependency as present, even b"".
        self._ensure_open()
        digest = wire.code_hash(code)
        key = wire._instance(digest, parameters)
        states: dict[Key, bytes | None] = dict(related.items())
        frame = bincode.put(code, state, parameters, related=states)
        auth = self._headers.get("Authorization")
        session = NativeSession(self._url, timeout=self._timeout,
                                token=auth[7:] if auth else None,
                                max_size=self._max_size)
        async with deadline(self._timeout), self._slots:
            self._ensure_open()
            async with session:
                self._ensure_open()
                ws = session._socket()
                self._sockets.add(ws)
                try:
                    await session.send(frame)
                    result = await session.recv(decode=bincode.decode)
                finally:
                    self._sockets.discard(ws)
        if not isinstance(result, wire.Response):
            raise wire.ProtocolError("Expected a native PUT response")
        _check(result, "put", key)
        if result.code_hash != digest:
            raise wire.ProtocolError("Unexpected contract code hash")
        self._remember(key, digest)
        return result

    async def put(self, code: bytes, state: bytes, *,
                  parameters: bytes = b"",
                  related: Related | None = None) -> wire.Response:
        """Publish a contract. Supply related states as raw bytes."""
        supplied: dict[Key, bytes] = {}
        if related is not None:
            for address, value in related.items():
                if value is None:
                    return await self._put_missing(code, state, parameters,
                                                   related)
                supplied[address] = value
        key, digest, frame = wire._prepare_put(code, state, parameters,
                                               supplied)
        result = await self.request(
            frame, check=lambda response: _check(response, "put", key)
        )
        self._remember(key, digest)
        return result

    async def update(self, key: Key, data: bytes, *,
                     delta: bool = False, extra_delta: bytes | None = None,
                     related_to: Key | None = None,
                     code_hash: bytes | None = None) -> wire.Response:
        """Send a state, a delta, or both. Fetch missing code hashes."""
        code_hash = wire._update_hash(key, code_hash)
        key = wire.decode_key(key)
        if delta and extra_delta is not None:
            raise ValueError("A delta cannot have an extra delta")
        if related_to is not None:
            related_to = wire.decode_key(related_to)
        known = self._hashes.get(key)
        if code_hash is None:
            code_hash = known
        elif known is not None and known != code_hash:
            raise ValueError("Code hash does not match the contract")
        if code_hash is None:
            result = await self.get(key, fetch_contract=True)
            code_hash = result.code_hash
            if code_hash is None:
                raise wire.ProtocolError("The node did not supply the code")
        frame = wire.update(key, data, code_hash=code_hash, delta=delta,
                            extra_delta=extra_delta, related_to=related_to)
        return await self.request(
            frame, check=lambda response: _check(response, "update", key)
        )

    async def subscribe(
        self, key: Key, *, summary: bytes = b"", reconnect_attempts: int = 0,
    ) -> AsyncGenerator[wire.Response, None]:
        """Resume with a fresh snapshot after a transport failure."""
        if type(reconnect_attempts) is not int or reconnect_attempts < 0:
            raise ValueError("Use a nonnegative reconnect count")
        key = wire.decode_key(key)
        frame = wire.subscribe(key, summary)
        acknowledged = False
        for attempt in range(reconnect_attempts + 1):
            try:
                if acknowledged:
                    # Reusing the original summary can replay a delta.
                    async with self._resume(key) as sub:
                        yield wire.Response("notification", key,
                                            sub.initial.data)
                        async for event in sub:
                            yield event
                else:
                    async with aclosing(self.stream(frame)) as stream:
                        pending = _Pending(self._max_size)
                        async with deadline(self._timeout):
                            async for response in stream:
                                if response.kind != "notification":
                                    _check(response, "subscribe", key)
                                    break
                                _check(response, "notification", key)
                                pending.add(response)
                            else:
                                raise wire.ProtocolError("Missing subscribe")
                        acknowledged = True
                        yield response
                        while pending.events:
                            yield pending.events.popleft()
                        async for response in stream:
                            _check(response, "notification", key)
                            yield response
                return
            except (TransportError, asyncio.TimeoutError):
                if self._closed or attempt == reconnect_attempts:
                    raise
                await asyncio.sleep(0.1 * 2 ** min(attempt, 5))
                self._ensure_open()

    @overload
    def contract(self, key: Key) -> Contract[bytes]: ...

    @overload
    def contract(self, key: Key, codec: StateCodec[T]) -> Contract[T]: ...

    def contract(self, key: Key,
                 codec: StateCodec[Any] = RAW) -> Contract[Any]:
        """Bind a key and a codec without a network request."""
        return Contract(self, key, codec)

    def __getitem__(self, key: Key) -> Contract[bytes]:
        return self.contract(key)

    @overload
    async def deploy(
        self, code: bytes, state: bytes, *, parameters: bytes = b"",
        related: Related | None = None,
    ) -> Contract[bytes]: ...

    @overload
    async def deploy(self, code: bytes, state: T, *, codec: StateCodec[T],
                     parameters: bytes = b"",
                     related: Related | None = None) -> Contract[T]: ...

    async def deploy(self, code: bytes, state: Any, *,
                     codec: StateCodec[Any] = RAW,
                     parameters: bytes = b"",
                     related: Related | None = None) -> Contract[Any]:
        """Publish a contract and return its typed handle."""
        response = await self.put(code, codec.encode(state),
                                  parameters=parameters, related=related)
        assert response.key is not None
        return self.contract(response.key, codec)


class _Unset:
    pass


_UNSET = _Unset()


class Contract(Generic[T]):
    """Read and update one contract with a specified state codec."""

    def __init__(self, client: Client, key: Key, codec: StateCodec[T]) -> None:
        self.client = client
        self.key = wire.decode_key(key)
        self._target = key if isinstance(key, wire.ContractKey) else self.key
        self.codec = codec

    @property
    def address(self) -> str:
        """Return the Base58 contract key."""
        return wire.encode_key(self.key)

    async def read(self) -> T:
        """Read and decode the current state."""
        response = await self.client.get(self.key)
        return self.codec.decode(response.data)

    async def write(self, state: T, *,
                    extra_delta: bytes | None = None) -> wire.Response:
        """Submit a complete state and an optional binary delta."""
        return await self.client.update(self._target, self.codec.encode(state),
                                        extra_delta=extra_delta)

    async def update_related(
        self, key: Key, data: bytes, *, delta: bool = False,
        extra_delta: bytes | None = None,
    ) -> wire.Response:
        """Send the related contract data to this contract."""
        return await self.client.update(self._target, data, related_to=key,
                                        delta=delta, extra_delta=extra_delta)

    async def delta(self, data: bytes) -> wire.Response:
        """Submit a delta in the format that the contract requires."""
        return await self.client.update(self._target, data, delta=True)

    @overload
    def watch(
        self, *,
        summary: bytes = b"",
        initial: T | _Unset = _UNSET,
        reduce: Callable[[T, bytes], T] | None = None,
        reconnect_attempts: int = 0,
        include_related: Literal[False] = False,
    ) -> AsyncGenerator[T, None]: ...

    @overload
    def watch(
        self, *,
        summary: bytes = b"",
        initial: T | _Unset = _UNSET,
        reduce: Callable[[T, bytes], T] | None = None,
        reconnect_attempts: int = 0,
        include_related: bool,
    ) -> AsyncGenerator[T | RelatedUpdate, None]: ...

    async def watch(
        self, *,
        summary: bytes = b"",
        initial: T | _Unset = _UNSET,
        reconnect_attempts: int = 0,
        reduce: Callable[[T, bytes], T] | None = None,
        include_related: bool = False,
    ) -> AsyncGenerator[T | RelatedUpdate, None]:
        """Yield each new state. This operation does not fetch a snapshot.

        Set include_related to receive raw dependency updates.
        Supply the base state that matches the summary for an initial delta.
        Use contextlib.aclosing if you stop the loop early.
        """
        state = initial
        options = {}
        if type(reconnect_attempts) is not int or reconnect_attempts:
            options["reconnect_attempts"] = reconnect_attempts
        events = self.client.subscribe(self.key, summary=summary, **options)
        async with aclosing(events):
            async for event in events:
                if event.kind == "subscribe":
                    continue
                if event.related_to is not None:
                    if not include_related:
                        raise DeltaError("Set include_related=True to receive "
                                         "related updates.")
                    yield RelatedUpdate(
                        event.related_to,
                        None if event.delta else event.data,
                        event.data if event.delta else event.extra_delta,
                    )
                    continue
                if event.delta:
                    if reduce is None or isinstance(state, _Unset):
                        raise DeltaError("A delta needs a base and a reducer.")
                    state = reduce(state, event.data)
                else:
                    state = self.codec.decode(event.data)
                yield state
