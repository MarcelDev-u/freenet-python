"""Encode native client requests."""

from collections.abc import Mapping
from struct import pack

from . import wire
from .delegates import (
    ApplicationMessage, DelegateKey, Inbound, UserInputResponse,
)
from .node import Diagnostics
from .wire import Key, decode_key


def _size(data: bytes) -> bytes:
    if not isinstance(data, bytes):
        raise TypeError("Expected bytes")
    return pack("<Q", len(data))


def _optional(value: bytes | None) -> bytes:
    return b"\0" if value is None else b"\1" + _size(value) + value


def get(key: Key, *, fetch_contract: bool = False, subscribe: bool = False,
        blocking_subscribe: bool = False) -> bytes:
    flags = wire._flags(subscribe, blocking_subscribe)
    return pack("<II32s???", 1, 2, decode_key(key), fetch_contract, *flags)


def put(code: bytes, state: bytes, parameters: bytes = b"", *,
        related: Mapping[Key, bytes | None] | None = None,
        subscribe: bool = False, blocking_subscribe: bool = False) -> bytes:
    """Supply None for each related contract with no available state."""
    flags = wire._flags(subscribe, blocking_subscribe)
    digest = wire.code_hash(code)
    key = wire._instance(digest, parameters)
    states = related or {}
    # The container stores the hash in both the code and the contract key.
    fields = [pack("<IIII", 1, 0, 0, 0), _size(code), code, digest,
              _size(parameters), parameters, key, digest, _size(state), state,
              pack("<Q", len(states))]
    seen = set()
    for address, value in states.items():
        instance = decode_key(address)
        if instance in seen:
            raise ValueError("Duplicate related contract ID")
        seen.add(instance)
        fields.extend((instance, _optional(value)))
    fields.append(pack("<??", *flags))
    return b"".join(fields)


def update(key: Key, data: bytes, *, code_hash: bytes, delta: bool = False,
           extra_delta: bytes | None = None,
           related_to: Key | None = None) -> bytes:
    if delta and extra_delta is not None:
        raise ValueError("A delta cannot have an extra delta")
    tag = 2 if extra_delta is not None else int(bool(delta))
    target = b""
    if related_to is not None:
        target = decode_key(related_to)
        tag += 3
    fields = [pack("<II", 1, 1), decode_key(key), decode_key(code_hash),
              pack("<I", tag), target, _size(data), data]
    if extra_delta is not None:
        fields.extend((_size(extra_delta), extra_delta))
    return b"".join(fields)


def subscribe(key: Key, summary: bytes | None = None) -> bytes:
    return pack("<II", 1, 3) + decode_key(key) + _optional(summary)


def unsubscribe(key: Key) -> bytes:
    return pack("<II", 1, 4) + decode_key(key)


def register(code: bytes, parameters: bytes = b"") -> bytes:
    key = DelegateKey.from_code(code, parameters)
    # The node discards the last two fields. Rust requires both arrays.
    return b"".join((pack("<IIII", 0, 1, 0, 0), _size(parameters), parameters,
                     _size(code), code, key.code_hash, key.instance,
                     key.code_hash, bytes(32 + 24)))


def unregister(key: DelegateKey) -> bytes:
    return pack("<II", 0, 2) + key.instance + key.code_hash


def _inbound(value: Inbound) -> bytes:
    if isinstance(value, bytes):
        value = ApplicationMessage(value)
    if not isinstance(value, (ApplicationMessage, UserInputResponse)):
        raise TypeError("Unsupported delegate message")
    if len(value.context) >= 409600:
        raise ValueError("The delegate context must be below 409600 bytes")
    context = _size(value.context) + value.context
    if isinstance(value, ApplicationMessage):
        return b"".join((pack("<I", 0), _size(value.payload), value.payload,
                         context, pack("<?", value.processed)))
    if not 0 <= value.request_id < 2**32:
        raise ValueError("A request ID must be an unsigned 32-bit integer")
    return b"".join((pack("<II", 1, value.request_id), _size(value.response),
                     value.response, context))


def messages(key: DelegateKey, *values: Inbound,
             parameters: bytes = b"") -> bytes:
    fields = [pack("<II", 0, 0), key.instance, key.code_hash,
              _size(parameters), parameters, pack("<Q", len(values))]
    fields.extend(_inbound(value) for value in values)
    return b"".join(fields)


def authenticate(token: str) -> bytes:
    data = token.encode()
    return pack("<I", 3) + _size(data) + data


def disconnect(cause: str | None = None) -> bytes:
    return pack("<I", 2) + _optional(None if cause is None else cause.encode())


def close() -> bytes:
    return pack("<I", 5)


def connected_peers() -> bytes:
    return pack("<II", 4, 0)


def subscription_info() -> bytes:
    return pack("<II", 4, 1)


def diagnostics(config: Diagnostics = Diagnostics()) -> bytes:
    return pack("<II", 4, 2) + config.encode()


def neighbor_hosting() -> bytes:
    return pack("<II", 4, 3)
