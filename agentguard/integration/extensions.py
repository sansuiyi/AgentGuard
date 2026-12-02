"""Planned extension points that are intentionally NOT implemented yet.

The integration contract must never fabricate impact mappings or generated test
cases. Each stub therefore returns an explicit ``NOT_IMPLEMENTED`` status plus a
reason, which the orchestrator records verbatim in the unified report.

None of these stubs are called on the default path: GuardTest falls back to the
full golden dataset when the mapping is unavailable.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol

from agentguard.integration.contracts import MappingStatus

NOT_IMPLEMENTED = MappingStatus.NOT_IMPLEMENTED


@dataclass(frozen=True)
class CapabilityMapping:
    """Result of mapping a diff to affected agent capabilities."""

    status: MappingStatus
    capabilities: list[str] = field(default_factory=list)
    reason: str = ""


@dataclass(frozen=True)
class DependencyGraphResult:
    """Result of joining a code dependency graph with the capability registry."""

    status: MappingStatus
    edges: list[tuple[str, str]] = field(default_factory=list)
    reason: str = ""


@dataclass(frozen=True)
class PlannedSelection:
    """Result of capability-based golden-case selection."""

    status: MappingStatus
    case_ids: list[str] = field(default_factory=list)
    reason: str = ""


@dataclass(frozen=True)
class GeneratedCases:
    """Result of LLM-generated supplementary test cases."""

    status: MappingStatus
    cases: list[Any] = field(default_factory=list)
    reason: str = ""


@dataclass(frozen=True)
class ValidationVerdict:
    """Result of validating generated cases before they enter the golden set."""

    status: MappingStatus
    accepted: list[Any] = field(default_factory=list)
    rejected: list[Any] = field(default_factory=list)
    reason: str = ""


class DiffCapabilityMapper(Protocol):
    """TODO: map changed files/symbols to agent capabilities."""

    def map(self, diff_files: list[Any]) -> CapabilityMapping: ...


class DependencyGraphProvider(Protocol):
    """TODO: build a code dependency graph and join it with a capability registry."""

    def build(self, repository: str, changed_files: list[str]) -> DependencyGraphResult: ...


class CapabilityTestPlanner(Protocol):
    """TODO: select golden cases whose capabilities intersect the mapping."""

    def plan(self, capabilities: list[str]) -> PlannedSelection: ...


class TestCaseGenerator(Protocol):
    """TODO: generate supplementary cases with an LLM."""

    def generate(self, capabilities: list[str], gaps: list[str]) -> GeneratedCases: ...


class GeneratedCaseValidator(Protocol):
    """TODO: validate generated cases, then promote them into the golden set."""

    def validate(self, cases: list[Any]) -> ValidationVerdict: ...


class NotImplementedDiffCapabilityMapper:
    """Stub that reports the missing feature instead of returning a fake mapping."""

    reason = "diff→capability mapping is not implemented"

    def map(self, diff_files: list[Any]) -> CapabilityMapping:
        return CapabilityMapping(status=NOT_IMPLEMENTED, reason=self.reason)


class NotImplementedDependencyGraphProvider:
    reason = "dependency graph + capability registry join is not implemented"

    def build(self, repository: str, changed_files: list[str]) -> DependencyGraphResult:
        return DependencyGraphResult(status=NOT_IMPLEMENTED, reason=self.reason)


class NotImplementedCapabilityTestPlanner:
    reason = "capability-based golden-case selection is not implemented"

    def plan(self, capabilities: list[str]) -> PlannedSelection:
        return PlannedSelection(status=NOT_IMPLEMENTED, reason=self.reason)


class NotImplementedTestCaseGenerator:
    reason = "LLM-generated supplementary cases are not implemented"

    def generate(self, capabilities: list[str], gaps: list[str]) -> GeneratedCases:
        return GeneratedCases(status=NOT_IMPLEMENTED, reason=self.reason)


class NotImplementedGeneratedCaseValidator:
    reason = "generated-case validation and promotion is not implemented"

    def validate(self, cases: list[Any]) -> ValidationVerdict:
        return ValidationVerdict(status=NOT_IMPLEMENTED, reason=self.reason)
