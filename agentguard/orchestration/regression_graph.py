"""LangGraph orchestration for multi-agent behavior regression.

Three agents share one graph state:

``plan``      -> :class:`PlanningAgent` retrieves golden cases for the impacted
                 capabilities and applies the selection strategy,
``generate``  -> :class:`GenerationAgent` supplements uncovered capabilities
                 with schema-validated scenarios,
``execute``   -> :class:`ExecutionAgent` runs Base/Candidate and returns the
                 full trace-backed report.

The graph is deterministic and offline; each node appends an audit line so a
report explains how its case set was assembled.
"""

from __future__ import annotations

from typing import Any, Callable, Iterable, Optional, TypedDict

from langgraph.graph import END, START, StateGraph

from agentguard.agents.test_execution import ExecutionAgent
from agentguard.agents.test_generation import GenerationAgent
from agentguard.agents.test_planning import PlanningAgent
from agentguard.config.schemas import Config
from agentguard.core.models import TestCase
from agentguard.dataset.loader import load_dataset
from agentguard.orchestration.workflow import Workflow

CasesLoader = Callable[[str], list[TestCase]]
WorkflowFactory = Callable[[Config], Any]


class RegressionGraphState(TypedDict, total=False):
    """Shared state carried by the regression graph."""

    run_id: str
    impact: dict[str, Any]
    source_cases: list[TestCase]
    planned_cases: list[TestCase]
    generated_cases: list[TestCase]
    plan: dict[str, Any]
    execution: dict[str, Any]
    audit: list[str]


class RegressionOrchestrator:
    """Builds and runs the planning -> generation -> execution graph."""

    def __init__(
        self,
        config: Config,
        cases_loader: CasesLoader = load_dataset,
        workflow_factory: WorkflowFactory = Workflow,
        generation_max_cases: int = 5,
    ) -> None:
        self._config = config
        self._load_cases = cases_loader
        self._workflow_factory = workflow_factory
        self._generation_max_cases = generation_max_cases

    def run(
        self,
        run_id: str,
        cases: Optional[list[TestCase]] = None,
        impact: Optional[Any] = None,
        selection: Optional[str] = None,
        categories: Optional[list[str]] = None,
        impact_categories: Optional[list[str]] = None,
        scope_tags: Optional[list[str]] = None,
        base_faults: Optional[Iterable[str]] = None,
        candidate_faults: Optional[Iterable[str]] = None,
        base_ref: Optional[str] = None,
        head_ref: Optional[str] = None,
        supplement: bool = True,
    ) -> dict[str, Any]:
        """Run the graph and return the report plus the plan that produced it."""
        source = list(cases) if cases is not None else self._load_cases(self._config.dataset_dir)
        impact_payload = _as_dict(impact)

        planner = PlanningAgent(self._config)
        generator = GenerationAgent(self._config, max_cases=self._generation_max_cases)
        executor = ExecutionAgent(self._config, workflow_factory=self._workflow_factory)

        def plan_node(state: RegressionGraphState) -> dict[str, Any]:
            outcome = planner.plan(
                state["source_cases"],
                state.get("impact"),
                selection=selection,
                categories=categories,
                impact_categories=impact_categories,
                scope_tags=scope_tags,
            )
            return {
                "planned_cases": outcome.cases,
                "plan": {
                    "mode": outcome.mode,
                    "reason": outcome.reason,
                    "categories": outcome.categories,
                    "scope_tags": outcome.scope_tags,
                    "retrieved": len(outcome.cases),
                },
                "audit": [*state.get("audit", []), f"plan: {outcome.reason}"],
            }

        def generate_node(state: RegressionGraphState) -> dict[str, Any]:
            generated = (
                generator.supplement(state["planned_cases"], state.get("impact"))
                if supplement
                else []
            )
            audit = state.get("audit", [])
            if generated:
                audit = [
                    *audit,
                    f"generate: supplemented {len(generated)} scenario(s): "
                    + ", ".join(case.case_id for case in generated),
                ]
            else:
                audit = [*audit, "generate: no additional scenario required"]
            return {"generated_cases": generated, "audit": audit}

        def execute_node(state: RegressionGraphState) -> dict[str, Any]:
            executed = [*state["planned_cases"], *state.get("generated_cases", [])]
            report = executor.execute(
                executed,
                run_id=state["run_id"],
                base_faults=base_faults,
                candidate_faults=candidate_faults,
                base_ref=base_ref,
                head_ref=head_ref,
            )
            return {
                "execution": report,
                "audit": [
                    *state.get("audit", []),
                    f"execute: {len(executed)} case(s) across base and candidate",
                ],
            }

        graph = StateGraph(RegressionGraphState)
        graph.add_node("plan", plan_node)
        graph.add_node("generate", generate_node)
        graph.add_node("execute", execute_node)
        graph.add_edge(START, "plan")
        graph.add_edge("plan", "generate")
        graph.add_edge("generate", "execute")
        graph.add_edge("execute", END)
        compiled = graph.compile()

        initial: RegressionGraphState = {
            "run_id": run_id,
            "impact": impact_payload,
            "source_cases": source,
            "planned_cases": [],
            "generated_cases": [],
            "plan": {},
            "execution": {},
            "audit": [],
        }
        result = compiled.invoke(initial)
        report = dict(result.get("execution") or {})
        plan = dict(result.get("plan") or {})
        generated = result.get("generated_cases") or []
        report["multi_agent"] = {
            "plan": plan,
            "generated_case_ids": [case.case_id for case in generated],
            "executed_cases": plan.get("retrieved", 0) + len(generated),
            "audit": result.get("audit", []),
        }
        return report


def _as_dict(value: Optional[Any]) -> dict[str, Any]:
    if value is None:
        return {}
    if isinstance(value, dict):
        return value
    dump = getattr(value, "model_dump", None)
    return dump() if callable(dump) else {}
