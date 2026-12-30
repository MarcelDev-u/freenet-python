from typing import Any, Callable, Generic, Protocol, TypeVar, overload

from .api import StateCodec
from .guest import Requirements, Update

_T = TypeVar("_T")
_P = TypeVar("_P")
_Child = TypeVar("_Child")
_Patch = TypeVar("_Patch")
_Record = dict[str, Any]
_S = TypeVar("_S")
_D = TypeVar("_D")

class Codec(Generic[_T]):
    encode: Callable[[_T], bytes]
    decode: Callable[[bytes], _T]
    def __init__(self, encode: Callable[[_T], bytes],
                 decode: Callable[[bytes], _T]) -> None: ...

RAW: Codec[bytes]

class Change(Generic[_T, _D]):
    related_to: bytes | None
    has_state: bool
    has_delta: bool
    state: _T | None
    delta: _D | None
    def __init__(self, key: bytes | None, state: bytes | None,
                 delta: bytes | None, state_codec: StateCodec[_T],
                 delta_codec: StateCodec[_D]) -> None: ...

    def project(self, state: Callable[[_T], _Child],
                delta: Callable[[_D], _Patch]) -> Change[_Child, _Patch]: ...

class Context(Generic[_P]):
    record: _Record
    parameters: _P
    related: dict[bytes, Any]
    pending: dict[bytes, bool]
    not_found: dict[bytes, bool]
    def status(self, key: bytes) -> str: ...
    def __init__(self, record: _Record, parameters: _P,
                 related: dict[bytes, Any] | None = ...) -> None: ...

class _Component(Protocol[_T, _S, _D, _P]):
    def validate(self, value: _T, ctx: Context[_P],
                 /) -> bool | Requirements: ...
    def merge(self, value: _T, changes: tuple[Change[_T, _D], ...],
              ctx: Context[_P], /) -> _T | Requirements: ...
    def summarize(self, value: _T, ctx: Context[_P], /) -> _S: ...
    def delta(self, value: _T, known: _S | None, ctx: Context[_P],
              /) -> _D: ...

class Vector(Generic[_T, _S, _D, _P]):
    def __init__(self, component: _Component[_T, _S, _D, _P],
                 initial: Callable[[], _S],
                 merge_summary: Callable[[_S, _S], _S],
                 merge_delta: Callable[[_D, _D], _D]) -> None: ...
    def validate(self, values: list[_T], ctx: Context[_P]
                 ) -> bool | Requirements: ...
    def merge(self, values: list[_T], changes: tuple[Change[list[_T], _D], ...],
              ctx: Context[_P]) -> list[_T] | Requirements: ...
    def summarize(self, values: list[_T], ctx: Context[_P]) -> _S: ...
    def delta(self, values: list[_T], known: _S | None,
              ctx: Context[_P]) -> _D: ...

class Field(Generic[_T, _S, _D, _P]):
    def as_contract(self, instance_id: Callable[[_P], bytes],
                    parameters: StateCodec[_P] | None = ...
                    ) -> TypedContract[_T, _S, _D, _P]: ...
    component: _Component[_T, _S, _D, _P]
    state: StateCodec[_T]
    summary: StateCodec[_S]
    delta: StateCodec[_D]
    # The state codec defaults to bytes. Both other codecs default to state.
    @overload
    def __init__(self, component: _Component[_T, _S, _D, _P],
                 state: StateCodec[_T], summary: StateCodec[_S],
                 delta: StateCodec[_D]) -> None: ...
    @overload
    def __init__(self: Field[_T, _S, _T, _P],
                 component: _Component[_T, _S, _T, _P],
                 state: StateCodec[_T], summary: StateCodec[_S],
                 delta: None = ...) -> None: ...
    @overload
    def __init__(self: Field[_T, _T, _D, _P],
                 component: _Component[_T, _T, _D, _P],
                 state: StateCodec[_T], summary: None = ...,
                 *, delta: StateCodec[_D]) -> None: ...
    @overload
    def __init__(self: Field[_T, _T, _T, _P],
                 component: _Component[_T, _T, _T, _P],
                 state: StateCodec[_T], summary: None = ...,
                 delta: None = ...) -> None: ...
    @overload
    def __init__(self: Field[_T, _T, _D, _P],
                 component: _Component[_T, _T, _D, _P],
                 state: StateCodec[_T], summary: None,
                 delta: StateCodec[_D]) -> None: ...
    @overload
    def __init__(self: Field[bytes, _S, _D, _P],
                 component: _Component[bytes, _S, _D, _P],
                 state: None, summary: StateCodec[_S],
                 delta: StateCodec[_D]) -> None: ...
    @overload
    def __init__(self: Field[bytes, _S, _D, _P],
                 component: _Component[bytes, _S, _D, _P],
                 state: None = ..., *, summary: StateCodec[_S],
                 delta: StateCodec[_D]) -> None: ...
    @overload
    def __init__(self: Field[bytes, _S, bytes, _P],
                 component: _Component[bytes, _S, bytes, _P],
                 state: None, summary: StateCodec[_S],
                 delta: None = ...) -> None: ...
    @overload
    def __init__(self: Field[bytes, bytes, _D, _P],
                 component: _Component[bytes, bytes, _D, _P],
                 state: None, summary: None,
                 delta: StateCodec[_D]) -> None: ...
    @overload
    def __init__(self: Field[bytes, _S, bytes, _P],
                 component: _Component[bytes, _S, bytes, _P],
                 state: None = ..., *, summary: StateCodec[_S],
                 delta: None = ...) -> None: ...
    @overload
    def __init__(self: Field[bytes, bytes, _D, _P],
                 component: _Component[bytes, bytes, _D, _P],
                 state: None = ..., summary: None = ...,
                 *, delta: StateCodec[_D]) -> None: ...
    @overload
    def __init__(self: Field[bytes, bytes, bytes, _P],
                 component: _Component[bytes, bytes, bytes, _P],
                 state: None = ..., summary: None = ...,
                 delta: None = ...) -> None: ...

_Related = dict[bytes, tuple[StateCodec[Any], StateCodec[Any]]]

class Contract(Generic[_P]):
    fields: dict[str, Field[Any, Any, Any, _P]]
    parameters: StateCodec[_P]
    related: _Related
    strict_related: bool
    state: StateCodec[_Record]
    summary: StateCodec[_Record]
    delta: StateCodec[_Record]
    @overload
    def __init__(self, fields: dict[str, Field[Any, Any, Any, _P]],
                 parameters: StateCodec[_P],
                 related: _Related | None = ...,
                 strict_related: bool = ...) -> None: ...
    @overload
    def __init__(self: Contract[bytes],
                 fields: dict[str, Field[Any, Any, Any, bytes]],
                 parameters: None = ...,
                 related: _Related | None = ...,
                 strict_related: bool = ...) -> None: ...
    def validate(self, state: bytes, parameters: bytes | None = ...,
                 related: dict[bytes, bytes | None] | None = ...
                 ) -> bool | Requirements: ...
    def update_batch(self, state: bytes, updates: tuple[Update, ...],
                     parameters: bytes | None = ...) -> bytes | Requirements: ...
    def summarize(self, state: bytes,
                  parameters: bytes | None = ...) -> bytes: ...
    def get_delta(self, state: bytes, summary: bytes,
                  parameters: bytes | None = ...) -> bytes: ...

class RelatedStates:
    def __init__(self, states: dict[bytes, bytes | None] | None = ...
                 ) -> None: ...
    def get(self, contract: TypedContract[_T, Any, Any, _P], parameters: _P,
            ) -> tuple[str, _T | None]: ...
    def request(self, key: bytes) -> None: ...
    def merge(self, other: RelatedStates) -> None: ...
    def requirements(self) -> Requirements: ...

_Param = TypeVar("_Param", contravariant=True)

class _Hooks(Protocol[_T, _S, _D, _Param]):
    def instance_id(self, parameters: _Param, /) -> bytes: ...
    def verify(self, state: _T, parameters: _Param, related: RelatedStates,
               /) -> bool | Requirements: ...
    def merge(self, state: _T, parameters: _Param, change: Change[_T, _D],
              related: RelatedStates, /) -> _T | Requirements: ...
    def summarize(self, state: _T, parameters: _Param, /) -> _S: ...
    def delta(self, state: _T, parameters: _Param, summary: _S,
              /) -> _D: ...

class TypedContract(Generic[_T, _S, _D, _P]):
    hooks: _Hooks[_T, _S, _D, _P]
    state: StateCodec[_T]
    parameters: StateCodec[_P]
    summary: StateCodec[_S]
    delta: StateCodec[_D]
    def __init__(self, hooks: _Hooks[_T, _S, _D, _P],
                 state: StateCodec[_T], parameters: StateCodec[_P] = ...,
                 summary: StateCodec[_S] | None = ...,
                 delta: StateCodec[_D] | None = ...) -> None: ...
    def instance_id(self, parameters: _P) -> bytes: ...
    def validate(self, state: bytes, parameters: bytes = ...,
                 related: dict[bytes, bytes | None] | None = ...
                 ) -> bool | Requirements: ...
    def update_batch(self, state: bytes, updates: list[Update] |
                     tuple[Update, ...], parameters: bytes = ...
                     ) -> bytes | Requirements: ...
    def summarize(self, state: bytes, parameters: bytes = ...) -> bytes: ...
    def get_delta(self, state: bytes, summary: bytes, parameters: bytes = ...
                  ) -> bytes: ...
