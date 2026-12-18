from decimal import Decimal
from typing import Any

from pydantic import BaseModel, ConfigDict, field_serializer, field_validator


class Money(BaseModel):
    """Amount as Decimal; on the wire a plain decimal string. Floats are rejected."""

    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    amount: Decimal | None = None
    currency: str | None = None

    @field_validator("amount", mode="before")
    @classmethod
    def _no_float(cls, value: Any) -> Any:
        if isinstance(value, float):
            raise ValueError("pass an amount as Decimal or str, not float")
        return value

    @field_serializer("amount")
    def _plain(self, value: Decimal | None) -> str | None:
        return None if value is None else format(value, "f")
