"""Common strict schema primitives and guided error-recovery contracts."""

from __future__ import annotations

from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class StrictSchema(BaseModel):
    """Base Pydantic schema enforcing strict unknown-field rejection and clean JSON schemas."""

    model_config = ConfigDict(
        extra="forbid",
        populate_by_name=True,
        str_strip_whitespace=True,
        validate_assignment=True,
    )


class ErrorCode(str, Enum):
    """Canonical error categories returned to the LLM with targeted recovery playbooks."""

    INVALID_INPUT = "INVALID_INPUT"
    PERMISSION_DENIED = "PERMISSION_DENIED"
    API_NOT_ENABLED = "API_NOT_ENABLED"
    RESOURCE_NOT_FOUND = "RESOURCE_NOT_FOUND"
    RATE_LIMITED = "RATE_LIMITED"
    UPSTREAM_TIMEOUT = "UPSTREAM_TIMEOUT"
    CONFIRMATION_REQUIRED = "CONFIRMATION_REQUIRED"
    CONFIRMATION_REJECTED = "CONFIRMATION_REJECTED"
    MUTATIONS_DISABLED = "MUTATIONS_DISABLED"
    SECRET_UNAVAILABLE = "SECRET_UNAVAILABLE"
    GUARDRAIL_BLOCKED = "GUARDRAIL_BLOCKED"
    INTERNAL_ERROR = "INTERNAL_ERROR"


class ToolErrorResponse(StrictSchema):
    """Structured error payload giving the LLM concrete recovery instructions instead of crashing."""

    status: Literal["error"] = "error"
    error_code: ErrorCode = Field(
        ...,
        description="Machine-readable error classification.",
    )
    tool_name: str = Field(
        ...,
        description="Exact name of the tool that encountered the error.",
    )
    retryable: bool = Field(
        ...,
        description="Whether retrying with corrected inputs or backoff is appropriate.",
    )
    summary: str = Field(
        ...,
        description="Human-readable summary of what failed.",
    )
    recovery_instructions: list[str] = Field(
        ...,
        min_length=1,
        description=(
            "Ordered, actionable next steps instructing the LLM how to recover, "
            "adjust parameters, fall back to an alternate tool, or inform the operator."
        ),
    )
    suggested_next_tools: list[str] = Field(
        default_factory=list,
        description="Alternate or follow-up tool names that can resolve or bypass this error.",
    )
    diagnostic_context: dict[str, Any] = Field(
        default_factory=dict,
        description="Sanitized non-PII diagnostic metadata (e.g., project_id, missing_api).",
    )
