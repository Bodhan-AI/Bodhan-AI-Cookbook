"""`python -m bodhan_agent --task "..." --files inputs/ --out ./out`: run one task end to end."""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
import time
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

from . import __version__, report
from .config import AgentConfig, ConfigError
from .llm import LLM, TokenUsage
from .orchestrator import Agent
from .state import RunState
from .toolbox import Toolbox, stdio_server
from .trace import Trace

EXIT_CONFIG, EXIT_INTERNAL = 3, 4


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        prog="python -m bodhan_agent",
        description="Complete a plain-language task over Indian-language audio, text and documents with Bodhan models.",
    )
    p.add_argument("--task", required=True, help="What to do, in plain language.")
    p.add_argument("--files", nargs="*", default=[], help="Input files or directories.")
    p.add_argument("--out", default="./out", help="Output directory (default ./out).")
    p.add_argument("--max-steps", type=int, default=30, help="Maximum tool calls (default 30).")
    p.add_argument("--max-cost-inr", type=float, default=20.0, help="Bodhan spending cap in rupees (default 20).")
    p.add_argument("--call-timeout", type=float, default=600.0, help="Seconds allowed per tool call (default 600).")
    p.add_argument(
        "--max-seconds", type=float, default=1800.0, help="Seconds allowed for the whole run (default 1800)."
    )
    cache = p.add_mutually_exclusive_group()
    cache.add_argument(
        "--cache-dir", help="Persistent result cache shared across runs (default: $BODHAN_CACHE_DIR, else out/cache)."
    )
    cache.add_argument(
        "--no-cache", action="store_true", help="Cache in memory only (still never sends an input twice)."
    )
    p.add_argument("--dry-run", action="store_true", help="Plan and check feasibility, but call no paid model.")
    p.add_argument("--env-file", default=".env", help="dotenv file to load if present (default .env).")
    p.add_argument("--version", action="version", version=f"bodhan_agent {__version__}")
    return p.parse_args(argv)


def early_failure(config: AgentConfig, message: str, issues: list[str]) -> int:
    """Fail honestly before any model is called (missing inputs, a server that will not start)."""
    state = RunState(task=config.task, budget_inr=config.max_cost_inr, max_steps=config.max_steps)
    state.finished = {
        "status": "failed",
        "summary": message,
        "deliverables": [],
        "assumptions": [],
        "issues": issues,
        "ended_by": "agent",
    }
    report.write(config, state, TokenUsage(), 0.0)
    print(f"failed: {message}\nSee {config.out / 'result.md'}", file=sys.stderr)
    return report.EXIT_CODES["failed"]


async def run_agent(
    config: AgentConfig, *, llm: LLM | None = None, server: Any = None, missing: list[str] | None = None
) -> dict[str, Any]:
    """Run one task. `llm` and `server` (an in-process MCPServer) are injectable for tests."""
    started = time.monotonic()
    for d in (config.out, config.work_dir, config.artifacts_dir):
        d.mkdir(parents=True, exist_ok=True)
    trace = Trace(config.out / "trace.jsonl")
    trace.event(
        "run_start",
        task=config.task,
        files=[str(f) for f in config.files],
        max_steps=config.max_steps,
        max_cost_inr=config.max_cost_inr,
        llm_model=config.llm_model,
        dry_run=config.dry_run,
        version=__version__,
    )
    llm = llm or LLM(config.llm_model, config.llm_base_url, config.llm_api_key, config.out / "llm_calls")
    toolbox = Toolbox(server if server is not None else stdio_server(config.server_env(), cwd=Path.cwd()))
    try:
        try:
            await toolbox.start()
        except Exception as exc:
            trace.event("server_failed", error=f"{type(exc).__name__}: {exc}")
            raise ConfigError(f"The Bodhan MCP server did not start: {type(exc).__name__}: {exc}") from exc
        agent = Agent(config, llm, toolbox, trace, missing)
        await agent.run()
        result = report.write(config, agent.state, llm.usage, time.monotonic() - started)
        trace.event(
            "run_end", status=result["status"], cost_inr=result["cost"]["total_inr"], seconds=result["runtime_seconds"]
        )
        return result
    finally:
        await toolbox.aclose()
        await llm.aclose()
        trace.close()


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if Path(args.env_file).is_file():
        load_dotenv(args.env_file, override=False)
    out = Path(args.out).expanduser().resolve()
    files = [Path(f).expanduser().resolve() for f in args.files]
    existing, missing = [f for f in files if f.exists()], [str(f) for f in files if not f.exists()]
    shared = args.cache_dir or os.environ.get("BODHAN_CACHE_DIR")  # e.g. the Docker image's /cache volume
    cache_dir = None if args.no_cache else Path(shared).expanduser().resolve() if shared else out / "cache"
    try:
        config = AgentConfig.from_env(
            task=args.task.strip(),
            files=tuple(existing),
            out=out,
            max_steps=max(1, args.max_steps),
            max_cost_inr=max(0.0, args.max_cost_inr),
            call_timeout=args.call_timeout,
            max_seconds=args.max_seconds,
            cache_dir=cache_dir,
            dry_run=args.dry_run,
        )
    except ConfigError as exc:
        print(f"configuration error: {exc}", file=sys.stderr)
        return EXIT_CONFIG
    out.mkdir(parents=True, exist_ok=True)
    if files and not existing:
        return early_failure(
            config,
            "None of the input files exist, so nothing was done and nothing was spent.",
            [f"Not found: {m}" for m in missing],
        )
    try:
        result = asyncio.run(run_agent(config, missing=missing))
    except ConfigError as exc:
        early_failure(config, str(exc), [])
        return EXIT_CONFIG
    except KeyboardInterrupt:
        print("interrupted", file=sys.stderr)
        return EXIT_INTERNAL
    print(
        f"{result['status']}: {len(result['deliverables'])} deliverable(s), ₹{result['cost']['total_inr']:.4f} of "
        f"₹{config.max_cost_inr:.2f}, {result['runtime_seconds']:.1f} s\nSee {out / 'result.md'}"
    )
    return result["exit_code"]


if __name__ == "__main__":
    sys.exit(main())
