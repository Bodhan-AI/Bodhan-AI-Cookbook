"""A scripted OpenAI-compatible chat endpoint for agent tests.

The planner is a recipe: a function from the conversation so far to the next tool calls. It receives exactly the
messages the agent sends a real LLM, so tests can also assert what reached the LLM (and what never did).
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import httpx2
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

Calls = list[tuple[str, dict[str, Any]]]


@dataclass
class Conversation:
    messages: list[dict[str, Any]]

    @property
    def turn(self) -> int:
        return sum(1 for m in self.messages if m["role"] == "assistant")

    @property
    def inputs(self) -> list[str]:
        user = next(m["content"] for m in self.messages if m["role"] == "user")
        return re.findall(r'"path": "([^"]+)"', user)

    def results(self, tool: str) -> list[dict[str, Any]]:
        names = {
            c["id"]: c["function"]["name"]
            for m in self.messages
            if m["role"] == "assistant"
            for c in m.get("tool_calls") or []
        }
        return [
            json.loads(m["content"])
            for m in self.messages
            if m["role"] == "tool" and names.get(m["tool_call_id"]) == tool
        ]

    def last(self, tool: str) -> dict[str, Any]:
        found = self.results(tool)
        assert found, f"no result for {tool} yet"
        return found[-1]


def _why(calls: Calls) -> Calls:
    return [(name, {"why": f"test step: {name}", **args}) for name, args in calls]


def default_writer(messages: list[dict[str, Any]]) -> str:
    match = re.search(r"LENGTH: about (\d+) words", messages[-1]["content"]) or re.search(
        r"LENGTH: about (\d+) words", messages[1]["content"]
    )
    words = int(match.group(1)) if match else 60
    sentence = "The village saved rain water in new tanks and every family had enough water through the summer."
    pool = (sentence + " ") * (words // len(sentence.split()) + 2)
    return " ".join(pool.split()[:words]).rstrip(",") + "."


@dataclass
class FakeLLM:
    recipe: Callable[[Conversation], Calls | str]
    writer: Callable[[list[dict[str, Any]]], str] = default_writer
    classifier: Callable[[list[dict[str, Any]]], str] = lambda messages: "yes"
    requests: list[dict[str, Any]] = field(default_factory=list)
    # Request field -> the error it gets: HTTP 400 unless "status" says otherwise, with optional response "headers",
    # and "listed" to wrap the body in a list as Gemini does.
    rejects: dict[str, dict[str, Any]] = field(default_factory=dict)
    signatures: bool = False  # act like Gemini 3: sign each tool call and refuse a turn that drops a signature

    def __post_init__(self) -> None:
        self.app = Starlette(routes=[Route("/v1/chat/completions", self.chat, methods=["POST"])])
        self._n = 0

    def http_client(self) -> httpx2.AsyncClient:
        return httpx2.AsyncClient(transport=httpx2.ASGITransport(app=self.app))

    def planner_text(self) -> str:
        """Everything the planner was ever shown."""
        return "\n".join(json.dumps(r["messages"], ensure_ascii=False) for r in self.requests if r.get("tools"))

    async def chat(self, request: Request) -> JSONResponse:
        body = await request.json()
        self.requests.append(body)
        for param, reject in self.rejects.items():
            if param in body:  # e.g. OpenAI's reasoning models refuse temperature and max_tokens
                error = {"type": "invalid_request_error", "param": param} | {
                    k: v for k, v in reject.items() if k not in ("status", "headers", "listed")
                }
                payload = [{"error": error}] if reject.get("listed") else {"error": error}
                return JSONResponse(payload, status_code=reject.get("status", 400), headers=reject.get("headers"))
        messages = body["messages"]
        if self.signatures and any(
            not (c.get("extra_content") or {}).get("google", {}).get("thought_signature")
            for m in messages
            if m["role"] == "assistant"
            for c in m.get("tool_calls") or []
        ):
            error = {"code": 400, "message": "Function call is missing a thought_signature in functionCall parts."}
            return JSONResponse({"error": error}, status_code=400)
        if body.get("tools"):
            decision = self.recipe(Conversation(messages))
            if isinstance(decision, str):
                message: dict[str, Any] = {"role": "assistant", "content": decision}
                finish = "stop"
            else:
                calls = []
                for name, args in _why(decision):
                    self._n += 1
                    call = {
                        "id": f"call_{self._n}",
                        "type": "function",
                        "function": {"name": name, "arguments": json.dumps(args, ensure_ascii=False)},
                    }
                    if self.signatures:
                        call["extra_content"] = {"google": {"thought_signature": f"sig-{call['id']}"}}
                    calls.append(call)
                message, finish = {"role": "assistant", "content": None, "tool_calls": calls}, "tool_calls"
        else:
            system = messages[0]["content"]
            content = self.classifier(messages) if "choosing exactly one label" in system else self.writer(messages)
            message, finish = {"role": "assistant", "content": content}, "stop"
        return JSONResponse(
            {
                "id": f"chatcmpl-{len(self.requests)}",
                "object": "chat.completion",
                "created": 0,
                "model": body["model"],
                "choices": [{"index": 0, "message": message, "finish_reason": finish}],
                "usage": {"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120},
            }
        )
