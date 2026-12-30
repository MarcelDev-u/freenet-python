# Inspect a node

Use a node that you control. Freenet Core uses WebSocket port 7509 by
default in both local and network modes. `Client()`, `Node()` and
`NativeSession()` connect to `ws://127.0.0.1:7509/v1/contract/command`.
`Client` selects FlatBuffers. `Node` and `NativeSession` select the native
bincode 1 format of freenet-stdlib 0.12.4.

If you set a different port with `--ws-api-port` or in the node
configuration, pass the URL to each client. For example, use
`Node("ws://127.0.0.1:7510/v1/contract/command")` for port 7510.

```python
from freenet.node import Diagnostics, Node

async def inspect_node(url):
    async with Node(url) as node:
        return await node.diagnostics(Diagnostics.full())
```

Use `Diagnostics()` for basic status. To filter contract states, pass
`contracts=((instance_id, code_hash),)`. Each hash is 32 bytes. Use
`connected_peers()`, `subscription_info()` and `neighbor_hosting()` for
separate reports. Each call opens and closes one native socket.
Use Client for contract operations.

Reports can contain private peer information. The local-only mode of
Freenet 1.0.1 can reject queries with `QueryError`. The numeric error
code is in `.tag`. A different protocol version can cause ProtocolError.

## Read a neighbor hosting report

Unpatched Freenet Core 1.0.1 in network mode accepts the
`neighbor_hosting()` query but sends no reply. The call raises
`asyncio.TimeoutError` when the timeout expires. Use `Node(timeout=5)`
to limit the wait to five seconds. A timeout does not indicate an empty
report. Other queries such as `connected_peers()` can still succeed.

## Use typed fields

The report types in `freenet.reports` describe dictionaries. No conversion
step is necessary. An optional section can have a null value.

```python
from freenet import Diagnostics, Node
from freenet.reports import NodeDiagnosticsResponse

async def uptime(node: Node) -> int | None:
    report: NodeDiagnosticsResponse = await node.diagnostics(Diagnostics())
    info = report["node_info"]
    return None if info is None else info["uptime_seconds"]
```

## Diagnose one contract

Use `Diagnostics.basic_status()` for node and network information.
It is equivalent to `Diagnostics()`. Use `Diagnostics.full()` for all
contracts. To inspect how updates reach subscribers for one contract,
supply its complete key.

```python
from freenet import ContractKey, Diagnostics


async def inspect_updates(node, digest, parameters):
    key = ContractKey.from_hash(digest, parameters)
    config = Diagnostics.for_update_propagation_debugging(key)
    return await node.diagnostics(config)
```

This request includes peer and subscriber IDs. Keep the report private.
