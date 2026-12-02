"""Test planning: choose cases and produce a run plan."""

from __future__ import annotations

from agentguard.core.models import TestCase
from agentguard.planning.test_selector import select_cases


def plan(
    cases: list[TestCase],
    mode: str,
    categories: list[str] | None = None,
    smoke_count_per_category: int = 1,
    impact_categories: list[str] | None = None,
    scope_tags: list[str] | None = None,
) -> dict:
    selected = select_cases(
        cases,
        mode,
        categories,
        smoke_count_per_category,
        impact_categories=impact_categories,
        scope_tags=scope_tags,
    )
    return {
        "mode": mode,
        "total_available": len(cases),
        "selected": len(selected),
        "requested_categories": list(impact_categories or categories or []),
        "scope_tags": list(scope_tags or []),
        "case_ids": [c.case_id for c in selected],
        "cases": selected,
    }
