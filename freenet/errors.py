"""Read the bincode 1 ClientError variants in freenet-stdlib 0.12.4."""

from typing import TYPE_CHECKING

from .wire import ContractKey, NodeError, ProtocolError, encode_key

if TYPE_CHECKING:
    from .delegates import SecretsId


_KINDS = (
    "ChannelClosed", "DeserializationError", "Disconnect", "IncorrectState",
    "NodeUnavailable", "TransportProtocolDisconnect", "Unhandled",
    "UnknownClient", "RequestError", "OperationError", "FailedOperation",
    "Shutdown", "EmptyRing", "PeerNotJoined",
)
_REQUESTS = ("ContractError", "DelegateError", "Disconnect", "Timeout")
_CONTRACTS = (
    "Get", "Put", "Update", "Subscribe", "ContractStackOverflow",
    "MissingRelated", "MissingContract",
)
_DELEGATES = (
    "RegisterError", "ExecutionError", "Missing", "MissingSecret",
    "ForbiddenSecretAccess",
)


_TEXT = {
    "ChannelClosed": "comm channel between client/host closed",
    "DeserializationError": "error while deserializing: {cause}",
    "Disconnect": "client disconnected",
    "IncorrectState": "failed while trying to unpack state for {key}",
    "NodeUnavailable": "node not available",
    "TransportProtocolDisconnect": (
        "lost the connection with the protocol handling connections"),
    "Unhandled": "unhandled error: {cause}",
    "UnknownClient": "unknown client id: {client_id}",
    "OperationError": (
        "error while executing operation in the network: {cause}"),
    "FailedOperation": "operation timed out",
    "Shutdown": "peer should shutdown",
    "EmptyRing": "no ring connections found",
    "PeerNotJoined": "peer has not joined the network yet",
    "Request.Disconnect": "client disconnect",
    "Request.Timeout": "operation timed out",
    "Request.Get": "failed to get contract {key}, reason: {cause}",
    "Request.Put": "put error for contract {key}, reason: {cause}",
    "Request.Update": "update error for contract {key}, reason: {cause}",
    "Request.Subscribe": (
        "failed to subscribe for contract {key}, reason: {cause}"),
    "Request.ContractStackOverflow": (
        "dependency contract stack overflow : {key}"),
    "Request.MissingRelated": "missing related contract: {key}",
    "Request.MissingContract": "missing contract: {key}",
    "Request.RegisterError": "error while registering delegate {key}",
    "Request.ExecutionError": "execution error, cause {cause}",
    "Request.Missing": "missing delegate {key}",
    "Request.MissingSecret": "missing secret `{secret}` for delegate {key}",
    "Request.ForbiddenSecretAccess": "forbidden access to secret: {secret}",
}


class WsApiError(ProtocolError):
    """Report a request decoding error to a FlatBuffers client."""

    def __init__(self, kind: str, cause: str | None = None):
        messages = {
            "UnsupportedContractVersion": "Unsupported contract version",
            "UnpackingContractContainerError": (
                "Failed unpacking contract container"),
            "DeserError": "Failed decoding message from client request",
        }
        if kind not in messages:
            raise ValueError("Unknown WebSocket API error")
        self.kind = kind
        self.cause = cause
        super().__init__(messages[kind])

    @classmethod
    def deserialization(cls, cause: str) -> "WsApiError":
        return cls("DeserError", cause)

    def to_flatbuffers(self, *, include_details: bool = False) -> bytes:
        from .responses import error

        if include_details and self.kind == "DeserError":
            return error(f"{self}: {self.cause or ''}")
        return error(str(self))


class NativeError(NodeError):
    """A native node error. The cause can contain private text."""

    def __init__(self, tag: int, cause: str | None = None, *,
                 operation: str | None = None,
                 key: bytes | None = None,
                 code_hash: bytes | None = None,
                 client_id: int | None = None):
        self.tag = tag
        self.kind = _KINDS[tag]
        self.operation = operation
        self.key = key
        self.code_hash = code_hash
        self.client_id = client_id
        self.cause = cause
        # Do not put remote text or key material in exception messages.
        name = self.kind if operation is None else f"{self.kind}.{operation}"
        super().__init__(name)

    def to_flatbuffers(self, *, include_details: bool = False) -> bytes:
        """Opt into Rust error text only when allowed to disclose details."""
        from .responses import error

        if not include_details:
            return error(str(self))
        name = self.kind
        if self.operation is not None:
            name = "Request." + self.operation
        template = _TEXT.get(name)
        if template is None:
            raise ValueError("Unknown native error")
        fields = {}
        if self.key is not None:
            fields["key"] = encode_key(self.key)
        if self.client_id is not None:
            fields["client_id"] = str(self.client_id)
        if self.cause is not None:
            fields["cause"] = self.cause
        if isinstance(self, DelegateError) and self.secret_id is not None:
            fields["secret"] = self.secret_id.address
        try:
            return error("client error: " + template.format(**fields))
        except KeyError as exc:
            raise ValueError("Incomplete native error") from exc


class RequestError(NativeError):
    """A request failed or the client disconnected."""


class ContractError(RequestError):
    """A contract operation failed."""

    @classmethod
    def invalid_put(cls, key: ContractKey) -> "ContractError":
        return cls(8, "invalid put", operation="Put", key=key.instance,
                   code_hash=key.code_hash)

    @classmethod
    def invalid_update(cls, key: ContractKey) -> "ContractError":
        # Rust 0.12.4 uses INVALID_PUT for this update variant too.
        return cls(8, "invalid put", operation="Update", key=key.instance,
                   code_hash=key.code_hash)

    @classmethod
    def update_exec_error(cls, key: ContractKey,
                          additional_info: object) -> "ContractError":
        return cls(8, f"execution error: {additional_info}",
                   operation="Update", key=key.instance,
                   code_hash=key.code_hash)


class DelegateError(RequestError):
    """A delegate operation failed."""

    # Keep the identifier out of the exception dictionary and logs.
    __slots__ = ("_secret_id",)
    _secret_id: "SecretsId"

    @property
    def secret_id(self) -> "SecretsId | None":
        """Return the identifier for a missing or forbidden secret."""
        return getattr(self, "_secret_id", None)


def _tag(reader, names):
    tag = reader.u32()
    if tag >= len(names):
        raise ProtocolError("Unknown native error variant")
    return tag


def _contract(reader) -> ContractError:
    tag = _tag(reader, _CONTRACTS)
    key = bytes(reader.take(32))
    digest = bytes(reader.take(32)) if tag < 4 else None
    cause = reader.text() if tag < 4 else None
    return ContractError(8, cause, operation=_CONTRACTS[tag], key=key,
                         code_hash=digest)


def _delegate(reader) -> DelegateError:
    tag = _tag(reader, _DELEGATES)
    key = digest = cause = None
    if tag in (0, 2, 3):
        key = bytes(reader.take(32))
        digest = bytes(reader.take(32))
    if tag == 1:
        cause = reader.text()
    error = DelegateError(8, cause, operation=_DELEGATES[tag], key=key,
                          code_hash=digest)
    if tag in (3, 4):
        from .delegates import SecretsId
        name = reader.take(reader.u64())
        digest = bytes(reader.take(32))
        error._secret_id = SecretsId(bytes(name), digest)
    return error


def _request(reader) -> RequestError:
    tag = _tag(reader, _REQUESTS)
    if tag == 0:
        return _contract(reader)
    if tag == 1:
        return _delegate(reader)
    return RequestError(8, operation=_REQUESTS[tag])


def _read_error(reader) -> NativeError:
    tag = _tag(reader, _KINDS)
    if tag == 8:
        error: NativeError = _request(reader)
    elif tag == 3:
        error = NativeError(tag, key=bytes(reader.take(32)),
                            code_hash=bytes(reader.take(32)))
    elif tag == 7:
        error = NativeError(tag, client_id=reader.u64())
    else:
        cause = reader.text() if tag in (1, 6, 9) else None
        error = NativeError(tag, cause)
    if reader.data:
        raise ProtocolError("Unexpected bytes after the error")
    return error


def decode_error(frame: bytes) -> NativeError:
    """Return a typed error from a complete native Result::Err frame."""
    from .node import _Reader

    reader = _Reader(frame)
    if reader.u32() != 1:
        raise ProtocolError("Expected a native error")
    return _read_error(reader)
