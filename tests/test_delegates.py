"""Check delegate messages with a frame from the TypeScript SDK."""

import unittest
from struct import pack_into

from freenet import delegates as d, wire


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
