"""Test selection strategies."""

from __future__ import annotations

from agentguard.core.enums import Priority
from agentguard.core.models import TestCase

_PRIORITY_ORDER = {Priority.P0: 0, Priority.P1: 1, Priority.P2: 2, Priority.P3: 3}


def select_cases(
    cases: list[TestCase],
    mode: str,
    categories: list[str] | None = None,
    smoke_count_per_category: int = 1,
    impact_categories: list[str] | None = None,
    scope_tags: list[str] | None = None,
) -> list[TestCase]:
    """Select cases per the requested mode.

    ``full`` returns everything; ``smoke`` returns a per-category sample;
    ``impact`` filters to the categories reported by change-impact analysis and
    prefers cases whose tags match the impacted capabilities; ``risk_based``
    returns all P0/P1 cases plus non-critical cases sorted by risk.

    ``impact`` never silently drops coverage: when no impact scope is supplied
    it falls back to the full dataset, because an empty scope means "unknown",
    not "nothing can break".
    """
    if categories:
        cases = [c for c in cases if c.category.value in categories]

    if mode == "smoke":
        return _smoke(cases, smoke_count_per_category)
    if mode == "risk_based":
        return _risk_based(cases)
    if mode == "impact":
        return _impact(cases, impact_categories, scope_tags)
    # "full" and any unknown mode return the whole (category-filtered) set.
    return cases


def _smoke(cases: list[TestCase], per_category: int) -> list[TestCase]:
    """Take the highest-risk ``per_category`` cases from each category.

    Ordering by priority then case id keeps the sample deterministic and biases
    it toward P0/P1 cases, while the original dataset order is preserved in the
    returned list.
    """
    selected_ids: set[str] = set()
    categories = dict.fromkeys(c.category.value for c in cases)
    for category in categories:
        ordered = sorted(
            (c for c in cases if c.category.value == category),
            key=lambda c: (_PRIORITY_ORDER[c.priority], c.case_id),
        )
        selected_ids.update(c.case_id for c in ordered[:per_category])
    # preserve deterministic order by original list
    return [c for c in cases if c.case_id in selected_ids]


def _impact(
    cases: list[TestCase],
    impact_categories: list[str] | None,
    scope_tags: list[str] | None,
) -> list[TestCase]:
    """Select the cases that cover the impacted capabilities.

    The category filter is the primary scope. Tags then narrow the selection to
    cases that exercise the specific impacted capability; if no case carries a
    matching tag, the whole impacted category is kept rather than returning an
    empty, falsely reassuring scope.
    """
    if not impact_categories:
        return cases

    scoped = [c for c in cases if c.category.value in set(impact_categories)]
    if scope_tags:
        tags = {tag.lower() for tag in scope_tags}
        tagged = [c for c in scoped if tags & {t.lower() for t in c.tags}]
        if tagged:
            scoped = tagged
    return _risk_based(scoped)


def _risk_based(cases: list[TestCase]) -> list[TestCase]:
    ordered = sorted(cases, key=lambda c: (_PRIORITY_ORDER[c.priority], c.case_id))
    return ordered
