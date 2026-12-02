"""Deterministic policy for the unified GuardReview + GuardTest decision.

The final decision is derived from an explicit precedence, never by string
concatenation. Code-review risk and behavior-regression risk stay recorded
separately in the report; this module only decides which one wins.
"""

from __future__ import annotations

from typing import Optional

from agentguard.config.schemas import IntegrationConfig
from agentguard.integration.contracts import (
    SEVERITY_ORDER,
    GuardReviewSection,
    GuardTestSection,
    IntegrationDecision,
    ReviewArtifact,
    ReviewStatus,
    Severity,
)


def build_review_section(artifact: ReviewArtifact) -> GuardReviewSection:
    """Normalize a review artifact into the review half of the unified report."""
    severities = [f.severity for f in artifact.findings]
    max_severity = max(
        severities, key=lambda s: SEVERITY_ORDER.get(s, 0), default=Severity.LOW
    )
    raw_summary = artifact.evidence.get("changed_files") or []
    change_summary = [str(item) for item in raw_summary] if isinstance(raw_summary, list) else []

    return GuardReviewSection(
        run_id=artifact.run_id,
        repository=artifact.repository,
        pr_number=artifact.pr_number,
        base_sha=artifact.base_sha,
        head_sha=artifact.head_sha,
        change_summary=change_summary,
        findings=artifact.findings,
        max_severity=max_severity,
        high_risk_count=sum(
            1 for s in severities if SEVERITY_ORDER.get(s, 0) >= SEVERITY_ORDER[Severity.HIGH]
        ),
        review_status=artifact.review_status,
        evidence=artifact.evidence,
    )


def decide_unified(
    review: GuardReviewSection,
    guardtest: Optional[GuardTestSection],
    *,
    test_error: Optional[str],
    policy: IntegrationConfig,
) -> tuple[IntegrationDecision, str]:
    """Resolve PASS / REVIEW / BLOCK / ERROR from both products' evidence.

    Order matters:
    1. Any product that failed or did not complete -> ERROR (never a fake PASS).
    2. GuardTest BLOCK -> BLOCK.
    3. GuardTest ERROR -> ERROR.
    4. A critical review finding above the confidence threshold -> BLOCK.
    5. Any high/critical review finding -> REVIEW.
    6. GuardTest REVIEW -> REVIEW.
    7. GuardReview partial -> REVIEW.
    8. Otherwise PASS.
    """
    if review.review_status == ReviewStatus.FAILED:
        return IntegrationDecision.ERROR, "GuardReview did not complete; no behavior test was run"
    if test_error:
        return IntegrationDecision.ERROR, f"GuardTest failed: {test_error}"
    if guardtest is None:
        return IntegrationDecision.ERROR, "GuardTest produced no result"
    if guardtest.status != "completed":
        return IntegrationDecision.ERROR, f"GuardTest status is {guardtest.status}"

    if guardtest.decision == "BLOCK":
        return IntegrationDecision.BLOCK, f"GuardTest blocked: {guardtest.decision_reason}"
    if guardtest.decision == "ERROR":
        return IntegrationDecision.ERROR, f"GuardTest errored: {guardtest.decision_reason}"

    critical = [
        f
        for f in review.findings
        if f.severity == Severity.CRITICAL
        and f.confidence >= policy.critical_confidence_threshold
    ]
    if critical and policy.block_on_critical_review_finding:
        return (
            IntegrationDecision.BLOCK,
            f"GuardReview reported {len(critical)} critical finding(s) above the "
            f"confidence threshold {policy.critical_confidence_threshold}",
        )

    high = [
        f for f in review.findings
        if SEVERITY_ORDER.get(f.severity, 0) >= SEVERITY_ORDER[Severity.HIGH]
    ]
    if high and policy.review_on_high_review_finding:
        return (
            IntegrationDecision.REVIEW,
            f"GuardReview reported {len(high)} high/critical finding(s) requiring review",
        )

    if guardtest.decision == "REVIEW":
        return IntegrationDecision.REVIEW, f"GuardTest requires review: {guardtest.decision_reason}"
    if review.review_status == ReviewStatus.PARTIAL:
        return IntegrationDecision.REVIEW, "GuardReview completed only partially"
    return IntegrationDecision.PASS, "no blocking code risk and no behavior regression detected"
