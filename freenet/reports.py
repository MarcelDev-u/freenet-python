"""Field types for native reports from freenet-stdlib 0.12.4."""

from typing import TypedDict


Peer = tuple[str, tuple[str, int]]


class SubscriptionInfo(TypedDict):
    contract_key: str
    client_id: int


class NetworkDebug(TypedDict):
    subscriptions: list[SubscriptionInfo]
    connected_peers: list[Peer]


class NodeInfo(TypedDict):
    peer_id: str
    is_gateway: bool
    location: str | None
    listening_address: str | None
    uptime_seconds: int


class NetworkInfo(TypedDict):
    connected_peers: list[tuple[str, str]]
    active_connections: int


class ContractState(TypedDict):
    subscribers: int
    subscriber_peer_ids: list[str]
    size_bytes: int


class SystemMetrics(TypedDict):
    active_connections: int
    hosting_contracts: int


class ConnectedPeerInfo(TypedDict):
    peer_id: str
    address: str


class NodeDiagnosticsResponse(TypedDict):
    node_info: NodeInfo | None
    network_info: NetworkInfo | None
    subscriptions: list[SubscriptionInfo]
    contract_states: dict[str, ContractState]
    system_metrics: SystemMetrics | None
    connected_peers_detailed: list[ConnectedPeerInfo]


class ContractHostingEntry(TypedDict):
    contract_key: str
    hosting_hash: int
    hosted_since: int


class NeighborHostingDetail(TypedDict):
    peer_id: str
    known_contracts: list[int]
    last_update: int
    update_count: int


class HostingStats(TypedDict):
    hosting_announces_sent: int
    hosting_announces_received: int
    updates_via_proximity: int
    updates_via_subscription: int
    false_positive_forwards: int
    avg_neighbor_hosting_size: float


class NeighborHostingInfo(TypedDict):
    my_hosted: list[ContractHostingEntry]
    neighbor_hosting: list[NeighborHostingDetail]
    stats: HostingStats
