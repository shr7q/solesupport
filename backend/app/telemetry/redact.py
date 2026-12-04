"""Sanitize prompt traces for the inspector: truncate, and mask anything that looks like a
credential. Demo verification codes never enter prompts (they go to the verify endpoint only)."""

from __future__ import annotations

import re
from typing import Any

from app.llm.types import flat_system

_SECRETS = [
    (re.compile(r"\bsk-[A-Za-z0-9_\-]{12,}"), "[redacted-key]"),
    (re.compile(r"\b(Bearer)\s+[A-Za-z0-9._\-]{12,}", re.I), r"\1 [redacted]"),
    (re.compile(r"\b(api[_-]?key|secret|password|token)(\s*[:=]\s*)\S+", re.I), r"\1\2[redacted]"),
]
MAX_CHARS = 1500


def redact_text(text: str, limit: int = MAX_CHARS) -> str:
    for pattern, repl in _SECRETS:
        text = pattern.sub(repl, text)
    return text if len(text) <= limit else text[:limit] + f"... [{len(text) - limit} more chars]"


def prompt_snapshot(system: str, messages: list[Any], tools: list[Any]) -> dict[str, Any]:
    """What was sent to the model, as the inspector shows it (no hidden reasoning)."""
    out = []
    for m in messages:
        item: dict[str, Any] = {"role": m.role}
        if m.text:
            item["text"] = redact_text(m.text)
        if m.tool_calls:
            item["tool_calls"] = [{"name": c.name, "arguments": c.arguments} for c in m.tool_calls]
        if m.tool_results:
            item["tool_results"] = [
                {
                    "call_id": r.call_id,
                    "is_error": r.is_error,
                    "content": redact_text(r.content, 800),
                }
                for r in m.tool_results
            ]
        out.append(item)
    return {
        "system": redact_text(flat_system(system), 6000),
        "messages": out,
        "tools": [t.name for t in tools],
    }
