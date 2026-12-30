"""Use the browser WebSocket API in Pyodide."""

import asyncio
from enum import IntEnum
from importlib import import_module
from urllib.parse import parse_qsl, urlencode, urlsplit


class State(IntEnum):
    OPEN = 1
    CLOSED = 3


def endpoint(url, headers):
    if "Authorization" in headers:
        raise ValueError("Browsers cannot set a bearer header. "
                         "Use the app session URL from the node.")
    parts = urlsplit(url)
    query = [(k, v) for k, v in parse_qsl(parts.query, True)
             if k != "encodingProtocol"]
    query.append(("encodingProtocol", headers["encoding-protocol"]))
    return parts._replace(query=urlencode(query)).geturl()


class ClientConnection:
    """Keep the callback proxies alive until the socket closes."""

    def __init__(self, socket, limit, proxy):
        self.socket = socket
        self.limit = limit
        self.pending = 0
        self.queue = asyncio.Queue()
        self.ready = asyncio.Event()
        self.closed = False
        self.error = "Browser WebSocket closed"
        socket.binaryType = "arraybuffer"
        self.callbacks = {
            "onopen": proxy(lambda event: self.ready.set()),
            "onmessage": proxy(self._receive),
            "onerror": proxy(self._end),
            "onclose": proxy(self._end),
        }
        for name, callback in self.callbacks.items():
            setattr(socket, name, callback)

    @property
    def state(self):
        if self.closed:
            return State.CLOSED
        return self.socket.readyState

    def _receive(self, event):
        data = event.data
        if isinstance(data, str):
            self.error = "Expected a binary frame"
            self._end()
            return
        if self.pending + data.byteLength > self.limit or (
                self.queue.qsize() >= 1024):
            self.error = "Browser receive queue limit exceeded"
            self._end()
            return
        block = bytes(data.to_py())
        self.pending += len(block)
        self.queue.put_nowait(block)

    def _end(self, event=None, reason=""):
        if self.closed:
            return
        self.closed = True
        self.ready.set()
        self.queue.put_nowait(None)
        for name, callback in self.callbacks.items():
            setattr(self.socket, name, None)
            callback.destroy()
        self.socket.close(1000, reason)

    async def close(self, reason=""):
        self._end(reason=reason)

    async def send(self, data):
        while self.state == State.OPEN:
            if self.socket.bufferedAmount <= 512 * 1024:
                ffi = import_module("pyodide.ffi")
                payload = ffi.to_js(data)
                try:
                    self.socket.send(payload)
                except ffi.JsException:
                    raise OSError("Browser WebSocket send failed") from None
                return
            await asyncio.sleep(0.01)
        raise OSError(self.error)

    async def recv(self):
        if self.closed and self.queue.empty():
            raise OSError(self.error)
        block = await self.queue.get()
        if block is None:
            raise OSError(self.error)
        self.pending -= len(block)
        return block


async def connect(url, *, additional_headers, max_size, open_timeout, **_):
    address = endpoint(url, additional_headers)
    ffi = import_module("pyodide.ffi")
    try:
        socket = import_module("js").WebSocket.new(address)
    except ffi.JsException:
        raise OSError("Browser WebSocket open failed") from None
    connection = ClientConnection(socket, max_size, ffi.create_proxy)
    try:
        await asyncio.wait_for(connection.ready.wait(), open_timeout)
        if connection.closed:
            raise OSError(connection.error)
        return connection
    except BaseException:
        await connection.close()
        raise


def digest(data: bytes) -> bytes:
    """Use the BLAKE3 function that the app registers with Pyodide."""
    try:
        hash_bytes = import_module("freenet_hash").blake3
    except ImportError as exc:
        raise RuntimeError("Register freenet_hash with Pyodide") from exc
    return bytes(hash_bytes(import_module("pyodide.ffi").to_js(data)).to_py())
