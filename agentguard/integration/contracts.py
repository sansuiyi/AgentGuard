"""Cross-product data contracts for the AgentGuard integration layer.

Only these Pydantic models cross the GuardReview / GuardTest boundary. GuardReview
produces a :class:`ReviewArtifact`; the integration orchestrator validates it and
hands it to GuardTest. GuardReview never imports GuardTest internals and vice
versa.

Every model rejects unknown keys so contract drift is caught at construction time
instead of being silently ignored downstream.
"""

from __future__ import annotations

from enum import Enum
from typing import Any, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

SCHEMA_VERSION = "1.0"


class ReviewStatus(str, Enum):
    """Completion state of the GuardReview pass."""

    COMPLETED = "completed"
    PARTIAL = "partial"
    FAILED = "failed"


class MappingStatus(str, Enum):
    """Availability of the diff-to-capability impact mapping.

    ``NOT_IMPLEMENTED`` is deliberately distinct from ``UNAVAILABLE`` so callers
    can never mistake a missing feature for a successful empty mapping.
    """

    AVAILABLE = "available"
    UNAVAILABLE = "unavailable"
    NOT_IMPLEMENTED = "NOT_IMPLEMENTED"


class Severity(str, Enum):
    """Normalized risk severity used across both products."""

    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


SEVERITY_ORDER: dict[str, int] = {
    Severity.LOW: 0,
    Severity.MEDIUM: 1,
    Severity.HIGH: 2,
    Severity.CRITICAL: 3,
}


class IntegrationDecision(str, Enum):
    """Final decision of the unified report."""

    PASS = "PASS"
    REVIEW = "REVIEW"
    BLOCK = "BLOCK"
    ERROR = "ERROR"


class ProductStatus(str, Enum):
    """Lifecycle state recorded for each product in the integration run."""

    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    SKIPPED = "skipped"


class ReviewFinding(BaseModel):
    """One GuardReview finding, normalized for cross-product consumption."""

    model_config = ConfigDict(extra="forbid")

    finding_id: str
    file: str = ""
    function: Optional[str] = None
    line_number: Optional[int] = None
    severity: Severity = Severity.MEDIUM
    confidence: float = Field(default=0.5, ge=0.0, le=1.0)
    title: str
    description: str = ""
    evidence: list[str] = Field(default_factory=list)
    affected_capabilities: list[str] = Field(default_factory=list)
    verified: Optional[bool] = None
    verification_note: Optional[str] = None

    @field_validator("finding_id", "title")
    @classmethod
    def _nonblank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("field must not be blank")
        return value

    @classmethod
    def from_core_finding(cls, finding: Any) -> "ReviewFinding":
        """Adapt ``agentguard.core.schemas.Finding`` without importing it at module load."""
        risk = getattr(finding, "risk_level", Severity.MEDIUM)
        severity_value = getattr(risk, "value", risk)
        return cls(
            finding_id=str(getattr(finding, "id", "")),
            file=str(getattr(finding, "file_path", "") or ""),
            line_number=getattr(finding, "line_number", None),
            severity=Severity(str(severity_value).lower()),
            confidence=float(getattr(finding, "confidence", 0.5)),
            title=str(getattr(finding, "title", "") or "untitled finding"),
            description=str(getattr(finding, "description", "") or ""),
            evidence=list(getattr(finding, "evidence", []) or []),
            verified=getattr(finding, "verified", None),
            verification_note=getattr(finding, "verification_note", None),
        )


class TestScope(BaseModel):
    """How GuardTest selected cases for this artifact."""

    model_config = ConfigDict(extra="forbid")

    mode: str = "full"
    reason: str = ""
    requested_categories: list[str] = Field(default_factory=list)
    executed_cases: int = 0
    dataset_version: str = ""


class ReviewArtifact(BaseModel):
    """Structured output of GuardReview and the only input GuardTest accepts."""

    model_config = ConfigDict(extra="forbid")

    schema_version: str = SCHEMA_VERSION
    run_id: str
    repository: str = ""
    pr_number: Optional[int] = None
    base_sha: str
    head_sha: str
    review_status: ReviewStatus = ReviewStatus.COMPLETED
    findings: list[ReviewFinding] = Field(default_factory=list)
    affected_capabilities: list[str] = Field(default_factory=list)
    test_scope: TestScope = Field(default_factory=TestScope)
    mapping_status: MappingStatus = MappingStatus.NOT_IMPLEMENTED
    evidence: dict[str, Any] = Field(default_factory=dict)

    @field_validator("run_id", "base_sha", "head_sha")
    @classmethod
    def _nonblank(cls, value: str) -> str:
        value = (value or "").strip()
        if not value:
            raise ValueError("field must not be blank")
        return value

    def effective_capabilities(self) -> list[str]:
        """Artifact-level capabilities, falling back to the union of findings."""
        if self.affected_capabilities:
            return list(dict.fromkeys(self.affected_capabilities))
        collected: list[str] = []
        for finding in self.findings:
            collected.extend(finding.affected_capabilities)
        return list(dict.fromkeys(collected))


class TestCaseOutcome(BaseModel):
    """Per-case GuardTest outcome, linked back to GuardReview findings."""

    model_config = ConfigDict(extra="forbid")

    case_id: str
    title: str
    category: str
    priority: str
    base_status: str
    candidate_status: str
    regressed: bool = False
    related_finding_ids: list[str] = Field(default_factory=list)


class GuardReviewSection(BaseModel):
    """GuardReview portion of the unified report."""

    model_config = ConfigDict(extra="forbid")

    run_id: str
    repository: str = ""
    pr_number: Optional[int] = None
    base_sha: str
    head_sha: str
    change_summary: list[str] = Field(default_factory=list)
    findings: list[ReviewFinding] = Field(default_factory=list)
    max_severity: Severity = Severity.LOW
    high_risk_count: int = 0
    review_status: ReviewStatus = ReviewStatus.COMPLETED
    evidence: dict[str, Any] = Field(default_factory=dict)


class GuardTestSection(BaseModel):
    """GuardTest portion of the unified report."""

    model_config = ConfigDict(extra="forbid")

    run_id: str
    dataset_version: str
    executed_cases: int
    selection_mode: str
    selection_reason: str
    base_passed: int = 0
    candidate_passed: int = 0
    regressed_case_ids: list[str] = Field(default_factory=list)
    failed_cases: list[TestCaseOutcome] = Field(default_factory=list)
    behavior_metrics: dict[str, float] = Field(default_factory=dict)
    p0_count: int = 0
    p1_count: int = 0
    decision: str = "ERROR"
    decision_reason: str = ""
    evidence_refs: list[str] = Field(default_factory=list)
    trace_refs: list[str] = Field(default_factory=list)
    related_finding_ids: list[str] = Field(default_factory=list)
    unmapped_finding_ids: list[str] = Field(default_factory=list)
    association_basis: str = "unavailable"
    status: str = "completed"


class UnifiedReport(BaseModel):
    """Single report that keeps both products' risk evidence separate."""

    model_config = ConfigDict(extra="forbid")

    schema_version: str = SCHEMA_VERSION
    integration_run_id: str
    review_run_id: str
    test_run_id: Optional[str] = None
    created_at: str = ""
    review: GuardReviewSection
    guardtest: Optional[GuardTestSection] = None
    final_decision: IntegrationDecision = IntegrationDecision.ERROR
    final_reason: str = ""
    policy_version: str = "1.0.0"
    failed_products: list[str] = Field(default_factory=list)


class IntegrationRunState(BaseModel):
    """Persisted execution state so a failed run never looks like a pass."""

    model_config = ConfigDict(extra="forbid")

    integration_run_id: str
    review_run_id: str
    test_run_id: Optional[str] = None
    review_status: ProductStatus = ProductStatus.PENDING
    test_status: ProductStatus = ProductStatus.PENDING
    final_decision: IntegrationDecision = IntegrationDecision.ERROR
    error: Optional[str] = None
    artifact_paths: dict[str, str] = Field(default_factory=dict)
    updated_at: str = ""
