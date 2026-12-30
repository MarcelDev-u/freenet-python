"""Use the same positional records in the client and the guest."""

from dataclasses import dataclass
from enum import Enum
from typing import Annotated

from freenet import BincodeEncoder, JsonEncoder
from freenet.serde import I16, Option, U8, Variants, positional


class Status(Enum):
    Enabled = 1


class Change:
    pass


@dataclass
class Stop(Change):
    pass


@positional
@dataclass
class Count(Change):
    value: I16

    def __hash__(self):
        return hash(self.value)


@positional
@dataclass
class Swap(Change):
    left: U8
    right: U8


@dataclass
class SetValue(Change):
    value: I16
    flag: bool | None


@positional
@dataclass
class Unit:
    pass


@dataclass
class Record:
    counts: dict[Count, U8]
    extra: dict[Option[Count], U8]
    status: Status
    unit: Unit
    amount: Count
    pair: Swap
    events: list[Annotated[Change, Variants(Stop, Count, Swap, SetValue)]]


JSON = JsonEncoder(Record)
BINARY = BincodeEncoder(Record)
