"""Contract tests for the GuardReview → GuardTest data models."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from agentguard.core.schemas import Finding, RiskLevel
from agentguard.integration.contracts import (
    MappingStatus,
    ReviewArtifact,
    ReviewFinding,
    ReviewStatus,
    Severity,
)
from agentguard.integration.review_bridge import artifact_from_review

BASE_SHA = "a" * 40
HEAD_SHA = "b" * 40


def _artifact(**overrides) -> ReviewArtifact:
    payload = {
        "run_id": "review-1",
        "repository": "sansuiyi/AgentGuard",
        "pr_number": 12,
        "base_sha": BASE_SHA,
        "head_sha": HEAD_SHA,
    }
    payload.update(overrides)
    return ReviewArtifact(**payload)


def test_artifact_json_roundtrip() -> None:
    artifact = _artifact(
        findings=[
            ReviewFinding(
                finding_id="F-1",
                file="agentguard/memory.py",
                function="recall",
                severity=Severity.HIGH,
                confidence=0.8,
                title="memory overwrite",
                description="recall overwrites long-term state",
                evidence=["line 42"],
                affected_capabilities=["long_term_memory"],
            )
        ],
        affected_capabilities=["long_term_memory"],
    )
    restored = ReviewArtifact.model_validate_json(artifact.model_dump_json())
    assert restored == artifact
    assert restored.findings[0].severity is Severity.HIGH


def test_artifact_requires_run_and_shas() -> None:
    with pytest.raises(ValidationError):
        ReviewArtifact(run_id="", base_sha=BASE_SHA, head_sha=HEAD_SHA)
    with pytest.raises(ValidationError):
        ReviewArtifact(run_id="review-1", base_sha="", head_sha=HEAD_SHA)
    with pytest.raises(ValidationError):
        ReviewArtifact(run_id="review-1", base_sha=BASE_SHA, head_sha="   ")


def test_unknown_fields_are_rejected() -> None:
    with pytest.raises(ValidationError):
        _artifact(unexpected="value")
    with pytest.raises(ValidationError):
        ReviewFinding(finding_id="F-1", title="t", extra="nope")


def test_mapping_defaults_to_not_implemented() -> None:
    artifact = _artifact()
    assert artifact.mapping_status is MappingStatus.NOT_IMPLEMENTED
    assert artifact.review_status is ReviewStatus.COMPLETED
    assert artifact.effective_capabilities() == []


def test_effective_capabilities_falls_back_to_findings() -> None:
    artifact = _artifact(
        findings=[
            ReviewFinding(
                finding_id="F-1",
                title="t",
                affected_capabilities=["emotion_state", "long_term_memory"],
            ),
            ReviewFinding(
                finding_id="F-2",
                title="u",
                affected_capabilities=["long_term_memory"],
            ),
        ]
    )
    assert artifact.effective_capabilities() == ["emotion_state", "long_term_memory"]


def test_finding_blank_id_is_rejected() -> None:
    with pytest.raises(ValidationError):
        ReviewFinding(finding_id="  ", title="t")


def test_from_core_finding_maps_risk_and_evidence() -> None:
    core = Finding(
        id="F-9",
        file_path="agentguard/orchestration/nodes.py",
        line_number=120,
        title="unbounded loop",
        description="loop may not terminate",
        risk_level=RiskLevel.CRITICAL,
        confidence=0.9,
        evidence=["step budget missing"],
        verified=False,
        verification_note="confirmed by verifier",
    )
    mapped = ReviewFinding.from_core_finding(core)
    assert mapped.finding_id == "F-9"
    assert mapped.file == "agentguard/orchestration/nodes.py"
    assert mapped.line_number == 120
    assert mapped.severity is Severity.CRITICAL
    assert mapped.evidence == ["step budget missing"]
    assert mapped.verified is False


def test_artifact_from_review_is_deterministic_and_does_not_guess_capabilities() -> None:
    core = Finding(id="F-1", title="t", risk_level=RiskLevel.HIGH)
    artifact = artifact_from_review(
        [core],
        run_id="review-7",
        base_sha=BASE_SHA,
        head_sha=HEAD_SHA,
        repository="sansuiyi/AgentGuard",
        pr_number=7,
        change_summary=["agentguard/memory.py"],
    )
    assert artifact.run_id == "review-7"
    assert artifact.mapping_status is MappingStatus.NOT_IMPLEMENTED
    assert artifact.affected_capabilities == []
    assert artifact.evidence["findings_count"] == 1
    assert artifact.evidence["changed_files"] == ["agentguard/memory.py"]
