"""Unified report writers (JSON + self-contained HTML).

Both product sections are rendered from the typed model, so no string assembly of
risk conclusions is involved: the decision is already resolved by
``agentguard.integration.policy``.
"""

from __future__ import annotations

import html
from pathlib import Path

from agentguard.integration.contracts import GuardTestSection, UnifiedReport

_DECISION_COLORS = {
    "PASS": "#16a34a",
    "REVIEW": "#d97706",
    "BLOCK": "#dc2626",
    "ERROR": "#6b7280",
}

_SEVERITY_COLORS = {
    "low": "#16a34a",
    "medium": "#d97706",
    "high": "#ea580c",
    "critical": "#dc2626",
}


def _badge(text: str, color: str) -> str:
    style = (
        f"background:{color};color:#fff;padding:2px 10px;"
        "border-radius:12px;font-size:12px;font-weight:600"
    )
    return f'<span style="{style}">{html.escape(text)}</span>'


def _finding_rows(report: UnifiedReport) -> str:
    rows = []
    for finding in report.review.findings:
        severity = finding.severity.value
        rows.append(
            "<tr>"
            f"<td><code>{html.escape(finding.finding_id)}</code></td>"
            f"<td>{html.escape(finding.file)}"
            f"{':' + str(finding.line_number) if finding.line_number else ''}</td>"
            f"<td>{html.escape(finding.title)}</td>"
            f"<td>{_badge(severity, _SEVERITY_COLORS.get(severity, '#6b7280'))}</td>"
            f"<td>{finding.confidence:.2f}</td>"
            f"<td>{html.escape(finding.verification_note or ('verified' if finding.verified else 'unverified'))}</td>"
            "</tr>"
        )
    return "".join(rows)


def _failed_case_rows(section: GuardTestSection) -> str:
    rows = []
    for case in section.failed_cases:
        rows.append(
            "<tr>"
            f"<td><code>{html.escape(case.case_id)}</code></td>"
            f"<td>{html.escape(case.title)}</td>"
            f"<td>{html.escape(case.category)}</td>"
            f"<td>{html.escape(case.base_status)}</td>"
            f"<td>{html.escape(case.candidate_status)}</td>"
            f"<td>{html.escape(', '.join(case.related_finding_ids) or '-')}</td>"
            "</tr>"
        )
    return "".join(rows)


def render_unified_html(report: UnifiedReport) -> str:
    decision = report.final_decision.value
    guardtest = report.guardtest
    decision_badge = _badge(decision, _DECISION_COLORS.get(decision, "#6b7280"))
    severity_badge = _badge(
        report.review.max_severity.value,
        _SEVERITY_COLORS.get(report.review.max_severity.value, "#6b7280"),
    )

    if guardtest is not None:
        test_cards = f"""
<div class="cards">
<div class="card"><div class="label">执行用例</div><div class="value">{guardtest.executed_cases}</div></div>
<div class="card"><div class="label">Base 通过</div><div class="value">{guardtest.base_passed}</div></div>
<div class="card"><div class="label">Candidate 通过</div><div class="value">{guardtest.candidate_passed}</div></div>
<div class="card"><div class="label">回归</div><div class="value">{len(guardtest.regressed_case_ids)}</div></div>
<div class="card">
<div class="label">P0 / P1</div>
<div class="value">{guardtest.p0_count} / {guardtest.p1_count}</div>
</div>
</div>
<div class="reason"><strong>GuardTest 决策：</strong>
{_badge(guardtest.decision, _DECISION_COLORS.get(guardtest.decision, '#6b7280'))}
{html.escape(guardtest.decision_reason)}<br>
<strong>选例依据：</strong>{html.escape(guardtest.selection_reason)}
· 数据集 {html.escape(guardtest.dataset_version or 'unknown')}
· 关联依据 {html.escape(guardtest.association_basis)}</div>
<table>
<thead><tr><th>失败用例</th><th>标题</th><th>能力</th><th>Base</th><th>Candidate</th><th>关联 Finding</th></tr></thead>
<tbody>{_failed_case_rows(guardtest)}</tbody>
</table>
"""
    else:
        test_cards = (
            '<div class="reason"><strong>GuardTest：</strong>未执行或未产生结果，'
            "因此最终结论不可能是 PASS。</div>"
        )

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>AgentGuard 统一审查报告 — {html.escape(report.integration_run_id)}</title>
<style>
body {{ font-family: -apple-system, "Segoe UI", "Microsoft YaHei", sans-serif;
        margin: 0; background: #f5f6f8; color: #1f2937; }}
.container {{ max-width: 1080px; margin: 0 auto; padding: 24px; }}
h1 {{ font-size: 22px; margin: 0 0 4px; }}
h2 {{ font-size: 17px; margin: 28px 0 12px; }}
.sub {{ color: #6b7280; font-size: 13px; margin-bottom: 20px; }}
.cards {{ display: flex; gap: 16px; flex-wrap: wrap; margin-bottom: 16px; }}
.card {{ background: #fff; border: 1px solid #e5e7eb; border-radius: 10px; padding: 14px 18px; min-width: 140px; }}
.card .label {{ font-size: 12px; color: #6b7280; }}
.card .value {{ font-size: 24px; font-weight: 700; margin-top: 4px; }}
.reason {{ background: #fff; border: 1px solid #e5e7eb; border-radius: 10px;
          padding: 14px 20px; margin-bottom: 20px; font-size: 14px; }}
table {{ width: 100%; border-collapse: collapse; background: #fff;
        border: 1px solid #e5e7eb; border-radius: 10px; overflow: hidden; }}
th, td {{ text-align: left; padding: 9px 12px; border-bottom: 1px solid #eef0f3; font-size: 13px; }}
th {{ background: #f9fafb; color: #374151; font-weight: 600; }}
code {{ background: #f3f4f6; padding: 1px 6px; border-radius: 4px; }}
</style>
</head>
<body>
<div class="container">
<h1>AgentGuard 统一审查报告</h1>
<div class="sub">
Integration: <code>{html.escape(report.integration_run_id)}</code>
· GuardReview: <code>{html.escape(report.review_run_id)}</code>
· GuardTest: <code>{html.escape(report.test_run_id or '-')}</code>
· {html.escape(report.created_at)}
</div>

<div class="cards">
<div class="card"><div class="label">最终结论</div><div class="value">{decision_badge}</div></div>
<div class="card"><div class="label">Findings</div><div class="value">{len(report.review.findings)}</div></div>
<div class="card"><div class="label">最高风险</div><div class="value">{severity_badge}</div></div>
</div>
<div class="reason"><strong>结论依据：</strong>{html.escape(report.final_reason)}</div>

<h2>GuardReview 代码风险</h2>
<div class="reason">
仓库 <code>{html.escape(report.review.repository or '-')}</code>
· PR {report.review.pr_number if report.review.pr_number is not None else '-'}
· Base <code>{html.escape(report.review.base_sha)}</code>
· Head <code>{html.escape(report.review.head_sha)}</code>
· 状态 {html.escape(report.review.review_status.value)}
</div>
<table>
<thead><tr><th>ID</th><th>位置</th><th>标题</th><th>严重度</th><th>置信度</th><th>复核</th></tr></thead>
<tbody>{_finding_rows(report)}</tbody>
</table>

<h2>GuardTest 行为回归</h2>
{test_cards}
</div>
</body>
</html>"""


def write_unified_report(report: UnifiedReport, run_dir: str | Path) -> dict[str, Path]:
    """Write the unified JSON + HTML report into ``run_dir``."""
    directory = Path(run_dir)
    directory.mkdir(parents=True, exist_ok=True)
    json_path = directory / "unified_report.json"
    html_path = directory / "unified_report.html"
    json_path.write_text(report.model_dump_json(indent=2), encoding="utf-8")
    html_path.write_text(render_unified_html(report), encoding="utf-8")
    return {"json": json_path, "html": html_path}
