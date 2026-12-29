# Inspect a node

Use the native WebSocket interface for diagnostics. Node uses the
bincode 1 layout of freenet-stdlib 0.12.4. Use the same endpoint URL as
for Client. Node selects native encoding. Use a node that you control.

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
