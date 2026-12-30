from typing import Any, Callable, Generic, TypeVar

from .api import StateCodec
from .guest import Requirements, Update

_T = TypeVar("_T")
_P = TypeVar("_P")
_Record = dict[str, Any]

class Codec(Generic[_T]):
    encode: Callable[[_T], bytes]
    decode: Callable[[bytes], _T]
    def __init__(self, encode: Callable[[_T], bytes],
                 decode: Callable[[bytes], _T]) -> None: ...

RAW: Codec[bytes]

class Change:
    related_to: bytes | None
    has_state: bool
    has_delta: bool
    state: Any
    delta: Any
    def __init__(self, key: bytes | None, state: bytes | None,
                 delta: bytes | None, state_codec: StateCodec[Any],
                 delta_codec: StateCodec[Any]) -> None: ...

class Context(Generic[_P]):
    record: _Record
    parameters: _P
    related: dict[bytes, Any]
    def __init__(self, record: _Record, parameters: _P,
                 related: dict[bytes, Any] | None = ...) -> None: ...

class Field:
    component: Any
    state: StateCodec[Any]
    summary: StateCodec[Any]
    delta: StateCodec[Any]
    def __init__(self, component: Any, state: StateCodec[Any] | None = ...,
                 summary: StateCodec[Any] | None = ...,
                 delta: StateCodec[Any] | None = ...) -> None: ...

_Related = dict[bytes, tuple[StateCodec[Any], StateCodec[Any]]]

class Contract:
    fields: dict[str, Field]
    parameters: StateCodec[Any]
    related: _Related
    state: StateCodec[_Record]
    summary: StateCodec[_Record]
    delta: StateCodec[_Record]
    def __init__(self, fields: dict[str, Field],
                 parameters: StateCodec[Any] | None = ...,
                 related: _Related | None = ...) -> None: ...
    def validate(self, state: bytes, parameters: bytes | None = ...,
                 related: dict[bytes, bytes | None] | None = ...
                 ) -> bool | Requirements: ...
    def update_batch(self, state: bytes, updates: tuple[Update, ...],
                     parameters: bytes | None = ...) -> bytes | Requirements: ...
    def summarize(self, state: bytes,
                  parameters: bytes | None = ...) -> bytes: ...
    def get_delta(self, state: bytes, summary: bytes,
                  parameters: bytes | None = ...) -> bytes: ...
