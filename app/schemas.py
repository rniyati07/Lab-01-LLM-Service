
"""Request and response schemas for the LLM service."""

from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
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
