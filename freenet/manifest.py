"""Read the Freenet custom section without running the module."""

from dataclasses import dataclass
import json


@dataclass(frozen=True)
class DelegateManifest:
    manifest_version: int
    lifecycle: tuple[str, ...]
    capabilities: tuple[str, ...]
    wakeups: tuple[tuple[str, int], ...]

    def effective_wakeups(self) -> dict[str, int]:
        """Return at most four distinct tags and their intervals in seconds."""
        result: dict[str, int] = {}
        for tag, seconds in self.wakeups:
            if tag and len(tag.encode()) <= 64:
                result.setdefault(tag, min(604800, max(60, seconds)))
            if len(result) == 4:
                break
        return result

    def wants_lifecycle(self, kind: str) -> bool:
        return kind != "unknown" and kind in self.lifecycle

    def wants_capability(self, name: str) -> bool:
        return name != "unknown" and name in self.capabilities

    def known_capabilities(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys(c for c in self.capabilities
                                   if c != "unknown"))

    def wants_wakeups(self) -> bool:
        return bool(self.effective_wakeups())


def _object(pairs):
    result = {}
    for key, value in pairs:
        if key in result and key in ("manifest_version", "capabilities",
                                     "wakeups", "lifecycle"):
            raise ValueError(f"Duplicate manifest field {key}")
        result[key] = value
    return result


def _invalid(token):
    raise ValueError(f"Invalid JSON number {token}")


def _decode(data: bytes) -> DelegateManifest:
    try:
        info = json.loads(data.decode(), object_pairs_hook=_object,
                          parse_constant=_invalid)
        # Reject unpaired surrogates and numbers that exceed the JSON range.
        json.dumps(info, ensure_ascii=False, allow_nan=False).encode()
    except RecursionError as exc:
        raise ValueError("Too many nested manifest fields") from exc
    if not isinstance(info, dict):
        raise ValueError("Expected a manifest object")
    version = info.get("manifest_version")
    if type(version) is not int or not 1 <= version <= 65535:
        raise ValueError("Invalid manifest version")

    def entries(field):
        values = info.get(field)
        return values if isinstance(values, list) else []

    def names(field, known):
        return tuple(v if v in known else "unknown" for v in entries(field))

    schedules = []
    for item in entries("wakeups"):
        if isinstance(item, dict):
            tag = item.get("tag")
            secs = item.get("every_secs")
            if (isinstance(tag, str) and type(secs) is int
                    and 0 <= secs < 2 ** 64):
                schedules.append((tag, secs))
    return DelegateManifest(
        version, names("lifecycle", ("installed", "node_started")),
        names("capabilities", ("background",)), tuple(schedules))


def _size(code: bytes, pos: int, end: int) -> tuple[int, int]:
    value = 0
    for shift in range(0, 35, 7):
        if pos >= end:
            break
        byte = code[pos]
        pos += 1
        value |= (byte & 127) << shift
        if byte < 128 and value < 2 ** 32:
            return value, pos
    raise ValueError("Invalid WASM section length")


def inspect_manifest(code: bytes) -> DelegateManifest | None:
    """Return None if the raw WASM has no Freenet manifest."""
    if not code.startswith(b"\0asm\1\0\0\0"):
        raise ValueError("Expected raw WASM")
    found = None
    pos = 8
    while pos < len(code):
        section = code[pos]
        size, start = _size(code, pos + 1, len(code))
        pos = start + size
        if pos > len(code):
            raise ValueError("Truncated WASM section")
        if section:
            continue
        length, start = _size(code, start, pos)
        body = start + length
        if body > pos:
            raise ValueError("Truncated WASM section name")
        if length == 16 and code[start:body] == b"freenet-manifest":
            if found is not None:
                raise ValueError("Duplicate delegate manifest")
            if pos - body > 4096:
                raise ValueError("Delegate manifest exceeds 4096 bytes")
            found = code[body:pos]
    return None if found is None else _decode(found)
