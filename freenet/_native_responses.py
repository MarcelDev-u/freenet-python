"""Write native Result::Ok frames for freenet-stdlib 0.12.4."""

from __future__ import annotations

from dataclasses import dataclass, fields
from ipaddress import ip_address
from struct import pack
from typing import TYPE_CHECKING

from . import bincode, wire
from .delegates import DelegateKey, DelegateResponse
from .requests import StreamChunk
from .streaming import StreamHeader

if TYPE_CHECKING:
    from .delegate_abi import Outbound


@dataclass(frozen=True, slots=True)
class DelegateReply:
    """A host reply that can include internal delegate actions."""

    key: DelegateKey
    values: tuple[Outbound, ...]


def _uint(n: int, width: int = 4) -> bytes:
    if type(n) is not int or not 0 <= n < 1 << (8 * width):
        raise ValueError(f"Expected an unsigned {8 * width}-bit integer")
    return n.to_bytes(width, "little")


def _long(n: int) -> bytes:
    return _uint(n, 8)


def _flag(value: bool) -> bytes:
    if type(value) is not bool:
        raise ValueError("Expected a Boolean")
    return bytes([value])


def _blob(data: bytes) -> bytes:
    return bincode._size(data) + data


def _text(value: str) -> bytes:
    if not isinstance(value, str):
        raise TypeError("Expected text")
    return _blob(value.encode())


def _optional(value, encode):
    return b"\0" if value is None else b"\1" + encode(value)


def _many(values, encode):
    if not isinstance(values, (list, tuple)):
        raise TypeError("Expected a list or tuple")
    return _long(len(values)) + b"".join(map(encode, values))


def _record(value, **encoders):
    # The order of the fields in the Rust struct determines the wire order.
    if not isinstance(value, dict) or value.keys() != encoders.keys():
        raise ValueError("Unexpected report fields")
    return b"".join(encode(value[k]) for k, encode in encoders.items())


def _pair(value):
    if not isinstance(value, tuple) or len(value) != 2:
        raise ValueError("Expected a pair")
    return value


def _peer(value):
    name, address = _pair(value)
    host, port = _pair(address)
    if not isinstance(host, str) or "%" in host:
        raise ValueError("Expected an IP address without a scope ID")
    ip = ip_address(host)
    family = _uint(int(ip.version == 6))
    return _text(name) + family + ip.packed + _uint(port, 2)


def _subscriptions(values):
    def entry(item):
        return _record(item, contract_key=wire.decode_key, client_id=_long)

    return _many(values, entry)


def _network(value):
    def pair(item):
        name, address = _pair(item)
        return _text(name) + _text(address)

    return _record(value, connected_peers=lambda v: _many(v, pair),
                   active_connections=_long)


def _node(value):
    def text(v):
        return _optional(v, _text)

    return _record(value, peer_id=_text, is_gateway=_flag, location=text,
                   listening_address=text, uptime_seconds=_long)


def _states(values):
    if not isinstance(values, dict):
        raise TypeError("Expected a map of contract states")
    parts = [_long(len(values))]
    for key, state in values.items():
        parts.append(_text(key))
        parts.append(_record(state, subscribers=_uint,
                             subscriber_peer_ids=lambda v: _many(v, _text),
                             size_bytes=_long))
    return b"".join(parts)


def _diagnostics(value):
    def metrics(v):
        return _record(v, active_connections=_uint, hosting_contracts=_uint)

    def peer(v):
        return _record(v, peer_id=_text, address=_text)

    return _record(value, node_info=lambda v: _optional(v, _node),
                   network_info=lambda v: _optional(v, _network),
                   subscriptions=_subscriptions, contract_states=_states,
                   system_metrics=lambda v: _optional(v, metrics),
                   connected_peers_detailed=lambda v: _many(v, peer))


def _average(value):
    if type(value) not in (int, float):
        raise TypeError("Expected a numeric average")
    return pack("<f", value)


def _hosting(value):
    def hosted(v):
        return _record(v, contract_key=_text, hosting_hash=_uint,
                       hosted_since=_long)

    def neighbor(v):
        return _record(v, peer_id=_text,
                       known_contracts=lambda items: _many(items, _uint),
                       last_update=_long, update_count=_long)

    def stats(v):
        return _record(v, hosting_announces_sent=_long,
                       hosting_announces_received=_long,
                       updates_via_proximity=_long,
                       updates_via_subscription=_long,
                       false_positive_forwards=_long,
                       avg_neighbor_hosting_size=_average)

    return _record(value, my_hosted=lambda v: _many(v, hosted),
                   neighbor_hosting=lambda v: _many(v, neighbor), stats=stats)


def _query(value: bincode.QueryResponse) -> bytes:
    tag = bincode._REPORTS.index(value.kind)
    report = value.report
    if tag == 0:
        body = _many(report, _peer)
    elif tag == 1:
        body = _record(report, subscriptions=_subscriptions,
                       connected_peers=lambda v: _many(v, _peer))
    elif tag == 2:
        body = _diagnostics(report)
    else:
        body = _hosting(report)
    return _uint(tag) + body


def _header(value: StreamHeader) -> bytes:
    body = _uint(value.stream_id) + _long(value.total_bytes)
    if value.content == "raw":
        if (value.key is not None or value.code_hash is not None
                or value.includes_contract is not None):
            raise ValueError("Raw streams have no contract fields")
        return body + _uint(1)
    if value.content != "get" or value.includes_contract is None:
        raise ValueError("Expected raw or GET stream metadata")
    return (body + _uint(0) + _key(value.key, value.code_hash)
            + _flag(value.includes_contract))


def _key(instance: bytes | None, digest: bytes | None) -> bytes:
    if instance is None or digest is None:
        raise ValueError("Supply the instance ID and code hash")
    key = wire.ContractKey(instance, digest)
    return key.instance + key.code_hash


def _only(value: wire.Response, *allowed: str) -> None:
    for field in fields(wire.Response):
        if field.name == "kind" or field.name in allowed:
            continue
        data = getattr(value, field.name)
        if type(data) is not type(field.default) or data != field.default:
            raise ValueError(f"{value.kind} cannot carry {field.name}")


def _get(value: wire.Response, key: bytes) -> bytes:
    if value.code is None:
        if value.parameters is not None:
            raise ValueError("Contract parameters require code")
        return b"\0" + _blob(value.data)
    params = b"" if value.parameters is None else value.parameters
    digest = wire.code_hash(value.code)
    if (digest != value.code_hash or
            wire._instance(digest, params) != value.key):
        raise ValueError("Contract code or parameters do not match key")
    return (b"\1" + bytes(8) + _blob(value.code) + digest
            + _blob(params) + key + _blob(value.data))


def _response(value: wire.Response) -> bytes:
    kind = value.kind
    if isinstance(value, bincode.SubscribeResponse) and kind != "subscribe":
        raise ValueError("Unexpected subscription status")
    if kind == "ok":
        _only(value)
        return _uint(3)
    if kind == "unsubscribe":
        _only(value, "key", "was_subscribed")
        if value.key is None or value.was_subscribed is None:
            raise ValueError("Supply the instance ID and previous status")
        return (_uint(0) + _uint(6) + wire.decode_key(value.key)
                + _flag(value.was_subscribed))
    key = _key(value.key, value.code_hash)
    common = ("key", "code_hash")
    if kind == "get":
        _only(value, *common, "code", "parameters", "data")
        return _uint(0) + _uint(0) + key + _get(value, key)
    if kind == "put":
        _only(value, *common)
        return _uint(0) + _uint(1) + key
    if kind == "notification":
        _only(value, *common, "data", "delta", "extra_delta", "related_to")
        _flag(value.delta)
        update = bincode._update_fields(value.data, value.delta,
                                        value.extra_delta, value.related_to)
        return b"".join((_uint(0), _uint(2), key, *update))
    if kind == "update":
        _only(value, *common, "data")
        return _uint(0) + _uint(3) + key + _blob(value.data)
    if kind == "subscribe":
        _only(value, *common)
        status = True
        if isinstance(value, bincode.SubscribeResponse):
            status = value.subscribed
        return _uint(0) + _uint(4) + key + _flag(status)
    raise ValueError("Unknown contract response")


def encode_response(value: wire.Response | wire.ContractNotFound |
                    bincode.QueryResponse | DelegateReply | StreamChunk |
                    StreamHeader) -> bytes:
    """Write one complete successful native host result."""
    from .delegate_abi import encode_outbound

    if isinstance(value, wire.ContractNotFound):
        body = _uint(0) + _uint(5) + wire.decode_key(value.key)
    elif isinstance(value, DelegateResponse):
        _only(value, "key", "code_hash")
        if value.kind != "delegate":
            raise ValueError("Expected a delegate response")
        body = (_uint(1) + _key(value.key, value.code_hash)
                + _many(value.values, encode_outbound))
    elif isinstance(value, DelegateReply):
        if not isinstance(value.key, DelegateKey):
            raise TypeError("Expected a delegate key")
        body = (_uint(1) + value.key.instance + value.key.code_hash
                + _many(value.values, encode_outbound))
    elif isinstance(value, bincode.QueryResponse):
        body = _uint(2) + _query(value)
    elif isinstance(value, StreamChunk):
        body = (_uint(4) + _uint(value.stream_id) + _uint(value.index)
                + _uint(value.total) + _blob(value.data))
    elif isinstance(value, StreamHeader):
        body = _uint(5) + _header(value)
    elif isinstance(value, wire.Response):
        body = _response(value)
    else:
        raise TypeError("Expected a native host response")
    return _uint(0) + body
