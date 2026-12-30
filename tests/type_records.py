"""Run mypy with --warn-unused-ignores to check the client adapter."""

from freenet import Client
from freenet.typed import Contract


async def publish(client: Client, model: Contract, wasm: bytes) -> None:
    data = {"score": 99}
    item = await client.deploy(wasm, data, codec=model.state)
    record: dict = await item.read()
    await item.write(record)
    await item.write(b"bad")  # type: ignore[arg-type]
