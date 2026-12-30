# Compose a typed contract

A model pairs a dataclass codec with contract code. Choose one merge
rule per field. The node applies each rule independently. Use this for
data such as scores and badges that can arrive in any order.

```python
from dataclasses import dataclass

from freenet import wasm
from freenet.models import Component, Model


@dataclass(frozen=True)
class Player:
    score: int
    badges: bytes


player = Model(Player, score=Component(4), badges=Component(2, "union"))
project = wasm.create("player", backend="static", source=player.source())
code = wasm.build(project)


async def publish(client):
    ref = await client.deploy(code, Player(10, b"\x01\x00"),
                              codec=player.codec)
    await ref.write(Player(8, b"\x02\x00"))
    assert await ref.read() == Player(10, b"\x03\x00")
```

Use a new contract for the example. The embedded backend accepts the
same source. The model uses up to 8 fields and 28 bytes to stay within
both compilers' syntax limits.

- Use unsigned integers or bytes of the exact field width.
- The codec writes fields in dataclass order. Integers use big-endian
  order. The wire format has no field names or type tags.
- The default rule is `max`. Both `max` and `min` compare the entire
  field in byte order. `union` uses bitwise OR. `intersection` uses AND.
- The summary contains the full record. A delta is empty for matching
  states. Otherwise the delta contains the full record.
- Each field has an independent result. Do not use this model when two
  fields must come from the same update. The generated contract checks
  the record size only. Anyone can submit a valid record.

Keep the schema with your application. Two layouts with the same widths
and rules can produce identical code. Use different contract parameters
to separate independent instances.
