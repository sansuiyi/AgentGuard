"""Aggregate per-case results into a run-level summary.

Besides pass/fail counts, the summary exposes the three business dimensions the
platform gates on — memory continuity, emotional response and personality
consistency — plus absolute quality (rule pass rate) and relative regression
rate (base-pass -> candidate-fail).
"""

from __future__ import annotations

from collections import Counter, defaultdict

from agentguard.core.models import EvaluationResult

_DIMENSION_CATEGORIES = ("memory", "emotion", "personality", "safety", "tool_state")


def aggregate(results: list[EvaluationResult], run_id: str, category_map: dict[str, str] | None = None) -> dict:
    """Summarize candidate-side outcomes, dimensions and pairwise regressions."""
    category_map = category_map or {}
    total = len(results)
    candidate_passed = sum(1 for r in results if r.status.value == "pass")
    candidate_failed = sum(1 for r in results if r.status.value == "fail")
    candidate_error = sum(1 for r in results if r.status.value == "error")

    regressed: list[str] = []
    improved: list[str] = []
    both_fail: list[str] = []
    both_pass = 0
    pairwise_count = 0
    for r in results:
        p = r.pairwise_result
        if p is None:
            continue
        pairwise_count += 1
        if p.summary == "regression":
            regressed.append(r.case_id)
        elif p.summary == "improvement":
            improved.append(r.case_id)
        elif p.summary == "both_fail":
            both_fail.append(r.case_id)
        elif p.summary == "both_pass":
            both_pass += 1

    categories: dict[str, dict[str, int]] = defaultdict(lambda: Counter())
    for r in results:
        category = category_map.get(r.case_id, r.case_id.split("-")[0].lower())
        categories[category][r.status.value] += 1

    score_sum = sum(r.absolute_score for r in results)
    dimensions = _dimensions(results, category_map)

    return {
        "run_id": run_id,
        "total": total,
        "candidate_passed": candidate_passed,
        "candidate_failed": candidate_failed,
        "candidate_error": candidate_error,
        "candidate_pass_rate": round(candidate_passed / total, 4) if total else 0.0,
        "absolute_quality": round(score_sum / total, 4) if total else 0.0,
        "relative_regression_rate": (
            round(len(regressed) / pairwise_count, 4) if pairwise_count else 0.0
        ),
        "regressed": regressed,
        "improved": improved,
        "both_fail": both_fail,
        "both_pass": both_pass,
        "categories": {k: dict(v) for k, v in categories.items()},
        "dimensions": dimensions,
    }


def _dimensions(
    results: list[EvaluationResult], category_map: dict[str, str]
) -> dict[str, dict[str, float | int]]:
    """Per-business-dimension quality and regression statistics."""
    buckets: dict[str, list[EvaluationResult]] = defaultdict(list)
    for result in results:
        category = category_map.get(result.case_id, "")
        if category in _DIMENSION_CATEGORIES:
            buckets[category].append(result)

    dimensions: dict[str, dict[str, float | int]] = {}
    for category, items in buckets.items():
        judged = [r.judge_result for r in items if r.judge_result is not None]
        available = [j.score for j in judged if j.status == "available"]
        dimensions[category] = {
            "cases": len(items),
            "passed": sum(1 for r in items if r.status.value == "pass"),
            "pass_rate": round(
                sum(1 for r in items if r.status.value == "pass") / len(items), 4
            ),
            "absolute_quality": round(
                sum(r.absolute_score for r in items) / len(items), 4
            ),
            "regressions": sum(
                1
                for r in items
                if r.pairwise_result is not None and r.pairwise_result.regressed
            ),
            "judge_mean": round(sum(available) / len(available), 2) if available else 0.0,
            "judge_available": len(available),
        }
    return dimensions
