"""Check keys, messages, and stream limits."""

import unittest
from unittest.mock import patch

from freenet import wire


KEY = bytes(range(32))


def message(text=b"ready", tag=4):
    b = wire._Request(128)
    return b.finish(tag, b.table(b.CreateString(text)))


def chunk(data, index=0, total=2, stream=1):
    b = wire._Request(128)
    offset = b.CreateByteVector(data)
    b.StartObject(4)
    for slot, scalar in enumerate((stream, index, total)):
        b.PrependUint32Slot(slot, scalar, 0)
    b.PrependUOffsetTRelativeSlot(3, offset, 0)
    return b.finish(6, b.EndObject())


class WireTests(unittest.TestCase):
    def test_key(self):
        self.assertEqual(wire.decode_key(wire.encode_key(KEY)), KEY)
        self.assertEqual(wire.encode_key(bytes(32)), "1" * 32)
        for bad in (b"", KEY[:-1], KEY + b"x", "0" * 32, "1" * 32 + " "):
            with self.assertRaises(ValueError):
                wire.decode_key(bad)

    def test_put(self):
        key, frame = wire.put_request(b"test", b"state", b"params")
        self.assertEqual(key.hex(), "2d897415f015223c6ba4fb1180ea8b0c"
                         "6b4e7cbe2f22285613101789072e3d11")
        self.assertEqual(key, wire.contract_id(b"test", b"params"))
        self.assertEqual(frame, wire.put(b"test", b"state", b"params"))

    def test_requests(self):
        change = wire.update(KEY, b"data", code_hash=KEY, delta=True)
        for tag, frame in [(2, change),
                           (3, wire.get(KEY, fetch_contract=True)),
                           (4, wire.subscribe(KEY, b"summary"))]:
            outer, request = wire._envelope(frame)
            self.assertEqual((outer, request.scalar(0)), (1, tag))
            key = request.table(1).table(0)
            self.assertEqual(key.table(0).instance(), KEY)
        tag, body = wire._envelope(wire.authenticate("token"))
        self.assertEqual((tag, body.vector(0)), (4, b"token"))

    def test_fetched_contract(self):
        code = b"wasm"
        instance = wire.contract_id(code)
        digest = wire.blake3(code).digest()

        def reply(key=instance, code_hash=digest, key_hash=digest):
            b = wire._Request(512)
            inner = b.key(key, b.CreateByteVector(key_hash))
            data = b.table(b.CreateByteVector(code),
                           b.CreateByteVector(code_hash))
            wasm = b.table(data, b.CreateByteVector(b""), inner)
            body = b.table(b.key(instance), b.union(1, wasm),
                           b.CreateByteVector(b"state"))
            return b.contract(1, body)

        self.assertEqual(wire.decode(reply()).code, code)
        for frame in (reply(KEY), reply(code_hash=KEY), reply(key_hash=KEY)):
            with self.assertRaises(wire.ProtocolError):
                wire.decode(frame)

    def test_notification(self):
        b = wire._Request(256)
        pair = b.table(b.CreateByteVector(b"state"),
                       b.CreateByteVector(b"delta"))
        body = b.table(b.key(KEY), b.union(3, pair))
        response = wire.decode(b.contract(3, body))
        self.assertEqual(response, wire.Response(
            "notification", KEY, b"state", extra_delta=b"delta"
        ))

    def test_not_found(self):
        b = wire._Request(256)
        body = b.table(b.table(b.CreateByteVector(KEY)))
        with self.assertRaises(wire.ContractNotFound) as result:
            wire.decode(b.contract(5, body))
        self.assertEqual(result.exception.key, KEY)

    def test_node_error(self):
        with self.assertRaisesRegex(wire.NodeError, "denied"):
            wire.decode(message(b"denied", 5))
        b = wire._Request(256)
        with self.assertRaisesRegex(wire.NodeError, "rejected"):
            wire.decode(b.contract(6, b.table(b.key(KEY))))

    def test_bad_frame(self):
        for frame in (b"", bytes(16), b"\xff" * 16, message()[:-5],
                      message(tag=9), chunk(b"data")):
            with self.assertRaises(wire.ProtocolError):
                wire.decode(frame)

    def test_send(self):
        small = bytes(wire.CHUNK_THRESHOLD)
        self.assertIs(next(wire.frames(small)), small)
        parts = list(wire.frames(small + b"!"))
        self.assertEqual(len(parts), 3)
        tag, body = wire._envelope(parts[-1])
        self.assertEqual((tag, body.vector(3)), (5, b"!"))

    def test_out_of_order(self):
        decoder = wire.Decoder()
        data = message()
        self.assertIsNone(decoder.feed(chunk(data[12:], index=1)))
        self.assertEqual(decoder.feed(chunk(data[:12])), wire.decode(data))

    def test_stream_errors(self):
        for bad in (chunk(b"x"), chunk(b"x", total=3),
                    chunk(b"x", index=2), chunk(b"x", total=257)):
            decoder = wire.Decoder()
            decoder.feed(chunk(b"first"))
            with self.assertRaises(wire.ProtocolError):
                decoder.feed(bad)

    def test_resource_limits(self):
        decoder = wire.Decoder(max_size=300)
        decoder.feed(chunk(bytes(160)))
        with self.assertRaises(wire.ProtocolError):
            decoder.feed(chunk(bytes(160), stream=2))
        decoder = wire.Decoder()
        with patch.object(wire, "monotonic", side_effect=[0, 61]):
            decoder.feed(chunk(b"first"))
            with self.assertRaisesRegex(wire.ProtocolError, "expired"):
                decoder.feed(chunk(b"last", index=1))
