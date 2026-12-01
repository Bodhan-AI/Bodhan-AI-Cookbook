"""Structured, actionable tool errors.

Every failure a tool can anticipate is raised as `ToolFailure` and reaches the
MCP client as an `isError` result whose text is JSON:

    {"error": {"code": "UNSUPPORTED_LANGUAGE", "message": "...", "hint": "...",
               "retryable": false, "details": {...}}}

`code` is stable and machine-readable; `message` says what went wrong; `hint`
says what to do about it.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Any


class ErrorCode(StrEnum):
    INVALID_ARGUMENT = "INVALID_ARGUMENT"
    UNKNOWN_TOOL = "UNKNOWN_TOOL"
    FILE_NOT_FOUND = "FILE_NOT_FOUND"
    PATH_NOT_ALLOWED = "PATH_NOT_ALLOWED"
    UNSUPPORTED_FORMAT = "UNSUPPORTED_FORMAT"
    UNSUPPORTED_LANGUAGE = "UNSUPPORTED_LANGUAGE"
    LANGUAGE_MISMATCH = "LANGUAGE_MISMATCH"
    UNKNOWN_VOICE = "UNKNOWN_VOICE"
    EMPTY_INPUT = "EMPTY_INPUT"
    INPUT_TOO_LARGE = "INPUT_TOO_LARGE"
    MEDIA_DECODE_FAILED = "MEDIA_DECODE_FAILED"
    BUDGET_EXCEEDED = "BUDGET_EXCEEDED"
    AUTH_MISSING = "AUTH_MISSING"
    AUTH_FAILED = "AUTH_FAILED"
    RATE_LIMITED = "RATE_LIMITED"
    UPSTREAM_TIMEOUT = "UPSTREAM_TIMEOUT"
    UPSTREAM_UNAVAILABLE = "UPSTREAM_UNAVAILABLE"
    UPSTREAM_REJECTED = "UPSTREAM_REJECTED"
    UPSTREAM_BAD_RESPONSE = "UPSTREAM_BAD_RESPONSE"
    INTERNAL_ERROR = "INTERNAL_ERROR"


_RETRYABLE = {ErrorCode.RATE_LIMITED, ErrorCode.UPSTREAM_TIMEOUT, ErrorCode.UPSTREAM_UNAVAILABLE}


class ToolFailure(Exception):
    """An anticipated failure, reported to the caller as a structured error."""

    def __init__(
        self,
        code: ErrorCode,
        message: str,
        *,
        hint: str | None = None,
        retryable: bool | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.hint = hint
        self.retryable = code in _RETRYABLE if retryable is None else retryable
        self.details = details or {}

    def to_dict(self) -> dict[str, Any]:
        return {
            "error": {
                "code": self.code.value,
                "message": self.message,
                "hint": self.hint,
                "retryable": self.retryable,
                "details": self.details,
            }
        }

    def __repr__(self) -> str:
        return f"ToolFailure({self.code.value}: {self.message})"
