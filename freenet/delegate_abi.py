"""Read and write Rust 0.12.4 delegate frames at the WASM boundary."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from struct import pack
from typing import Literal, TypeVar

from . import bincode, wire
from .delegates import (
    ApplicationMessage, ContextUpdated, DelegateKey, RequestUserInput,
    UserInputResponse,
)
from .wire import ProtocolError


MAX_CONTEXT = 409600


@dataclass(frozen=True, slots=True)
class DelegateMessage:
    target: DelegateKey
    sender: DelegateKey
    payload: bytes
    context: bytes = b""
    processed: bool = False


@dataclass(frozen=True, slots=True)
class GetContractResponse:
    contract_id: bytes
    state: bytes | None
    context: bytes = b""


@dataclass(frozen=True, slots=True)
class ContractResult:
    operation: Literal["put", "update", "subscribe", "unsubscribe"]
    contract_id: bytes
    error: str | None = None
    context: bytes = b""


@dataclass(frozen=True, slots=True)
class ContractNotification:
    contract_id: bytes
    new_state: bytes
    context: bytes = b""


@dataclass(frozen=True, slots=True)
class WakeupFired:
    tag: bytes


@dataclass(frozen=True, slots=True)
class Installed:
    kind = "installed"


@dataclass(frozen=True, slots=True)
class NodeStarted:
    kind = "node_started"
    down_since_ms: int | None = None


@dataclass(frozen=True, slots=True)
class ContractRequest:
    operation: Literal["get", "subscribe", "unsubscribe"]
    contract_id: bytes
    context: bytes = b""
    processed: bool = False


@dataclass(frozen=True, slots=True)
class PutContractRequest:
    code: bytes
    state: bytes
    parameters: bytes = b""
    related: Mapping[bytes, bytes | None] = field(default_factory=dict)
    context: bytes = b""
    processed: bool = False


@dataclass(frozen=True, slots=True)
class UpdateContractRequest:
    contract_id: bytes
    data: bytes
    delta: bool = False
    extra_delta: bytes | None = None
    related_to: bytes | None = None
    context: bytes = b""
    processed: bool = False


@dataclass(frozen=True, slots=True)
class DelegateError:
    kind: Literal["deser", "other"]
    message: str


Inbound = (ApplicationMessage | UserInputResponse | DelegateMessage |
           GetContractResponse | ContractResult | ContractNotification |
           WakeupFired | Installed | NodeStarted)
Outbound = (ApplicationMessage | RequestUserInput | ContextUpdated |
            ContractRequest | PutContractRequest | UpdateContractRequest |
            DelegateMessage)
Result = tuple[Outbound, ...] | DelegateError
Origin = bytes | DelegateKey | None

_RESULTS: dict[int, Literal["put", "update", "subscribe", "unsubscribe"]] = {
    3: "put", 4: "update", 5: "subscribe", 8: "unsubscribe",
}
_REQUESTS: dict[int, Literal["get", "subscribe", "unsubscribe"]] = {
    3: "get", 6: "subscribe", 8: "unsubscribe",
}


def _tag(n: int) -> bytes:
    if type(n) is not int or not 0 <= n < 2**32:
        raise ValueError("Expected an unsigned 32-bit integer")
    return pack("<I", n)


def _operation(tags: Mapping[int, str], name: str) -> bytes:
    for tag, operation in tags.items():
        if name == operation:
            return _tag(tag)
    raise ValueError("Unknown contract operation")


def _blob(data: bytes) -> bytes:
    return bincode._size(data) + data


def _check_context(data: bytes, previous: int = 0) -> None:
    if not isinstance(data, bytes):
        raise TypeError("Expected bytes for delegate context")
    if len(data) + previous >= MAX_CONTEXT:
        raise ValueError("Delegate context must be below 409600 bytes")


def _context(data: bytes) -> bytes:
    _check_context(data)
    return _blob(data)


_Message = TypeVar("_Message", bound=Inbound | Outbound)


def get_context(value: Inbound | Outbound) -> bytes | None:
    """Return the routing context, or None for messages without one."""
    if isinstance(value, (WakeupFired, Installed, NodeStarted,
                          RequestUserInput, ContextUpdated)):
        return None
    _check_context(value.context)
    return value.context


def with_context(value: _Message, context: bytes) -> _Message:
    """Return a copy with a replacement routing context."""
    if isinstance(value, (WakeupFired, Installed, NodeStarted,
                          RequestUserInput, ContextUpdated)):
        raise ValueError("Message has no routing context")
    _check_context(context)
    return replace(value, context=context)


def append_context(value: _Message, data: bytes) -> _Message:
    """Return a copy with data appended to its routing context."""
    current = get_context(value)
    if current is None:
        raise ValueError("Message has no routing context")
    _check_context(data, len(current))
    return with_context(value, current + data)


def processed(value: Outbound) -> bool:
    """Read the flag used by the runtime when dispatching an action."""
    if isinstance(value, (RequestUserInput, ContextUpdated)):
        return True
    if not isinstance(value.processed, bool):
        raise TypeError("Expected a Boolean")
    return value.processed


def _flag(value: bool) -> bytes:
    if not isinstance(value, bool):
        raise TypeError("Expected a Boolean")
    return bytes([value])


def _key(key: DelegateKey) -> bytes:
    return key.instance + key.code_hash


def _message(value: ApplicationMessage | DelegateMessage) -> bytes:
    header = (_tag(7) + _key(value.target) + _key(value.sender)
              if isinstance(value, DelegateMessage) else _tag(0))
    return (header + _blob(value.payload) + _context(value.context)
            + _flag(value.processed))


def encode_inbound(value: Inbound) -> bytes:
    if isinstance(value, (ApplicationMessage, DelegateMessage)):
        return _message(value)
    if isinstance(value, UserInputResponse):
        return (_tag(1) + _tag(value.request_id) + _blob(value.response)
                + _context(value.context))
    if isinstance(value, GetContractResponse):
        return (_tag(2) + wire.decode_key(value.contract_id)
                + bincode._optional(value.state) + _context(value.context))
    if isinstance(value, ContractResult):
        status = (_tag(0) if value.error is None
                  else _tag(1) + _blob(value.error.encode()))
        return (_operation(_RESULTS, value.operation)
                + wire.decode_key(value.contract_id) + status
                + _context(value.context))
    if isinstance(value, ContractNotification):
        return (_tag(6) + wire.decode_key(value.contract_id)
                + _blob(value.new_state) + _context(value.context))
    if isinstance(value, WakeupFired):
        return _tag(9) + _blob(value.tag)
    if isinstance(value, Installed):
        return _tag(10) + _tag(0)
    if isinstance(value, NodeStarted):
        time = value.down_since_ms
        if time is None:
            return _tag(10) + _tag(1) + b"\0"
        if type(time) is not int or not 0 <= time < 2**64:
            raise ValueError("Expected an unsigned 64-bit time")
        return _tag(10) + _tag(1) + b"\1" + pack("<Q", time)
    raise TypeError("Expected an inbound delegate event")


def encode_outbound(value: Outbound) -> bytes:
    if isinstance(value, (ApplicationMessage, DelegateMessage)):
        return _message(value)
    if isinstance(value, RequestUserInput):
        return (_tag(1) + _tag(value.request_id) + _blob(value.message)
                + pack("<Q", len(value.responses))
                + b"".join(map(_blob, value.responses)))
    if isinstance(value, ContextUpdated):
        return _tag(2) + _context(value.context)
    if isinstance(value, ContractRequest):
        fields = [_operation(_REQUESTS, value.operation),
                  wire.decode_key(value.contract_id)]
    elif isinstance(value, PutContractRequest):
        fields = [_tag(4), *bincode._put_fields(
            value.code, value.state, value.parameters, value.related)]
    elif isinstance(value, UpdateContractRequest):
        _flag(value.delta)
        fields = [_tag(5), wire.decode_key(value.contract_id),
                  *bincode._update_fields(value.data, value.delta,
                                          value.extra_delta, value.related_to)]
    else:
        raise TypeError("Expected an outbound delegate message")
    return b"".join((*fields, _context(value.context), _flag(value.processed)))


def encode_result(value: Result) -> bytes:
    if isinstance(value, DelegateError):
        return (_tag(1) + _operation({0: "deser", 1: "other"}, value.kind)
                + _blob(value.message.encode()))
    return (_tag(0) + pack("<Q", len(value))
            + b"".join(map(encode_outbound, value)))


def encode_origin(value: Origin) -> bytes:
    """Encode the optional caller buffer. No origin uses an empty buffer."""
    if value is None:
        return b""
    if isinstance(value, DelegateKey):
        return _tag(1) + _key(value)
    return _tag(0) + wire.decode_key(value)


class _Frame(bincode._Reply):
    def end(self) -> None:
        if self.data:
            raise ProtocolError("Trailing delegate data")

    def delegate_key(self) -> DelegateKey:
        return DelegateKey(self.key(), self.key())

    def context(self) -> bytes:
        size = self.u64()
        if size >= MAX_CONTEXT:
            raise ProtocolError("Invalid delegate context length")
        return bytes(self.take(size))

    def shared(self, tag: int) -> ApplicationMessage | DelegateMessage:
        if tag == 0:
            return ApplicationMessage(self.blob(), self.context(), self.flag())
        return DelegateMessage(self.delegate_key(), self.delegate_key(),
                               self.blob(), self.context(), self.flag())

    def inbound(self) -> Inbound:
        tag = self.u32()
        if tag in (0, 7):
            return self.shared(tag)
        if tag == 1:
            return UserInputResponse(self.u32(), self.blob(), self.context())
        if tag == 2:
            return GetContractResponse(self.key(), self.optional(self.blob),
                                       self.context())
        if tag in _RESULTS:
            key, status = self.key(), self.u32()
            if status > 1:
                raise ProtocolError("Invalid contract result")
            error = self.text() if status else None
            return ContractResult(_RESULTS[tag], key, error, self.context())
        if tag == 6:
            return ContractNotification(self.key(), self.blob(),
                                        self.context())
        if tag == 9:
            return WakeupFired(self.blob())
        if tag == 10:
            event = self.u32()
            if event == 0:
                return Installed()
            if event == 1:
                return NodeStarted(self.optional(self.u64))
        raise ProtocolError("Unknown delegate event")

    def put_fields(
        self,
    ) -> tuple[bytes, bytes, bytes, dict[bytes, bytes | None]]:
        """Read fields shared by native and delegate PUT requests."""
        if self.u32() or self.u32():
            raise ProtocolError("Unsupported contract version")
        code, digest, params = self.blob(), self.key(), self.blob()
        if (wire.code_hash(code) != digest
                or wire._instance(digest, params) != self.key()
                or digest != self.key()):
            raise ProtocolError("Inconsistent contract key")
        state = self.blob()
        related: dict[bytes, bytes | None] = {}
        pairs = self.many(lambda: (self.key(), self.optional(self.blob)))
        for key, value in pairs:
            if key in related:
                raise ProtocolError("Duplicate related contract ID")
            related[key] = value
        return code, state, params, related

    def outbound(self) -> Outbound:
        tag = self.u32()
        if tag in (0, 7):
            return self.shared(tag)
        if tag == 1:
            return RequestUserInput(self.u32(), self.blob(),
                                    tuple(self.many(self.blob)))
        if tag == 2:
            return ContextUpdated(self.context())
        if tag in _REQUESTS:
            return ContractRequest(_REQUESTS[tag], self.key(), self.context(),
                                   self.flag())
        if tag == 4:
            return PutContractRequest(*self.put_fields(), self.context(),
                                      self.flag())
        if tag == 5:
            key, change = self.key(), self.u32()
            if change > 5:
                raise ProtocolError("Unknown delegate update")
            target = self.key() if change >= 3 else None
            data = self.blob()
            extra = self.blob() if change % 3 == 2 else None
            return UpdateContractRequest(key, data, change % 3 == 1, extra,
                                         target, self.context(), self.flag())
        raise ProtocolError("Unknown outbound delegate message")


def decode_inbound(data: bytes) -> Inbound:
    frame = _Frame(data)
    event = frame.inbound()
    frame.end()
    return event


def decode_outbound(data: bytes) -> Outbound:
    frame = _Frame(data)
    message = frame.outbound()
    frame.end()
    return message


def decode_result(data: bytes) -> Result:
    frame = _Frame(data)
    tag = frame.u32()
    result: Result
    if tag == 0:
        result = tuple(frame.many(frame.outbound))
    elif tag == 1:
        kind = frame.u32()
        if kind > 1:
            raise ProtocolError("Unknown delegate error")
        result = DelegateError("other" if kind else "deser", frame.text())
    else:
        raise ProtocolError("Unknown delegate result")
    frame.end()
    return result


def decode_origin(data: bytes) -> Origin:
    frame = _Frame(data)
    if not data:
        return None
    tag = frame.u32()
    if tag > 1:
        raise ProtocolError("Unknown message origin")
    value = frame.delegate_key() if tag else frame.key()
    frame.end()
    return value
