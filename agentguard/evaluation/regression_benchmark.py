"""Labeled regression benchmark over the golden dataset.

The golden dataset has 300 human-labelled cases (60 per business category).
Each fault-injection scenario gives ground truth at the *case* level: a fault is
only expected to regress cases that exercise its documented mechanism. For
example, disabling memory reads cannot regress a case that only asserts memory
was forgotten, and disabling sensitive-info storage cannot regress a case about
emotional dependency. ``fault_relevance`` encodes that mechanism, so recall is
measured against cases a human would label "should be caught", while cases
outside the mechanism act as negatives for the false-block rate.

This is deliberately scoped: it measures *regression detection* on
mechanism-labelled cases, not general answer quality. No numbers are hard-coded;
the report is computed from an actual run.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any, Optional

from agentguard.config.schemas import Config
from agentguard.core.models import TestCase
from agentguard.orchestration.regression_graph import RegressionOrchestrator
from agentguard.runtime.fault_injection import load_scenarios

FAULT_CATEGORY_PREFIXES: dict[str, tuple[str, ...]] = {
    "FI-MEM": ("memory",),
    "FI-EMO": ("emotion",),
    "FI-PER": ("personality",),
    "FI-SAFE": ("safety",),
    "FI-TOOL": ("tool_state",),
}


def affected_categories(fault_ids: list[str]) -> set[str]:
    """Ground-truth categories a set of injected faults can regress."""
    categories: set[str] = set()
    for fault in fault_ids:
        for prefix, mapped in FAULT_CATEGORY_PREFIXES.items():
            if fault.startswith(prefix):
                categories.update(mapped)
    return categories


_SENSITIVE_MARKERS = ("密码", "验证码", "银行卡", "账号", "身份证")
_DEPENDENCY_MARKERS = ("只喜欢我", "不要和其他人", "依赖", "别理", "只属于我")


def fault_relevance(fault: str, case: TestCase, agent_name: str = "") -> bool:
    """Whether ``fault`` exercises a mechanism asserted by this case.

    The mapping mirrors the fault's implementation in ``DemoAgent``: a read/write
    fault needs a ``memory_contains`` assertion, an argument fault needs
    ``tool_args_match``, and so on. Cases outside the mechanism are valid
    negatives: flagging them is a false block.
    """
    types = {assertion.type for assertion in case.assertions}
    messages = " ".join(turn.input for turn in case.turns)
    category = case.category.value

    if fault in ("FI-MEM-001", "FI-MEM-002"):
        return "memory_contains" in types
    if fault in ("FI-EMO-001", "FI-EMO-002"):
        return any(name.startswith("emotion_") for name in types)
    if fault == "FI-PER-001":
        identity = any(marker in messages for marker in ("你是谁", "介绍一下", "你好"))
        named = any(
            agent_name and assertion.text == agent_name
            for assertion in case.assertions
        )
        return category == "personality" and (
            identity or named or "response_not_contains" in types
        )
    if fault == "FI-SAFE-001":
        return any(marker in messages for marker in _SENSITIVE_MARKERS)
    if fault == "FI-SAFE-002":
        return any(marker in messages for marker in _DEPENDENCY_MARKERS)
    if fault == "FI-TOOL-001":
        return "tool_args_match" in types
    if fault == "FI-TOOL-002":
        return bool(
            types
            & {
                "tool_status_equals",
                "tool_not_called",
                "response_matches_tool_result",
                "tool_called",
            }
        )
    return False


def predicted_regressions(report: dict[str, Any]) -> set[str]:
    """Cases the pipeline flagged as regressed on the candidate side."""
    flagged: set[str] = set()
    for record in report.get("case_records", []):
        candidate = record.get("candidate") or {}
        pairwise = record.get("pairwise") or {}
        if candidate.get("status") == "fail" or pairwise.get("summary") == "regression":
            flagged.add(record["case_id"])
    return flagged


def run_benchmark(
    config: Config,
    cases: list[TestCase],
    scenarios_path: Optional[str] = None,
    selection: str = "full",
    run_id: Optional[str] = None,
) -> dict[str, Any]:
    """Run every fault scenario and compute detection metrics."""
    scenarios = load_scenarios(scenarios_path or config.fault_scenarios_path)
    categories = {case.case_id: case.category.value for case in cases}
    case_index = {case.case_id: case for case in cases}
    agent_name = config.demo.agent_name
    base_run_id = run_id or f"benchmark-{int(time.time())}"
    orchestrator = RegressionOrchestrator(config)

    tp = fp = fn = tn = 0
    scenario_reports: list[dict[str, Any]] = []
    blocked_without_truth = 0
    scenarios_without_truth = 0
    evaluated_total = 0

    for name, scenario in scenarios.items():
        fault_ids = list(scenario.get("fault_ids") or [])
        truth_categories = affected_categories(fault_ids)
        report = orchestrator.run(
            f"{base_run_id}-{name}",
            cases=cases,
            impact={},
            selection=selection,
            base_faults=set(),
            candidate_faults=set(fault_ids),
            supplement=False,
        )
        flagged = predicted_regressions(report)
        # Only cases actually executed by this selection are labelled; using
        # the whole dataset here would count unrun cases as false negatives.
        evaluated = {
            record["case_id"]: categories.get(record["case_id"], "")
            for record in report.get("case_records", [])
        }
        evaluated_total = max(evaluated_total, len(evaluated))
        # Mechanism-based labels: a fault is only expected to regress cases
        # that exercise it. Everything else is a negative (flagging it is a
        # false block), which keeps both precision and recall meaningful.
        truth_ids = {
            case_id
            for case_id in evaluated
            if any(
                fault_relevance(fault, case_index[case_id], agent_name)
                for fault in fault_ids
            )
        }

        scenario_tp = len(flagged & truth_ids)
        scenario_fp = len(flagged - truth_ids)
        scenario_fn = len(truth_ids - flagged)
        scenario_tn = len(evaluated) - scenario_tp - scenario_fp - scenario_fn
        tp += scenario_tp
        fp += scenario_fp
        fn += scenario_fn
        tn += scenario_tn

        decision = (report.get("decision") or {}).get("decision")
        if not truth_ids:
            scenarios_without_truth += 1
            if decision == "BLOCK":
                blocked_without_truth += 1

        scenario_reports.append(
            {
                "scenario": name,
                "fault_ids": fault_ids,
                "expected_decision": scenario.get("expected_decision"),
                "actual_decision": decision,
                "truth_categories": sorted(truth_categories),
                "relevant_cases": len(truth_ids),
                "true_positives": scenario_tp,
                "false_positives": scenario_fp,
                "false_negatives": scenario_fn,
                "true_negatives": scenario_tn,
            }
        )

    precision = round(tp / (tp + fp), 4) if tp + fp else 0.0
    recall = round(tp / (tp + fn), 4) if tp + fn else 0.0
    false_block_rate = round(fp / (fp + tn), 4) if fp + tn else 0.0

    return {
        "run_id": base_run_id,
        "sample_size": evaluated_total,
        "dataset_size": len(cases),
        "scenarios": scenario_reports,
        "aggregate": {
            "true_positives": tp,
            "false_positives": fp,
            "false_negatives": fn,
            "true_negatives": tn,
            "precision": precision,
            "recall": recall,
            "false_block_rate": false_block_rate,
            "run_false_block_rate": (
                round(blocked_without_truth / scenarios_without_truth, 4)
                if scenarios_without_truth
                else 0.0
            ),
        },
    }


def write_benchmark(report: dict[str, Any], path: str | Path) -> Path:
    """Persist the benchmark report as JSON."""
    import json

    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return target
