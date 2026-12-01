"""`python -m bodhan_mcp`: run the MCP server over stdio (default) or Streamable HTTP."""

import argparse
import hmac
import json
import logging
import os
import secrets
import subprocess
import sys
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

from . import __version__
from .core.media import find_ffmpeg
from .errors import ToolFailure
from .settings import Settings


def configure_logging(settings: Settings, level: str = "INFO") -> None:
    handler: logging.Handler
    if settings.log_file:
        settings.log_file.parent.mkdir(parents=True, exist_ok=True)
        handler = logging.FileHandler(settings.log_file, encoding="utf-8")
    else:
        handler = logging.StreamHandler(sys.stderr)  # stdout carries the MCP protocol; never log there
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level)
    for noisy in ("httpx", "httpcore", "mcp.server.lowlevel"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


class BearerAuth:
    """Minimal ASGI middleware: every HTTP request must carry `Authorization: Bearer <token>`."""

    def __init__(self, app: Any, token: str) -> None:
        self.app = app
        self.expected = f"Bearer {token}".encode()

    async def __call__(self, scope: dict, receive: Any, send: Any) -> None:
        if scope["type"] == "http":
            supplied = dict(scope.get("headers") or []).get(b"authorization", b"")
            if not hmac.compare_digest(supplied, self.expected):
                await send(
                    {
                        "type": "http.response.start",
                        "status": 401,
                        "headers": [(b"content-type", b"application/json"), (b"www-authenticate", b"Bearer")],
                    }
                )
                await send({"type": "http.response.body", "body": b'{"error": "missing or invalid bearer token"}'})
                return
        await self.app(scope, receive, send)


def check(settings: Settings) -> int:
    report: dict[str, Any] = {
        "version": __version__,
        "base_url": settings.base_url,
        "api_keys": settings.key_status(),
        "cache_dir": str(settings.cache_dir) if settings.cache_dir else "disabled",
        "output_dir": str(settings.output_dir.resolve()),
        "allowed_dirs": [str(p) for p in settings.allowed_dirs] or "any",
    }
    try:
        ffmpeg = find_ffmpeg(settings.ffmpeg)
        version = subprocess.run([ffmpeg, "-version"], capture_output=True, text=True, timeout=20).stdout.split("\n")[0]
        report["ffmpeg"] = {"path": ffmpeg, "version": version}
    except (ToolFailure, OSError, subprocess.SubprocessError) as exc:
        report["ffmpeg"] = f"missing: {exc}"
    print(json.dumps(report, indent=2))
    ok = isinstance(report["ffmpeg"], dict) and any(report["api_keys"].values())
    return 0 if ok else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m bodhan_mcp",
        description="Bodhan MCP server: Indic speech-to-text, translation, speech synthesis and OCR as tools.",
    )
    parser.add_argument("--http", action="store_true", help="Serve Streamable HTTP (with bearer-token auth).")
    parser.add_argument("--host", default="127.0.0.1", help="HTTP bind address (default 127.0.0.1).")
    parser.add_argument("--port", type=int, default=8765, help="HTTP port (default 8765).")
    parser.add_argument("--check", action="store_true", help="Print the configuration (no secrets) and exit.")
    parser.add_argument("--env-file", default=".env", help="Optional dotenv file to load (default .env).")
    parser.add_argument("--log-level", default="INFO", choices=["DEBUG", "INFO", "WARNING", "ERROR"])
    args = parser.parse_args(argv)

    if Path(args.env_file).is_file():
        load_dotenv(args.env_file, override=False)
    settings = Settings.from_env()
    configure_logging(settings, args.log_level)
    if args.check:
        return check(settings)

    from .server import build_server

    server = build_server(settings)
    if not args.http:
        server.run("stdio")
        return 0

    import uvicorn

    token = os.environ.get("BODHAN_MCP_TOKEN", "").strip()
    if not token:
        token = secrets.token_urlsafe(24)
        print(f"BODHAN_MCP_TOKEN not set; generated one for this run: {token}", file=sys.stderr)
    print(f"Streamable HTTP on http://{args.host}:{args.port}/mcp (Authorization: Bearer <token>)", file=sys.stderr)
    uvicorn.run(BearerAuth(server.streamable_http_app(), token), host=args.host, port=args.port, log_level="warning")
    return 0


if __name__ == "__main__":
    sys.exit(main())
