"""Check related states and the six FlatBuffers update types."""

import json
from pathlib import Path
import unittest

from freenet import DeltaError, JSON, wire
from tests.test_api import Script


KEY = b"\x01" * 32
OTHER = b"\x02" * 32
CODE = b"code"
DIGEST = wire.code_hash(CODE)
STATE = b"\x01\x02\x03"
DELTA = b"\x04\x05"


class RelatedTests(unittest.IsolatedAsyncioTestCase):
    def test_reference_notifications(self):
        frames = json.loads(Path(__file__).with_name("related.json")
                            .read_text())
        for related in (None, OTHER):
            for name, data, delta, extra in (
                ("State", STATE, False, None),
                ("Delta", DELTA, True, None),
                ("StateAndDelta", STATE, False, DELTA),
            ):
                variant = ("Related" if related else "") + name + "Update"
                with self.subTest(variant=variant):
                    frame = bytes.fromhex(frames[variant])
                    self.assertEqual(wire.decode(frame), wire.Response(
                        "notification", KEY, data, delta, extra_delta=extra,
                        related_to=related
                    ))

    def test_update_tags(self):
        for related in (None, OTHER):
            for tag, options in enumerate(
                ({}, {"delta": True}, {"extra_delta": b""}), start=1
            ):
                frame = wire.update(KEY, STATE, related_to=related,
                                    code_hash=DIGEST, **options)
                _, request = wire._envelope(frame)
                body = request.table(1)
                self.assertEqual(body.table(0).vector(1), DIGEST)
                update = body.table(1)
                self.assertEqual(update.scalar(0), tag + (3 if related else 0))
                change = update.table(1)
                if related:
                    self.assertEqual(change.table(0).instance(), OTHER)
                slot = int(related is not None)
                self.assertEqual(change.vector(slot), STATE)
                if tag == 3:
                    self.assertEqual(change.vector(slot + 1), b"")

    def test_bad_inputs(self):
        with self.assertRaises(ValueError):
            duplicate = {KEY: b"", wire.encode_key(KEY): b""}
            wire.put(CODE, STATE, related=duplicate)
        with self.assertRaises(TypeError):
            wire.put(CODE, STATE, related={OTHER: None})
        with self.assertRaises(ValueError):
            wire.update(KEY, STATE, delta=True, extra_delta=b"",
                        code_hash=DIGEST)
        with self.assertRaises(ValueError):
            wire.update(KEY, STATE, code_hash=b"")

    async def test_deploy_and_update(self):
        key = wire.contract_id(CODE)
        ack = wire.Response("update", key)
        client = Script(wire.Response("put", key), ack, ack)
        item = await client.deploy(CODE, 1, codec=JSON,
                                   related={wire.encode_key(OTHER): STATE})
        await item.write(2, extra_delta=DELTA)
        await item.update_related(OTHER, DELTA, delta=True)
        self.assertEqual(client.frames, [
            wire.put(CODE, b"1", related={OTHER: STATE}),
            wire.update(key, b"2", code_hash=DIGEST, extra_delta=DELTA),
            wire.update(key, DELTA, code_hash=DIGEST, related_to=OTHER,
                        delta=True),
        ])

    async def test_hash_resolution(self):
        key = wire.contract_id(CODE)
        ack = wire.Response("update", key)
        client = Script(wire.Response("get", key, code=CODE,
                                      code_hash=DIGEST), ack, ack)
        await client.update(key, STATE)
        await client[key].write(STATE)
        with self.assertRaises(ValueError):
            await client.update(key, STATE, code_hash=OTHER)
        update = wire.update(key, STATE, code_hash=DIGEST)
        self.assertEqual(client.frames, [
            wire.get(key, fetch_contract=True), update, update
        ])
        direct = Script(ack)
        await direct.update(key, STATE, code_hash=DIGEST)
        self.assertEqual(direct.frames, [update])

    async def test_missing_code(self):
        client = Script(wire.Response("get", KEY))
        with self.assertRaises(wire.ProtocolError):
            await client[KEY].write(STATE)
        self.assertEqual(client.frames, [wire.get(KEY, fetch_contract=True)])

    async def test_watch_does_not_replace_state(self):
        client = Script(wire.Response("subscribe", KEY),
                        wire.Response("notification", KEY, STATE,
                                      related_to=OTHER))
        with self.assertRaises(DeltaError):
            await anext(client[KEY].watch())
        self.assertTrue(client.closed)
