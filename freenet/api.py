"""Access Freenet contracts with raw bytes or a state codec."""

from __future__ import annotations

import json
from contextlib import aclosing
from dataclasses import dataclass
from typing import Any, AsyncGenerator, Callable, Generic, TypeVar, overload

from . import wire
from .subscriptions import Subscriptions
from .delegates import Delegates

T = TypeVar("T")
Key = str | bytes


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


def _decode_json(data: bytes) -> Any:
    return json.loads(data.decode(), parse_constant=_reject_constant)


def _raw(data: bytes) -> bytes:
    if not isinstance(data, bytes):
        raise TypeError("The raw state must be bytes.")
    return data


RAW = Codec[bytes](_raw, _raw)
TEXT = Codec[str](str.encode, bytes.decode)
JSON = Codec[Any](_encode_json, _decode_json)


class DeltaError(ValueError):
    """The application cannot apply a delta to the current state."""


def _check(response: wire.Response, kind: str, key: bytes) -> None:
    if response.kind != kind:
        raise wire.ProtocolError(f"Expected {kind}. Got {response.kind}.")
    if response.key != key:
        raise wire.ProtocolError("The response has a different contract key.")


class Client(Delegates, Subscriptions):
    """Send contract operations through a Freenet node."""

    async def get(self, key: Key, *,
                  fetch_contract: bool = False) -> wire.Response:
        """Get the full state. Optionally get the code and parameters."""
        key = wire.decode_key(key)
        frame = wire.get(key, fetch_contract=fetch_contract)
        return await self.request(
            frame, check=lambda response: _check(response, "get", key)
        )

    async def put(self, code: bytes, state: bytes, *,
                  parameters: bytes = b"") -> wire.Response:
        """Publish a contract with its initial state."""
        key, frame = wire.put_request(code, state, parameters)
        return await self.request(
            frame, check=lambda response: _check(response, "put", key)
        )

    async def update(self, key: Key, data: bytes, *,
                     delta: bool = False) -> wire.Response:
        """Send a full state or a contract delta."""
        key = wire.decode_key(key)
        frame = wire.update(key, data, delta=delta)
        return await self.request(
            frame, check=lambda response: _check(response, "update", key)
        )

    async def subscribe(
        self, key: Key, *, summary: bytes = b""
    ) -> AsyncGenerator[wire.Response, None]:
        """Yield the acknowledgement and then each notification."""
        key = wire.decode_key(key)
        frame = wire.subscribe(key, summary)
        async with aclosing(self.stream(frame)) as stream:
            kind = "subscribe"
            async for response in stream:
                _check(response, kind, key)
                yield response
                kind = "notification"

    @overload
    def contract(self, key: Key) -> Contract[bytes]: ...

    @overload
    def contract(self, key: Key, codec: Codec[T]) -> Contract[T]: ...

    def contract(self, key: Key, codec: Codec[Any] = RAW) -> Contract[Any]:
        """Bind a key and a codec without a network request."""
        return Contract(self, key, codec)

    def __getitem__(self, key: Key) -> Contract[bytes]:
        return self.contract(key)

    @overload
    async def deploy(self, code: bytes, state: bytes, *,
                     parameters: bytes = b"") -> Contract[bytes]: ...

    @overload
    async def deploy(self, code: bytes, state: T, *, codec: Codec[T],
                     parameters: bytes = b"") -> Contract[T]: ...

    async def deploy(self, code: bytes, state: Any, *,
                     codec: Codec[Any] = RAW,
                     parameters: bytes = b"") -> Contract[Any]:
        """Publish a contract and return its typed handle."""
        response = await self.put(code, codec.encode(state),
                                  parameters=parameters)
        assert response.key is not None
        return self.contract(response.key, codec)


class _Unset:
    pass


_UNSET = _Unset()


class Contract(Generic[T]):
    """Read and update one contract with a specified state codec."""

    def __init__(self, client: Client, key: Key, codec: Codec[T]) -> None:
        self.client = client
        self.key = wire.decode_key(key)
        self.codec = codec

    @property
    def address(self) -> str:
        """Return the Base58 contract key."""
        return wire.encode_key(self.key)

    async def read(self) -> T:
        """Read and decode the current state."""
        response = await self.client.get(self.key)
        return self.codec.decode(response.data)

    async def write(self, state: T) -> wire.Response:
        """Submit a complete state. The contract controls the merge."""
        return await self.client.update(self.key, self.codec.encode(state))

    async def delta(self, data: bytes) -> wire.Response:
        """Submit a delta in the format that the contract requires."""
        return await self.client.update(self.key, data, delta=True)

    async def watch(
        self, *,
        summary: bytes = b"",
        initial: T | _Unset = _UNSET,
        reduce: Callable[[T, bytes], T] | None = None,
    ) -> AsyncGenerator[T, None]:
        """Yield each new state. This operation does not fetch a snapshot.

        Supply the base state that matches the summary for an initial delta.
        Use contextlib.aclosing if you stop the loop early.
        """
        state = initial
        events = self.client.subscribe(self.key, summary=summary)
        async with aclosing(events):
            async for event in events:
                if event.kind == "subscribe":
                    continue
                if event.delta:
                    if reduce is None or isinstance(state, _Unset):
                        raise DeltaError("A delta needs a base and a reducer.")
                    state = reduce(state, event.data)
                else:
                    state = self.codec.decode(event.data)
                yield state
