"""Server configuration, read once from environment variables."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from .errors import ErrorCode, ToolFailure

CAPABILITIES = ("transcribe", "translate", "speak", "ocr")
MODEL_IDS = {
    "transcribe": "indic-transcribe",
    "translate": "indic-translate",
    "speak": "indic-speak",
    "ocr": "indic-ocr",
}
KEY_ENV = {
    "transcribe": "BODHAN_TRANSCRIBE_KEY",
    "translate": "BODHAN_TRANSLATE_KEY",
    "speak": "BODHAN_SPEAK_KEY",
    "ocr": "BODHAN_OCR_KEY",
}
DEFAULT_BASE_URL = "https://api.bodhan.ai"
_PLACEHOLDERS = {"changeme", "your_api_key_here", "paste_your_real_key_here", "xxx"}


def _is_placeholder(value: str | None) -> bool:
    v = (value or "").strip()
    return not v or v.startswith("<") or v.lower() in _PLACEHOLDERS


def _number(env: Mapping[str, str], name: str, default: float, lo: float, hi: float) -> float:
    raw = env.get(name, "").strip()
    if not raw:
        return default
    try:
        return min(hi, max(lo, float(raw)))
    except ValueError:
        return default


@dataclass(frozen=True)
class Settings:
    base_url: str = DEFAULT_BASE_URL
    keys: Mapping[str, str] = field(default_factory=dict)
    cache_dir: Path | None = None
    output_dir: Path = Path("bodhan_outputs")
    allowed_dirs: tuple[Path, ...] = ()
    max_concurrency: int = 4
    http_timeout: float = 90.0
    max_attempts: int = 3
    # Model limits, handled inside the tools so callers never see them.
    asr_window_seconds: float = 25.0  # Indic-Transcribe takes ~30 s per request; keep a margin
    tts_max_chars: int = 250  # Indic-Speak: "a sentence or two" per request
    translate_max_chars: int = 1500  # per Indic-Translate request
    ocr_dpi: int = 170  # page rasterisation; 150-200 DPI is the documented sweet spot
    ocr_max_side: int = 2400  # pixels, after rasterising or for photos
    max_input_mb: int = 512
    max_audio_seconds: float = 3 * 3600
    # "auto": POST /translate, falling back to the chat-completions route if the gateway answers 404.
    translate_route: str = "auto"
    ffmpeg: str | None = None
    log_file: Path | None = None

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> Settings:
        env = os.environ if env is None else env
        keys: dict[str, str] = {}
        for capability, var in KEY_ENV.items():
            value = env.get(var, "")
            if not _is_placeholder(value):
                keys[capability] = value.strip()

        cache_dir: Path | None
        if env.get("BODHAN_CACHE", "on").strip().lower() in {"off", "0", "false", "no"}:
            cache_dir = None
        else:
            cache_dir = Path(env.get("BODHAN_CACHE_DIR") or Path.home() / ".cache" / "bodhan_mcp").expanduser()

        allowed = tuple(
            Path(p).expanduser().resolve()
            for p in env.get("BODHAN_MCP_ALLOWED_DIRS", "").split(os.pathsep)
            if p.strip()
        )
        log_file = env.get("BODHAN_MCP_LOG_FILE", "").strip()
        base_url = (env.get("BODHAN_BASE_URL") or DEFAULT_BASE_URL).strip().rstrip("/")
        if base_url.endswith("/v1"):  # the docs quote the OpenAI-style base; endpoint paths here include /v1
            base_url = base_url[: -len("/v1")]
        route = env.get("BODHAN_TRANSLATE_ROUTE", "auto").strip().lower()
        return cls(
            base_url=base_url,
            keys=keys,
            cache_dir=cache_dir,
            output_dir=Path(env.get("BODHAN_MCP_OUTPUT_DIR") or "bodhan_outputs").expanduser(),
            allowed_dirs=allowed,
            max_concurrency=int(_number(env, "BODHAN_MAX_CONCURRENCY", 4, 1, 16)),
            http_timeout=_number(env, "BODHAN_HTTP_TIMEOUT", 90.0, 5.0, 600.0),
            max_attempts=int(_number(env, "BODHAN_MAX_ATTEMPTS", 3, 1, 6)),
            asr_window_seconds=_number(env, "BODHAN_ASR_WINDOW_SECONDS", 25.0, 5.0, 29.0),
            tts_max_chars=int(_number(env, "BODHAN_TTS_MAX_CHARS", 250, 40, 1000)),
            translate_max_chars=int(_number(env, "BODHAN_TRANSLATE_MAX_CHARS", 1500, 200, 8000)),
            ocr_dpi=int(_number(env, "BODHAN_OCR_DPI", 170, 72, 300)),
            ocr_max_side=int(_number(env, "BODHAN_OCR_MAX_SIDE", 2400, 800, 4000)),
            max_input_mb=int(_number(env, "BODHAN_MAX_INPUT_MB", 512, 1, 4096)),
            max_audio_seconds=_number(env, "BODHAN_MAX_AUDIO_SECONDS", 3 * 3600, 30, 24 * 3600),
            translate_route=route if route in {"auto", "translate", "chat"} else "auto",
            ffmpeg=env.get("BODHAN_FFMPEG") or None,
            log_file=Path(log_file).expanduser() if log_file else None,
        )

    def key_for(self, capability: str) -> str:
        key = self.keys.get(capability)
        if not key:
            raise ToolFailure(
                ErrorCode.AUTH_MISSING,
                f"No API key is configured for {MODEL_IDS[capability]}.",
                hint=f"Set {KEY_ENV[capability]} in the MCP server's environment. "
                "Keys are issued at https://console.bodhan.ai.",
                retryable=False,
            )
        return key

    def key_status(self) -> dict[str, bool]:
        return {MODEL_IDS[c]: c in self.keys for c in CAPABILITIES}
