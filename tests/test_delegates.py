"""Check delegate messages with a frame from the TypeScript SDK."""

import unittest
from struct import pack_into

from freenet import delegates as d, wire
from tests.test_api import Script


# Use node tests/delegate.cjs with @freenetorg/freenet-stdlib 0.4.0.
FRAME = bytes.fromhex("""
04000000d8ffffff080000000000000228ffffff08000000d80000000300000094000000
2c0000000c00000008000c000b000400080000000800000000000003b2ffffff04000000
0100000010000000a4ffffff1000000000020a0010000c00080004000a0000000c000000
3800000067452381020000001c00000004000000f2ffffff04000000010000000e000600
080004000600000004000000010000000d000000010000000f00000008000a0009000400
080000001000000000010a0010000c00080007000a00000000000001080000000c000000
010000000c000000010000000b00000008000c0008000400080000000800000028000000
200000000808080808080808080808080808080808080808080808080808080808080808
200000000707070707070707070707070707070707070707070707070707070707070707
""")
KEY = d.DelegateKey(bytes([7]) * 32, bytes([8]) * 32)
VALUES = (
    d.ApplicationMessage(b"\x0b", b"\x0c", True),
    d.RequestUserInput(0x81234567, b"\x0f", (b"\x0d", b"\x0e")),
    d.ContextUpdated(b"\x10"),
)


class DelegateResponses(unittest.TestCase):
    def test_reference(self):
        reply = wire.decode(FRAME)
        self.assertIsInstance(reply, d.DelegateResponse)
        self.assertEqual(reply.kind, "delegate")
        self.assertEqual(reply.key, KEY.instance)
        self.assertEqual(reply.code_hash, KEY.code_hash)
        self.assertEqual(reply.values, VALUES)
        prompt = reply.values[1]
        answer = prompt.reply(prompt.responses[1], context=b"x")
        expected = d.UserInputResponse(0x81234567, b"\x0e", b"x")
        self.assertEqual(answer, expected)

    def test_optional_prompt_and_answer_data(self):
        b = wire._Request(256)
        choices = b.tables([b.table()])
        prompt = b.table(0, 0, choices)
        values = b.tables([b.union(2, prompt)])
        key = b.table(b.CreateByteVector(KEY.instance),
                      b.CreateByteVector(KEY.code_hash))
        reply = wire.decode(b.finish(2, b.table(key, values)))
        self.assertEqual(reply.values, (d.RequestUserInput(0, b"", (b"",)),))

    def test_repeated_table_limit(self):
        for size in (0, 1024):
            b = wire._Request(256)
            app = b.table(b.CreateByteVector(bytes(size)),
                          b.CreateByteVector(b""))
            values = b.tables([b.union(1, app)] * 256)
            key = b.table(b.CreateByteVector(KEY.instance),
                          b.CreateByteVector(KEY.code_hash))
            frame = b.finish(2, b.table(key, values))
            with self.assertRaisesRegex(wire.ProtocolError, "budget"):
                wire.decode(frame)

    def test_invalid_frame(self):
        _, body = wire._envelope(FRAME)
        vector = body.target(1)
        first = next(body.tables(1))
        for pos, value in ((vector, 2**32 - 1), (vector + 4, 0),
                           (body.table(0).target(1), 31)):
            frame = bytearray(FRAME)
            pack_into("<I", frame, pos, value)
            with self.assertRaises(wire.ProtocolError):
                wire.decode(bytes(frame))
        frame = bytearray(FRAME)
        frame[first.field(0, 1)] = 99
        with self.assertRaises(wire.ProtocolError):
            wire.decode(bytes(frame))


class DelegateRequests(unittest.TestCase):
    def operation(self, frame, expected):
        kind, wrapper = wire._envelope(frame)
        self.assertEqual(kind, 2)
        self.assertEqual(wrapper.scalar(0), expected)
        return wrapper.table(1)

    def test_registration(self):
        key, frame = d.register_request(b"wasm", b"params")
        self.assertEqual(d.register(b"wasm", b"params"), frame)
        # Compare with freenet-stdlib 0.12.4.
        digest = "27NBiivQMcAVBSGS5TB3UFjvfPY3uzqA8houWjJnVEQa"
        address = "86rQXFxpSfXqgSeh6kPJEtLYwUsxWpEqzqB79aYM8xT4"
        self.assertEqual(key, d.DelegateKey.from_hash(digest, b"params"))
        self.assertEqual(key.address, address)
        reg = self.operation(frame, 2)
        self.assertEqual(reg.vector(1), bytes(32))
        self.assertEqual(reg.vector(2), bytes(24))
        self.assertEqual(reg.table(0).scalar(0), 1)
        wasm = reg.table(0).table(1)
        self.assertEqual(wasm.vector(0), b"params")
        self.assertEqual(wasm.table(1).vector(0), b"wasm")
        self.assertEqual(wasm.table(1).vector(1), key.code_hash)
        unreg = self.operation(d.unregister(key), 3)
        for table in (wasm.table(2), unreg.table(0)):
            self.assertEqual(table.instance(), key.instance)
            self.assertEqual(table.vector(1), key.code_hash)

    def test_messages(self):
        answer = d.UserInputResponse(2**32 - 1, b"yes", b"ctx")
        frame = d.messages(KEY, b"one", VALUES[0], answer, parameters=b"p")
        body = self.operation(frame, 1)
        self.assertEqual(body.table(0).instance(), KEY.instance)
        self.assertEqual(body.table(0).vector(1), KEY.code_hash)
        self.assertEqual(body.vector(1), b"p")
        first, second, third = body.tables(2)
        budget = d._Budget(len(frame) * 2)
        expected = d.ApplicationMessage(b"one")
        self.assertEqual(d._outbound(first, budget), expected)
        self.assertEqual(d._outbound(second, budget), VALUES[0])
        self.assertEqual(third.scalar(0), 2)
        reply = third.table(1)
        self.assertEqual(reply.scalar(0, wire._U32), 2**32 - 1)
        self.assertEqual(reply.table(1).vector(0), b"yes")
        self.assertEqual(reply.vector(2), b"ctx")

    def test_validation(self):
        with self.assertRaises(ValueError):
            d.DelegateKey(bytes(32), b"bad")
        with self.assertRaises(TypeError):
            d.messages(KEY, VALUES[1])
        for number in (-1, 2**32):
            with self.assertRaises(ValueError):
                d.messages(KEY, d.UserInputResponse(number, b"yes"))
        with self.assertRaises(ValueError):
            d.messages(KEY, d.ApplicationMessage(b"", bytes(409600)))
        d.messages(KEY, d.ApplicationMessage(b"", bytes(409599)))


class DelegateClient(unittest.IsolatedAsyncioTestCase):
    async def test_lifecycle(self):
        key, frame = d.register_request(b"wasm", b"params")
        empty = d.DelegateResponse("delegate", key.instance,
                                   code_hash=key.code_hash)
        reply = d.DelegateResponse("delegate", key.instance,
                                   code_hash=key.code_hash, values=VALUES)
        client = Script(empty, reply, wire.Response("ok"))
        handle = await client.register_delegate(b"wasm", b"params")
        self.assertEqual(handle.key, key)
        self.assertEqual(await handle.send(b"hello"), VALUES)
        self.assertTrue(client.closed)
        await handle.unregister()
        self.assertEqual(client.frames, [
            frame, d.messages(key, b"hello", parameters=b"params"),
            d.unregister(key),
        ])

    async def test_listen(self):
        client = Script(wire.decode(FRAME), wire.decode(FRAME))
        batches = client.delegate(KEY).listen(b"begin")
        self.assertEqual([x async for x in batches], [VALUES, VALUES])
        self.assertTrue(client.closed)

    async def test_wrong_response(self):
        bad = [
            wire.Response("ok"),
            d.DelegateResponse("delegate", bytes(32), code_hash=KEY.code_hash),
            d.DelegateResponse("delegate", KEY.instance, code_hash=bytes(32)),
        ]
        for reply in bad:
            client = Script(reply)
            with self.assertRaises(wire.ProtocolError):
                await client.delegate(KEY).send(b"hello")
            self.assertTrue(client.closed)
        with self.assertRaises(wire.ProtocolError):
            await Script(wire.decode(FRAME)).delegate(KEY).unregister()

    async def test_keyed_removal(self):
        empty = d.DelegateResponse("delegate", KEY.instance,
                                   code_hash=KEY.code_hash)
        await Script(empty).delegate(KEY).unregister()
