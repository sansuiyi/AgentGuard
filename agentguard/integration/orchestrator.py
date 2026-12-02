"""Integration orchestrator: GuardReview artifact → GuardTest → unified report.

Responsibilities:
1. receive the GuardReview completion event (artifact file or payload),
2. validate the contract and both SHAs,
3. gate on ``review_status``,
4. run GuardTest through the existing workflow,
5. link both ``run_id`` values,
6. persist per-product status plus the unified report.

No product failure may ever produce a PASS.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional, Protocol, Union

from agentguard.config.schemas import Config
from agentguard.integration.contracts import (
    GuardTestSection,
    IntegrationDecision,
    IntegrationRunState,
    ProductStatus,
    ReviewArtifact,
    ReviewStatus,
    UnifiedReport,
)
from agentguard.integration.guardtest_runner import GuardTestRunner
from agentguard.integration.policy import build_review_section, decide_unified
from agentguard.integration.reporting import write_unified_report


class TestRunner(Protocol):
    """Minimal interface the orchestrator needs from GuardTest."""

    def run(self, artifact: ReviewArtifact, test_run_id: str) -> GuardTestSection: ...


class IntegrationOrchestrator:
    """Owns the hand-off between GuardReview and GuardTest."""

    def __init__(
        self,
        config: Config,
        test_runner: Optional[TestRunner] = None,
        output_dir: Optional[str] = None,
    ) -> None:
        self._config = config
        self._output_dir = Path(output_dir or config.integration.output_dir)
        self._test_runner = test_runner or GuardTestRunner(config)

    def on_review_completed(
        self, event: Union[ReviewArtifact, dict]
    ) -> UnifiedReport:
        """Entry point for a GuardReview completion event."""
        artifact = event if isinstance(event, ReviewArtifact) else ReviewArtifact.model_validate(event)
        return self.run(artifact)

    def run_from_artifact_file(self, path: str | Path) -> UnifiedReport:
        """Load a GuardReview artifact written by the review product and run."""
        artifact = ReviewArtifact.model_validate_json(Path(path).read_text(encoding="utf-8"))
        return self.run(artifact)

    def run(self, artifact: ReviewArtifact) -> UnifiedReport:
        integration_run_id = f"integration-{artifact.run_id}"
        test_run_id = f"test-{artifact.run_id}"
        review = build_review_section(artifact)

        state = IntegrationRunState(
            integration_run_id=integration_run_id,
            review_run_id=artifact.run_id,
            test_run_id=test_run_id,
            review_status=(
                ProductStatus.FAILED
                if artifact.review_status == ReviewStatus.FAILED
                else ProductStatus.COMPLETED
            ),
        )

        guardtest: Optional[GuardTestSection] = None
        test_error: Optional[str] = None
        failed_products: list[str] = []

        validation_error = self._validate(artifact)
        if validation_error:
            state.review_status = ProductStatus.FAILED
            state.test_status = ProductStatus.SKIPPED
            state.error = validation_error
            failed_products.append("GuardReview")
            decision, reason = IntegrationDecision.ERROR, validation_error
        else:
            try:
                guardtest = self._test_runner.run(artifact, test_run_id)
                state.test_status = ProductStatus.COMPLETED
            except Exception as exc:  # a product crash must be recorded, not hidden
                test_error = str(exc)
                state.test_status = ProductStatus.FAILED
                state.error = test_error
                failed_products.append("GuardTest")
            decision, reason = decide_unified(
                review,
                guardtest,
                test_error=test_error,
                policy=self._config.integration,
            )
            if guardtest is not None and guardtest.decision == "ERROR":
                state.test_status = ProductStatus.FAILED
                state.error = guardtest.decision_reason
                failed_products.append("GuardTest")

        report = UnifiedReport(
            integration_run_id=integration_run_id,
            review_run_id=artifact.run_id,
            test_run_id=test_run_id if guardtest is not None else None,
            created_at=datetime.now(timezone.utc).isoformat(),
            review=review,
            guardtest=guardtest,
            final_decision=decision,
            final_reason=reason,
            failed_products=failed_products,
        )

        state.final_decision = decision
        self._persist(artifact, report, state)
        return report

    def _validate(self, artifact: ReviewArtifact) -> Optional[str]:
        """Validate SHAs and the review status gate; return an error or None."""
        policy = self._config.integration
        if artifact.review_status == ReviewStatus.FAILED:
            return "GuardReview status is failed; behavior tests were not started"
        if artifact.base_sha == artifact.head_sha:
            return "base_sha and head_sha must differ"
        for name, sha in (("base_sha", artifact.base_sha), ("head_sha", artifact.head_sha)):
            if len(sha) < policy.min_sha_length:
                return f"{name} is shorter than {policy.min_sha_length} characters"
        return None

    def _persist(
        self,
        artifact: ReviewArtifact,
        report: UnifiedReport,
        state: IntegrationRunState,
    ) -> None:
        run_dir = self._output_dir / report.integration_run_id
        run_dir.mkdir(parents=True, exist_ok=True)

        artifact_path = run_dir / "review_artifact.json"
        artifact_path.write_text(artifact.model_dump_json(indent=2), encoding="utf-8")

        paths = write_unified_report(report, run_dir)
        state.artifact_paths = {
            "review_artifact": str(artifact_path),
            "unified_report_json": str(paths["json"]),
            "unified_report_html": str(paths["html"]),
        }
        state.updated_at = datetime.now(timezone.utc).isoformat()
        (run_dir / "run_state.json").write_text(
            json.dumps(state.model_dump(mode="json"), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
