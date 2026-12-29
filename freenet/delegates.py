"""Delegate operations for the Freenet 0.12.4 FlatBuffers client API."""

from __future__ import annotations

from dataclasses import dataclass

from blake3 import blake3

from . import wire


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
        return cls.from_hash(blake3(code).digest(), parameters)

    @property
    def address(self) -> str:
        return wire.encode_key(self.instance)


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


def _outbound(msg: wire._Table) -> Outbound:
    tag = msg.scalar(0)
    data = msg.table(1)
    if tag == 1:
        return ApplicationMessage(data.vector(0), data.vector(1),
                                  bool(data.scalar(2)))
    if tag == 2:
        choices = tuple(item.vector(0) for item in data.tables(2))
        return RequestUserInput(data.scalar(0, wire._U32), data.vector(1),
                                choices)
    if tag == 3:
        return ContextUpdated(data.vector(0))
    raise wire.ProtocolError("Unknown delegate message.")


def _decode(body: wire._Table) -> DelegateResponse:
    key = body.table(0)
    instance = key.instance()
    digest = key.vector(1)
    if len(digest) != 32:
        raise wire.ProtocolError("Invalid delegate code hash.")
    values = tuple(_outbound(msg) for msg in body.tables(1))
    return DelegateResponse("delegate", instance, code_hash=digest,
                            values=values)
