"""Tests for harness context compression."""

from __future__ import annotations

from agentguard.core.schemas import ToolResult, ToolStatus
from agentguard.orchestration.context import compress_tool_results, estimate_tokens


def _result(index: int, payload: str) -> ToolResult:
    return ToolResult(
        tool_name="read_file_context",
        success=True,
        status=ToolStatus.COMPLETED,
        data={"file_path": f"file_{index}.py", "context": payload},
    )


def test_small_context_is_not_compressed() -> None:
    results = [_result(0, "small")]
    compressed = compress_tool_results(results, max_tokens=1000)
    assert compressed.compacted_results == 0
    assert compressed.dropped_results == 0
    assert compressed.tokens_after == compressed.tokens_before


def test_large_context_is_compacted_and_dropped_under_budget() -> None:
    payload = "x" * 2000
    results = [_result(i, payload) for i in range(10)]
    compressed = compress_tool_results(results, max_tokens=200, keep_recent=2)

    assert compressed.tokens_before > 200
    assert compressed.tokens_after <= 200
    assert compressed.compacted_results + compressed.dropped_results > 0
    assert compressed.dropped_results > 0
    assert "omitted_results" in compressed.text


def test_estimate_tokens_is_positive_for_empty_text() -> None:
    assert estimate_tokens("") >= 1
