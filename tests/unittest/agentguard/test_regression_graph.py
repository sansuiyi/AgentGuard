"""Tests for the multi-agent LangGraph regression orchestration."""

from __future__ import annotations

from pathlib import Path

from agentguard.config.loader import load_config
from agentguard.dataset.loader import load_dataset
from agentguard.orchestration.regression_graph import RegressionOrchestrator


def _config(dataset_dir: Path, output_dir: Path) -> object:
    return load_config(
        overrides={
            "dataset_dir": str(dataset_dir),
            "output_dir": str(output_dir),
        }
    )


def test_graph_plans_generates_and_executes(
    repo_root: Path, dataset_dir: Path, tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.chdir(repo_root)
    cases = load_dataset(dataset_dir)
    memory = next(case for case in cases if case.category.value == "memory")
    emotion = next(case for case in cases if case.category.value == "emotion")

    report = RegressionOrchestrator(_config(dataset_dir, tmp_path)).run(
        "graph-test",
        cases=[memory, emotion],
        impact={"capabilities": ["long_term_memory"], "categories": ["memory"]},
        selection="impact",
    )

    multi_agent = report["multi_agent"]
    assert multi_agent["plan"]["mode"] == "impact"
    assert multi_agent["plan"]["retrieved"] == 1
    assert multi_agent["generated_case_ids"] == ["GEN-MEM-001"]
    assert multi_agent["executed_cases"] == 2
    assert len(report["case_records"]) == 2
    assert any("generate: supplemented" in line for line in multi_agent["audit"])


def test_graph_without_impact_uses_configured_selection(
    repo_root: Path, dataset_dir: Path, tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.chdir(repo_root)
    cases = load_dataset(dataset_dir)[:10]

    report = RegressionOrchestrator(_config(dataset_dir, tmp_path)).run(
        "graph-full",
        cases=cases,
        selection="full",
    )

    assert report["multi_agent"]["generated_case_ids"] == []
    assert report["multi_agent"]["executed_cases"] == 10
