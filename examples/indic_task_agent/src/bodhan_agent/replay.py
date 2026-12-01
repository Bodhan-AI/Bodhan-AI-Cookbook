"""`python -m bodhan_agent.replay out/trace.jsonl`: re-run a recorded run's tool calls, without the LLM.

Each MCP call is sent again with the exact arguments recorded in the trace (paths under the original output
directory are mapped to the new one). With the original cache directory every call is a free cache hit, so a
replay reproduces the artifacts at no cost; the report compares each verification status with the original.
Files the agent wrote itself (compose_text, write_text, assemble_document) are restored from the trace.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

from .config import AgentConfig
from .toolbox import Toolbox, stdio_server
from .trace import read_trace


def _status(payload: dict[str, Any]) -> str | None:
    return (payload.get("verification") or {}).get("status") or (payload.get("error") or {}).get("code")


def _remap(value: Any, old: str, new: str) -> Any:
    if isinstance(value, str):
        return new + value[len(old) :] if value.startswith(old) else value
    if isinstance(value, list):
        return [_remap(v, old, new) for v in value]
    if isinstance(value, dict):
        return {k: _remap(v, old, new) for k, v in value.items()}
    return value


async def replay(trace_path: Path, out: Path, cache_dir: Path | None, server: Any = None) -> dict[str, Any]:
    events = read_trace(trace_path)
    start = next(e for e in events if e["type"] == "run_start")
    old_out = str(trace_path.resolve().parent)
    results = {e["step"]: e for e in events if e["type"] == "tool_result"}
    config = AgentConfig(
        task=start["task"],
        files=tuple(Path(f) for f in start["files"]),
        out=out,
        llm_model="replay",
        cache_dir=cache_dir,
        env=dict(os.environ),
    )
    config.work_dir.mkdir(parents=True, exist_ok=True)
    for e in events:
        if e["type"] == "local_file":  # files the agent wrote itself (compose_text, write_text, assemble_document)
            target = Path(_remap(e["path"], old_out, str(out)))
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(e["text"], encoding="utf-8")
    toolbox = Toolbox(server if server is not None else stdio_server(config.server_env()))
    await toolbox.start()
    rows = []
    try:
        for e in events:
            if e["type"] != "tool_sent":
                continue
            _, payload = await toolbox.call(e["tool"], _remap(e["arguments"], old_out, str(out)), 600)
            before = results.get(e["step"], {}).get("payload", {})
            rows.append(
                {
                    "step": e["step"],
                    "tool": e["tool"],
                    "original": _status(before),
                    "replayed": _status(payload),
                    "cost_inr": payload.get("cost_inr", 0),
                }
            )
    finally:
        await toolbox.aclose()
    summary = {
        "calls": len(rows),
        "matching": sum(r["original"] == r["replayed"] for r in rows),
        "cost_inr": round(sum(r["cost_inr"] or 0 for r in rows), 4),
        "rows": rows,
    }
    (out / "replay.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return summary


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m bodhan_agent.replay", description=__doc__.split("\n")[0])
    p.add_argument("trace", help="trace.jsonl of a previous run")
    p.add_argument("--out", default="./out_replay")
    p.add_argument("--cache-dir", help="Cache to reuse (default: the original run's out/cache).")
    args = p.parse_args(argv)
    if Path(".env").is_file():
        load_dotenv(".env", override=False)
    trace = Path(args.trace).resolve()
    cache = Path(args.cache_dir).resolve() if args.cache_dir else trace.parent / "cache"
    summary = asyncio.run(replay(trace, Path(args.out).resolve(), cache if cache.exists() else None))
    print(
        f"replayed {summary['calls']} tool calls; {summary['matching']} match the original; ₹{summary['cost_inr']:.4f}"
    )
    return 0 if summary["matching"] == summary["calls"] else 1


if __name__ == "__main__":
    sys.exit(main())
