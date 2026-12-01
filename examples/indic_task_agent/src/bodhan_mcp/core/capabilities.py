"""Languages, voices, styles and prices of the four Bodhan models, with forgiving lookups.

Callers may say "Tamil", "ta", "tam", a region-tagged code or "தமிழ்"; all resolve to `ta`, the ISO code Bodhan expects.
Languages outside Bodhan's registry ("French") resolve too, so the error can say
exactly what is unsupported instead of "unknown input".
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from functools import cache
from importlib import resources
from typing import Any

from ..errors import ErrorCode, ToolFailure
from ..settings import MODEL_IDS

_AUTO = {"", "auto", "detect", "auto-detect", "autodetect", "unknown", "any", "none", "null"}
_REGION = re.compile(r"^([a-z]{2,3})[-_]([a-z]{2}|\d{3})$", re.IGNORECASE)
_SCRIPT_VARIANT = re.compile(r"^([a-z]{2,3})[-_]([a-z]{4})$", re.IGNORECASE)
_GENDER_WORDS = {"woman": "female", "f": "female", "girl": "female", "man": "male", "m": "male", "boy": "male"}


@dataclass(frozen=True)
class LanguageRef:
    code: str
    name: str
    in_registry: bool  # one of Bodhan's languages, for at least one model


class Capabilities:
    def __init__(self, data: dict[str, Any]) -> None:
        self.data = data
        self.models: dict[str, dict[str, Any]] = data["models"]
        self.names: dict[str, str] = data["language_names"]
        self.world: dict[str, str] = data["world_languages"]
        self._codes = {code.lower(): code for code in self.names}
        self._aliases = {k.lower(): v for k, v in data["aliases"].items()}
        self._names = {name.lower(): code for code, name in self.names.items()}
        self._world_names = {name.lower(): code for code, name in self.world.items()}
        self._world_names.update({k.lower(): v for k, v in data.get("world_language_aliases", {}).items()})

    @classmethod
    @cache
    def load(cls) -> Capabilities:
        text = resources.files("bodhan_mcp").joinpath("data/capabilities.json").read_text(encoding="utf-8")
        return cls(json.loads(text))

    # -- languages -------------------------------------------------------------

    def languages(self, capability: str) -> list[str]:
        return list(self.models[capability].get("languages", []))

    def supports(self, capability: str, code: str) -> bool:
        return code in self.models[capability].get("languages", [])

    def name(self, code: str | None) -> str:
        if not code:
            return "unknown"
        return self.names.get(code) or self.world.get(code) or code

    def describe(self, codes: list[str]) -> str:
        return ", ".join(f"{code} ({self.name(code)})" for code in codes)

    def normalize(self, value: object) -> LanguageRef | None:
        """Resolve a code or name to a LanguageRef; None means "not given / detect it"."""
        if value is None:
            return None
        raw = str(value).strip()
        key = re.sub(r"\s+language$", "", raw.lower()).strip()
        if key in _AUTO:
            return None
        for table in (self._codes, self._aliases, self._names):
            if key in table:
                code = table[key] if table is not self._codes else self._codes[key]
                return LanguageRef(code, self.names[code], True)
        if m := _SCRIPT_VARIANT.match(key):
            candidate = f"{m[1].lower()}-{m[2].title()}"
            if candidate in self.names:
                return LanguageRef(candidate, self.names[candidate], True)
        if m := _REGION.match(key):
            return self.normalize(m[1])
        if key in self.world:
            return LanguageRef(key, self.world[key], False)
        if key in self._world_names:
            code = self._world_names[key]
            return LanguageRef(code, self.world.get(code, raw), False)
        stripped = re.sub(r"\(.*?\)", "", key).strip()
        if stripped and stripped != key:
            return self.normalize(stripped)
        return LanguageRef(raw, raw, False)

    def require(self, capability: str, value: object, *, field: str = "language") -> str:
        """Return the canonical code, or raise a structured error naming what is supported."""
        model = MODEL_IDS[capability]
        supported = self.languages(capability)
        ref = self.normalize(value)
        if ref is None:
            raise ToolFailure(
                ErrorCode.INVALID_ARGUMENT,
                f"`{field}` is required.",
                hint=f"Pass an ISO code or a language name. {model} supports: {self.describe(supported)}.",
            )
        if ref.code in supported:
            return ref.code
        recognised = ref.in_registry or ref.code in self.world
        if recognised:
            message = f"{ref.name} ({ref.code}) is not supported by {model}."
        else:
            message = f"'{value}' is not a language this server recognises."
        raise ToolFailure(
            ErrorCode.UNSUPPORTED_LANGUAGE,
            message,
            hint=f"{model} supports: {self.describe(supported)}.",
            details={"requested": str(value), "normalized": ref.code, "supported": supported},
        )

    # -- voices and styles -----------------------------------------------------

    def voices(self, code: str) -> dict[str, list[str]]:
        return dict(self.models["speak"]["voices"].get(code, {}))

    def resolve_voice(self, code: str, voice: str | None = None, gender: str | None = None) -> tuple[str, str]:
        """Pick a voice by name or gender (default: the first female voice). Returns (voice, gender)."""
        table = self.voices(code)
        if not table:
            raise ToolFailure(ErrorCode.UNKNOWN_VOICE, f"No voice is available for {self.name(code)} ({code}).")
        listing = "; ".join(f"{g}: {', '.join(names)}" for g, names in table.items())
        if voice and voice.strip():
            wanted = voice.strip().lower()
            for g, names in table.items():
                for name in names:
                    if name.lower() == wanted:
                        return name, g
            elsewhere = sorted(
                lang
                for lang, t in self.models["speak"]["voices"].items()
                if any(n.lower() == wanted for names in t.values() for n in names)
            )
            hint = f"Voices for {code}: {listing}."
            if elsewhere:
                hint += f" '{voice}' belongs to: {', '.join(elsewhere)}."
            raise ToolFailure(
                ErrorCode.UNKNOWN_VOICE,
                f"Voice '{voice}' is not available for {self.name(code)} ({code}).",
                hint=hint + " Voices come from a fixed library; voice cloning is not supported.",
                details={"voices": table},
            )
        if gender and gender.strip():
            g = _GENDER_WORDS.get(gender.strip().lower(), gender.strip().lower())
            if not table.get(g):
                raise ToolFailure(
                    ErrorCode.UNKNOWN_VOICE,
                    f"There is no {g} voice for {self.name(code)} ({code}).",
                    hint=f"Available: {listing}.",
                    details={"voices": table},
                )
            return table[g][0], g
        for g in ("female", "male"):
            if table.get(g):
                return table[g][0], g
        g, names = next(iter(table.items()))
        return names[0], g

    def resolve_style(self, style: str | None) -> str | None:
        if not style or not style.strip():
            return None
        styles: list[str] = self.models["speak"]["styles"]
        wanted = style.strip().lower()
        for s in styles:
            if s.lower() == wanted:
                return s
        partial = [s for s in styles if wanted in s.lower()]
        if len(partial) == 1:
            return partial[0]
        raise ToolFailure(
            ErrorCode.INVALID_ARGUMENT,
            f"Unknown speaking style '{style}'.",
            hint=f"Use one of: {', '.join(styles)}; or omit `style` for a neutral delivery.",
        )

    # -- misc ------------------------------------------------------------------

    def pricing(self) -> dict[str, float]:
        return dict(self.data["pricing_inr"])

    def summary(self) -> dict[str, Any]:
        """A compact, client-friendly view (used by list_capabilities and the resources)."""
        return {
            "speech_to_text": {
                "model": MODEL_IDS["transcribe"],
                "languages": {c: self.name(c) for c in self.languages("transcribe")},
            },
            "translation": {
                "model": MODEL_IDS["translate"],
                "languages": {c: self.name(c) for c in self.languages("translate")},
                "scripts": self.models["translate"]["scripts"],
                "note": "Any supported language to any other; the source language is detected automatically.",
            },
            "speech_synthesis": {
                "model": MODEL_IDS["speak"],
                "languages": {c: self.name(c) for c in self.languages("speak")},
                "voices": self.models["speak"]["voices"],
                "styles": self.models["speak"]["styles"],
                "notes": self.models["speak"].get("voice_notes", {}),
            },
            "ocr": {
                "model": MODEL_IDS["ocr"],
                "inputs": "PNG/JPEG/WebP/TIFF/BMP images and PDF documents (pages are rasterised automatically)",
                "table_formats": self.models["ocr"]["table_formats"],
            },
            "pricing_inr": self.pricing(),
        }
