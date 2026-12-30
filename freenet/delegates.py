"""Delegate operations for the Freenet 0.12.4 FlatBuffers client API."""

from __future__ import annotations

from collections.abc import AsyncGenerator
from contextlib import aclosing
from dataclasses import dataclass, field
from typing import Annotated

from . import wire
from .serde import Fixed
from .transport import Transport


@dataclass(frozen=True, slots=True)
class DelegateKey:
    """The instance ID and the code hash identify a delegate."""

    instance: bytes
    code_hash: bytes

    def __post_init__(self) -> None:
        for value in (self.instance, self.code_hash):
            if not isinstance(value, bytes) or len(value) != 32:
                raise ValueError("A delegate key needs two 32-byte values.")

    @classmethod
    def from_hash(cls, code_hash: wire.Key,
                  parameters: bytes = b"") -> DelegateKey:
        digest = wire.decode_key(code_hash)
        return cls(wire._instance(digest, parameters), digest)

    @classmethod
    def from_code(cls, code: bytes, parameters: bytes = b"") -> DelegateKey:
        return cls.from_hash(wire.code_hash(code), parameters)

    @property
    def address(self) -> str:
        return wire.encode_key(self.instance)


@dataclass(frozen=True, slots=True)
class SecretsId:
    """Identify a secret by its key bytes and digest."""

    key: bytes = field(repr=False)
    hash: Annotated[bytes, Fixed(32)]

    def __post_init__(self) -> None:
        if not isinstance(self.key, bytes):
            raise TypeError("Supply the secret key as bytes")
        if not isinstance(self.hash, bytes) or len(self.hash) != 32:
            raise ValueError("Supply a 32-byte secret hash")

    @classmethod
    def from_key(cls, key: bytes) -> SecretsId:
        return cls(key, wire._digest(key))

    @classmethod
    def from_delegate(cls, owner: DelegateKey) -> SecretsId:
        """Use the delegate ID as the digest, even for an empty key."""
        return cls(b"", owner.instance)

    @property
    def address(self) -> str:
        return wire.encode_key(self.hash)

    @classmethod
    def from_flatbuffers(cls, data: bytes) -> SecretsId:
        """Decode a standalone common.SecretsId table."""
        root = wire._read(data, 0)
        if root < 4:
            raise wire.ProtocolError("Invalid secret ID table")
        table = wire._Table(data, root)
        digest = table.vector(1)
        if len(digest) != 32:
            raise wire.ProtocolError("Invalid secret hash length")
        return cls(table.vector(0), digest)


@dataclass(frozen=True, slots=True)
class ApplicationMessage:
    payload: bytes
    context: bytes = b""
    processed: bool = False


@dataclass(frozen=True, slots=True)
class UserInputResponse:
    request_id: int
    response: bytes
    context: bytes = b""


@dataclass(frozen=True, slots=True)
class RequestUserInput:
    request_id: int
    message: bytes
    responses: tuple[bytes, ...]

    def reply(self, answer: bytes, *,
              context: bytes = b"") -> UserInputResponse:
        """Attach the request ID to an answer that the user selected."""
        return UserInputResponse(self.request_id, answer, context)


@dataclass(frozen=True, slots=True)
class ContextUpdated:
    context: bytes


Inbound = bytes | ApplicationMessage | UserInputResponse
Outbound = ApplicationMessage | RequestUserInput | ContextUpdated


@dataclass(frozen=True, slots=True)
class DelegateResponse(wire.Response):
    code_hash: bytes = b""
    values: tuple[Outbound, ...] = ()


@dataclass(slots=True)
class _Budget:
    """Limit the cost of repeated references to the same table."""

    remaining: int

    def charge(self, size: int) -> None:
        self.remaining -= size
        if self.remaining < 0:
            raise wire.ProtocolError("The delegate reply exceeds its budget.")

    def vector(self, table: wire._Table, slot: int,
               optional: bool = False) -> bytes:
        if optional and not table.field(slot):
            return b""
        self.charge(wire._read(table.buf, table.target(slot)))
        return table.vector(slot)


def _outbound(msg: wire._Table, budget: _Budget) -> Outbound:
    budget.charge(32)
    tag = msg.scalar(0)
    data = msg.table(1)
    if tag == 1:
        return ApplicationMessage(budget.vector(data, 0),
                                  budget.vector(data, 1), bool(data.scalar(2)))
    if tag == 2:
        choices = []
        for item in data.tables(2):
            budget.charge(16)
            choices.append(budget.vector(item, 0, optional=True))
        prompt = budget.vector(data, 1, optional=True)
        return RequestUserInput(data.scalar(0, wire._U32), prompt,
                                tuple(choices))
    if tag == 3:
        return ContextUpdated(budget.vector(data, 0))
    raise wire.ProtocolError("Unknown delegate message.")


def _decode(body: wire._Table) -> DelegateResponse:
    key = body.table(0)
    instance = key.instance()
    digest = key.vector(1)
    if len(digest) != 32:
        raise wire.ProtocolError("Invalid delegate code hash.")
    budget = _Budget(2 * len(body.buf))
    values = tuple(_outbound(msg, budget) for msg in body.tables(1))
    return DelegateResponse("delegate", instance, code_hash=digest,
                            values=values)


def _key(b: wire._Request, key: DelegateKey) -> int:
    return b.table(b.CreateByteVector(key.instance),
                   b.CreateByteVector(key.code_hash))


def register_request(code: bytes,
                     parameters: bytes = b"") -> tuple[DelegateKey, bytes]:
    """Build the key and request with a single pass over the code."""
    key = DelegateKey.from_code(code, parameters)
    b = wire._Request(len(code) + len(parameters) + 512)
    data = b.table(b.CreateByteVector(code), b.CreateByteVector(key.code_hash))
    wasm = b.table(b.CreateByteVector(parameters), data, _key(b, key))
    container = b.union(1, wasm)
    # Rust requires these two fields. Current nodes discard both values.
    body = b.table(container, b.CreateByteVector(bytes(32)),
                   b.CreateByteVector(bytes(24)))
    return key, b.finish(2, b.union(2, body))


def register(code: bytes, parameters: bytes = b"") -> bytes:
    """Encode a WasmDelegateV1 registration."""
    return register_request(code, parameters)[1]


def unregister(key: DelegateKey) -> bytes:
    """Encode an unregister request."""
    b = wire._Request(256)
    return b.finish(2, b.union(3, b.table(_key(b, key))))


def _inbound(b: wire._Request, value: Inbound) -> int:
    if isinstance(value, bytes):
        value = ApplicationMessage(value)
    if not isinstance(value, (ApplicationMessage, UserInputResponse)):
        raise TypeError("Unsupported delegate message.")
    if len(value.context) >= 409600:
        raise ValueError("The delegate context must be below 409600 bytes.")
    context = b.CreateByteVector(value.context)
    if isinstance(value, ApplicationMessage):
        payload = b.CreateByteVector(value.payload)
        return b.union(1, b.table(payload, context, flags=(value.processed,)))
    if not 0 <= value.request_id < 2**32:
        raise ValueError("A request ID must be an unsigned 32-bit integer.")
    answer = b.table(b.CreateByteVector(value.response))
    b.StartObject(3)
    b.PrependUint32Slot(0, value.request_id, 0)
    b.PrependUOffsetTRelativeSlot(1, answer, 0)
    b.PrependUOffsetTRelativeSlot(2, context, 0)
    return b.union(2, b.EndObject())


def messages(key: DelegateKey, *values: Inbound,
             parameters: bytes = b"") -> bytes:
    """Encode one ordered batch of messages."""
    b = wire._Request(512)
    items = b.tables([_inbound(b, value) for value in values])
    body = b.table(_key(b, key), b.CreateByteVector(parameters), items)
    return b.finish(2, b.union(1, body))


def _values(response: wire.Response, key: DelegateKey) -> tuple[Outbound, ...]:
    if not isinstance(response, DelegateResponse):
        raise wire.ProtocolError("Expected a delegate response.")
    if response.key != key.instance or response.code_hash != key.code_hash:
        raise wire.ProtocolError("The delegate key does not match.")
    return response.values


def _check_empty(response: wire.Response, key: DelegateKey) -> None:
    if _values(response, key):
        raise wire.ProtocolError("Unexpected messages in the acknowledgement.")


@dataclass(frozen=True, slots=True)
class Delegate:
    """Send messages to one delegate on the connected node."""

    client: Transport
    key: DelegateKey
    parameters: bytes = field(default=b"", repr=False)

    async def listen(
        self, *values: Inbound
    ) -> AsyncGenerator[tuple[Outbound, ...], None]:
        """Yield the initial reply and later batches on a separate socket."""
        frame = messages(self.key, *values, parameters=self.parameters)
        async with aclosing(self.client.stream(frame)) as stream:
            async for response in stream:
                yield _values(response, self.key)

    async def send(self, *values: Inbound) -> tuple[Outbound, ...]:
        """Send a batch and close the connection after the first reply."""
        async with aclosing(self.listen(*values)) as batches:
            return await anext(batches)

    async def unregister(self) -> None:
        """Request removal. The node can delete stored data."""
        def check(response: wire.Response) -> None:
            if response.kind != "ok":
                _check_empty(response, self.key)

        await self.client.request(unregister(self.key), check=check)


class Delegates(Transport):
    """Register or select a delegate."""

    def delegate(self, key: DelegateKey, parameters: bytes = b"") -> Delegate:
        """Bind an existing delegate without a network request."""
        return Delegate(self, key, parameters)

    async def register_delegate(self, code: bytes,
                                parameters: bytes = b"") -> Delegate:
        """Register raw WebAssembly and return a delegate handle."""
        key, frame = register_request(code, parameters)
        await self.request(frame, check=lambda reply: _check_empty(reply, key))
        return self.delegate(key, parameters)
