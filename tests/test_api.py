"""Check the typed and raw clients without an external node."""

from contextlib import aclosing
from unittest import IsolatedAsyncioTestCase

from freenet import (
    Client, Codec, DeltaError, JSON, ProtocolError, Response, TEXT, wire,
)

KEY = bytes(range(32))
HASH = wire.code_hash(b"code")
ADDRESS = wire.encode_key(KEY)
ACK = Response("subscribe", KEY)


class Script(Client):
    """Supply frames in a specified order and record each request."""

    def __init__(self, *responses):
        super().__init__()
        self.responses = iter(responses)
        self.frames = []
        self.closed = False

    async def request(self, frame, *, check=None):
        self.frames.append(frame)
        response = next(self.responses)
        if check:
            check(response)
        return response

    async def stream(self, frame):
        self.frames.append(frame)
        try:
            for response in self.responses:
                yield response
        finally:
            self.closed = True


class ApiTests(IsolatedAsyncioTestCase):

    async def test_raw(self):
        client = Script(Response("get", KEY, b"old", code_hash=HASH),
                        Response("update", KEY, b"summary"),
                        Response("update", KEY))
        ref = client[ADDRESS]
        self.assertEqual(ref.address, ADDRESS)
        self.assertEqual(await ref.read(), b"old")
        self.assertEqual((await ref.write(b"new")).data, b"summary")
        await ref.delta(b"change")
        self.assertEqual(client.frames, [
            wire.get(KEY), wire.update(KEY, b"new", code_hash=HASH),
            wire.update(KEY, b"change", code_hash=HASH, delta=True),
        ])

    async def test_raw_requires_bytes(self):
        client = Script()
        with self.assertRaises(TypeError):
            await client[KEY].write(100)
        self.assertFalse(client.frames)

    async def test_custom_codec(self):
        client = Script(Response("get", KEY, b"4", code_hash=HASH),
                        Response("update", KEY))
        codec = Codec(lambda value: str(value).encode(), int)
        ref = client.contract(KEY, codec)
        await ref.write(await ref.read() + 1)
        self.assertEqual(client.frames[-1],
                         wire.update(KEY, b"5", code_hash=HASH))

    async def test_deploy(self):
        code, params = b"wasm", b"params"
        key = wire.contract_id(code, params)
        client = Script(Response("put", key), Response("get", key, b"[]"))
        ref = await client.deploy(code, ["Ł"], parameters=params, codec=JSON)
        self.assertEqual(ref.key, key)
        self.assertEqual(await ref.read(), [])
        expected = wire.put(code, '["Ł"]'.encode(), params)
        self.assertEqual(client.frames[0], expected)

    async def test_repeat_put(self):
        key = wire.contract_id(b"code", b"params")
        reply = Response("update", key, b"summary")
        client = Script(reply, reply, Response("update", key))
        result = await client.put(b"code", b"s", parameters=b"params")
        self.assertIs(result, reply)
        ref = await client.deploy(b"code", "t", parameters=b"params",
                                  codec=TEXT)
        self.assertEqual(ref.key, key)
        await ref.write("u")
        self.assertEqual(client.frames[-1],
                         wire.update(key, b"u", code_hash=HASH))

    async def test_put_requires_matching_reply(self):
        key = wire.contract_id(b"code")
        for reply in (Response("update", KEY), Response("get", key)):
            with self.assertRaises(ProtocolError):
                await Script(reply).put(b"code", b"s")

    async def test_code_request(self):
        client = Script(Response("get", KEY, code=b"code"))
        response = await client.get(ADDRESS, fetch_contract=True)
        self.assertEqual(response.code, b"code")
        self.assertEqual(client.frames, [wire.get(KEY, fetch_contract=True)])

    async def test_response_must_match(self):
        for response in (Response("get", bytes(32)), Response("update", KEY)):
            with self.assertRaises(ProtocolError):
                await Script(response).get(KEY)

    async def test_state_then_delta(self):
        state = Response("notification", KEY, b"abc", extra_delta=b"c")
        client = Script(ACK, state,
                        Response("notification", KEY, b"d", delta=True))
        events = client.contract(KEY, TEXT).watch(
            reduce=lambda text, data: text + data.decode()
        )
        self.assertEqual([x async for x in events], ["abc", "abcd"])
        self.assertTrue(client.closed)

    async def test_null_base_and_early_close(self):
        client = Script(ACK, Response("notification", KEY, b"1", delta=True))
        events = client.contract(KEY, JSON).watch(
            summary=b"h", initial=None, reduce=lambda x, d: [x, int(d)]
        )
        async with aclosing(events):
            self.assertEqual(await anext(events), [None, 1])
        self.assertTrue(client.closed)
        self.assertEqual(client.frames, [wire.subscribe(KEY, b"h")])

    async def test_missing_base_or_reducer(self):
        delta = Response("notification", KEY, b"+", delta=True)
        for kwargs in ({"initial": b""}, {"reduce": bytes.__add__}):
            client = Script(ACK, delta)
            with self.assertRaises(DeltaError):
                await anext(client[KEY].watch(**kwargs))
            self.assertTrue(client.closed)

    async def test_bad_stream(self):
        for frames in [(Response("notification", KEY),), (ACK, ACK),
                       (ACK, Response("notification", bytes(32)))]:
            client = Script(*frames)
            with self.assertRaises(ProtocolError):
                await anext(client[KEY].watch())
            self.assertTrue(client.closed)

    async def test_json_errors(self):
        client = Script(ACK, Response("notification", KEY, b"NaN"))
        ref = client.contract(KEY, JSON)
        with self.assertRaises(ValueError):
            await ref.write(float("inf"))
        self.assertFalse(client.frames)
        with self.assertRaises(ValueError):
            await anext(ref.watch())
        self.assertTrue(client.closed)
