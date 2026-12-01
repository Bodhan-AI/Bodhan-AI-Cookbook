"""The agent's connection to the Bodhan MCP server (stdio subprocess, or in-process for tests)."""

from __future__ import annotations

import copy
import json
import sys
from contextlib import AsyncExitStack
from pathlib import Path
from typing import Any

from mcp import Client, StdioServerParameters

# Tools the planner may call. read_text is deliberately absent: the planner never reads file content.
PLANNER_TOOLS = (
    "list_capabilities",
    "inspect_media",
    "transcribe_audio",
    "translate_text",
    "synthesize_speech",
    "ocr_document",
    "verify_speech",
    "verify_translation",
    "build_subtitles",
)
PAID_TOOLS = {
    "transcribe_audio",
    "translate_text",
    "synthesize_speech",
    "ocr_document",
    "verify_speech",
    "verify_translation",
}
AGENT_CONTROLLED = ("output_dir", "max_cost_inr")  # set by the agent, hidden from the planner
WHY = {"type": "string", "description": "One short sentence: why you are making this call (recorded in the trace)."}


def stdio_server(env: dict[str, str], cwd: Path | None = None) -> StdioServerParameters:
    return StdioServerParameters(command=sys.executable, args=["-m", "bodhan_mcp"], env=env, cwd=cwd)


def simplify_schema(schema: Any) -> Any:
    """Plain JSON Schema that every OpenAI-compatible server accepts: no titles, optionals instead of nullables."""
    if isinstance(schema, list):
        return [simplify_schema(s) for s in schema]
    if not isinstance(schema, dict):
        return schema
    out = {k: simplify_schema(v) for k, v in schema.items() if k != "title"}
    options = out.get("anyOf")
    if isinstance(options, list):
        concrete = [o for o in options if o.get("type") != "null"]
        if len(concrete) == 1:
            out.pop("anyOf")
            out = concrete[0] | out
    if out.get("default", ...) is None:
        out.pop("default")
    return out


def function_schema(name: str, description: str, parameters: dict[str, Any]) -> dict[str, Any]:
    params = copy.deepcopy(parameters)
    params.setdefault("type", "object")
    props = params.setdefault("properties", {})
    props["why"] = WHY
    params["required"] = [*params.get("required", []), "why"]
    return {"type": "function", "function": {"name": name, "description": description, "parameters": params}}


class Toolbox:
    def __init__(self, target: Any) -> None:
        self.target = target  # StdioServerParameters, or an MCPServer instance for in-process tests
        self.tools: dict[str, Any] = {}
        self._stack = AsyncExitStack()
        self._client: Client | None = None

    async def start(self) -> None:
        self._client = await self._stack.enter_async_context(Client(self.target))
        listed = await self._client.list_tools()
        self.tools = {t.name: t for t in listed.tools}
        missing = [name for name in PLANNER_TOOLS if name not in self.tools]
        if missing:
            raise RuntimeError(f"The MCP server does not provide: {', '.join(missing)}")

    def schemas(self) -> list[dict[str, Any]]:
        out = []
        for name in PLANNER_TOOLS:
            tool = self.tools[name]
            params = simplify_schema(tool.input_schema or {"type": "object", "properties": {}})
            for hidden in AGENT_CONTROLLED:
                params.get("properties", {}).pop(hidden, None)
            out.append(function_schema(name, tool.description or "", params))
        return out

    async def call(self, name: str, arguments: dict[str, Any], timeout: float) -> tuple[bool, dict[str, Any]]:
        assert self._client is not None
        try:
            result = await self._client.call_tool(name, arguments, read_timeout_seconds=timeout)
        except Exception as exc:  # transport failures, timeouts: report, never crash the run
            return True, {
                "error": {
                    "code": "TOOL_UNAVAILABLE",
                    "message": f"{name} did not complete: {type(exc).__name__}: {str(exc)[:200]}",
                    "hint": "Retry once; if it fails again, finish and report the failure.",
                    "retryable": True,
                }
            }
        if result.structured_content and not result.is_error:
            return False, dict(result.structured_content)
        text = result.content[0].text if result.content and hasattr(result.content[0], "text") else ""
        try:
            payload = json.loads(text) if text else {}
        except ValueError:
            payload = {"error": {"code": "BAD_TOOL_RESULT", "message": text[:300]}}
        return bool(result.is_error), payload if isinstance(payload, dict) else {"result": payload}

    async def aclose(self) -> None:
        await self._stack.aclose()
