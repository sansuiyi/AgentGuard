"""Integration layer connecting GuardReview (code-risk review) and GuardTest
(behavior regression).

The two products stay independent: this package only defines the shared
``ReviewArtifact`` contract, an orchestrator that consumes it, and the adapters
that feed the existing GuardTest workflow. Neither product imports the other's
implementation details.
"""

from agentguard.integration.contracts import (
    GuardReviewSection,
    GuardTestSection,
    IntegrationDecision,
    IntegrationRunState,
    MappingStatus,
    ProductStatus,
    ReviewArtifact,
    ReviewFinding,
    ReviewStatus,
    Severity,
    TestCaseOutcome,
    TestScope,
    UnifiedReport,
)
from agentguard.integration.review_bridge import artifact_from_review

__all__ = [
    "GuardReviewSection",
    "GuardTestSection",
    "IntegrationDecision",
    "IntegrationOrchestrator",
    "IntegrationRunState",
    "MappingStatus",
    "ProductStatus",
    "ReviewArtifact",
    "ReviewFinding",
    "ReviewStatus",
    "Severity",
    "TestCaseOutcome",
    "TestScope",
    "UnifiedReport",
    "artifact_from_review",
]


def __getattr__(name: str):
    """Lazily expose the orchestrator so GuardReview never imports GuardTest.

    ``pr_agent`` only imports :mod:`agentguard.integration.review_bridge`; keeping
    the orchestrator lazy avoids pulling the whole GuardTest workflow stack into
    the review process.
    """
    if name == "IntegrationOrchestrator":
        from agentguard.integration.orchestrator import IntegrationOrchestrator

        return IntegrationOrchestrator
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

