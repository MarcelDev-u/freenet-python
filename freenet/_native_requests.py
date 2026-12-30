"""Read one native Rust ClientRequest from a bincode 1 frame."""

from __future__ import annotations

from typing import TYPE_CHECKING

from . import requests as req
from .delegates import DelegateKey
from .node import Diagnostics
from .wire import ProtocolError

if TYPE_CHECKING:
    from .delegate_abi import _Frame


def _contract(reader: _Frame) -> req.ContractRequest:
    tag = reader.u32()
    if tag == 0:
        code, state, params, related = reader.put_fields()
        return req.Put(code, params, state, related,
                       reader.flag(), reader.flag())
    if tag == 1:
        key, digest, change = reader.key(), reader.key(), reader.u32()
        if change > 5:
            raise ProtocolError("Unknown contract update")
        target = reader.key() if change >= 3 else None
        data = reader.blob()
        extra = reader.blob() if change % 3 == 2 else None
        return req.Update(key, digest, data, change % 3 == 1, extra, target)
    if tag == 2:
        return req.Get(reader.key(), reader.flag(), reader.flag(),
                       reader.flag())
    if tag == 3:
        return req.Subscribe(reader.key(), reader.optional(reader.blob))
    if tag == 4:
        return req.Unsubscribe(reader.key())
    raise ProtocolError("Unknown contract request")


def _delegate(reader: _Frame) -> req.DelegateRequest:
    tag = reader.u32()
    if tag == 0:
        key, params = reader.delegate_key(), reader.blob()
        return req.ApplicationMessages(key, params,
                                       tuple(reader.many(reader.inbound)))
    if tag == 1:
        if reader.u32() or reader.u32():
            raise ProtocolError("Unsupported delegate version")
        params, code, digest = reader.blob(), reader.blob(), reader.key()
        expected = DelegateKey.from_code(code, params)
        if digest != expected.code_hash or reader.delegate_key() != expected:
            raise ProtocolError("Inconsistent delegate key")
        return req.RegisterDelegate(code, params, reader.key(),
                                    bytes(reader.take(24)))
    if tag == 2:
        return req.UnregisterDelegate(reader.delegate_key())
    raise ProtocolError("Unknown delegate request")


def _query(reader: _Frame) -> req.NodeQuery:
    tag = reader.u32()
    if tag == 0:
        return req.NodeQuery("connected_peers")
    if tag == 1:
        return req.NodeQuery("subscription_info")
    if tag == 2:
        config = Diagnostics(
            reader.flag(), reader.flag(), reader.flag(),
            tuple(reader.many(lambda: (reader.key(), reader.key()))),
            reader.flag(), reader.flag(), reader.flag(),
        )
        return req.NodeQuery("diagnostics", config)
    if tag == 3:
        return req.NodeQuery("neighbor_hosting")
    raise ProtocolError("Unknown node query")


def _request(reader: _Frame) -> req.ClientRequest:
    tag = reader.u32()
    if tag == 0:
        return _delegate(reader)
    if tag == 1:
        return _contract(reader)
    if tag == 2:
        return req.Disconnect(reader.optional(reader.text))
    if tag == 3:
        return req.Authenticate(reader.text())
    if tag == 4:
        return _query(reader)
    if tag == 5:
        return req.Close()
    if tag == 6:
        return req.StreamChunk(reader.u32(), reader.u32(), reader.u32(),
                               reader.blob())
    raise ProtocolError("Unknown native client request")


def decode_request(frame: bytes) -> req.ClientRequest:
    """Decode one frame. Reassemble chunks before reading their payload."""
    from .delegate_abi import _Frame

    reader = _Frame(frame)
    request = _request(reader)
    if reader.data:
        raise ProtocolError("Trailing native request data")
    return request
