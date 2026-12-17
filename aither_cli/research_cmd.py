"""``awsh research`` / ``/research`` — Aither Fusion Multi-Peer Research & Global Law UI."""

from __future__ import annotations

import json
import shlex
import sys
from typing import Any

from plugins.research import global_law, peer_harness


def _render_live_event(ev: dict[str, Any], *, plain: bool = False) -> None:
    kind = ev.get("type")
    if kind == "start":
        cost_tag = "$0.00 sovereign local" if ev.get("is_local") else "metered"
        sys.stderr.write(
            f"\n◈ Aither Fusion Research · mode={ev.get('mode')} · peers={ev.get('peers')} "
            f"· preset={ev.get('preset')} · style={ev.get('writing_style')}\n"
            f"  Architect: {ev.get('model')} · Peer Scouts: {ev.get('scout_model')} ({cost_tag})\n"
            f"  ───────────────────────────────────────────────────────────────────────\n"
        )
        sys.stderr.flush()
    elif kind == "stage":
        stage = ev.get("stage")
        status = ev.get("status")
        if stage == "decompose" and status == "done":
            rubric = ev.get("rubric") or []
            sys.stderr.write(f"  [peer_0] Rubric ({len(rubric)} mandatory checks) + {len(ev.get('missions') or [])} peer missions dispatched\n")
            sys.stderr.flush()
        elif stage == "peer" and status == "start":
            sys.stderr.write(f"  ├─ {ev.get('peer')} ({ev.get('role')}): {str(ev.get('mission', ''))[:90]}\n")
            sys.stderr.flush()
        elif stage == "peer" and status == "done":
            sys.stderr.write(
                f"  │  ✓ {ev.get('peer')} ({ev.get('role')}): "
                f"{ev.get('findings', 0)} claims · {ev.get('law_docs', 0)} Global Law docs\n"
            )
            sys.stderr.flush()
        elif stage == "crossref" and status == "done":
            sys.stderr.write(f"  ├─ [crossref] Followed {ev.get('followed', 0)} statutory cross-reference(s) (defined terms + what_else_changes)\n")
            sys.stderr.flush()
        elif stage == "citation_gate" and status == "done":
            sys.stderr.write(f"  ├─ [citation_gate] Global Law deterministically verified {ev.get('resolved', 0)} citation(s)\n")
            sys.stderr.flush()
        elif stage == "verify" and status == "done":
            sys.stderr.write(
                f"  ├─ [ignis] Verified {ev.get('supported', 0)} claim(s) ({ev.get('dropped', 0)} refuted)\n"
            )
            sys.stderr.flush()
        elif stage == "closer" and status == "start":
            sys.stderr.write(f"  ├─ [closer] Fusion editorial closer ({ev.get('preset')}) tightening draft...\n")
            sys.stderr.flush()
    elif kind == "peer_board" and not plain:
        if ev.get("kind") in ("lead", "crossref", "citation_check"):
            sys.stderr.write(
                f"  │  [board {ev.get('ts', 0):4.1f}s] {ev.get('sender')} → {ev.get('recipient')}: "
                f"{str(ev.get('content', ''))[:100]}\n"
            )
            sys.stderr.flush()


def format_research_markdown(result: dict[str, Any]) -> str:
    """Render a complete Fusion Research result as cited Markdown with PeerBoard summary."""
    lines: list[str] = []
    answer = (result.get("answer") or "").strip()
    if answer:
        lines.append(answer)
    else:
        lines.append("(No answer synthesized.)")

    sources = result.get("sources") or []
    if sources:
        lines.append("\n\n## Verified Sources")
        for s in sources:
            tier = f" [{s.get('tier')}]" if s.get("tier") else ""
            lines.append(f"[{s.get('index')}] {s.get('title')}{tier}\n    {s.get('url')}")

    board = result.get("peer_board") or {}
    audit = board.get("citation_audit") or {}
    if audit.get("checked"):
        resolved = audit.get("resolved_paths") or []
        lines.append(
            f"\n\n## Deterministic Global Law Citation Audit ({len(resolved)} resolved)"
        )
        for p in resolved[:10]:
            lines.append(f"- `{p}`")

    cost_s = "$0.00 (local sovereign)" if result.get("is_local") else "metered"
    usage = result.get("usage") or {}
    lines.append(
        "\n\n---"
        f"\n*Aither Fusion Research · peers={result.get('peers')} · preset={result.get('preset')} · "
        f"model={result.get('model')} / scout={result.get('scout_model')} · "
        f"verified={len(result.get('verified_claims') or [])} (refuted={result.get('dropped_claims', 0)}) · "
        f"tokens={usage.get('prompt_tokens', 0)}in/{usage.get('completion_tokens', 0)}out · "
        f"elapsed={result.get('elapsed_s', 0)}s · cost={cost_s}*"
    )
    return "\n".join(lines) + "\n"


def _cmd_law(args: Any) -> int:
    action = str(getattr(args, "law_action", "") or "search_law").strip()
    aliases = {
        "search": "search_law",
        "find": "find_provision",
        "read": "read_law",
        "show": "read_law",
        "blame": "who_wrote",
        "diff": "compare_dates",
        "history": "provision_history",
        "resolve": "resolve_citations",
        "check": "case_check",
        "jurisdictions": "list_jurisdictions",
    }
    tool_name = aliases.get(action, action)
    target = " ".join(getattr(args, "target", None) or []).strip()
    call_args: dict[str, Any] = {}
    if tool_name in ("read_law", "who_wrote", "compare_dates", "provision_history", "what_else_changes", "case_check"):
        if target:
            call_args["path"] = target
    elif tool_name == "resolve_citations":
        if target:
            call_args["text"] = target
    elif tool_name in ("search_law", "find_provision", "search_changes"):
        if target:
            call_args["query"] = target
    elif tool_name == "list_jurisdictions" and target:
        call_args["jurisdiction"] = target

    if getattr(args, "jurisdiction", "") and tool_name != "resolve_citations":
        call_args["jurisdiction"] = args.jurisdiction
    if getattr(args, "date", ""):
        call_args["date_a" if tool_name == "compare_dates" else "date"] = args.date
    if getattr(args, "date_b", ""):
        call_args["date_b"] = args.date_b
    if getattr(args, "commenced", ""):
        call_args["commenced"] = args.commenced
    if getattr(args, "max_results", None) and tool_name in ("search_law", "find_provision"):
        call_args["max_results"] = int(args.max_results)

    res = global_law.call_global_law(tool_name, call_args)
    if getattr(args, "json_out", False):
        print(json.dumps(res, indent=2, ensure_ascii=False))
    elif res.get("ok"):
        print(res.get("text") or json.dumps(res.get("structured"), indent=2, ensure_ascii=False))
    else:
        print(f"global-law error ({tool_name}): {res.get('error')}", file=sys.stderr)
        return 1
    return 0


def _cmd_bench(args: Any) -> int:
    from plugins.research import benchmark

    task_ids = [t for t in (getattr(args, "target", None) or []) if t]
    try:
        report = benchmark.run_benchmark(
            peers=int(getattr(args, "peers", 4) or 4),
            preset=str(getattr(args, "preset", "sovereign") or "sovereign"),
            task_ids=task_ids or None,
            enable_web=not bool(getattr(args, "no_web", True)),
            base_url=str(getattr(args, "base_url", "") or ""),
            model=str(getattr(args, "model", "") or ""),
            on_progress=None if getattr(args, "json_out", False) else (lambda msg: sys.stderr.write(msg + "\n") or sys.stderr.flush()),
        )
    except Exception as exc:
        print(f"awsh research bench failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1

    out_text = (
        json.dumps(report, indent=2, ensure_ascii=False) + "\n"
        if getattr(args, "json_out", False)
        else benchmark.format_benchmark_markdown(report)
    )
    out_file = getattr(args, "out_file", None)
    if out_file:
        with open(out_file, "w", encoding="utf-8") as fh:
            fh.write(out_text)
        sys.stderr.write(f"  ✓ Wrote benchmark report to {out_file}\n")
    else:
        sys.stdout.write(out_text)
        sys.stdout.flush()
    return 0


def cmd_research(args: Any) -> int:
    """Entry point for ``awsh research ...``."""
    sub = getattr(args, "research_sub", None)
    if sub == "law":
        return _cmd_law(args)
    if sub == "bench":
        return _cmd_bench(args)

    question = " ".join(getattr(args, "question", None) or []).strip()
    if not question and not sys.stdin.isatty():
        question = sys.stdin.read().strip()
    if not question:
        print(
            "Usage: awsh research [--peers 4] [--legal] [--jurisdiction united-states] "
            "[--date YYYY-MM-DD] [--preset sovereign|balanced|max] [--style report|legal_memo|brief|essay] "
            '"<question>"\n'
            "   or: awsh research law <read|find|search|blame|diff|history|resolve|check|jurisdictions> <target>",
            file=sys.stderr,
        )
        return 2

    legal_flag: bool | None = True if getattr(args, "legal", False) else (
        False if getattr(args, "no_legal", False) else None
    )
    plain = bool(getattr(args, "plain", False) or getattr(args, "json_out", False))
    try:
        res = peer_harness.run_fusion_peer_research(
            question,
            peers=int(getattr(args, "peers", 4) or 4),
            legal_mode=legal_flag,
            jurisdiction=str(getattr(args, "jurisdiction", "") or ""),
            date=str(getattr(args, "date", "") or ""),
            preset=str(getattr(args, "preset", "sovereign") or "sovereign"),
            writing_style=str(getattr(args, "style", "") or ""),
            enable_web=not bool(getattr(args, "no_web", False)),
            base_url=str(getattr(args, "base_url", "") or ""),
            model=str(getattr(args, "model", "") or ""),
            on_event=None if getattr(args, "json_out", False) else (lambda ev: _render_live_event(ev, plain=plain)),
        )
    except Exception as exc:
        print(f"awsh research failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1

    out_text = (
        json.dumps(res, indent=2, ensure_ascii=False) + "\n"
        if getattr(args, "json_out", False)
        else format_research_markdown(res)
    )
    out_file = getattr(args, "out_file", None)
    if out_file:
        with open(out_file, "w", encoding="utf-8") as fh:
            fh.write(out_text)
        sys.stderr.write(f"  ✓ Wrote research report to {out_file}\n")
    else:
        sys.stdout.write(out_text)
        sys.stdout.flush()
    return 0


def parse_slash_research(raw_args: str) -> dict[str, Any]:
    """Parse ``/research [--peers N] [--legal] [--style S] [--preset P] [--jurisdiction J] [--date D] <question>``."""
    tokens = shlex.split(raw_args) if raw_args.strip() else []
    opts: dict[str, Any] = {
        "peers": 4,
        "legal_mode": None,
        "jurisdiction": "",
        "date": "",
        "preset": "sovereign",
        "writing_style": "",
        "enable_web": True,
        "question": "",
    }
    rest: list[str] = []
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if tok == "--legal":
            opts["legal_mode"] = True
        elif tok == "--no-legal":
            opts["legal_mode"] = False
        elif tok == "--no-web":
            opts["enable_web"] = False
        elif tok in ("--peers", "-k") and i + 1 < len(tokens):
            opts["peers"] = max(1, min(8, int(tokens[i + 1])))
            i += 1
        elif tok in ("--jurisdiction", "-j") and i + 1 < len(tokens):
            opts["jurisdiction"] = tokens[i + 1]
            i += 1
        elif tok == "--date" and i + 1 < len(tokens):
            opts["date"] = tokens[i + 1]
            i += 1
        elif tok == "--preset" and i + 1 < len(tokens):
            opts["preset"] = tokens[i + 1]
            i += 1
        elif tok == "--style" and i + 1 < len(tokens):
            opts["writing_style"] = tokens[i + 1]
            i += 1
        else:
            rest.append(tok)
        i += 1
    opts["question"] = " ".join(rest).strip()
    return opts


__all__ = ["cmd_research", "format_research_markdown", "parse_slash_research"]
