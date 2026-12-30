"""Run mypy with --warn-unused-ignores to check the client adapter."""

from __future__ import annotations

from freenet import Client
from freenet.typed import RAW, Change, Codec, Context, Contract, Field


async def publish(client: Client, model: Contract, wasm: bytes) -> None:
    data = {"score": 99}
    item = await client.deploy(wasm, data, codec=model.state)
    record: dict = await item.read()
    await item.write(record)
    await item.write(b"bad")  # type: ignore[arg-type]


class Score:
    def validate(self, value: int, ctx: Context[int]) -> bool:
        return value <= ctx.parameters

    def merge(self, value: int, changes: tuple[Change[int, bytes], ...],
              ctx: Context[int]) -> int:
        for change in changes:
            if change.state is not None:
                value = max(value, change.state)
        return value

    def summarize(self, value: int, ctx: Context[int]) -> str:
        return str(value)

    def delta(self, value: int, known: str | None, ctx: Context[int]) -> bytes:
        return b"" if known == str(value) else bytes([value])


number: Codec[int] = Codec(lambda n: bytes([n]), lambda data: data[0])
text: Codec[str] = Codec(str.encode, bytes.decode)
score = Field(Score(), number, text, RAW)
contract = Contract({"score": score}, parameters=number)


def reject_mismatches() -> None:
    score.state.encode(b"bad")  # type: ignore[arg-type]
    score.summary.encode(1)  # type: ignore[arg-type]
    score.delta.encode("bad")  # type: ignore[arg-type]
    Field(Score(), text, text, RAW)  # type: ignore[misc]
    Field(Score(), number, number, RAW)  # type: ignore[misc]
    Field(Score(), number, text, number)  # type: ignore[misc]
    Contract({"score": score}, parameters=text)  # type: ignore[misc]
    Field(Score())  # type: ignore[arg-type]
    Field(Score(), number)  # type: ignore[misc]
    Contract({"score": score})  # type: ignore[dict-item]
