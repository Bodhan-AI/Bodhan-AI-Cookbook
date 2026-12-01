"""Rules enforced on every planner-written argument, whatever the prompt says.

The LLM may write English. Indian-language text must come from a Bodhan model, so any Indian-script word in an
argument the planner wrote must appear verbatim in the user's task (e.g. a name the user typed). File paths are
exempt: they name data, they are not text the LLM wrote.
"""

from __future__ import annotations

from typing import Any

from bodhan_mcp.core.langid import indian_script_words

from .firewall import _is_path_key


def authored_strings(value: Any, key: str = "") -> list[str]:
    if isinstance(value, dict):
        return [s for k, v in value.items() for s in authored_strings(v, k)]
    if isinstance(value, list):
        return [s for v in value for s in authored_strings(v, key)]
    if isinstance(value, str) and not _is_path_key(key):
        return [value]
    return []


def indic_violations(arguments: dict[str, Any], task: str) -> list[str]:
    """Indian-script words the planner wrote that the user did not."""
    allowed = set(indian_script_words(task))
    seen: list[str] = []
    for text in authored_strings(arguments):
        seen.extend(w for w in indian_script_words(text) if w not in allowed and w not in seen)
    return seen


def indic_error(words: list[str]) -> dict[str, Any]:
    return {
        "error": {
            "code": "INDIC_TEXT_NOT_ALLOWED",
            "message": f"The call contains Indian-language text that you wrote ({len(words)} word(s)); it was not sent.",
            "hint": "Write English and translate it with translate_text, or pass the path of a file a Bodhan tool "
            "produced (text_path). Use language codes or English names such as 'ta' or 'Tamil'.",
            "retryable": False,
        }
    }
