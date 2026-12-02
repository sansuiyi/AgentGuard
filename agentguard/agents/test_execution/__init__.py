"""Test Execution Agent: run Base/Candidate and collect full-chain traces.

Execution is delegated to the existing deterministic ``Workflow`` (dual-version
run, trace capture, rule evaluation, pairwise comparison, risk decision). This
agent adds the orchestration seam: it receives the planned + generated cases
from the shared graph state and returns one structured report.
"""

from __future__ import annotations

from typing import Any, Callable, Iterable, Optional

from agentguard.config.schemas import Config
from agentguard.core.errors import RuntimeExecutionError
from agentguard.core.models import TestCase
from agentguard.orchestration.workflow import Workflow
from agentguard.runtime.isolation import IsolatedSuiteRunner

WorkflowFactory = Callable[[Config], Any]


class ExecutionAgent:
    """Executes a case set against Base and Candidate versions."""

    def __init__(
        self,
        config: Config,
        workflow_factory: WorkflowFactory = Workflow,
    ) -> None:
        self._config = config
        self._workflow_factory = workflow_factory

    def execute(
        self,
        cases: list[TestCase],
        run_id: str,
        base_faults: Optional[Iterable[str]] = None,
        candidate_faults: Optional[Iterable[str]] = None,
        base_ref: Optional[str] = None,
        head_ref: Optional[str] = None,
    ) -> dict:
        workflow = self._workflow_factory(self._config)
        if self._config.isolation.enabled:
            if not base_ref or not head_ref:
                raise RuntimeExecutionError(
                    "isolation.enabled requires explicit base_ref and head_ref",
                    context={"run_id": run_id},
                )
            isolated = IsolatedSuiteRunner(self._config.isolation).run(
                cases,
                base_ref=base_ref,
                head_ref=head_ref,
                run_id=run_id,
                base_faults=set(base_faults or []),
                candidate_faults=set(candidate_faults or []),
            )
            evaluate = getattr(workflow, "evaluate_traces", None)
            if not callable(evaluate):
                raise RuntimeExecutionError(
                    "workflow_factory does not support isolated trace evaluation",
                    context={"run_id": run_id},
                )
            return evaluate(
                cases,
                isolated.base_traces,
                isolated.candidate_traces,
                run_id,
            )

        return workflow.run(
            cases,
            run_id=run_id,
            base_faults=set(base_faults or []),
            candidate_faults=set(candidate_faults or []),
        )
