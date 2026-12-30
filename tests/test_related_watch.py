"""Read related notifications without replacing the main state."""

from contextlib import aclosing
import json
from pathlib import Path
import unittest

from freenet import JSON, RelatedUpdate, Response, wire
from tests.test_api import Script
from tests.test_related import DELTA, KEY, OTHER, STATE


ACK = Response("subscribe", KEY)


class RelatedWatchTests(unittest.IsolatedAsyncioTestCase):
    async def test_reference_frames(self):
        frames = json.loads(Path(__file__).with_name("related.json")
                            .read_text())
        changes = [wire.decode(bytes.fromhex(frames[f"Related{name}Update"]))
                   for name in ("State", "Delta", "StateAndDelta")]
        client = Script(ACK, Response("notification", KEY, b"3"), *changes,
                        Response("notification", KEY, b"4", delta=True))
        events = client.contract(KEY, JSON).watch(
            include_related=True, reduce=lambda n, data: n + int(data))
        self.assertEqual([x async for x in events], [
            3,
            RelatedUpdate(OTHER, STATE, None),
            RelatedUpdate(OTHER, None, DELTA),
            RelatedUpdate(OTHER, STATE, DELTA),
            7,
        ])
        self.assertTrue(client.closed)
        self.assertEqual(client.frames, [wire.subscribe(KEY)])

    async def test_empty_fields_and_close(self):
        client = Script(ACK, Response("notification", KEY, related_to=OTHER,
                                      extra_delta=b""),
                        Response("notification", KEY, related_to=OTHER,
                                 delta=True))
        events = client.contract(KEY, JSON).watch(include_related=True)
        async with aclosing(events):
            self.assertEqual(await anext(events),
                             RelatedUpdate(OTHER, b"", b""))
            self.assertEqual(await anext(events),
                             RelatedUpdate(OTHER, None, b""))
        self.assertTrue(client.closed)

    async def test_reject_wrong_parent(self):
        client = Script(ACK, Response("notification", OTHER, related_to=KEY))
        with self.assertRaises(wire.ProtocolError):
            await anext(client[KEY].watch(include_related=True))
        self.assertTrue(client.closed)
