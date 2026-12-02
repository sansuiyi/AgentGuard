"""Deterministic context compression for the bounded AgentGuard harness.

Tool results grow every iteration, and a raw JSON dump quickly consumes the
run's token budget. This module compresses observations *before* they reach the
model: the most recent results stay verbatim, older results are reduced to a
compact summary, and the oldest summaries are dropped when the budget is still
exceeded. The compression is recorded in the trajectory, so a reviewer can see
that context was shortened rather than silently truncated.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from agentguard.core.schemas import ToolResult

_SUMMARY_KEYS = (
    "analysis",
    "issues",
    "references",
    "files",
    "context",
    "count",
    "cache_hit",
)


def estimate_tokens(text: str) -> int:
    """Cheap deterministic token estimate (~4 characters per token)."""
    return max(1, (len(text) + 3) // 4)


@dataclass(frozen=True)
class CompressionResult:
    """Compressed observation text plus audit counters."""

    text: str
    tokens_before: int
    tokens_after: int
    compacted_results: int = 0
    dropped_results: int = 0

    def as_stats(self) -> dict[str, int]:
        return {
            "tokens_before": self.tokens_before,
            "tokens_after": self.tokens_after,
            "compacted_results": self.compacted_results,
            "dropped_results": self.dropped_results,
        }


def _summary_data(result: ToolResult, max_chars: int) -> dict[str, Any]:
    data = result.data or {}
    summary: dict[str, Any] = {}
    for key in _SUMMARY_KEYS:
        if key not in data:
            continue
        value = data[key]
        if isinstance(value, list):
            summary[key] = {
                "count": len(value),
                "sample": value[:3],
            }
        elif isinstance(value, dict):
            summary[key] = value
        else:
            summary[key] = value
    if result.error:
        summary["error"] = result.error
    compact = {
        "tool_name": result.tool_name,
        "success": result.success,
        "status": result.status.value if hasattr(result.status, "value") else str(result.status),
        "summary": summary,
    }
    encoded = json.dumps(compact, ensure_ascii=False)
    if len(encoded) <= max_chars:
        return compact
    return {
        "tool_name": result.tool_name,
        "success": result.success,
        "status": compact["status"],
        "summary": encoded[: max(0, max_chars - 80)] + "…",
    }


def compress_tool_results(
    results: list[ToolResult],
    max_tokens: int,
    keep_recent: int = 2,
    summary_chars: int = 400,
) -> CompressionResult:
    """Compress tool observations under ``max_tokens``.

    The budget is a hard ceiling for the rendered text: if even compact
    summaries do not fit, the oldest records are dropped and replaced with an
    explicit omission marker.
    """
    raw = json.dumps([r.model_dump() for r in results], ensure_ascii=False)
    tokens_before = estimate_tokens(raw)
    if tokens_before <= max_tokens:
        return CompressionResult(raw, tokens_before, tokens_before)

    keep = max(0, min(keep_recent, len(results)))
    split = len(results) - keep
    rendered: list[Any] = [
        _summary_data(result, summary_chars) for result in results[:split]
    ]
    rendered.extend(result.model_dump() for result in results[split:])

    text = json.dumps(rendered, ensure_ascii=False)
    dropped = 0
    while estimate_tokens(text) > max_tokens and rendered:
        rendered.pop(0)
        dropped += 1
        text = json.dumps(
            [{"omitted_results": dropped}, *rendered],
            ensure_ascii=False,
        )

    if not rendered:
        text = json.dumps([{"omitted_results": dropped}], ensure_ascii=False)

    return CompressionResult(
        text=text,
        tokens_before=tokens_before,
        tokens_after=estimate_tokens(text),
        compacted_results=max(0, split - dropped),
        dropped_results=dropped,
    )
