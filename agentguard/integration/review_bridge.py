"""GuardReview → ReviewArtifact bridge.

This is the only place GuardReview code touches the integration contract. It
depends solely on ``agentguard.core.schemas.Finding`` and never imports GuardTest
modules, so the review product stays independent.
"""

from __future__ import annotations

from typing import Any, Iterable, Optional

from agentguard.integration.contracts import (
    MappingStatus,
    ReviewArtifact,
    ReviewFinding,
    ReviewStatus,
)


def artifact_from_review(
    findings: Iterable[Any],
    *,
    run_id: str,
    base_sha: str,
    head_sha: str,
    repository: str = "",
    pr_number: Optional[int] = None,
    review_status: ReviewStatus = ReviewStatus.COMPLETED,
    affected_capabilities: Optional[list[str]] = None,
    mapping_status: MappingStatus = MappingStatus.NOT_IMPLEMENTED,
    change_summary: Optional[list[str]] = None,
    evidence: Optional[dict[str, Any]] = None,
) -> ReviewArtifact:
    """Build the structured hand-off object from GuardReview findings.

    ``affected_capabilities`` stays empty in the current implementation because
    the diff→capability mapper is a NOT_IMPLEMENTED extension point. GuardTest
    therefore falls back to the full golden dataset instead of guessing.
    """
    normalized = [ReviewFinding.from_core_finding(f) for f in findings]
    review_evidence = dict(evidence or {})
    review_evidence.setdefault("findings_count", len(normalized))
    review_evidence.setdefault(
        "verified_count", sum(1 for f in normalized if f.verified is True)
    )
    review_evidence.setdefault(
        "refuted_count", sum(1 for f in normalized if f.verified is False)
    )
    if change_summary:
        review_evidence.setdefault("changed_files", list(change_summary))

    return ReviewArtifact(
        run_id=run_id,
        repository=repository,
        pr_number=pr_number,
        base_sha=base_sha,
        head_sha=head_sha,
        review_status=review_status,
        findings=normalized,
        affected_capabilities=list(affected_capabilities or []),
        mapping_status=mapping_status,
        evidence=review_evidence,
    )
