"""Client request models and FlatBuffers decoding for hosts and proxies."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Literal

from . import wire
from .delegates import ApplicationMessage, DelegateKey, UserInputResponse
from .wire import ProtocolError, _Table, _U32

if TYPE_CHECKING:
    from .delegate_abi import Inbound
    from .node import Diagnostics


@dataclass(frozen=True, slots=True)
class Put:
    code: bytes
    parameters: bytes
    state: bytes
    related: dict[bytes, bytes | None]
    subscribe: bool
    blocking_subscribe: bool

    @property
    def key(self) -> bytes:
        return wire.contract_id(self.code, self.parameters)


@dataclass(frozen=True, slots=True)
class Update:
    key: bytes
    code_hash: bytes
    data: bytes
    delta: bool
    extra_delta: bytes | None
    related_to: bytes | None


@dataclass(frozen=True, slots=True)
class Get:
    key: bytes
    fetch_contract: bool
    subscribe: bool
    blocking_subscribe: bool


@dataclass(frozen=True, slots=True)
class Subscribe:
    key: bytes
    summary: bytes | None


@dataclass(frozen=True, slots=True)
class Unsubscribe:
    key: bytes


@dataclass(frozen=True, slots=True)
class ApplicationMessages:
    key: DelegateKey
    parameters: bytes
    inbound: tuple[Inbound, ...]


@dataclass(frozen=True, slots=True)
class RegisterDelegate:
    code: bytes
    parameters: bytes
    cipher: bytes = field(repr=False)
    nonce: bytes = field(repr=False)

    @property
    def key(self) -> DelegateKey:
        return DelegateKey.from_code(self.code, self.parameters)


@dataclass(frozen=True, slots=True)
class UnregisterDelegate:
    key: DelegateKey


@dataclass(frozen=True, slots=True)
class Disconnect:
    cause: str | None


@dataclass(frozen=True, slots=True)
class Authenticate:
    token: str = field(repr=False)


@dataclass(frozen=True, slots=True)
class StreamChunk:
    stream_id: int
    index: int
    total: int
    data: bytes


@dataclass(frozen=True, slots=True)
class Close:
    """Close the native connection without a disconnect cause."""


@dataclass(frozen=True, slots=True)
class NodeQuery:
    kind: Literal["connected_peers", "subscription_info", "diagnostics",
                  "neighbor_hosting"]
    config: Diagnostics | None = None


ContractRequest = Put | Update | Get | Subscribe | Unsubscribe
DelegateRequest = ApplicationMessages | RegisterDelegate | UnregisterDelegate
ClientRequest = (ContractRequest | DelegateRequest | Disconnect |
                 Authenticate | NodeQuery | Close | StreamChunk)


def _fixed(table: _Table, slot: int, n: int = 32) -> bytes:
    if wire._read(table.buf, table.target(slot)) != n:
        raise ProtocolError(f"Expected a {n}-byte field")
    return table.vector(slot)


def _text(table: _Table) -> str:
    raw = table.vector(0)
    end = table.target(0) + 4 + len(raw)
    if end >= len(table.buf) or table.buf[end]:
        raise ProtocolError("Missing string terminator")
    try:
        return raw.decode()
    except UnicodeDecodeError:
        raise ProtocolError("Invalid UTF-8 string") from None


def _container(table: _Table, delegate: bool) -> tuple[bytes, bytes]:
    if table.scalar(0) != 1:
        raise ProtocolError("Unsupported WASM container")
    wasm = table.table(1)
    data = wasm.table(int(delegate))
    # Rust verifies the supplied fields but derives identity from code and
    # parameters. Never use an embedded hash to authorize a caller.
    data.vector(1)
    key = wasm.table(2)
    if delegate:
        key.vector(0)
        key.vector(1)
    else:
        key.table(0).vector(0)
        if key.field(1):
            key.vector(1)
    return data.vector(0), wasm.vector(int(not delegate))


class _Budget:
    """Bound expansion when a vector references the same table repeatedly."""

    def __init__(self, table: _Table):
        self.remaining = 2 * len(table.buf)

    def vector(self, table: _Table, slot: int) -> bytes:
        self.remaining -= 16 + wire._read(table.buf, table.target(slot))
        if self.remaining < 0:
            raise ProtocolError("Request exceeds its expansion budget")
        return table.vector(slot)


def _contract(wrapper: _Table) -> ContractRequest:
    tag = wrapper.scalar(0)
    value = wrapper.table(1)
    if tag == 1:
        code, params = _container(value.table(0), False)
        budget = _Budget(value)
        related: dict[bytes, bytes | None] = {}
        for item in value.table(2).tables(0):
            address = item.table(0).instance()
            related[address] = budget.vector(item, 1)
        return Put(code, params, value.vector(1), related,
                   bool(value.scalar(3)), bool(value.scalar(4)))
    key = value.table(0)
    instance = key.table(0).instance()
    if tag == 2:
        update = value.table(1)
        kind = update.scalar(0)
        if not 1 <= kind <= 6:
            raise ProtocolError("Unsupported update type")
        change = update.table(1)
        slot = int(kind > 3)
        target = change.table(0).instance() if slot else None
        extra = change.vector(slot + 1) if kind in (3, 6) else None
        return Update(instance, _fixed(key, 1), change.vector(slot),
                      kind in (2, 5), extra, target)
    if key.field(1):
        key.vector(1)
    if tag == 3:
        return Get(instance, bool(value.scalar(1)), bool(value.scalar(2)),
                   bool(value.scalar(3)))
    if tag == 4:
        return Subscribe(instance, value.vector(1) if value.field(1) else None)
    if tag == 5:
        return Unsubscribe(instance)
    raise ProtocolError("Unknown contract request")


def _message(wrapper: _Table, budget: _Budget
             ) -> ApplicationMessage | UserInputResponse:
    tag = wrapper.scalar(0)
    value = wrapper.table(1)
    if tag not in (1, 2):
        raise ProtocolError("Unknown inbound delegate message")
    context = budget.vector(value, tag)
    if len(context) >= 409600:
        raise ProtocolError("Delegate context must be below 409600 bytes")
    if tag == 1:
        return ApplicationMessage(budget.vector(value, 0), context,
                                  bool(value.scalar(2)))
    return UserInputResponse(value.scalar(0, _U32),
                             budget.vector(value.table(1), 0), context)


def _delegate(wrapper: _Table) -> DelegateRequest:
    tag = wrapper.scalar(0)
    value = wrapper.table(1)
    if tag == 2:
        code, params = _container(value.table(0), True)
        return RegisterDelegate(code, params, _fixed(value, 1),
                                _fixed(value, 2, 24))
    raw = value.table(0)
    key = DelegateKey(_fixed(raw, 0), _fixed(raw, 1))
    if tag == 1:
        budget = _Budget(value)
        items = tuple(_message(item, budget) for item in value.tables(2))
        return ApplicationMessages(key, value.vector(1), items)
    if tag == 3:
        return UnregisterDelegate(key)
    raise ProtocolError("Unknown delegate request")


def decode(frame: bytes) -> ClientRequest:
    """Read one request. Reassemble StreamChunk data before decoding it."""
    tag, value = wire._envelope(frame)
    if tag == 1:
        return _contract(value)
    if tag == 2:
        return _delegate(value)
    if tag == 3:
        return Disconnect(_text(value) if value.field(0) else None)
    if tag == 4:
        return Authenticate(_text(value))
    if tag == 5:
        return StreamChunk(value.scalar(0, _U32), value.scalar(1, _U32),
                           value.scalar(2, _U32), value.vector(3))
    raise ProtocolError("Unknown client request")
