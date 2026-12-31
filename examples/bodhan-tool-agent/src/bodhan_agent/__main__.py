from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path

from .agent import run_agent


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="bodhan_agent",
        description="Autonomous CLI task agent over the Bodhan MCP tool server.",
    )
    parser.add_argument("--task", required=True, help="Plain-language task instruction.")
    parser.add_argument(
        "--files",
        nargs="*",
        default=[],
        help="Optional list of input media/document file paths.",
    )
    parser.add_argument(
        "--out",
        default="./out",
        help="Output directory for result.md, artifacts/, trace.jsonl, and report.json.",
    )
    parser.add_argument("--max-steps", type=int, default=20, help="Maximum tool/LLM steps.")
    parser.add_argument(
        "--max-cost-inr", type=float, default=2.0, help="Maximum INR budget for Bodhan API calls."
    )
    parser.add_argument(
        "--timeout-sec", type=float, default=900.0, help="Maximum wall-clock runtime in seconds."
    )
    return parser


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()
    summary = asyncio.run(
        run_agent(
            task=args.task,
            files=args.files,
            out_dir=Path(args.out),
            max_steps=args.max_steps,
            max_cost_inr=args.max_cost_inr,
            timeout_sec=args.timeout_sec,
        )
    )
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
