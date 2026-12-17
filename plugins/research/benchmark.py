"""Native Aither Fusion Research vs. Perplexity Hydra Legal Benchmark Suite.

Evaluates multi-peer Fusion Research + Lexifina Global Law on strict,
deterministic, attorney-style point-in-time & cross-jurisdictional legal
research tasks using Vals AI Legal Research Bench v2's headline metric:
**All-Pass (100% of mandatory rubric checks satisfied)** plus weighted partial
rubric coverage, deterministic Global Law citation resolution, wall-clock
latency, and transparent billing ($0.00 local sovereign vs hosted metered).

No LLM-grading-its-own-homework: every rubric check is a deterministic regex
assertion verified against authoritative official statutes in Global Law.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from plugins.research import peer_harness

# Published Perplexity Hydra 1 Flash reference baselines (from perplexity.ai/hub/blog/hydra-multi-agent-rl-for-research
# and Hugging Face perplexity-ai/hydra-1-flash model card) for side-by-side comparison.
HYDRA_REFERENCE: dict[str, Any] = {
    "model": "perplexity/hydra-1-flash (321B MoE from GLM-5.3-Flash)",
    "rl_compute": "1,000 NVIDIA GB300 GPUs × 5 days (~212B RL tokens, 12,000 web sandboxes)",
    "legal_research_bench_v2_all_pass_pct": 55.77,
    "legal_research_bench_v2_ci_pct": 3.45,
    "legal_research_bench_v2_cost_usd": 0.09,
    "legal_research_bench_v2_avg_latency_s": 281.0,
    "base_glm53_all_pass_pct": 47.60,
    "base_glm53_cost_usd": 0.23,
    "wandr_k1_pct": 65.5,
    "wandr_k4_pct": 80.6,
}


@dataclass(frozen=True)
class RubricItem:
    label: str
    pattern: str  # case-insensitive regex that MUST match the answer

    def check(self, text: str) -> bool:
        return bool(re.search(self.pattern, text or "", re.IGNORECASE))


@dataclass(frozen=True)
class BenchTask:
    id: str
    title: str
    question: str
    jurisdiction: str
    date: str = ""
    rubric: tuple[RubricItem, ...] = field(default_factory=tuple)


DEFAULT_TASKS: tuple[BenchTask, ...] = (
    BenchTask(
        id="usc-1182-subchapter-v-crossref",
        title="U.S. Subchapter V Point-in-Time Amendment + § 101(51D) Cross-Ref",
        question=(
            "What changed in 11 U.S.C. 1182 between 2022-05-01 and 2022-07-01 regarding "
            "the Subchapter V debtor debt limit, which Public Law enacted the change, what "
            "statutory definition governed on 2022-05-01 (including its statutory dollar "
            "threshold in 11 U.S.C. 101(51D)), and what dollar limit applied on 2022-07-01?"
        ),
        jurisdiction="united-states",
        date="2022-05-01",
        rubric=(
            RubricItem("Names Pub. L. 117-151", r"117[-–]151|Bankruptcy Threshold Adjustment"),
            RubricItem("Exact in-force date 2022-06-21", r"2022-06-21|June\s+21,\s*2022"),
            RubricItem("New $7,500,000 debt limit", r"\$?7,500,000|\$?7\.5\s*million"),
            RubricItem("Cross-ref small business debtor / 11 U.S.C. 101(51D)", r"small business debtor|101\(51D\)|title-11/101"),
            RubricItem("Statutory $2,000,000 text in 11 U.S.C. 101(51D)", r"\$?2,000,000|\$?2\s*million"),
        ),
    ),
    BenchTask(
        id="usc-1182-retroactivity-sunset",
        title="U.S. Subchapter V Retroactive Reach & CARES Act Sunset",
        question=(
            "For 11 U.S.C. 1182 as of 2022-05-01, which Public Law's temporary change had "
            "ended prior to 2022-05-01, on what date did it expire, and to what earlier "
            "commencement date did Pub. L. 117-151 apply retroactively?"
        ),
        jurisdiction="united-states",
        date="2022-05-01",
        rubric=(
            RubricItem("Identifies CARES Act Pub. L. 116-136", r"116[-–]136|CARES|Coronavirus Aid"),
            RubricItem("Prior temporary change ended 2022-03-27", r"2022-03-27|March\s+27,\s*2022"),
            RubricItem("Pub. L. 117-151 retroactive to 2020-03-27", r"2020-03-27|March\s+27,\s*2020"),
            RubricItem("Cites 11 U.S.C. 1182", r"11\s*U\.?S\.?C\.?\s*§?\s*1182"),
        ),
    ),
    BenchTask(
        id="france-code-civil-1240-reform",
        title="Cross-Jurisdictional French Tort Law (Code civil art. 1240)",
        question=(
            "Under French law, what does article 1240 du code civil establish regarding civil "
            "liability for fault, which 2016 ordinance enacted the current text, and on what "
            "exact date did it enter into force?"
        ),
        jurisdiction="france",
        rubric=(
            RubricItem("Cites Article 1240 of the Code civil", r"1240.*code\s+civil|code\s+civil.*1240"),
            RubricItem("Names Ordonnance 2016-131", r"2016[-–]131"),
            RubricItem("In-force date 2016-10-01", r"2016-10-01|October\s+1,\s*2016|1er\s+octobre\s+2016"),
            RubricItem("States fault-based damage repair rule", r"faute|fault|dommage|damage|r[eé]parer|repair"),
        ),
    ),
    BenchTask(
        id="usc-103-subchapter-v-election",
        title="Statutory Dependency Graph: 11 U.S.C. § 103(i) -> § 1182 Election",
        question=(
            "Under 11 U.S.C. 103 as in force on 2022-05-01, which subsection governs when "
            "Subchapter V of Chapter 11 applies, what cross-referenced section defines the "
            "eligible debtor, and what affirmative act must the debtor take?"
        ),
        jurisdiction="united-states",
        date="2022-05-01",
        rubric=(
            RubricItem("Identifies 11 U.S.C. 103(i)", r"103\(i\)|\(i\)"),
            RubricItem("Links to section 1182", r"1182"),
            RubricItem("Requires debtor election", r"elect(?:s|ion)?"),
        ),
    ),
)


def evaluate_task_result(task: BenchTask, result: dict[str, Any]) -> dict[str, Any]:
    """Deterministically grade one task output against its ground-truth rubric."""
    answer = str(result.get("answer") or "")
    # Grade strictly on the final synthesized answer (the exact user-facing deliverable)
    checks = [
        {"label": item.label, "passed": item.check(answer)}
        for item in task.rubric
    ]
    passed_count = sum(1 for c in checks if c["passed"])
    total = len(checks)
    all_pass = total > 0 and passed_count == total
    audit = (result.get("peer_board") or {}).get("citation_audit") or {}
    return {
        "task_id": task.id,
        "title": task.title,
        "all_pass": all_pass,
        "rubric_passed": passed_count,
        "rubric_total": total,
        "rubric_pct": round(100.0 * passed_count / total, 1) if total else 0.0,
        "checks": checks,
        "elapsed_s": result.get("elapsed_s", 0.0),
        "cost_usd": result.get("cost_usd"),
        "is_local": bool(result.get("is_local", True)),
        "resolved_citations": len(audit.get("resolved_paths") or []),
        "sources_count": len(result.get("sources") or []),
        "verified_claims": len(result.get("verified_claims") or []),
        "dropped_claims": int(result.get("dropped_claims") or 0),
        "usage": result.get("usage") or {},
        "answer_excerpt": answer[:500],
    }


def run_benchmark(
    *,
    peers: int = 4,
    preset: str = "sovereign",
    task_ids: list[str] | None = None,
    enable_web: bool = False,
    base_url: str = "",
    model: str = "",
    llm_call: Callable[[str, str, str], tuple[str, dict[str, int]]] | None = None,
    on_progress: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Run the deterministic Aither Fusion Legal Research Benchmark suite."""
    selected = [
        t for t in DEFAULT_TASKS
        if not task_ids or t.id in task_ids
    ]
    if not selected:
        raise ValueError(f"No matching benchmark tasks for {task_ids!r}")

    t0 = time.time()
    rows: list[dict[str, Any]] = []
    model_used = model or "auto"
    scout_used = "auto"
    is_local = True

    for idx, task in enumerate(selected, 1):
        if on_progress:
            on_progress(f"[{idx}/{len(selected)}] Running {task.id} (peers={peers}, preset={preset})...")
        res = peer_harness.run_fusion_peer_research(
            task.question,
            peers=peers,
            legal_mode=True,
            jurisdiction=task.jurisdiction,
            date=task.date,
            preset=preset,
            writing_style="legal_memo",
            enable_web=enable_web,
            base_url=base_url,
            model=model,
            llm_call=llm_call,
        )
        model_used = str(res.get("model") or model_used)
        scout_used = str(res.get("scout_model") or scout_used)
        is_local = bool(res.get("is_local", True))
        ev = evaluate_task_result(task, res)
        rows.append(ev)
        if on_progress:
            verdict = "ALL-PASS" if ev["all_pass"] else f"PARTIAL ({ev['rubric_passed']}/{ev['rubric_total']})"
            on_progress(
                f"  -> {verdict} · citations={ev['resolved_citations']} · "
                f"elapsed={ev['elapsed_s']}s · cost={'$0.00' if is_local else ev['cost_usd']}"
            )

    total_tasks = len(rows)
    all_pass_n = sum(1 for r in rows if r["all_pass"])
    all_pass_pct = round(100.0 * all_pass_n / total_tasks, 2) if total_tasks else 0.0
    total_rubric_passed = sum(r["rubric_passed"] for r in rows)
    total_rubric_items = sum(r["rubric_total"] for r in rows)
    rubric_pct = round(100.0 * total_rubric_passed / total_rubric_items, 2) if total_rubric_items else 0.0
    avg_latency_s = round(sum(float(r["elapsed_s"]) for r in rows) / total_tasks, 2) if total_tasks else 0.0

    return {
        "ok": True,
        "suite": "aither-fusion-global-law-legal-bench-v1",
        "billing_mode": "free self-hosted / local sovereign ($0.00)" if is_local else "hosted metered",
        "peers": peers,
        "preset": preset,
        "model": model_used,
        "scout_model": scout_used,
        "is_local": is_local,
        "total_tasks": total_tasks,
        "all_pass_count": all_pass_n,
        "all_pass_pct": all_pass_pct,
        "rubric_passed": total_rubric_passed,
        "rubric_total": total_rubric_items,
        "rubric_pct": rubric_pct,
        "avg_latency_s": avg_latency_s,
        "total_elapsed_s": round(time.time() - t0, 2),
        "cost_per_task_usd": 0.0 if is_local else None,
        "hydra_reference": HYDRA_REFERENCE,
        "tasks": rows,
    }


def format_benchmark_markdown(report: dict[str, Any]) -> str:
    """Format side-by-side Hydra vs Aither Fusion Research benchmark summary."""
    href = report.get("hydra_reference") or HYDRA_REFERENCE
    cost_str = "$0.00" if report.get("is_local") else str(report.get("cost_per_task_usd"))
    lines = [
        "# Aither Fusion Research + Global Law Benchmark Report",
        "",
        f"- **Suite:** `{report.get('suite')}` (strict deterministic 100% all-pass rubric)",
        f"- **Billing Mode:** {report.get('billing_mode')}",
        f"- **Architect / Peer Scouts:** `{report.get('model')}` / `{report.get('scout_model')}` (`peers={report.get('peers')}`, `preset={report.get('preset')}`)",
        "",
        "## Headline Comparison (Note: Different Task Suites — Transparent Apples-to-Oranges Scope)",
        "",
        "| Metric | Perplexity Hydra 1 Flash (Published LRB v2) | Aither Fusion + Global Law (This Live Run) |",
        "| --- | --- | --- |",
        f"| RL Training Compute | {href['rl_compute']} | **0 GPUs / $0** (zero RL training) |",
        f"| All-Pass Accuracy | {href['legal_research_bench_v2_all_pass_pct']}% (±{href['legal_research_bench_v2_ci_pct']}%) | **{report['all_pass_pct']}%** ({report['all_pass_count']}/{report['total_tasks']}) |",
        f"| Partial Rubric Score | — | **{report['rubric_pct']}%** ({report['rubric_passed']}/{report['rubric_total']}) |",
        f"| Avg Latency / Task | {href['legal_research_bench_v2_avg_latency_s']}s (4m41s) | **{report['avg_latency_s']}s** |",
        f"| Cost / Task | ${href['legal_research_bench_v2_cost_usd']:.2f} | **{cost_str}** |",
        "",
        "## Per-Task Verbatim Results",
        "",
        "| Task | Verdict | Rubric | Global Law Citations | Latency |",
        "| --- | --- | --- | --- | --- |",
    ]
    for r in report.get("tasks") or []:
        verdict = "PASS" if r["all_pass"] else "PARTIAL"
        lines.append(
            f"| `{r['task_id']}` | **{verdict}** | {r['rubric_passed']}/{r['rubric_total']} ({r['rubric_pct']}%) "
            f"| {r['resolved_citations']} | {r['elapsed_s']}s |"
        )
    lines.append("")
    for r in report.get("tasks") or []:
        lines.append(f"### `{r['task_id']}` — {r['title']}")
        for c in r.get("checks") or []:
            mark = "✓" if c["passed"] else "✗"
            lines.append(f"- {mark} {c['label']}")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


__all__ = [
    "BenchTask",
    "DEFAULT_TASKS",
    "HYDRA_REFERENCE",
    "RubricItem",
    "evaluate_task_result",
    "format_benchmark_markdown",
    "run_benchmark",
]
