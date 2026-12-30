"""Read and write FlatBuffers host messages for a client, proxy or test."""

from dataclasses import replace

from . import wire
from .bincode import SubscribeResponse
from .delegates import (
    ApplicationMessage, ContextUpdated, DelegateKey, DelegateResponse,
    Outbound, RequestUserInput, _key,
)
from .wasm import WrappedContract
from .wire import ContractKey, ContractNotFound, Response, _Request


def error(message: str) -> bytes:
    """Encode a public error message. The client can read all of this text."""
    b = _Request(256)
    return b.finish(5, b.table(b.CreateString(message)))


def _message(b: _Request, value: Outbound) -> int:
    if isinstance(value, ApplicationMessage):
        body = b.table(b.CreateByteVector(value.payload),
                       b.CreateByteVector(value.context),
                       flags=(value.processed,))
        return b.union(1, body)
    if isinstance(value, RequestUserInput):
        choices = b.tables([b.table(b.CreateByteVector(raw))
                            for raw in value.responses])
        message = b.CreateByteVector(value.message)
        b.StartObject(3)
        b.PrependUint32Slot(0, value.request_id, 0)
        b.PrependUOffsetTRelativeSlot(1, message, 0)
        b.PrependUOffsetTRelativeSlot(2, choices, 0)
        return b.union(2, b.EndObject())
    if isinstance(value, ContextUpdated):
        return b.union(3, b.table(b.CreateByteVector(value.context)))
    raise TypeError("Expected a client-facing delegate message")


def _get(b: _Request, value: Response, target: int) -> bytes:
    container = 0
    if value.code is not None:
        params = value.parameters or b""
        digest = wire.code_hash(value.code)
        if (digest != value.code_hash or
                wire._instance(digest, params) != value.key):
            raise ValueError("Contract code or parameters do not match key")
        data = b.table(b.CreateByteVector(value.code),
                       b.CreateByteVector(digest))
        wasm = b.table(data, b.CreateByteVector(params), target)
        container = b.union(1, wasm)
    elif value.parameters is not None:
        raise ValueError("Contract parameters require code")
    return b.contract(1, b.table(target, container,
                                 b.CreateByteVector(value.data)))


def encode(value: Response | ContractNotFound) -> bytes:
    """Encode one complete FlatBuffers reply. Queries require bincode."""
    b = _Request(256)
    if isinstance(value, ContractNotFound):
        instance = b.table(b.CreateByteVector(wire.decode_key(value.key)))
        return b.contract(5, b.table(instance))
    if not isinstance(value, Response):
        raise TypeError("Expected a FlatBuffers host response")
    if value.kind == "ok":
        return b.finish(4, b.table(b.CreateString(value.data.decode())))
    if value.key is None:
        raise ValueError("Missing response key")
    if isinstance(value, DelegateResponse):
        key = DelegateKey(value.key, value.code_hash)
        items = b.tables([_message(b, message) for message in value.values])
        return b.finish(2, b.table(_key(b, key), items))
    if value.kind == "unsubscribe":
        if not isinstance(value.was_subscribed, bool):
            raise ValueError("Missing previous subscription status")
        instance = b.table(b.CreateByteVector(wire.decode_key(value.key)))
        return b.contract(7, b.table(instance, flags=(value.was_subscribed,)))
    if not isinstance(value.code_hash, bytes) or len(value.code_hash) != 32:
        raise ValueError("Expected a 32-byte code hash")
    target = b.key(value.key, b.CreateByteVector(value.code_hash))
    if value.kind == "get":
        return _get(b, value, target)
    if value.kind == "put":
        return b.contract(2, b.table(target))
    if value.kind == "notification":
        change = wire._change(b, value.data, value.delta, value.extra_delta,
                              value.related_to)
        return b.contract(3, b.table(target, change))
    if value.kind == "update":
        return b.contract(4, b.table(target, b.CreateByteVector(value.data)))
    if value.kind == "subscribe":
        subscribed = (value.subscribed if isinstance(value, SubscribeResponse)
                      else True)
        return b.contract(6, b.table(target, flags=(subscribed,)))
    raise ValueError("Unknown contract response")


def decode(frame: bytes) -> Response:
    """Retain the reported code hash and negative subscription replies."""
    tag, body = wire._envelope(frame)
    if tag != 1 or body.scalar(0) in (5, 7):
        return wire._response(tag, body)
    value = body.table(1)
    key = value.table(0)
    digest = key.vector(1) if key.field(1) else None
    if digest is not None and len(digest) != 32:
        raise wire.ProtocolError("Invalid reported code hash")
    if body.scalar(0) == 6:
        return SubscribeResponse("subscribe", key.table(0).instance(),
                                 code_hash=digest,
                                 subscribed=bool(value.scalar(1)))
    reply = wire._response(tag, body)
    if digest is None or reply.code_hash is not None:
        return reply
    return replace(reply, code_hash=digest)


def unwrap_put(reply: Response) -> ContractKey:
    """Return a full key from a PUT acknowledgment."""
    if reply.kind != "put":
        raise ValueError("Expected a PUT response")
    if reply.key is None or reply.code_hash is None:
        raise ValueError("Expected a complete contract key")
    return ContractKey(reply.key, reply.code_hash)


def unwrap_get(reply: Response) -> tuple[bytes, WrappedContract | None]:
    """Return the raw GET state and any contract sent with it."""
    if reply.kind != "get":
        raise ValueError("Expected a GET response")
    if reply.code is None:
        return reply.data, None
    contract = WrappedContract(reply.code, reply.parameters or b"")
    if contract.key.instance != reply.key or (
            reply.code_hash is not None and
            contract.key.code_hash != reply.code_hash):
        raise ValueError("Contract code or parameters do not match key")
    return reply.data, contract
