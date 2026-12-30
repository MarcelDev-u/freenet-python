# Manage a subscription

Use one context for each subscription. The client opens a dedicated socket.
The first response is in `initial`. The iterator yields only notifications.

```python
from freenet import Client

async def first_change(key):
    async with Client() as client:
        async with client.get_and_subscribe(key) as sub:
            snapshot = sub.initial.data
            change = await anext(sub)
            removed = await sub.unsubscribe()
            return snapshot, change, removed
```

- Use `client.subscription(key, summary=b"")` for updates without a snapshot.
- Use `client.get_and_subscribe(key, fetch_contract=True)` to request
  contract code with the state.
- Use `client.put_and_subscribe(code, state, parameters=params)` to
  publish a contract and subscribe. Supply related states with `related`.
  The first reply contains the contract key.

When you publish the same contract again, Core can apply the PUT as an
update. Both `client.put()` and `sub.initial` preserve the reply. If
`kind` is `"update"`, `data` contains the update summary. The SDK checks
the contract key in both reply types. `client.deploy()` still returns a
contract handle.

GET and PUT send both subscription flags by default. Set `blocking=False`
to clear the flag that asks the node to wait for subscription setup.
The SDK also sends SUBSCRIBE on the same socket and waits for confirmation.
The local Freenet 1.0.1 test node did not send updates with the flags alone.
Keep the default unless you have tested update delivery on your patched
node. On such a node, set `confirm=False` to skip the second request.
A successful GET or PUT alone does not confirm a subscription.

A change can occur between a snapshot and confirmation. A timeout during
confirmation does not mean that a write failed. Check the contract before
you repeat the write. Use the contract rules to apply deltas. A new
subscription can receive data that the snapshot already contains.

The client timeout covers setup and confirmation. The client retains up
to 64 early notifications with a combined payload of up to `max_size`
bytes. If either limit is exceeded, setup fails with `ProtocolError`.
After setup, use one reader and set your own deadline if necessary.

Use `await sub.unsubscribe()` after the read ends. It discards pending
updates and returns the node's `was_subscribed` flag. A second call returns
`False`. If an older node rejects the request or the deadline expires,
the SDK closes the socket and reports the error. To close without a reply,
use `await sub.aclose()` or exit the context. Cancellation of a read also
closes the socket. Other subscriptions stay open.

## Resume a read after disconnection

Use `client.subscribe(key, reconnect_attempts=3)` or
`client[key].watch(reconnect_attempts=3)`. The default is zero retries.
The limit applies to the entire iterator. Each retry waits at least
0.1 seconds. The delay doubles up to 3.2 seconds.

Before acknowledgement the SDK repeats the read-only subscription.
After acknowledgement it requests a fresh state with a subscription
and yields the state as a full notification before later changes. This
resets a watch reducer. The snapshot can repeat a state. Intermediate
events can be lost. Do not rely on exact event delivery across a gap.

Only transport failures and timeouts trigger recovery. Protocol errors,
node rejections and explicit close stop the iterator. Writes and combined
PUT subscriptions never retry automatically.
