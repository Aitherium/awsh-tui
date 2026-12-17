"""Unit tests for awsh-tui Aither Fusion Research & Lexifina Global Law plugin/CLI."""

from __future__ import annotations

import json
import sys
from pathlib import Path

_REPO = Path(__file__).resolve().parents[1]
if str(_REPO) not in sys.path:
    sys.path.insert(0, str(_REPO))

from aither_cli.research_cmd import format_research_markdown, parse_slash_research
from plugins.research import (
    _handle_legal_citation_audit,
    global_law,
    peer_harness,
    register,
)


def test_plugin_registers_three_research_tools():
    registered = []

    class _Ctx:
        def register_tool(self, *, name, toolset, schema, handler, description):
            registered.append((name, toolset, schema["name"], callable(handler), bool(description)))

    register(_Ctx())
    names = [r[0] for r in registered]
    assert names == ["global_law", "fusion_research", "legal_citation_audit"]
    assert all(r[1] == "research" and r[3] and r[4] for r in registered)


def test_parse_slash_research():
    opts = parse_slash_research(
        '--peers 6 --legal --jurisdiction united-states --date 2022-05-01 --preset balanced --style legal_memo "11 U.S.C. 1182"'
    )
    assert opts["peers"] == 6
    assert opts["legal_mode"] is True
    assert opts["jurisdiction"] == "united-states"
    assert opts["date"] == "2022-05-01"
    assert opts["preset"] == "balanced"
    assert opts["writing_style"] == "legal_memo"
    assert opts["question"] == "11 U.S.C. 1182"


def test_fusion_peer_harness_end_to_end_mocked(monkeypatch):
    path = "united-states/federal/usc/title-11/1182.md"
    url = global_law.canonical_law_url(path, "2022-05-01")

    def fake_global_law(action: str, arguments=None, **_kw):
        if action == "resolve_citations":
            return {"ok": True, "tool": action, "text": f"{path}  11 U.S.C. § 1182", "structured": {"matches": [{"path": path}]}, "url": url}
        if action == "read_law":
            return {
                "ok": True,
                "tool": action,
                "text": "11 U.S.C. § 1182(1)(A): Subchapter V small business debtor threshold $7,500,000.",
                "structured": {},
                "url": url,
            }
        if action in ("compare_dates", "provision_history"):
            return {"ok": True, "tool": action, "text": "Pub. L. 117-151 restored $7,500,000 limit on 2022-06-21.", "structured": {}, "url": url}
        return {"ok": True, "tool": action, "text": "", "structured": {}, "url": url}

    monkeypatch.setattr(global_law, "call_global_law", fake_global_law)

    tiers_seen: list[str] = []

    def fake_llm(system: str, user: str, tier: str):
        tiers_seen.append(tier)
        if "Coordinator" in system:
            return json.dumps({
                "missions": [
                    {"role": "statute_hunter", "mission": "Verify 11 U.S.C. 1182 text", "law_queries": ["11 U.S.C. 1182"]},
                    {"role": "history_auditor", "mission": "Verify 2022-05-01 to 2022-07-01 diff", "law_queries": ["11 U.S.C. 1182"]},
                ],
                "rubric": ["Exact text of 11 U.S.C. § 1182", "2022-06-21 Pub. L. 117-151 amendment"],
            }), {"prompt_tokens": 120, "completion_tokens": 60}
        if "Fusion research team" in system:
            return json.dumps({
                "findings": [
                    {"claim": "11 U.S.C. § 1182(1)(A) sets the Subchapter V threshold at $7,500,000.", "source_url": url},
                    {"claim": "Invented claim to be refuted.", "source_url": url},
                ],
                "open_leads": ["Confirm sunset clause"],
            }), {"prompt_tokens": 200, "completion_tokens": 80}
        if "Ignis" in system:
            return json.dumps([
                {"index": 0, "supported": True, "reason": "In primary text"},
                {"index": 1, "supported": False, "reason": "Not in source"},
            ]), {"prompt_tokens": 150, "completion_tokens": 40}
        if "Closer" in system:
            return "## Legal Memo (Closer Verified)\n\nUnder 11 U.S.C. § 1182 [1], the debt limit is $7,500,000.", {"prompt_tokens": 100, "completion_tokens": 50}
        return "## Legal Memo\n\nUnder 11 U.S.C. § 1182 [1], the debt limit is $7,500,000.", {"prompt_tokens": 180, "completion_tokens": 70}

    events: list[dict] = []
    res = peer_harness.run_fusion_peer_research(
        "What changed in 11 U.S.C. § 1182 between 2022-05-01 and 2022-07-01?",
        peers=2,
        legal_mode=True,
        jurisdiction="united-states",
        preset="balanced",
        writing_style="legal_memo",
        enable_web=False,
        llm_call=fake_llm,
        on_event=events.append,
    )

    assert res["ok"] is True
    assert res["cost_usd"] == 0.0
    assert res["dropped_claims"] >= 1
    assert res["closer_ran"] is True
    assert "Closer Verified" in res["answer"]
    assert res["peer_board"]["citation_audit"]["checked"] is True
    assert set(tiers_seen) >= {"architect", "scout", "verifier", "closer"}
    md = format_research_markdown(res)
    assert "Deterministic Global Law Citation Audit" in md
    assert "$0.00 (local sovereign)" in md


def test_legal_citation_audit_handler(monkeypatch):
    def fake_global_law(action: str, arguments=None, **_kw):
        path = "united-states/federal/usc/title-11/1182.md"
        if action == "resolve_citations":
            return {"ok": True, "tool": action, "text": f"{path} -> 11 U.S.C. § 1182", "structured": {"matches": [{"path": path}]}}
        return {"ok": True, "tool": action, "text": "Still in force.", "structured": {}}

    monkeypatch.setattr(global_law, "call_global_law", fake_global_law)
    out = json.loads(_handle_legal_citation_audit({
        "text": "See 11 U.S.C. § 1182.",
        "jurisdiction": "united-states",
        "commenced": "2022-05-01",
    }))
    assert out["ok"] is True
    assert out["resolved_count"] == 1
    assert len(out["case_checks"]) == 1


def test_crossref_follower_resolves_delegated_term_and_window(monkeypatch):
    def fake_gl(action: str, arguments=None, **_kw):
        if action == "search_law":
            return {
                "ok": True,
                "tool": action,
                "text": "united-states/federal/usc/title-11/101.md:287: (51D) The term \"small business debtor\"—",
                "structured": {"matches": [{"path": "united-states/federal/usc/title-11/101.md"}]},
            }
        if action == "read_law":
            pad = "x" * 5000
            return {
                "ok": True,
                "tool": action,
                "text": f"Header\n{pad}\n(51D) The term \"small business debtor\" means a person with debts not more than $2,000,000.\n{pad}",
                "url": "https://global-law.lexifina.com/v1/read_law?path=united-states/federal/usc/title-11/101.md",
            }
        return {"ok": True, "tool": action, "text": "", "structured": {}}

    monkeypatch.setattr(global_law, "call_global_law", fake_gl)
    board = peer_harness.PeerBoard("test", "legal", 2, "sovereign", "legal_memo")
    reg = []
    added = peer_harness._follow_statutory_crossrefs(
        [("united-states/federal/usc/title-11/1182.md", 'The term "debtor" means a small business debtor.', "2022-05-01")],
        register_source=lambda u, t, body, **_kw: reg.append((u, t, body)) or len(reg),
        board=board,
        emit=lambda ev: None,
        max_hops=2,
    )
    assert len(added) == 1
    assert added[0]["path"] == "united-states/federal/usc/title-11/101.md"
    assert "$2,000,000" in added[0]["text"]


def test_benchmark_runner_and_markdown_formatter(monkeypatch):
    from plugins.research import benchmark

    monkeypatch.setattr(
        peer_harness,
        "run_fusion_peer_research",
        lambda q, **_kw: {
            "ok": True,
            "model": "bonsai2.5-27b-5070",
            "scout_model": "aitherbits-4b-v3-omni",
            "is_local": True,
            "cost_usd": 0.0,
            "elapsed_s": 12.5,
            "answer": (
                "Under 11 U.S.C. 1182, Pub. L. 117-151 took effect on 2022-06-21 raising the "
                "Subchapter V threshold to $7,500,000 from small business debtor under 11 U.S.C. 101(51D) ($2,000,000)."
            ),
            "sources": [{"index": 1, "url": "https://example.test", "title": "t"}],
            "verified_claims": [{"claim": "c", "source_url": "https://example.test"}],
            "dropped_claims": 0,
            "peer_board": {"citation_audit": {"checked": True, "resolved_paths": ["united-states/federal/usc/title-11/1182.md"]}},
            "usage": {"prompt_tokens": 500, "completion_tokens": 120, "llm_calls": 4},
        },
    )
    rep = benchmark.run_benchmark(peers=2, preset="sovereign", task_ids=["usc-1182-subchapter-v-crossref"])
    assert rep["all_pass_count"] == 1
    assert rep["all_pass_pct"] == 100.0
    assert rep["cost_per_task_usd"] == 0.0
    md = benchmark.format_benchmark_markdown(rep)
    assert "Perplexity Hydra 1 Flash" in md
    assert "100.0%" in md


def test_repair_quantized_numerals_fixes_leading_digit_drops():
    primary = [
        "11 U.S.C. § 1182(1)(A): aggregate debts not more than $7,500,000.",
        "11 U.S.C. § 101(51D): debts not more than $2,000,000.",
    ]
    corrupted = "The limit rose from $000,000 to $500,000 under Pub. L. 117-151."
    fixed = peer_harness._repair_quantized_numerals(corrupted, primary)
    assert "$2,000,000" in fixed
    assert "$7,500,000" in fixed
    assert "$000,000" not in fixed
    assert "$500,000" not in fixed


