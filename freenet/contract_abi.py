"""Contract input and result payloads for Freenet 0.12.4 WASM guests."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from struct import pack

from . import bincode, guest, wire
from .wire import ProtocolError


@dataclass(frozen=True, slots=True)
class RequestRelated:
    """Validation needs these contract IDs in order."""

    ids: tuple[bytes, ...]


@dataclass(frozen=True, slots=True)
class UpdateModification:
    """An update result. Each related ID has a subscription flag."""

    new_state: bytes | None
    related: tuple[tuple[bytes, bool], ...] = ()

    @classmethod
    def requires(cls, *requests: tuple[bytes, bool]) -> "UpdateModification":
        if not requests:
            raise ValueError("At least one related contract is required")
        return cls(None, requests)

    def unwrap_valid(self) -> bytes:
        if self.new_state is None:
            raise ValueError("Update has no state")
        return self.new_state


@dataclass(frozen=True, slots=True)
class ContractError:
    """An error returned by a contract, separate from a node error."""

    kind: str
    message: str | None = None


Result = bool | RequestRelated | UpdateModification | bytes | ContractError
_ERRORS = ("Deser", "InvalidUpdate", "InvalidUpdateWithInfo", "InvalidState",
           "InvalidDelta", "Other")
_TEXT = (0, 2, 5)


def encode_updates(updates: Sequence[guest.Update]) -> bytes:
    """Encode all six UpdateData variants in batch order."""
    parts = [pack("<Q", len(updates))]
    for item in updates:
        delta_only = item.state is None
        payload = item.delta if delta_only else item.state
        extra = None if delta_only else item.delta
        parts.extend(bincode._update_fields(payload, delta_only, extra,
                                            item.related_to))
    return b"".join(parts)


def decode_updates(data: bytes) -> tuple[guest.Update, ...]:
    if not isinstance(data, bytes):
        raise ProtocolError("Expected bytes")
    try:
        return guest._BatchReader(data).read()
    except ValueError as exc:
        raise ProtocolError(str(exc)) from exc


def encode_related(states: Mapping[bytes, bytes | None]) -> bytes:
    """Encode a RelatedContracts map. None means a missing state."""
    parts = [pack("<Q", len(states))]
    for key, state in states.items():
        guest._check_key(key)
        parts.extend((key, bincode._optional(state)))
    return b"".join(parts)


class _Frame(bincode._Reply):
    def end(self) -> None:
        if self.data:
            raise ProtocolError("Trailing contract data")

    def related(self) -> tuple[bytes, bool]:
        key, mode = self.key(), self.u32()
        if mode > 1:
            raise ProtocolError("Invalid related mode")
        return key, bool(mode)

    def result(self, kind: int) -> Result:
        tag = self.u32()
        if tag == 1:
            error = self.u32()
            if error >= len(_ERRORS):
                raise ProtocolError("Unknown contract error")
            message = self.text() if error in _TEXT else None
            return ContractError(_ERRORS[error], message)
        if tag:
            raise ProtocolError("Unknown contract result tag")
        if kind == 0:
            status = self.u32()
            if status < 2:
                return status == 0
            if status == 2:
                return RequestRelated(tuple(self.many(self.key)))
            raise ProtocolError("Unknown validation result")
        if kind == 1:
            return self.flag()
        if kind == 2:
            return UpdateModification(self.optional(self.blob),
                                      tuple(self.many(self.related)))
        return self.blob()


def decode_related(data: bytes) -> dict[bytes, bytes | None]:
    frame = _Frame(data)
    pairs = frame.many(lambda: (frame.key(), frame.optional(frame.blob)))
    frame.end()
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ProtocolError("Duplicate related contract ID")
    return result


def decode_result(kind: int, data: bytes) -> Result:
    """Decode the pair from Memory.contract_result."""
    if type(kind) is not int or kind not in range(5):
        raise ProtocolError("Unknown contract result kind")
    frame = _Frame(data)
    value = frame.result(kind)
    frame.end()
    return value


def encode_result(kind: int, value: Result) -> bytes:
    """Encode the payload without the guest pointer and result header."""
    if type(kind) is not int or kind not in range(5):
        raise ValueError("Unknown contract result kind")
    if isinstance(value, ContractError):
        tag = _ERRORS.index(value.kind)
        data = pack("<II", 1, tag)
        if tag in _TEXT and isinstance(value.message, str):
            text = value.message.encode()
            return data + bincode._size(text) + text
        if tag not in _TEXT and value.message is None:
            return data
        raise ValueError("Check the contract error message")
    if kind == 0 and isinstance(value, bool):
        return pack("<II", 0, int(not value))
    if kind == 0 and isinstance(value, RequestRelated):
        return (pack("<IIQ", 0, 2, len(value.ids))
                + b"".join(map(wire.decode_key, value.ids)))
    if kind == 1 and isinstance(value, bool):
        return pack("<I?", 0, value)
    if kind == 2 and isinstance(value, UpdateModification):
        parts = [bytes(4), bincode._optional(value.new_state),
                 pack("<Q", len(value.related))]
        for key, mode in value.related:
            if not isinstance(mode, bool):
                raise TypeError("Expected a subscription flag")
            parts.extend((wire.decode_key(key), pack("<I", mode)))
        return b"".join(parts)
    if kind in (3, 4) and isinstance(value, bytes):
        return bytes(4) + bincode._size(value) + value
    raise TypeError("Contract result does not match its kind")
