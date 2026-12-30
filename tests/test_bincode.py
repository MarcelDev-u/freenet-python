"""Compare the Python codec with bincode 1 and freenet-stdlib 0.12.4."""

import json
from pathlib import Path
from struct import pack
import unittest

from websockets.asyncio.server import serve

from freenet import (
    ApplicationMessage, ContextUpdated, ContractNotFound, DelegateKey,
    Diagnostics, NativeError, NativeSession, ProtocolError, RequestUserInput,
    UserInputResponse, bincode as bc,
)


def load(name):
    return json.loads(Path(__file__).with_name(name).read_text())


FRAMES = {k: bytes.fromhex(v) for k, v in load("bincode.json").items()}
ID = bytes([4]) * 32
CODE, PARAMS = b"\x02", b"\x01"
KEY = DelegateKey.from_code(CODE, PARAMS)
APP = ApplicationMessage(b"\x0a", b"\x0b", True)
ANSWER = UserInputResponse(501, b"\x07", b"\x08")


class CodecTests(unittest.TestCase):
    def test_requests(self):
        requests = {
            "get": bc.get(ID, fetch_contract=True, subscribe=True),
            "put": bc.put(CODE, b"\x03", PARAMS, related={ID: None},
                          subscribe=True, blocking_subscribe=True),
            "update": bc.update(KEY.address, b"\x05", code_hash=KEY.code_hash,
                                extra_delta=b"\x06", related_to=ID),
            "subscribe": bc.subscribe(ID, b"\x09"),
            "unsubscribe": bc.unsubscribe(ID),
            "register": bc.register(CODE, PARAMS),
            "messages": bc.messages(KEY, APP, ANSWER, parameters=PARAMS),
            "unregister": bc.unregister(KEY),
            "authenticate": bc.authenticate("abc"),
            "disconnect": bc.disconnect("done"),
            "close": bc.close(),
            "peers": bc.connected_peers(),
            "subscriptions": bc.subscription_info(),
            "diagnostics": bc.diagnostics(Diagnostics.full()),
            "hosting": bc.neighbor_hosting(),
        }
        for name, request in requests.items():
            with self.subTest(name=name):
                self.assertEqual(request, FRAMES[name])

    def test_optional_values(self):
        self.assertEqual(bc.subscribe(ID)[-1:], b"\0")
        self.assertEqual(bc.subscribe(ID, b"")[-9:], b"\1" + bytes(8))
        frame = bc.put(CODE, b"", related={ID: b""})
        self.assertEqual(frame[-43:], ID + b"\1" + bytes(10))
        self.assertEqual(bc.disconnect(), pack("<I?", 2, False))

    def test_bad_arguments(self):
        with self.assertRaises(ValueError):
            bc.get(ID, blocking_subscribe=True)
        with self.assertRaises(ValueError):
            bc.update(ID, b"", code_hash=ID, delta=True, extra_delta=b"")
        with self.assertRaises(ValueError):
            bc.put(CODE, b"", related={KEY.instance: b"", KEY.address: None})
        with self.assertRaises(ValueError):
            bc.messages(KEY, UserInputResponse(-1, b""))
        with self.assertRaises(TypeError):
            bc.messages(KEY, ContextUpdated(b""))
        with self.assertRaises(TypeError):
            bc.put(CODE, "wrong")

    def test_contract_responses(self):
        result = bc.decode(FRAMES["fetched"])
        self.assertEqual((result.key, result.code_hash),
                         (KEY.instance, KEY.code_hash))
        self.assertEqual((result.code, result.parameters, result.data),
                         (CODE, PARAMS, b"\x03"))
        self.assertEqual(bc.decode(FRAMES["published"]).kind, "put")
        self.assertEqual(bc.decode(FRAMES["updated"]).data, b"\x09")
        self.assertFalse(bc.decode(FRAMES["subscribed"]).subscribed)
        self.assertTrue(bc.decode(FRAMES["removed"]).was_subscribed)
        self.assertEqual(bc.decode(FRAMES["ok"]).kind, "ok")
        with self.assertRaises(ContractNotFound) as exc:
            bc.decode(FRAMES["missing"])
        self.assertEqual(exc.exception.key, ID)

    def test_changes(self):
        notice = FRAMES["notification"]
        for tag in range(6):
            with self.subTest(tag=tag):
                extra = b"x" if tag % 3 == 2 else None
                related = ID if tag >= 3 else None
                req = bc.update(KEY.instance, b"s", code_hash=KEY.code_hash,
                                delta=tag % 3 == 1, extra_delta=extra,
                                related_to=related)
                result = bc.decode(notice[:12] + req[8:])
                self.assertEqual(result.data, b"s")
                self.assertEqual(result.delta, tag % 3 == 1)
                self.assertEqual(result.extra_delta, extra)
                self.assertEqual(result.related_to, related)
        self.assertEqual(bc.decode(notice).extra_delta, b"\x06")

    def test_delegate(self):
        result = bc.decode(FRAMES["delegate"])
        prompt = RequestUserInput(501, b"42", (b"\x07",))
        self.assertEqual(result.key, KEY.instance)
        self.assertEqual(result.code_hash, KEY.code_hash)
        self.assertEqual(result.values, (APP, prompt, ContextUpdated(b"\x08")))

    def test_query_and_error_variants(self):
        for frame in load("errors.json").values():
            with self.assertRaises(NativeError):
                bc.decode(bytes.fromhex(frame))
        names = ("connected_peers", "subscription_info", "diagnostics",
                 "neighbor_hosting")
        for name, frame in zip(names, load("node.json"), strict=True):
            self.assertEqual(bc.decode(bytes.fromhex(frame)).kind, name)

    def test_bad_responses(self):
        for name in ("delegate", "fetched", "notification", "missing"):
            data = FRAMES[name]
            with self.subTest(name=name):
                for i in range(len(data)):
                    with self.assertRaises(ProtocolError):
                        bc.decode(data[:i])
                with self.assertRaises(ProtocolError):
                    bc.decode(data + b"x")
        for data in (FRAMES["subscribed"][:-1] + b"\x02",
                     FRAMES["delegate"][:72] + b"\xff" * 8,
                     FRAMES["notification"][:76] + pack("<I", 6),
                     pack("<III", 0, 2, 4), pack("<II", 0, 9)):
            with self.assertRaises(ProtocolError):
                bc.decode(data)
        for offset in (12, 44, 93):
            data = bytearray(FRAMES["fetched"])
            data[offset] ^= 1
            with self.assertRaises(ProtocolError):
                bc.decode(bytes(data))


class SessionTest(unittest.IsolatedAsyncioTestCase):
    async def test_native_session(self):
        async def handler(ws):
            if await ws.recv() != FRAMES["get"]:
                return
            await ws.send(FRAMES["fetched"])
            await ws.send(FRAMES["ok"])

        async with serve(handler, "127.0.0.1", 0) as server:
            port = server.sockets[0].getsockname()[1]
            async with NativeSession(f"ws://127.0.0.1:{port}") as session:
                await session.send(bc.get(ID, fetch_contract=True,
                                          subscribe=True))
                result = await session.recv(decode=bc.decode)
                self.assertEqual(result.code, CODE)
                self.assertEqual(await session.recv(), FRAMES["ok"])
