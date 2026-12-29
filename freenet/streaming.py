"""Receive a native response on a dedicated, ordered WebSocket."""

from struct import unpack

from .wire import ProtocolError


async def payloads(receive, limit, key=None, *, raw=False):
    """Yield the serialized response, with or without a stream header."""
    stream_id = count = size = None
    index = received = 0
    while True:
        frame = await receive()
        if not isinstance(frame, bytes) or len(frame) < 8:
            raise ProtocolError("Invalid native frame")
        result, tag = unpack("<II", frame[:8])
        if not result and tag == 5:
            if stream_id is not None or len(frame) < 24:
                raise ProtocolError("Invalid stream header")
            stream_id, size, kind = unpack("<IQI", frame[8:24])
            if not 0 < size <= limit or (kind, len(frame)) not in (
                    (0, 89), (1, 24)):
                raise ProtocolError("Invalid stream size or content")
            if kind == 0:
                wrong = frame[24:56] != key or frame[88] != 0
                if frame[88] > 1 or (not raw and wrong):
                    raise ProtocolError("Unexpected GET stream metadata")
            continue
        if result or tag != 4:
            if stream_id is not None or len(frame) > limit:
                raise ProtocolError("Unexpected response during stream")
            yield frame
            return
        if len(frame) < 28:
            raise ProtocolError("Incomplete chunk")
        current, number, total, length = unpack("<IIIQ", frame[8:28])
        if stream_id is None:
            stream_id = current
        if count is None:
            count = total
        received += length
        if (number != index or current != stream_id or count != total
                or not 0 < total <= 256 or length != len(frame) - 28
                or not length or received > limit):
            raise ProtocolError("Invalid native chunk")
        index += 1
        if size is not None and (received > size or
                                 (index == count) != (received == size)):
            raise ProtocolError("Incorrect stream length")
        yield frame[28:]
        if index == count:
            return
