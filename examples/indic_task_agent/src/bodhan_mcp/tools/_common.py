"""Shared plumbing for tools: structured results and errors, progress, output files, verification."""

import asyncio
import contextlib
import json
import logging
import mimetypes
from collections.abc import Awaitable, Callable, Iterable, Sequence
from pathlib import Path
from typing import Annotated, Any, TypeVar

from mcp.server.mcpserver import Context
from mcp_types import CallToolResult, TextContent
from pydantic import BaseModel, Field

from ..core.pricing import Meter, collect_meters
from ..errors import ErrorCode, ToolFailure
from ..models import Check, OutputFile, Verification

log = logging.getLogger("bodhan_mcp.tools")

INLINE_TEXT_LIMIT = 4000
T = TypeVar("T")

OutputName = Annotated[
    str | None,
    Field(description="File-name stem for the outputs (default: derived from the input file name).", max_length=80),
]
OutputDir = Annotated[
    str | None, Field(description="Directory for the outputs (default: the server's output directory).")
]
MaxCost = Annotated[
    float | None,
    Field(
        description="Spending cap for this call in rupees. The call refuses up front if its estimate is higher, "
        "and never sends a request that would exceed it.",
        ge=0,
    ),
]


def ok(result: BaseModel) -> CallToolResult:
    data = result.model_dump(mode="json")
    return CallToolResult(
        content=[TextContent(type="text", text=json.dumps(data, ensure_ascii=False))], structured_content=data
    )


def error(failure: ToolFailure, meters: Sequence[Meter] = ()) -> CallToolResult:
    payload: dict[str, Any] = failure.to_dict()
    usage = [u.model_dump(mode="json") for m in meters for u in m.usage()]
    if usage:  # a call that failed part-way still reports what it spent
        payload["cost_inr"] = round(sum(m.total for m in meters), 6)
        payload["usage"] = usage
    return CallToolResult(
        content=[TextContent(type="text", text=json.dumps(payload, ensure_ascii=False))], is_error=True
    )


async def run_tool(name: str, body: Callable[[], Awaitable[BaseModel]]) -> CallToolResult:
    """Run a tool body; anticipated failures and crashes both come back as structured errors."""
    with collect_meters() as meters:
        try:
            return ok(await body())
        except ToolFailure as failure:
            log.info("%s failed: %s %s", name, failure.code.value, failure.message)
            return error(failure, meters)
        except Exception as exc:
            log.exception("%s crashed", name)
            return error(
                ToolFailure(
                    ErrorCode.INTERNAL_ERROR,
                    f"{name} hit an unexpected error: {type(exc).__name__}: {str(exc)[:200]}. "
                    "The server is still running.",
                    hint="Retrying the same input will most likely fail the same way.",
                    retryable=False,
                ),
                meters,
            )


class Progress:
    """Best-effort MCP progress notifications; silent when the client did not ask for them."""

    def __init__(self, ctx: Context | None, total: float | None = None) -> None:
        self.ctx = ctx
        self.total = total
        self.done = 0.0

    async def advance(self, amount: float = 1.0, message: str | None = None) -> None:
        self.done += amount
        if self.ctx is None:
            return
        with contextlib.suppress(Exception):  # no progress token, or no request context (in-process use)
            await self.ctx.report_progress(self.done, self.total, message)


def output_file(path: Path, role: str, mime: str | None = None) -> OutputFile:
    guessed = mimetypes.guess_type(path.name)[0]
    return OutputFile(
        path=str(path), role=role, mime=mime or guessed or "application/octet-stream", bytes=path.stat().st_size
    )


def write_text(path: Path, text: str) -> None:
    path.write_text(text if text.endswith("\n") else text + "\n", encoding="utf-8")


def write_json(path: Path, data: Any) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def inline_text(text: str) -> tuple[str | None, bool]:
    """(text, False) when short enough to return inline, else (None, True)."""
    return (text, False) if len(text) <= INLINE_TEXT_LIMIT else (None, True)


def verify(checks: Iterable[Check]) -> Verification:
    checks = list(checks)
    errors = [c for c in checks if not c.passed and c.severity == "error"]
    warnings = [c for c in checks if not c.passed and c.severity == "warning"]
    status = "fail" if errors else "warn" if warnings else "pass"
    if status == "pass":
        summary = f"All {len(checks)} checks passed."
    else:
        summary = "; ".join(f"{c.name}: {c.detail}" for c in errors + warnings)[:600]
    return Verification(status=status, checks=checks, summary=summary)


async def gather_settled(coros: Iterable[Awaitable[T]]) -> list[T | ToolFailure]:
    """Run concurrently; each slot holds a result or the ToolFailure it raised. Other errors propagate."""
    results = await asyncio.gather(*coros, return_exceptions=True)
    out: list[T | ToolFailure] = []
    for item in results:
        if isinstance(item, ToolFailure):
            out.append(item)
        elif isinstance(item, BaseException):
            raise item
        else:
            out.append(item)
    return out


def first_failure(results: Iterable[object]) -> ToolFailure | None:
    return next((r for r in results if isinstance(r, ToolFailure)), None)
