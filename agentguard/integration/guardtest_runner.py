"""GuardTest entry point that accepts a ``ReviewArtifact``.

This adapter reuses the existing deterministic ``Workflow`` (dual-version
execution, rule assertions, optional LLM judge, risk engine, merge gate). It only
adds the integration concerns: SHA presence, capability mapping fallback, and
finding↔case association.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable, Optional

import yaml

from agentguard.config.schemas import Config
from agentguard.core.errors import IntegrationError
from agentguard.core.models import TestCase
from agentguard.dataset.loader import load_dataset
from agentguard.dataset.registry import CATEGORY_NAMES
from agentguard.integration.association import (
    associate_findings,
    load_capability_scopes,
)
from agentguard.integration.contracts import (
    GuardTestSection,
    MappingStatus,
    ReviewArtifact,
    TestCaseOutcome,
)
from agentguard.orchestration.regression_graph import RegressionOrchestrator
from agentguard.orchestration.workflow import Workflow

DatasetLoader = Callable[[str], list[TestCase]]
WorkflowFactory = Callable[[Config], Any]


@dataclass(frozen=True)
class _Selection:
    """Resolved selection mode plus the impact scope that produced it."""

    mode: str
    reason: str
    categories: tuple[str, ...] = ()
    scope_tags: tuple[str, ...] = ()


class GuardTestRunner:
    """Runs the existing regression workflow for an integration artifact."""

    def __init__(
        self,
        config: Config,
        *,
        selection: Optional[str] = None,
        candidate_faults: Optional[Iterable[str]] = None,
        dataset_loader: DatasetLoader = load_dataset,
        workflow_factory: WorkflowFactory = Workflow,
    ) -> None:
        self._config = config
        self._selection = selection
        self._faults = set(candidate_faults or [])
        self._load_dataset = dataset_loader
        self._workflow_factory = workflow_factory

    def run(self, artifact: ReviewArtifact, test_run_id: str) -> GuardTestSection:
        cases = self._load_dataset(self._config.dataset_dir)
        selection = self._resolve_selection(artifact)
        impact = {
            "capabilities": artifact.effective_capabilities(),
            "categories": list(selection.categories),
            "scope_tags": list(selection.scope_tags),
        } if selection.mode == "impact" else {}
        report = RegressionOrchestrator(
            self._config,
            cases_loader=self._load_dataset,
            workflow_factory=self._workflow_factory,
        ).run(
            test_run_id,
            cases=cases,
            impact=impact,
            selection=selection.mode,
            categories=artifact.test_scope.requested_categories or None,
            base_faults=set(),
            candidate_faults=self._faults,
            base_ref=artifact.base_sha or None,
            head_ref=artifact.head_sha or None,
        )
        executed = int(
            (report.get("multi_agent") or {}).get("executed_cases")
            or report["aggregate"]["total"]
        )
        if not executed:
            raise IntegrationError(
                "GuardTest selected zero cases",
                context={"selection": selection.mode, "reason": selection.reason},
            )
        return self._build_section(
            artifact=artifact,
            report=report,
            mode=selection.mode,
            reason=selection.reason,
            executed_cases=executed,
            test_run_id=test_run_id,
        )

    def _resolve_selection(self, artifact: ReviewArtifact) -> _Selection:
        """Choose the selection mode; never skip the run when mapping is missing."""
        if self._selection:
            return _Selection(self._selection, f"explicit selection override: {self._selection}")

        capabilities = artifact.effective_capabilities()
        mapping_missing = (
            artifact.mapping_status != MappingStatus.AVAILABLE or not capabilities
        )
        if mapping_missing:
            if self._config.integration.force_full_when_mapping_unavailable:
                return _Selection(
                    "full",
                    "capability mapping is missing "
                    f"({artifact.mapping_status.value}); executing the full golden dataset",
                )
            return _Selection(
                self._config.selection,
                "capability mapping is missing "
                f"({artifact.mapping_status.value}); using configured selection",
            )

        scopes = load_capability_scopes(self._config.capability_mapping_path)
        categories: list[str] = []
        tags: list[str] = []
        for capability in capabilities:
            scope = scopes.get(capability) or {}
            categories.extend(scope.get("categories") or [])
            tags.extend(scope.get("tags") or [])
            if not scope and capability in CATEGORY_NAMES:
                categories.append(capability)
            if capability in CATEGORY_NAMES:
                categories.append(capability)
        categories = list(dict.fromkeys(categories))
        tags = list(dict.fromkeys(tags))

        if not categories:
            return _Selection(
                "full",
                "impact analysis found no mappable test category; executing the full dataset",
            )
        return _Selection(
            "impact",
            f"change-impact capabilities: {', '.join(capabilities)}",
            tuple(categories),
            tuple(tags),
        )

    def _build_section(
        self,
        *,
        artifact: ReviewArtifact,
        report: dict[str, Any],
        mode: str,
        reason: str,
        executed_cases: int,
        test_run_id: str,
    ) -> GuardTestSection:
        records = report["case_records"]
        aggregate = report["aggregate"]
        decision = report["decision"]

        association = associate_findings(
            artifact, records, self._config.capability_mapping_path
        )

        base_passed = sum(1 for r in records if r["base"]["status"] == "pass")
        candidate_passed = sum(1 for r in records if r["candidate"]["status"] == "pass")
        candidate_errors = sum(1 for r in records if r["candidate"]["status"] == "error")
        judge_available = sum(
            1
            for r in records
            if (r["candidate"].get("judge_result") or {}).get("status") == "available"
        )

        failed_cases = [
            TestCaseOutcome(
                case_id=r["case_id"],
                title=r["title"],
                category=r["category"],
                priority=r["priority"],
                base_status=r["base"]["status"],
                candidate_status=r["candidate"]["status"],
                regressed=bool(r["pairwise"]["regressed"]),
                related_finding_ids=association.by_case.get(r["case_id"], []),
            )
            for r in records
            if r["candidate"]["status"] != "pass"
        ]

        total = max(1, executed_cases)
        trace_dir = Path(self._config.output_dir) / test_run_id / "traces"

        return GuardTestSection(
            run_id=test_run_id,
            dataset_version=self._dataset_version(),
            executed_cases=executed_cases,
            selection_mode=mode,
            selection_reason=reason,
            base_passed=base_passed,
            candidate_passed=candidate_passed,
            regressed_case_ids=list(aggregate["regressed"]),
            failed_cases=failed_cases,
            behavior_metrics={
                "base_pass_rate": round(base_passed / total, 4),
                "candidate_pass_rate": round(candidate_passed / total, 4),
                "regression_rate": round(len(aggregate["regressed"]) / total, 4),
                "candidate_error_rate": round(candidate_errors / total, 4),
                "judge_available_rate": round(judge_available / total, 4),
            },
            p0_count=int(decision.get("p0_count", 0)),
            p1_count=int(decision.get("p1_count", 0)),
            decision=str(decision["decision"]),
            decision_reason=str(decision["decision_reason"]),
            evidence_refs=list(decision.get("evidence_refs", [])),
            trace_refs=[str(trace_dir)],
            related_finding_ids=association.related_finding_ids,
            unmapped_finding_ids=association.unmapped_finding_ids,
            association_basis=association.basis,
            status="completed",
        )

    def _dataset_version(self) -> str:
        """Read the real dataset version from the manifest; never invent one."""
        p = Path(self._config.manifest_path)
        if not p.exists():
            return ""
        try:
            data = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
        except (OSError, yaml.YAMLError):
            return ""
        name = data.get("dataset_name")
        version = data.get("dataset_version")
        if name and version:
            return f"{name}@{version}"
        return str(version or "")
