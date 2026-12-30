"""Share this JSON schema with the two PocketPy guests."""

from dataclasses import dataclass
from enum import Enum
from typing import Annotated

from freenet import JsonEncoder
from freenet.serde import Char, F32, I16, U8, U128, Variants


class Status(Enum):
    Idle = 10
    Ready: int = 20


class Event:
    pass


@dataclass
class Reset(Event):
    pass


@dataclass
class Changed(Event):
    data: bytes


@dataclass
class Group:
    scores: list[I16]
    alias: str | None


@dataclass
class Record:
    serial: U128
    status: Status
    label: str
    mark: Char
    weight: F32
    groups: dict[str, Group]
    events: list[Annotated[Event, Variants(Reset, Changed)]]
    count: U8


CODEC = JsonEncoder(Record)
