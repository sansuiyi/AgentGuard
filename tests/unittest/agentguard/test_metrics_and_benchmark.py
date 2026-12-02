"""Tests for dimension metrics, tiered gating and the labeled benchmark."""

from __future__ import annotations

from pathlib import Path

from agentguard.config.loader import load_config
from agentguard.core.enums import CaseStatus, DecisionStatus, Version
from agentguard.core.models import EvaluationResult, PairwiseResult, RiskDecision
from agentguard.dataset.loader import load_dataset
from agentguard.decision.merge_gate import merge_action
from agentguard.evaluation.aggregator import aggregate
from agentguard.evaluation.pairwise import compute_pairwise
from agentguard.evaluation.regression_benchmark import run_benchmark


def _result(case_id: str, passed: bool, score: float, summary: str) -> EvaluationResult:
    return EvaluationResult(
        case_id=case_id,
        version=Version.CANDIDATE,
        absolute_score=score,
        status=CaseStatus.PASS if passed else CaseStatus.FAIL,
        pairwise_result=PairwiseResult(summary=summary, regressed=summary == "regression"),
    )


def test_aggregate_exposes_dimensions_and_relative_regression() -> None:
    results = [
        _result("MEM-001", False, 0.5, "regression"),
        _result("MEM-002", True, 1.0, "both_pass"),
        _result("EMO-001", True, 1.0, "both_pass"),
    ]
    summary = aggregate(
        results,
        "run",
        {"MEM-001": "memory", "MEM-002": "memory", "EMO-001": "emotion"},
    )

    assert summary["relative_regression_rate"] == 0.3333
    assert summary["dimensions"]["memory"]["regressions"] == 1
    assert summary["dimensions"]["memory"]["pass_rate"] == 0.5
    assert summary["dimensions"]["emotion"]["pass_rate"] == 1.0


def test_merge_action_requests_human_review_for_review_tier() -> None:
    decision = RiskDecision(
        run_id="run",
        decision=DecisionStatus.REVIEW,
        decision_reason="P1 regression needs judgement",
        tier="human_review",
        human_review_required=True,
    )
    action = merge_action(decision)
    assert action["action"] == "require_human_review"
    assert action["human_review_required"] is True


def test_benchmark_reports_metrics_on_smoke_scale(
    repo_root: Path, dataset_dir: Path, tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.chdir(repo_root)
    config = load_config(
        overrides={"dataset_dir": str(dataset_dir), "output_dir": str(tmp_path)}
    )
    cases = load_dataset(dataset_dir)[:10]

    report = run_benchmark(config, cases, selection="full", run_id="bench-test")

    assert report["sample_size"] == 10
    aggregate_metrics = report["aggregate"]
    assert 0.0 <= aggregate_metrics["precision"] <= 1.0
    assert 0.0 <= aggregate_metrics["recall"] <= 1.0
    assert 0.0 <= aggregate_metrics["false_block_rate"] <= 1.0
    assert len(report["scenarios"]) == 7


def test_pairwise_marks_regression_only_when_base_passes() -> None:
    base = _result("MEM-001", True, 1.0, "")
    candidate = _result("MEM-001", False, 0.0, "")
    pairwise = compute_pairwise(base, candidate)
    assert pairwise.regressed is True
    assert pairwise.summary == "regression"
