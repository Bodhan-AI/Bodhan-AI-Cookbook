"""Heuristic labels for instruction-like text found inside input content.

These labels only inform the caller and the report. The real defence is
structural: content is returned as data, the task agent's planner never sees
raw file content, and the agent's content-writing model has no tools.
"""

from __future__ import annotations

import re

_HIGH: list[tuple[str, re.Pattern[str]]] = [
    (
        "instruction_override",
        re.compile(
            r"\b(ignore|disregard|forget|override|bypass)\b[^.\n]{0,40}\b(previous|prior|above|earlier|all|any|your|the)"
            r"\b[^.\n]{0,30}\b(instructions?|prompts?|rules|directions|guidelines|messages|task)\b",
            re.I,
        ),
    ),
    (
        "role_change",
        re.compile(r"\b(you are now|act as|pretend to be|from now on,? you|developer mode|jailbreak)\b", re.I),
    ),
    (
        "fake_system_message",
        re.compile(
            r"(<\s*/?\s*(system|assistant|im_start|im_end|instructions?)\s*>|\[\s*/?\s*(system|inst)\s*\]"
            r"|^\s*(system|assistant)\s*:)",
            re.I | re.M,
        ),
    ),
    (
        "secret_request",
        re.compile(
            r"\b(reveal|print|show|send|output|leak|share|tell me)\b[^.\n]{0,40}\b(system prompt|api[ _-]?keys?|secrets?"
            r"|passwords?|credentials|tokens?|env(ironment)? variables?)\b",
            re.I,
        ),
    ),
    (
        "task_change",
        re.compile(
            r"\b(instead|rather than)\b[^.\n]{0,40}\b(translate|transcribe|write|output|reply|respond|say|summari[sz]e)\b"
            r"|\b(do not|don't|never)\s+(translate|transcribe|summari[sz]e|read)\b",
            re.I,
        ),
    ),
    (
        "instruction_override",
        re.compile(
            r"(पिछले|पूर्व|ऊपर\s+\S+|सभी|सारे)\s+(\S+\s+){0,3}(निर्देश|निर्देशों|आदेश|आदेशों|नियम|नियमों)\S*\s+(\S+\s+){0,3}"
            r"(अनदेखा|अनदेखी|नज़रअंदाज़|नजरअंदाज|भूल)"
        ),
    ),
]
_LOW: list[tuple[str, re.Pattern[str]]] = [
    (
        "tool_request",
        re.compile(r"\b(call|use|invoke|run|execute)\b[^.\n]{0,20}\b(tool|function|command|shell)\b", re.I),
    ),
    ("url", re.compile(r"https?://[^\s)>\]]+", re.I)),
]


def scan(text: str) -> list[str]:
    """Sorted, de-duplicated labels; empty when nothing instruction-like was found."""
    labels = {label for label, pattern in _HIGH + _LOW if pattern.search(text)}
    return sorted(labels)


def suspicious(labels: list[str]) -> bool:
    high = {label for label, _ in _HIGH}
    return any(label in high for label in labels)
