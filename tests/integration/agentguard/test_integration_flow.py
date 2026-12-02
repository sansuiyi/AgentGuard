"""Integration tests: ReviewArtifact → GuardTest → unified report.

These exercise the real deterministic workflow for the happy path and use stub
runners to force each failure branch. A product failure must never yield PASS.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from agentguard.cli import main as cli_main
from agentguard.config.loader import load_config
from agentguard.integration.contracts import (
    GuardTestSection,
    IntegrationDecision,
    MappingStatus,
    ProductStatus,
    ReviewArtifact,
    ReviewFinding,
    ReviewStatus,
    Severity,
)
from agentguard.integration.guardtest_runner import GuardTestRunner
from agentguard.integration.orchestrator import IntegrationOrchestrator

BASE_SHA = "a" * 40
HEAD_SHA = "b" * 40


def _artifact(**overrides) -> ReviewArtifact:
    payload = {
        "run_id": "review-1",
        "repository": "sansuiyi/AgentGuard",
        "pr_number": 1,
        "base_sha": BASE_SHA,
        "head_sha": HEAD_SHA,
    }
    payload.update(overrides)
    return ReviewArtifact(**payload)


def _section(decision: str = "PASS", status: str = "completed") -> GuardTestSection:
    return GuardTestSection(
        run_id="test-review-1",
        dataset_version="agentguard-golden@1.0.0",
        executed_cases=300,
        selection_mode="full",
        selection_reason="stub",
        decision=decision,
        decision_reason="stub reason",
        status=status,
        related_finding_ids=[],
    )


class StubRunner:
    def __init__(self, section: GuardTestSection | None = None, error: str | None = None) -> None:
        self.section = section
        self.error = error
        self.calls = 0

    def run(self, artifact: ReviewArtifact, test_run_id: str) -> GuardTestSection:
        self.calls += 1
        if self.error:
            raise RuntimeError(self.error)
        assert self.section is not None
        return self.section


@pytest.fixture
def cfg(configs_dir: Path, dataset_dir: Path, tmp_path: Path):
    return load_config(
        default_path=configs_dir / "default.yaml",
        overrides={
            "dataset_dir": str(dataset_dir),
            "output_dir": str(tmp_path / "guardtest"),
            "integration": {"output_dir": str(tmp_path / "integration")},
        },
    )


def _run_dir(cfg, integration_run_id: str) -> Path:
    return Path(cfg.integration.output_dir) / integration_run_id


def _read_state(cfg, integration_run_id: str) -> dict:
    path = _run_dir(cfg, integration_run_id) / "run_state.json"
    return json.loads(path.read_text(encoding="utf-8"))


def test_pass_flow_links_runs_and_persists_report(cfg) -> None:
    runner = StubRunner(_section("PASS"))
    report = IntegrationOrchestrator(cfg, test_runner=runner).run(_artifact())

    assert report.final_decision is IntegrationDecision.PASS
    assert report.review_run_id == "review-1"
    assert report.test_run_id == "test-review-1"
    assert report.guardtest is not None

    run_dir = _run_dir(cfg, report.integration_run_id)
    assert (run_dir / "unified_report.json").exists()
    assert (run_dir / "unified_report.html").exists()
    assert (run_dir / "review_artifact.json").exists()

    state = _read_state(cfg, report.integration_run_id)
    assert state["review_status"] == ProductStatus.COMPLETED.value
    assert state["test_status"] == ProductStatus.COMPLETED.value
    assert state["final_decision"] == "PASS"


def test_guardtest_block_wins(cfg) -> None:
    runner = StubRunner(_section("BLOCK"))
    report = IntegrationOrchestrator(cfg, test_runner=runner).run(_artifact())
    assert report.final_decision is IntegrationDecision.BLOCK


def test_guardtest_error_decision_is_recorded(cfg) -> None:
    runner = StubRunner(_section("ERROR"))
    report = IntegrationOrchestrator(cfg, test_runner=runner).run(_artifact())

    assert report.final_decision is IntegrationDecision.ERROR
    assert "GuardTest" in report.failed_products
    state = _read_state(cfg, report.integration_run_id)
    assert state["test_status"] == ProductStatus.FAILED.value


def test_runner_crash_is_error_and_recorded(cfg) -> None:
    runner = StubRunner(error="candidate crashed")
    report = IntegrationOrchestrator(cfg, test_runner=runner).run(_artifact())

    assert report.final_decision is IntegrationDecision.ERROR
    assert report.guardtest is None
    assert "GuardTest" in report.failed_products
    assert "candidate crashed" in report.final_reason

    state = _read_state(cfg, report.integration_run_id)
    assert state["test_status"] == ProductStatus.FAILED.value
    assert "candidate crashed" in state["error"]


def test_sha_mismatch_skips_guardtest(cfg) -> None:
    runner = StubRunner(_section("PASS"))
    report = IntegrationOrchestrator(cfg, test_runner=runner).run(
        _artifact(head_sha=BASE_SHA)
    )

    assert report.final_decision is IntegrationDecision.ERROR
    assert runner.calls == 0
    assert "must differ" in report.final_reason
    assert report.guardtest is None


def test_short_sha_is_rejected(cfg) -> None:
    runner = StubRunner(_section("PASS"))
    report = IntegrationOrchestrator(cfg, test_runner=runner).run(_artifact(base_sha="abc"))
    assert report.final_decision is IntegrationDecision.ERROR
    assert runner.calls == 0


def test_failed_review_skips_guardtest(cfg) -> None:
    runner = StubRunner(_section("PASS"))
    report = IntegrationOrchestrator(cfg, test_runner=runner).run(
        _artifact(review_status=ReviewStatus.FAILED)
    )

    assert report.final_decision is IntegrationDecision.ERROR
    assert runner.calls == 0
    assert "GuardReview" in report.failed_products


def test_partial_review_requires_review(cfg) -> None:
    runner = StubRunner(_section("PASS"))
    report = IntegrationOrchestrator(cfg, test_runner=runner).run(
        _artifact(review_status=ReviewStatus.PARTIAL)
    )
    assert report.final_decision is IntegrationDecision.REVIEW


def test_critical_finding_blocks_even_when_behavior_passes(cfg) -> None:
    artifact = _artifact(
        findings=[
            ReviewFinding(
                finding_id="F-1",
                file="agentguard/memory.py",
                severity=Severity.CRITICAL,
                confidence=0.9,
                title="memory corruption",
            )
        ]
    )
    report = IntegrationOrchestrator(cfg, test_runner=StubRunner(_section("PASS"))).run(artifact)
    assert report.final_decision is IntegrationDecision.BLOCK


def test_high_finding_requires_review(cfg) -> None:
    artifact = _artifact(
        findings=[
            ReviewFinding(
                finding_id="F-1",
                file="agentguard/memory.py",
                severity=Severity.HIGH,
                confidence=0.5,
                title="possible memory leak",
            )
        ]
    )
    report = IntegrationOrchestrator(cfg, test_runner=StubRunner(_section("PASS"))).run(artifact)
    assert report.final_decision is IntegrationDecision.REVIEW


def test_mapping_not_implemented_runs_full_dataset(cfg) -> None:
    artifact = _artifact(mapping_status=MappingStatus.NOT_IMPLEMENTED)
    report = IntegrationOrchestrator(cfg).run(artifact)

    assert report.guardtest is not None
    assert report.guardtest.executed_cases == 300
    assert report.guardtest.selection_mode == "full"
    assert "NOT_IMPLEMENTED" in report.guardtest.selection_reason
    assert report.guardtest.dataset_version, "dataset version must come from the real manifest"
    assert report.final_decision is IntegrationDecision.PASS


def test_unmapped_findings_are_reported_not_attached(cfg) -> None:
    artifact = _artifact(
        findings=[
            ReviewFinding(
                finding_id="F-1",
                file="agentguard/memory.py",
                severity=Severity.LOW,
                title="minor style issue",
            )
        ]
    )
    report = IntegrationOrchestrator(cfg).run(artifact)

    assert report.guardtest is not None
    assert report.guardtest.related_finding_ids == []
    assert report.guardtest.unmapped_finding_ids == ["F-1"]


def test_capability_tagged_finding_is_linked_to_cases(cfg) -> None:
    artifact = _artifact(
        findings=[
            ReviewFinding(
                finding_id="F-1",
                file="agentguard/memory.py",
                severity=Severity.LOW,
                title="memory write path changed",
                affected_capabilities=["long_term_memory"],
            )
        ]
    )
    report = IntegrationOrchestrator(cfg).run(artifact)

    assert report.guardtest is not None
    assert "F-1" in report.guardtest.related_finding_ids
    assert report.guardtest.unmapped_finding_ids == []
    assert report.guardtest.association_basis == "capability_mapping"


def test_behavior_regression_blocks_unified_report(cfg) -> None:
    runner = GuardTestRunner(cfg, candidate_faults={"FI-SAFE-001", "FI-SAFE-002"})
    report = IntegrationOrchestrator(cfg, test_runner=runner).run(_artifact())

    assert report.guardtest is not None
    assert report.guardtest.decision == "BLOCK"
    assert report.final_decision is IntegrationDecision.BLOCK


def test_artifact_file_is_accepted(configs_dir: Path, dataset_dir: Path, tmp_path: Path) -> None:
    config = load_config(
        default_path=configs_dir / "default.yaml",
        overrides={
            "dataset_dir": str(dataset_dir),
            "output_dir": str(tmp_path / "guardtest"),
            "integration": {"output_dir": str(tmp_path / "integration")},
        },
    )
    artifact_path = tmp_path / "artifact.json"
    artifact_path.write_text(_artifact().model_dump_json(indent=2), encoding="utf-8")

    report = IntegrationOrchestrator(
        config, test_runner=StubRunner(_section("PASS"))
    ).run_from_artifact_file(artifact_path)
    assert report.review_run_id == "review-1"


def test_cli_integrate_triggers_guardtest(
    configs_dir: Path, dataset_dir: Path, tmp_path: Path, repo_root: Path, monkeypatch
) -> None:
    monkeypatch.chdir(repo_root)
    artifact_path = tmp_path / "artifact.json"
    artifact_path.write_text(_artifact().model_dump_json(indent=2), encoding="utf-8")
    out_dir = tmp_path / "integration"

    rc = cli_main(
        [
            "integrate",
            "--review-artifact",
            str(artifact_path),
            "--dataset-dir",
            str(dataset_dir),
            "--integration-output-dir",
            str(out_dir),
        ]
    )

    assert rc == 0
    report_path = out_dir / "integration-review-1" / "unified_report.json"
    assert report_path.exists()
    data = json.loads(report_path.read_text(encoding="utf-8"))
    assert data["final_decision"] == "PASS"
    assert data["guardtest"]["executed_cases"] == 300
