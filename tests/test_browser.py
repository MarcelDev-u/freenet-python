"""Check the browser transport without a JavaScript runtime."""

import asyncio
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from freenet._browser import ClientConnection, connect, endpoint, State


class BrowserTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.socket = Mock(readyState=1)
        self.ws = ClientConnection(self.socket, 4, self.proxy)

    @staticmethod
    def proxy(function):
        return Mock(side_effect=function)

    def push(self, data):
        block = Mock(byteLength=len(data))
        block.to_py.return_value = data
        self.socket.onmessage(SimpleNamespace(data=block))
        return block

    def test_endpoint(self):
        headers = {"encoding-protocol": "native"}
        url = "wss://node/path?a=1&encodingProtocol=flatbuffers"
        self.assertEqual(endpoint(url, headers),
                         "wss://node/path?a=1&encodingProtocol=native")
        headers["Authorization"] = "Bearer secret"
        with self.assertRaisesRegex(ValueError, "bearer"):
            endpoint(url, headers)

    async def test_limit_before_copy(self):
        self.push(b"abc")
        self.assertEqual(await self.ws.recv(), b"abc")
        self.push(b"1234")
        self.push(b"x").to_py.assert_not_called()
        self.assertEqual(await self.ws.recv(), b"1234")
        with self.assertRaisesRegex(OSError, "limit"):
            await self.ws.recv()
        self.assertEqual(self.ws.state, State.CLOSED)

    async def test_close_releases_reader_and_callbacks(self):
        reader = asyncio.create_task(self.ws.recv())
        await asyncio.sleep(0)
        self.socket.onclose(None)
        await self.ws.close()
        with self.assertRaises(OSError):
            await asyncio.wait_for(reader, 1)
        for key, proxy in self.ws.callbacks.items():
            self.assertIsNone(getattr(self.socket, key))
            proxy.destroy.assert_called_once()
        self.socket.close.assert_called_once()

    async def test_text_frame(self):
        self.socket.onmessage(SimpleNamespace(data="wrong"))
        with self.assertRaisesRegex(OSError, "binary"):
            await self.ws.recv()

    async def test_not_open(self):
        self.socket.bufferedAmount = 1024 * 1024
        for state in (0, 2, 3):
            self.socket.readyState = state
            with self.assertRaisesRegex(OSError, "closed"):
                await asyncio.wait_for(self.ws.send(b"test"), 0.5)
        self.socket.send.assert_not_called()

    @patch("freenet._browser.import_module")
    async def test_buffered(self, module):
        module.return_value.to_js.side_effect = bytes
        self.socket.bufferedAmount = 512 * 1024 + 1
        pending = asyncio.create_task(self.ws.send(b"data"))
        await asyncio.sleep(0)
        self.socket.send.assert_not_called()
        self.socket.bufferedAmount -= 1
        await asyncio.wait_for(pending, 1)
        self.socket.send.assert_called_once_with(b"data")
        await self.ws.close(reason="done")
        self.socket.close.assert_called_once_with(1000, "done")

    @patch("freenet._browser.import_module")
    async def test_js_errors(self, module):
        module.return_value.JsException = RuntimeError
        self.socket.bufferedAmount = 0
        self.socket.send.side_effect = RuntimeError("private")
        with self.assertRaisesRegex(OSError, "send failed"):
            await self.ws.send(b"data")
        module.return_value.WebSocket.new.side_effect = RuntimeError("private")
        with self.assertRaisesRegex(OSError, "open failed"):
            await connect("ws://node", max_size=10, open_timeout=1,
                          additional_headers={"encoding-protocol": "native"})
