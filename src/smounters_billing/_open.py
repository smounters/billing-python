from enum import StrEnum
from typing import Any


class OpenEnum(StrEnum):
    """An enum that keeps a value this SDK does not know yet instead of failing the parse."""

    @classmethod
    def _missing_(cls, value: object) -> Any:
        if not isinstance(value, str):
            return None
        member = str.__new__(cls, value)
        member._name_ = value
        member._value_ = value
        return member
