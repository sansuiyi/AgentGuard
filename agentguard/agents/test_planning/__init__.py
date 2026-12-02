"""Test Planning Agent: risk-driven test selection and planning.

The agent is deterministic. It consumes the change-impact analysis (when
available) and the golden dataset, applies the configured selection strategy,
and returns the exact case set plus the reason it was chosen. The reason is
carried into reports so a human can audit why a scope was tested or skipped.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

from agentguard.config.schemas import Config
from agentguard.core.models import TestCase
from agentguard.planning.test_planner import plan


@dataclass
class PlanOutcome:
    """Selected cases plus the evidence behind the scope."""

    cases: list[TestCase] = field(default_factory=list)
    mode: str = "smoke"
    reason: str = ""
    categories: list[str] = field(default_factory=list)
    scope_tags: list[str] = field(default_factory=list)


class PlanningAgent:
    """Chooses which golden cases cover the change under review."""

    def __init__(self, config: Config) -> None:
        self._config = config

    def plan(
        self,
        cases: list[TestCase],
        impact: Optional[dict[str, Any]] = None,
        selection: Optional[str] = None,
        categories: Optional[list[str]] = None,
        impact_categories: Optional[list[str]] = None,
        scope_tags: Optional[list[str]] = None,
    ) -> PlanOutcome:
        impact = impact or {}
        impact_categories = list(
            impact_categories or impact.get("categories") or []
        )
        scope_tags = list(scope_tags or impact.get("scope_tags") or [])
        capabilities = list(impact.get("capabilities") or [])

        mode = selection or (
            "impact" if impact_categories else self._config.selection
        )
        if mode == "impact" and not impact_categories:
            # Impact was requested without a scope: keep coverage instead of
            # silently testing nothing.
            mode = "full"
            reason = "impact selection requested without a scope; running the full dataset"
        elif mode == "impact":
            reason = (
                "change-impact scope: "
                f"capabilities={capabilities or 'unknown'}, "
                f"categories={impact_categories}, tags={scope_tags or 'all'}"
            )
        else:
            reason = f"configured selection: {mode}"

        result = plan(
            cases,
            mode,
            categories=categories,
            smoke_count_per_category=self._config.smoke_case_count_per_category,
            impact_categories=impact_categories or None,
            scope_tags=scope_tags or None,
        )
        return PlanOutcome(
            cases=result["cases"],
            mode=mode,
            reason=reason,
            categories=impact_categories,
            scope_tags=scope_tags,
        )
