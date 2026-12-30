"""Share one record between CPython, a contract and a delegate."""

from dataclasses import dataclass
from enum import Enum
from typing import Annotated, Optional

from freenet import serde as s


class Status(Enum):
    __doc__ = "A status code."
    IDLE: int = 3
    READY = 91


class Event:
    pass


@dataclass
class Reset(Event):
    pass


@dataclass
class Changed(Event):
    offset: s.I128
    data: bytes


@dataclass
class Record:
    serial: s.U128
    status: Status
    label: str
    mark: s.Char
    coordinates: tuple[s.F32, s.F64]
    flags: Annotated[list[bool], s.Fixed(3)]
    id: Annotated[bytes, s.Fixed(4)]
    index: dict[str, Optional[s.I32]]
    events: list[Annotated[Event, s.Variants(Reset, Changed)]]
    options: list[s.Option[s.Option[s.U8]]]


@dataclass
class Tree:
    children: list["Tree"]


@dataclass
class Forest:
    roots: list["Tree"]


CODEC = s.BincodeEncoder(Record)
