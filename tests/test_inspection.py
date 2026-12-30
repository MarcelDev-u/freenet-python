"""Inspect native and FlatBuffers responses without losing key metadata."""

from dataclasses import replace
import unittest

from freenet import bincode, requests, responses, wire
from tests.test_bincode import CODE, FRAMES, ID, KEY, PARAMS
from tests.test_responses import convert, frames


class InspectionTests(unittest.TestCase):
    def test_disconnect(self):
        for cause in (None, "", "done"):
            value = requests.decode(wire.disconnect(cause))
            self.assertIsInstance(value, requests.Disconnect)
            self.assertEqual(value.cause, cause)
        other = requests.decode(wire.authenticate("token"))
        self.assertNotIsInstance(other, requests.Disconnect)

    def test_replies(self):
        for frame in frames():
            try:
                reply = bincode.decode(frame)
            except wire.ContractNotFound:
                with self.assertRaises(wire.ContractNotFound):
                    responses.decode(convert(frame))
            else:
                decoded = responses.decode(convert(frame))
                self.assertEqual(decoded, reply)
        frame = convert(FRAMES["subscribed"])
        self.assertFalse(responses.decode(frame).subscribed)
        with self.assertRaises(wire.NodeError):
            wire.decode(frame)

    def test_put(self):
        for received in (bincode.decode(FRAMES["published"]),
                         responses.decode(convert(FRAMES["published"]))):
            key = responses.unwrap_put(received)
            self.assertEqual(key.instance, KEY.instance)
            self.assertEqual(key.code_hash, KEY.code_hash)
            with self.assertRaises(ValueError):
                responses.unwrap_get(received)
        with self.assertRaises(ValueError):
            responses.unwrap_put(wire.Response("put", ID))
        with self.assertRaises(ValueError):
            responses.unwrap_put(wire.Response("update", ID, code_hash=ID))

    def test_get(self):
        for reply in (bincode.decode(FRAMES["fetched"]),
                      responses.decode(convert(FRAMES["fetched"]))):
            state, contract = responses.unwrap_get(reply)
            self.assertEqual(state, b"\3")
            self.assertEqual(contract.code, CODE)
            self.assertEqual(contract.parameters, PARAMS)
            self.assertEqual(contract.key.instance, KEY.instance)
            with self.assertRaises(ValueError):
                responses.unwrap_get(replace(reply, code=b"bad"))
            state_only = replace(reply, code=None, parameters=None)
            frame = responses.encode(state_only)
            self.assertEqual(responses.decode(frame), state_only)
            self.assertEqual(responses.unwrap_get(state_only), (state, None))

    def test_optional_hash(self):
        for digest in (None, b"", b"x"):
            b = wire._Request(128)
            field = b.CreateByteVector(digest) if digest is not None else 0
            frame = b.contract(2, b.table(b.key(ID, field)))
            if digest is None:
                self.assertIsNone(responses.decode(frame).code_hash)
            else:
                with self.assertRaises(wire.ProtocolError):
                    responses.decode(frame)
