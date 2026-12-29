"""Read node reports with the native protocol of freenet-stdlib 0.12.4."""

from dataclasses import dataclass
from ipaddress import ip_address
from struct import pack, unpack
from urllib.parse import parse_qsl, urlencode, urlsplit

from .transport import DEFAULT_URL, Transport, _network, deadline
from .wire import NodeError, ProtocolError, decode_key, encode_key


@dataclass(frozen=True)
class Diagnostics:
    """Select the fields for a node report."""

    node: bool = True
    network: bool = True
    subscriptions: bool = False
    contracts: tuple[tuple[bytes | str, bytes], ...] = ()
    metrics: bool = False
    peers: bool = False
    subscribers: bool = False

    @classmethod
    def full(cls):
        return cls(True, True, True, (), True, True, True)

    def encode(self) -> bytes:
        keys = bytearray()
        for key, digest in self.contracts:
            if not isinstance(digest, bytes) or len(digest) != 32:
                raise ValueError("Supply the 32-byte code hash")
            keys.extend(decode_key(key) + digest)
        return (pack("<???Q", self.node, self.network, self.subscriptions,
                     len(self.contracts)) + keys
                + pack("<???", self.metrics, self.peers, self.subscribers))


class QueryError(NodeError):
    """The native endpoint rejected a request."""

    def __init__(self, tag, message):
        self.tag = tag
        super().__init__(message)


class _Reader:
    def __init__(self, data):
        if not isinstance(data, bytes):
            raise ProtocolError("Expected bytes")
        self.data = memoryview(data)

    def take(self, n):
        if n > len(self.data):
            raise ProtocolError("Incomplete native response")
        value, self.data = self.data[:n], self.data[n:]
        return value

    def u32(self):
        return unpack("<I", self.take(4))[0]

    def u64(self):
        return unpack("<Q", self.take(8))[0]

    def text(self):
        try:
            return bytes(self.take(self.u64())).decode()
        except UnicodeDecodeError as exc:
            raise ProtocolError("Invalid UTF-8") from exc

    def flag(self):
        tag = self.take(1)[0]
        if tag > 1:
            raise ProtocolError("Invalid flag")
        return bool(tag)

    def optional(self, read):
        return read() if self.flag() else None

    def many(self, read):
        size = self.u64()
        if size > min(len(self.data), 1_000_000):
            raise ProtocolError("Invalid collection length")
        return [read() for _ in range(size)]

    def peer(self):
        name, family = self.text(), self.u32()
        if family > 1:
            raise ProtocolError("Invalid address family")
        host = ip_address(bytes(self.take(16 if family else 4)))
        return name, (str(host), unpack("<H", self.take(2))[0])

    def subscription(self):
        return dict(contract_key=encode_key(bytes(self.take(32))),
                    client_id=self.u64())

    def node(self):
        return dict(peer_id=self.text(), is_gateway=self.flag(),
                    location=self.optional(self.text),
                    listening_address=self.optional(self.text),
                    uptime_seconds=self.u64())

    def network(self):
        return dict(connected_peers=self.many(
            lambda: (self.text(), self.text())), active_connections=self.u64())

    def state(self):
        return self.text(), dict(subscribers=self.u32(),
                                 subscriber_peer_ids=self.many(self.text),
                                 size_bytes=self.u64())

    def diagnostics(self):
        return dict(
            node_info=self.optional(self.node),
            network_info=self.optional(self.network),
            subscriptions=self.many(self.subscription),
            contract_states=dict(self.many(self.state)),
            system_metrics=self.optional(lambda: dict(
                active_connections=self.u32(), hosting_contracts=self.u32())),
            connected_peers_detailed=self.many(lambda: dict(
                peer_id=self.text(), address=self.text())),
        )

    def hosting(self):
        hosted = self.many(lambda: dict(
            contract_key=self.text(), hosting_hash=self.u32(),
            hosted_since=self.u64()))
        neighbors = self.many(lambda: dict(
            peer_id=self.text(), known_contracts=self.many(self.u32),
            last_update=self.u64(), update_count=self.u64()))
        stats = dict(hosting_announces_sent=self.u64(),
                     hosting_announces_received=self.u64(),
                     updates_via_proximity=self.u64(),
                     updates_via_subscription=self.u64(),
                     false_positive_forwards=self.u64(),
                     avg_neighbor_hosting_size=unpack("<f", self.take(4))[0])
        return dict(my_hosted=hosted, neighbor_hosting=neighbors, stats=stats)

    def report(self, expected):
        result = self.u32()
        if result == 1:
            tag = self.u32()
            detail = self.text() if tag in (1, 6, 9) else f"Node error {tag}"
            raise QueryError(tag, detail)
        if result or self.u32() != 2 or self.u32() != expected:
            raise ProtocolError("Unexpected node response")
        if expected == 0:
            report = self.many(self.peer)
        elif expected == 1:
            report = dict(subscriptions=self.many(self.subscription),
                          connected_peers=self.many(self.peer))
        elif expected == 2:
            report = self.diagnostics()
        else:
            report = self.hosting()
        if self.data:
            raise ProtocolError("Unexpected bytes after the report")
        return report


class Node(Transport):
    """Use a separate native connection for each diagnostic query."""

    def __init__(self, url=DEFAULT_URL, **options):
        parts = urlsplit(url)
        query = [(k, v) for k, v in parse_qsl(parts.query, True)
                 if k != "encodingProtocol"]
        query.append(("encodingProtocol", "native"))
        super().__init__(parts._replace(query=urlencode(query)).geturl(),
                         **options)
        self._headers["encoding-protocol"] = "native"

    async def _query(self, tag, data=b""):
        async with deadline(self._timeout), self._slots:
            ws = await self._open()
            try:
                with _network():
                    await ws.send(pack("<II", 4, tag) + data)
                    return _Reader(await ws.recv()).report(tag)
            finally:
                await self._discard(ws)

    async def connected_peers(self) -> list:
        return await self._query(0)

    async def subscription_info(self) -> dict:
        return await self._query(1)

    async def diagnostics(self, config: Diagnostics = Diagnostics()) -> dict:
        return await self._query(2, config.encode())

    async def neighbor_hosting(self) -> dict:
        return await self._query(3)
