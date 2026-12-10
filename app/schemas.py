
"""Request and response schemas for the LLM service."""

import re
from datetime import date as calendar_date
from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
)

from app.config import MAX_INPUT_CHARS


# Reusable validated input types.
InputText = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        min_length=1,
        max_length=MAX_INPUT_CHARS,
    ),
]

NonEmptyText = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        min_length=1,
    ),
]

NonNegativeAmount = Annotated[
    float,
    Field(ge=0, allow_inf_nan=False),
]

ProviderName = Literal["gemini", "groq", "nvidia"]

_ENGLISH_MONTHS = (
    "january february march april may june july august september october november december"
).split()
_MONTH_NUMBERS = {
    spelling: number
    for number, month in enumerate(_ENGLISH_MONTHS, start=1)
    for spelling in (month, month[:3])
}
_DAY_FIRST = re.compile(
    r"(?P<day>[0-9]{1,2})\s+(?P<month>[A-Za-z]+)\.?\s+(?P<year>[0-9]{4})"
)
_MONTH_FIRST = re.compile(
    r"(?P<month>[A-Za-z]+)\.?\s+(?P<day>[0-9]{1,2}),?\s+(?P<year>[0-9]{4})"
)
_ISO_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")


class StrictSchema(BaseModel):
    """Common validation rules for application schemas."""

    model_config = ConfigDict(
        extra="forbid",
        strict=True,
    )


class ChatRequest(StrictSchema):
    """Input schema for streaming chat."""

    message: InputText = Field(
        description="Message to send to the LLM.",
        examples=["Explain machine learning in simple terms."],
    )


class ExtractRequest(StrictSchema):
    """Input schema for structured data extraction."""

    text: InputText = Field(
        description="Unstructured payment-related text.",
        examples=["Rahul paid 500 rupees on 3 Dec."],
    )


class ExtractedData(StrictSchema):
    """Validated structured information extracted by an LLM."""

    name: NonEmptyText | None = Field(
        description="Name explicitly mentioned in the text.",
    )

    amount: NonNegativeAmount | None = Field(
        description="Payment amount explicitly mentioned.",
    )

    date: NonEmptyText | None = Field(
        description="Date mentioned in the original text.",
    )

    @field_validator("date")
    @classmethod
    def clear_impossible_dates(cls, value: str | None) -> str | None:
        """Check explicit calendar dates while preserving their original text."""
        if value is None:
            return None

        try:
            if _ISO_DATE.fullmatch(value):
                calendar_date.fromisoformat(value)
            else:
                named = _DAY_FIRST.fullmatch(value) or _MONTH_FIRST.fullmatch(value)
                if named and (month := _MONTH_NUMBERS.get(named["month"].lower())):
                    calendar_date(int(named["year"]), month, int(named["day"]))
        except ValueError:
            return None

        return value


class ResponseMetadata(StrictSchema):
    """Provider and latency information."""

    provider: ProviderName

    latency_ms: float = Field(
        ge=0,
        allow_inf_nan=False,
        description="Response latency in milliseconds.",
    )


class ExtractResponse(StrictSchema):
    """Structured extraction API response."""

    data: ExtractedData
    meta: ResponseMetadata


class HealthResponse(StrictSchema):
    """Lightweight application health status."""

    status: Literal["healthy"] = "healthy"
    service: str = "LLM Service"
    milestone: str = "M1"
