"""Native bincode 1 frames for freenet-stdlib."""

from collections.abc import Mapping
from dataclasses import dataclass
from struct import pack

from . import _native_responses, requests as req, wire
from .delegates import (
    ApplicationMessage, ContextUpdated, DelegateKey, DelegateResponse,
    Inbound, Outbound, RequestUserInput, UserInputResponse,
)
from .errors import NativeError, _read_error, encode_error as _encode_error
from .node import Diagnostics, _Reader
from .requests import ClientRequest
from .reports import (
    NeighborHostingInfo, NetworkDebug, NodeDiagnosticsResponse, Peer,
)
from .wire import (
    ContractNotFound, Key, ProtocolError, Response, decode_key,
)


DelegateReply = _native_responses.DelegateReply
encode_response = _native_responses.encode_response


def _size(data: bytes) -> bytes:
    if not isinstance(data, bytes):
        raise TypeError("Expected bytes")
    return pack("<Q", len(data))


def _optional(value: bytes | None) -> bytes:
    return b"\0" if value is None else b"\1" + _size(value) + value


def get(key: Key, *, fetch_contract: bool = False, subscribe: bool = False,
        blocking_subscribe: bool = False) -> bytes:
    flags = wire._flags(subscribe, blocking_subscribe)
    return _get(key, fetch_contract, *flags)


def _get(key: Key, fetch: bool, subscribe: bool, blocking: bool) -> bytes:
    return pack("<II32s???", 1, 2, decode_key(key), fetch, subscribe, blocking)


def put(code: bytes, state: bytes, parameters: bytes = b"", *,
        related: Mapping[Key, bytes | None] | None = None,
        subscribe: bool = False, blocking_subscribe: bool = False) -> bytes:
    """Supply None for each related contract with no available state."""
    flags = wire._flags(subscribe, blocking_subscribe)
    return _put(_put_fields(code, state, parameters, related), *flags)


def _put(fields: list[bytes], subscribe: bool, blocking: bool) -> bytes:
    return b"".join((pack("<II", 1, 0), *fields,
                     pack("<??", subscribe, blocking)))


def _put_fields(code: bytes, state: bytes, parameters: bytes,
                related: Mapping[Key, bytes | None] |
                Mapping[bytes, bytes | None] | None) -> list[bytes]:
    digest = wire.code_hash(code)
    key = wire._instance(digest, parameters)
    states = related or {}
    # The container stores the hash in both the code and the contract key.
    fields = [pack("<II", 0, 0), _size(code), code, digest,
              _size(parameters), parameters, key, digest, _size(state), state,
              pack("<Q", len(states))]
    seen = set()
    for address, value in states.items():
        instance = decode_key(address)
        if instance in seen:
            raise ValueError("Duplicate related contract ID")
        seen.add(instance)
        fields.extend((instance, _optional(value)))
    return fields


def update(key: Key, data: bytes, *, code_hash: bytes | None = None,
           delta: bool = False,
           extra_delta: bytes | None = None,
           related_to: Key | None = None) -> bytes:
    code_hash = wire._update_hash(key, code_hash)
    if code_hash is None:
        raise ValueError("Supply the contract code hash")
    fields = _update_fields(data, delta, extra_delta, related_to)
    return b"".join((pack("<II", 1, 1), decode_key(key),
                     decode_key(code_hash), *fields))


def _update_fields(data: bytes, delta: bool, extra_delta: bytes | None,
                   related_to: Key | None) -> list[bytes]:
    if delta and extra_delta is not None:
        raise ValueError("A delta cannot have an extra delta")
    tag = 2 if extra_delta is not None else int(bool(delta))
    target = b""
    if related_to is not None:
        target = decode_key(related_to)
        tag += 3
    fields = [pack("<I", tag), target, _size(data), data]
    if extra_delta is not None:
        fields.extend((_size(extra_delta), extra_delta))
    return fields


def subscribe(key: Key, summary: bytes | None = None) -> bytes:
    return pack("<II", 1, 3) + decode_key(key) + _optional(summary)


def unsubscribe(key: Key) -> bytes:
    return pack("<II", 1, 4) + decode_key(key)


def register(code: bytes, parameters: bytes = b"") -> bytes:
    # Core ignores the legacy fields. New requests use zeros.
    return _register(code, parameters, bytes(32), bytes(24))


def _register(code: bytes, parameters: bytes, cipher: bytes,
              nonce: bytes) -> bytes:
    if not isinstance(cipher, bytes) or len(cipher) != 32:
        raise ValueError("Expected a 32-byte cipher")
    if not isinstance(nonce, bytes) or len(nonce) != 24:
        raise ValueError("Expected a 24-byte nonce")
    key = DelegateKey.from_code(code, parameters)
    return b"".join((pack("<IIII", 0, 1, 0, 0), _size(parameters), parameters,
                     _size(code), code, key.code_hash, key.instance,
                     key.code_hash, cipher, nonce))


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
    return _messages(key, parameters, tuple(map(_inbound, values)))


def _messages(key: DelegateKey, parameters: bytes,
              events: tuple[bytes, ...]) -> bytes:
    return b"".join((pack("<II", 0, 0), key.instance, key.code_hash,
                     _size(parameters), parameters, pack("<Q", len(events)),
                     *events))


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


@dataclass(frozen=True, slots=True)
class SubscribeResponse(Response):
    subscribed: bool = False


@dataclass(frozen=True, slots=True)
class QueryResponse:
    kind: str
    report: (list[Peer] | NetworkDebug | NodeDiagnosticsResponse
             | NeighborHostingInfo)


_REPORTS = ("connected_peers", "subscription_info", "diagnostics",
            "neighbor_hosting")


class _Reply(_Reader):
    def key(self) -> bytes:
        return bytes(self.take(32))

    def blob(self) -> bytes:
        return bytes(self.take(self.u64()))

    def contract(self) -> Response:
        tag = self.u32()
        key = self.key()
        if tag == 5:
            if self.data:
                raise ProtocolError("Unexpected data after the missing ID")
            raise ContractNotFound(key)
        if tag == 6:
            return Response("unsubscribe", key, was_subscribed=self.flag())
        digest = self.key()
        if tag == 0:
            code = params = None
            if self.flag():
                if self.u32() or self.u32():
                    raise ProtocolError("Unsupported contract version")
                code = self.blob()
                stored = self.key()
                params = self.blob()
                if (stored != digest or self.key() != key
                        or self.key() != digest
                        or wire.code_hash(code) != digest
                        or wire._instance(digest, params) != key):
                    raise ProtocolError("Inconsistent contract key")
            return Response("get", key, self.blob(), code=code,
                            parameters=params, code_hash=digest)
        if tag == 1:
            return Response("put", key, code_hash=digest)
        if tag == 2:
            change = self.u32()
            if change > 5:
                raise ProtocolError("Unknown contract update")
            related = self.key() if change >= 3 else None
            data = self.blob()
            extra = self.blob() if change % 3 == 2 else None
            return Response("notification", key, data, delta=change % 3 == 1,
                            related_to=related, extra_delta=extra,
                            code_hash=digest)
        if tag == 3:
            return Response("update", key, self.blob(), code_hash=digest)
        if tag == 4:
            return SubscribeResponse("subscribe", key, code_hash=digest,
                                     subscribed=self.flag())
        raise ProtocolError("Unknown contract response")

    def message(self) -> Outbound:
        tag = self.u32()
        if tag == 0:
            return ApplicationMessage(self.blob(), self.blob(), self.flag())
        if tag == 1:
            return RequestUserInput(self.u32(), self.blob(),
                                    tuple(self.many(self.blob)))
        if tag == 2:
            return ContextUpdated(self.blob())
        raise ProtocolError("Expected a delegate message for an application")


def encode_error(error: NativeError) -> bytes:
    """Write Result::Err with all details, including any secret identifier."""
    return _encode_error(error)


def decode(frame: bytes) -> Response | QueryResponse:
    """Read one complete native result after NativeSession joins its chunks."""
    reader = _Reply(frame)
    result = reader.u32()
    if result == 1:
        raise _read_error(reader)
    if result:
        raise ProtocolError("Invalid native result")
    tag = reader.u32()
    if tag == 0:
        response = reader.contract()
    elif tag == 1:
        response = DelegateResponse(
            "delegate", reader.key(), code_hash=reader.key(),
            values=tuple(reader.many(reader.message)),
        )
    elif tag == 2:
        report = reader.u32()
        if report >= len(_REPORTS):
            raise ProtocolError("Unknown node report")
        return QueryResponse(_REPORTS[report], _Reader(frame).report(report))
    elif tag == 3:
        response = Response("ok")
    else:
        raise ProtocolError("Expected a complete native reply")
    if reader.data:
        raise ProtocolError("Unexpected bytes after the reply")
    return response


def decode_request(frame: bytes) -> ClientRequest:
    """Read one native client request, including a stream chunk."""
    from ._native_requests import decode_request as read

    return read(frame)


def _query_request(value: req.NodeQuery) -> bytes:
    if value.kind == "diagnostics":
        if not isinstance(value.config, Diagnostics):
            raise ValueError("Supply the diagnostics configuration")
        return diagnostics(value.config)
    if value.config is not None:
        raise ValueError("Only diagnostics accepts a configuration")
    if value.kind == "connected_peers":
        return connected_peers()
    if value.kind == "subscription_info":
        return subscription_info()
    if value.kind == "neighbor_hosting":
        return neighbor_hosting()
    raise ValueError("Unknown node query")


def encode_request(value: ClientRequest) -> bytes:
    """Write a native request with its original flags and delegate fields."""
    from .delegate_abi import encode_inbound

    # A proxy must preserve even the flag pairs that builders disallow.
    if isinstance(value, (req.Put, req.Get)):
        flags: tuple[bool, ...] = (value.subscribe, value.blocking_subscribe)
        if isinstance(value, req.Get):
            flags = (value.fetch_contract, *flags)
        if any(type(flag) is not bool for flag in flags):
            raise ValueError("Expected Boolean request flags")
        if isinstance(value, req.Get):
            return _get(value.key, *flags)
        fields = _put_fields(value.code, value.state, value.parameters,
                             value.related)
        return _put(fields, *flags)
    if isinstance(value, req.Update):
        if type(value.delta) is not bool:
            raise ValueError("Expected a Boolean delta flag")
        return update(value.key, value.data, code_hash=value.code_hash,
                      delta=value.delta, extra_delta=value.extra_delta,
                      related_to=value.related_to)
    if isinstance(value, req.Subscribe):
        return subscribe(value.key, value.summary)
    if isinstance(value, req.Unsubscribe):
        return unsubscribe(value.key)
    if isinstance(value, req.RegisterDelegate):
        return _register(value.code, value.parameters, value.cipher,
                         value.nonce)
    if isinstance(value, req.UnregisterDelegate):
        return unregister(value.key)
    if isinstance(value, req.ApplicationMessages):
        events = tuple(map(encode_inbound, value.inbound))
        return _messages(value.key, value.parameters, events)
    if isinstance(value, req.Disconnect):
        return disconnect(value.cause)
    if isinstance(value, req.Authenticate):
        return authenticate(value.token)
    if isinstance(value, req.Close):
        return close()
    if isinstance(value, req.NodeQuery):
        return _query_request(value)
    if isinstance(value, req.StreamChunk):
        for number in (value.stream_id, value.index, value.total):
            wire._number(number)
        header = pack("<IIII", 6, value.stream_id, value.index, value.total)
        return header + _size(value.data) + value.data
    raise TypeError("Expected a native client request")
