"""Read the Freenet custom section without running the module."""

from dataclasses import dataclass, replace
import json


class ManifestError(ValueError):
    """Report a manifest failure without parsing the message."""

    def __init__(self, kind: str, message: str, size: int | None = None):
        super().__init__(message)
        self.kind = kind
        self.size = size


@dataclass(frozen=True)
class DelegateManifest:
    manifest_version: int = 1
    lifecycle: tuple[str, ...] = ()
    capabilities: tuple[str, ...] = ()
    wakeups: tuple[tuple[str, int], ...] = ()

    def __post_init__(self):
        if (type(self.manifest_version) is not int
                or not 1 <= self.manifest_version <= 65535):
            raise ValueError("Invalid manifest version")
        for field, names in (("lifecycle", ("installed", "node_started")),
                             ("capabilities", ("background",))):
            values = tuple(getattr(self, field))
            if any(v not in (*names, "unknown") for v in values):
                raise ValueError(f"Unknown {field} entry")
            object.__setattr__(self, field, values)
        entries = []
        for tag, secs in self.wakeups:
            if (not isinstance(tag, str) or type(secs) is not int
                    or not 0 <= secs < 2 ** 64):
                raise ValueError("Invalid wakeup")
            entries.append((tag, secs))
        object.__setattr__(self, "wakeups", tuple(entries))

    def with_wakeup(self, tag: str, every_secs: int) -> "DelegateManifest":
        return replace(self, wakeups=self.wakeups + ((tag, every_secs),))

    def to_bytes(self, *, check_size: bool = True) -> bytes:
        """Encode a compact UTF-8 manifest for the Rust SDK."""
        data: dict[str, object] = {
            "manifest_version": self.manifest_version,
            "lifecycle": self.lifecycle,
            "capabilities": self.capabilities,
        }
        if self.wakeups:
            data["wakeups"] = [dict(tag=t, every_secs=n)
                               for t, n in self.wakeups]
        raw = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
        payload = raw.encode()
        if check_size:
            _check_size(len(payload))
        return payload

    @staticmethod
    def from_bytes(data: bytes) -> "DelegateManifest":
        """Read a manifest payload without a WASM section header."""
        _check_size(len(data))
        try:
            return _decode(data)
        except ManifestError:
            raise
        except ValueError as error:
            raise ManifestError("decode", str(error)) from error

    def attach(self, code: bytes) -> bytes:
        """Append a manifest to a raw module that does not have one."""
        if inspect_manifest(code) is not None:
            raise ManifestError("duplicate", "Duplicate delegate manifest")
        section = b"\x10freenet-manifest" + self.to_bytes()
        n = len(section)
        # A manifest section fits in two unsigned LEB128 bytes.
        size = bytes([n]) if n < 128 else bytes([128 | (n & 127), n >> 7])
        return code + b"\0" + size + section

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


def _check_size(size: int) -> None:
    if size > 4096:
        raise ManifestError("too_large", "Manifest exceeds 4096 bytes", size)


class _Object(tuple):
    """Keep JSON object entries until the root fields are known."""


_FIELDS = ("manifest_version", "lifecycle", "capabilities", "wakeups")


def _fields(root):
    if isinstance(root, list) and 1 <= len(root) <= len(_FIELDS):
        return dict(zip(_FIELDS, root))
    if not isinstance(root, _Object):
        raise ValueError("Expected a manifest object or field sequence")
    result = {}
    for key, value in root:
        key.encode()
        if key in _FIELDS:
            if key in result:
                raise ValueError(f"Duplicate manifest field {key}")
            result[key] = value
    return result


def _check_depth(value, depth=1):
    if isinstance(value, (list, _Object)):
        if depth >= 127:
            raise ValueError("Too many nested manifest fields")
        for item in value:
            child = item[1] if isinstance(value, _Object) else item
            _check_depth(child, depth + 1)


def _integer(token):
    if token == "-0" or len(token) > 20:
        return float(token)
    return int(token)


def _invalid(token):
    raise ValueError(f"Invalid JSON number {token}")


def _decode(data: bytes) -> DelegateManifest:
    try:
        root = json.loads(data.decode(), object_pairs_hook=_Object,
                          parse_constant=_invalid, parse_int=_integer)
        info = _fields(root)
        for value in info.values():
            _check_depth(value)
        # Rust skips unknown root values before it checks the lists.
        json.dumps(info, ensure_ascii=False, allow_nan=False).encode()
    except RecursionError as exc:
        raise ValueError("Too many nested manifest fields") from exc
    version = info.get("manifest_version")
    if type(version) is int and version == 0:
        raise ManifestError("bad_version", "Invalid manifest version")
    if type(version) is not int or not 1 <= version <= 65535:
        raise ValueError("Invalid manifest version")

    def entries(field):
        values = info.get(field)
        return values if isinstance(values, list) else []

    def names(field, known):
        for value in entries(field):
            if isinstance(value, _Object):
                obj = dict(value)
                if len(obj) == 1 and next(iter(obj.values())) is None:
                    value = next(iter(obj))
            yield value if value in known else "unknown"

    schedules = []
    for item in entries("wakeups"):
        if isinstance(item, _Object):
            schedule = dict(item)
            tag = schedule.get("tag")
            secs = schedule.get("every_secs")
        elif isinstance(item, list) and len(item) == 2:
            tag, secs = item
        else:
            continue
        if (isinstance(tag, str) and type(secs) is int
                and 0 <= secs < 2 ** 64):
            schedules.append((tag, secs))
    return DelegateManifest(
        version, tuple(names("lifecycle", ("installed", "node_started"))),
        tuple(names("capabilities", ("background",))), tuple(schedules))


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
    raise ManifestError("malformed", "Invalid WASM section length")


def inspect_manifest(code: bytes) -> DelegateManifest | None:
    """Return None if the raw WASM has no Freenet manifest."""
    if not code.startswith(b"\0asm\1\0\0\0"):
        raise ManifestError("not_wasm", "Expected raw WASM")
    found = None
    pos = 8
    while pos < len(code):
        section = code[pos]
        size, start = _size(code, pos + 1, len(code))
        pos = start + size
        if pos > len(code):
            raise ManifestError("malformed", "Truncated WASM section")
        if section:
            continue
        length, start = _size(code, start, pos)
        body = start + length
        if body > pos:
            raise ManifestError("malformed", "Truncated WASM section name")
        if length == 16 and code[start:body] == b"freenet-manifest":
            if found is not None:
                raise ManifestError("duplicate", "Duplicate delegate manifest")
            # Check all section headers before decoding the first payload.
            found = (body, pos)
    if found is None:
        return None
    start, end = found
    _check_size(end - start)
    return DelegateManifest.from_bytes(code[start:end])
