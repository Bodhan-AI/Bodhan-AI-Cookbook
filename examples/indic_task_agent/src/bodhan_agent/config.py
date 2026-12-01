"""Agent configuration from the command line and the environment."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

BODHAN_KEYS = ("BODHAN_TRANSCRIBE_KEY", "BODHAN_TRANSLATE_KEY", "BODHAN_SPEAK_KEY", "BODHAN_OCR_KEY")
# Non-secret server settings passed through to the MCP server when set.
SERVER_SETTINGS = (
    "BODHAN_BASE_URL",
    "BODHAN_FFMPEG",
    "BODHAN_MAX_CONCURRENCY",
    "BODHAN_HTTP_TIMEOUT",
    "BODHAN_MAX_ATTEMPTS",
    "BODHAN_TRANSLATE_ROUTE",
    "BODHAN_TTS_MAX_CHARS",
    "BODHAN_ASR_WINDOW_SECONDS",
)


class ConfigError(Exception):
    """Missing or invalid configuration; the run cannot start."""


def _placeholder(value: str) -> bool:
    return not value.strip() or value.strip().startswith("<")


@dataclass(frozen=True)
class AgentConfig:
    task: str
    files: tuple[Path, ...]
    out: Path
    llm_model: str
    llm_base_url: str | None = None
    llm_api_key: str = field(default="", repr=False)
    max_steps: int = 30
    max_cost_inr: float = 20.0
    call_timeout: float = 600.0
    max_seconds: float = 1800.0
    cache_dir: Path | None = None
    dry_run: bool = False
    env: Mapping[str, str] = field(default_factory=dict, repr=False)

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None, **values) -> AgentConfig:  # type: ignore[no-untyped-def]
        env = dict(os.environ if env is None else env)
        model = env.get("LLM_MODEL", "").strip()
        base_url = env.get("LLM_BASE_URL", "").strip()
        api_key = env.get("LLM_API_KEY", "").strip()
        if _placeholder(model):
            raise ConfigError("LLM_MODEL is not set. Set LLM_BASE_URL, LLM_MODEL and LLM_API_KEY (see .env.example).")
        if _placeholder(base_url):
            base_url = ""
        if _placeholder(api_key):
            if not base_url:
                raise ConfigError("LLM_API_KEY is not set (it may be omitted only for a local LLM_BASE_URL).")
            api_key = "not-needed"  # local OpenAI-compatible servers accept any key
        return cls(llm_model=model, llm_base_url=base_url or None, llm_api_key=api_key, env=env, **values)

    @property
    def work_dir(self) -> Path:
        return self.out / "work"

    @property
    def artifacts_dir(self) -> Path:
        return self.out / "artifacts"

    def server_env(self) -> dict[str, str]:
        """Environment for the MCP server process: Bodhan keys and settings only, never the LLM key."""
        env = {k: self.env[k] for k in (*BODHAN_KEYS, *SERVER_SETTINGS) if self.env.get(k)}
        roots = [str(p if p.is_dir() else p.parent) for p in self.files] + [str(self.out)]
        env |= {
            "BODHAN_MCP_OUTPUT_DIR": str(self.work_dir),
            "BODHAN_MCP_ALLOWED_DIRS": os.pathsep.join(dict.fromkeys(roots)),
            "BODHAN_MCP_LOG_FILE": str(self.out / "server.log"),
            "PYTHONIOENCODING": "utf-8",
        }
        if self.cache_dir is None:
            env["BODHAN_CACHE"] = "off"  # results are still shared within the run, in memory
        else:
            env["BODHAN_CACHE_DIR"] = str(self.cache_dir)
        return env
