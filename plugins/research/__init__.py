"""Aither Fusion Research & Lexifina Global Law plugin for awsh-tui (stdlib-only).

Registers 3 low-token tools under toolset ``research``:
  - ``global_law``: Direct access to all 18 live Lexifina Global Law MCP tools
    (213 countries, 972 corpora, CC0, zero API key).
  - ``fusion_research``: Hydra-class multi-peer Fusion Research & Writing Harness
    (Tier 0 parallel peer scouts + PeerBoard + Global Law primary sources +
    deterministic citation gate + Ignis verifier + optional closer — zero custom RL).
  - ``legal_citation_audit``: Deterministic statutory & case-law citation check
    on any draft text or legal brief via Global Law MCP.
"""

from __future__ import annotations

import json
from typing import Any

from plugins.research import global_law, peer_harness


def _dumps(obj: Any) -> str:
    return json.dumps(obj, indent=2, ensure_ascii=False, default=str)


def _handle_global_law(args: dict[str, Any], **_kwargs: Any) -> str:
    action = str(args.get("action") or "search_law").strip()
    tool_args: dict[str, Any] = {}
    for key in (
        "query", "path", "paths", "jurisdiction", "date", "date_a", "date_b",
        "text", "phrase", "commenced", "max_results", "offset", "max_chars",
        "include_text", "days", "limit",
    ):
        if key in args and args[key] is not None and args[key] != "":
            tool_args[key] = args[key]
    res = global_law.call_global_law(action, tool_args)
    return _dumps(res)


def _handle_fusion_research(args: dict[str, Any], **_kwargs: Any) -> str:
    question = str(args.get("question") or "").strip()
    if not question:
        return _dumps({"ok": False, "error": "Missing required 'question'"})
    try:
        res = peer_harness.run_fusion_peer_research(
            question,
            peers=int(args.get("peers") or 4),
            legal_mode=args.get("legal_mode"),
            jurisdiction=str(args.get("jurisdiction") or ""),
            date=str(args.get("date") or ""),
            preset=str(args.get("preset") or "sovereign"),
            writing_style=str(args.get("writing_style") or ""),
            enable_web=bool(args.get("enable_web", True)),
            base_url=str(args.get("base_url") or ""),
            model=str(args.get("model") or ""),
        )
        return _dumps(res)
    except Exception as exc:
        return _dumps({"ok": False, "error": f"{type(exc).__name__}: {exc}"})


def _handle_legal_citation_audit(args: dict[str, Any], **_kwargs: Any) -> str:
    text = str(args.get("text") or "").strip()
    if not text:
        return _dumps({"ok": False, "error": "Missing required 'text' to audit"})
    jurisdiction = str(args.get("jurisdiction") or "").strip()
    commenced = str(args.get("commenced") or "").strip()

    rc_args: dict[str, Any] = {"text": text}
    if commenced:
        rc_args["date"] = commenced
    res = global_law.call_global_law("resolve_citations", rc_args)
    paths = global_law.extract_paths(res, limit=15) if res.get("ok") else []

    case_checks: list[dict[str, Any]] = []
    if commenced and paths:
        for p in paths[:5]:
            cc = global_law.call_global_law("case_check", {"path": p, "commenced": commenced})
            case_checks.append({"path": p, "ok": cc.get("ok"), "text": (cc.get("text") or cc.get("error") or "")[:600]})

    return _dumps({
        "ok": bool(res.get("ok")),
        "resolved_count": len(paths),
        "resolved_paths": paths,
        "resolve_summary": res.get("text") or res.get("error") or "",
        "case_checks": case_checks,
    })


_TOOLS: list[tuple[str, str, dict[str, Any], Any]] = [
    (
        "global_law",
        "Query Lexifina Global Law (CC0, 213 countries, 972 corpora, keyless MCP): point-in-time statutes, who_wrote blame, compare_dates diffs, resolve_citations, and case_check.",
        {
            "name": "global_law",
            "description": "Query Lexifina Global Law (https://global-law.lexifina.com/mcp — 213 countries, 972 corpora, U.S.C., C.F.R., IRS guidance, 50 states & case law, zero API key).",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": list(global_law.GLOBAL_LAW_TOOLS),
                        "default": "search_law",
                    },
                    "query": {"type": "string", "description": "Provision number, act name, case name, or full-text query."},
                    "path": {"type": "string", "description": "Provision path (e.g. united-states/federal/usc/title-11/1182.md)."},
                    "jurisdiction": {"type": "string", "description": "Country or corpus prefix (e.g. united-states, united-states/federal/usc, germany, uk)."},
                    "date": {"type": "string", "description": "In-force date YYYY-MM-DD or 'today'."},
                    "date_a": {"type": "string", "description": "Start date YYYY-MM-DD for compare_dates / laws_between / changes_between."},
                    "date_b": {"type": "string", "description": "End date YYYY-MM-DD for compare_dates / laws_between / changes_between."},
                    "text": {"type": "string", "description": "Draft brief/text for resolve_citations."},
                    "commenced": {"type": "string", "description": "Case start date YYYY-MM-DD for case_check."},
                    "max_results": {"type": "integer", "default": 10},
                },
                "required": ["action"],
            },
        },
        _handle_global_law,
    ),
    (
        "fusion_research",
        "Run Aither Fusion multi-peer Deep Research & Writing (PeerBoard + Lexifina Global Law + keyless web + Ignis verifier + optional closer) on local/$0 or configured models — zero custom RL model required.",
        {
            "name": "fusion_research",
            "description": "Run Aither Fusion multi-peer Deep Research & Writing harness (1-8 parallel peers, PeerBoard, Lexifina Global Law MCP, keyless web search, deterministic citation gate, Ignis verifier).",
            "parameters": {
                "type": "object",
                "properties": {
                    "question": {"type": "string", "description": "Research, legal, or writing question/prompt."},
                    "peers": {"type": "integer", "default": 4, "description": "Parallel peer count (1-8)."},
                    "legal_mode": {"type": "boolean", "description": "Force Lexifina Global Law primary source lane + citation gate (auto-detected if omitted)."},
                    "jurisdiction": {"type": "string", "description": "Optional jurisdiction focus (e.g. united-states, germany)."},
                    "date": {"type": "string", "description": "Optional point-in-time date YYYY-MM-DD."},
                    "preset": {"type": "string", "enum": ["sovereign", "balanced", "max"], "default": "sovereign"},
                    "writing_style": {"type": "string", "enum": ["report", "legal_memo", "brief", "essay"], "default": "report"},
                    "enable_web": {"type": "boolean", "default": True},
                    "model": {"type": "string", "description": "Optional model override."},
                },
                "required": ["question"],
            },
        },
        _handle_fusion_research,
    ),
    (
        "legal_citation_audit",
        "Deterministically audit every statutory & legal citation in a draft memo/brief against Lexifina Global Law (resolve_citations + optional case_check).",
        {
            "name": "legal_citation_audit",
            "description": "Audit all legal citations in a text against Lexifina Global Law MCP (resolve_citations + optional case_check).",
            "parameters": {
                "type": "object",
                "properties": {
                    "text": {"type": "string", "description": "Draft brief, memo, or answer containing legal citations."},
                    "jurisdiction": {"type": "string", "description": "Optional jurisdiction hint (e.g. united-states, germany, uk)."},
                    "commenced": {"type": "string", "description": "Optional case start date YYYY-MM-DD to verify post-commencement statutory changes."},
                },
                "required": ["text"],
            },
        },
        _handle_legal_citation_audit,
    ),
]


def register(ctx: Any) -> None:
    """Register the 3 research & Global Law tools under toolset ``research``."""
    for name, desc, schema, handler in _TOOLS:
        ctx.register_tool(
            name=name,
            toolset="research",
            schema=schema,
            handler=handler,
            description=desc,
        )


__all__ = ["register", "_handle_global_law", "_handle_fusion_research", "_handle_legal_citation_audit"]
