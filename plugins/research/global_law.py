"""Stdlib-only Lexifina Global Law Streamable HTTP MCP client for awsh-tui.

Zero API key, zero account, CC0 public domain legal history across 213 countries
and 972 corpora (U.S.C., C.F.R., IRS guidance, all 50 states, state & appellate
caselaw, Germany, UK, France, EU, Switzerland, etc.) at
``https://global-law.lexifina.com/mcp``.
"""

from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

DEFAULT_MCP_URL = "https://global-law.lexifina.com/mcp"
DEFAULT_REST_BASE = "https://global-law.lexifina.com/v1"
USER_AGENT = "AitherOS-awsh-research/1.0 (+https://aitherium.com)"

GLOBAL_LAW_TOOLS: tuple[str, ...] = (
    "list_jurisdictions",
    "find_provision",
    "read_law",
    "world_on_date",
    "who_wrote",
    "compare_dates",
    "provision_history",
    "laws_between",
    "upcoming_changes",
    "search_law",
    "changes_between",
    "list_provisions",
    "search_changes",
    "resolve_citations",
    "what_else_changes",
    "phrase_history",
    "case_check",
    "law_details",
)

_LEGAL_SIGNAL_RE = re.compile(
    r"\b("
    r"u\.?s\.?c\.?|c\.?f\.?r\.?|statute|statutory|regulation|regulatory|"
    r"section\s+\d+|§\s*\d+|art(?:icle)?\.?\s*\d+|act\s+of\s+\d{4}|"
    r"public\s+law|p\.?l\.?\s*\d|amendment|enacted|in[\s-]force|"
    r"jurisdiction|supreme\s+court|circuit\s+court|case\s*law|precedent|"
    r"plaintiff|defendant|indictment|felony|misdemeanor|tort|liability|"
    r"bankruptcy|subchapter\s+v|tax\s+code|irc\s*§|gdpr|hipaa|ccpa|ferpa|"
    r"foia|erisa|bgb|stgb|code\s+civil|legislation|treaty|constitutional|"
    r"v\.\s+[A-Z][a-z]+|holding|overruled|superseded|repealed|legal"
    r")\b",
    re.IGNORECASE,
)


def mcp_url() -> str:
    return (os.environ.get("GLOBAL_LAW_MCP_URL") or DEFAULT_MCP_URL).strip()


def looks_legal_question(question: str) -> bool:
    return bool(_LEGAL_SIGNAL_RE.search(question or ""))


def canonical_law_url(path: str, date: str = "") -> str:
    clean = (path or "").strip().lstrip("/")
    if not clean:
        return "https://lexifina.com/law"
    qs: dict[str, str] = {"path": clean}
    if date and date.strip().lower() not in ("", "today"):
        qs["date"] = date.strip()
    return f"{DEFAULT_REST_BASE}/read_law?{urllib.parse.urlencode(qs)}"


def _extract_official_url(structured: Any, fallback_path: str = "", date: str = "") -> str:
    if isinstance(structured, dict):
        for key in ("official_url", "publisher_url", "source_url", "url"):
            val = structured.get(key)
            if isinstance(val, str) and val.startswith(("http://", "https://")):
                return val
        src = structured.get("source")
        if isinstance(src, dict):
            for key in ("url", "official_url"):
                val = src.get(key)
                if isinstance(val, str) and val.startswith(("http://", "https://")):
                    return val
    return canonical_law_url(fallback_path, date)


def call_global_law(
    action: str,
    arguments: dict[str, Any] | None = None,
    *,
    timeout: float = 20.0,
    url: str | None = None,
) -> dict[str, Any]:
    """Call any of the 18 Lexifina Global Law MCP tools over Streamable HTTP."""
    if action not in GLOBAL_LAW_TOOLS:
        return {
            "ok": False,
            "tool": action,
            "error": f"unknown global_law action {action!r}; valid: {', '.join(GLOBAL_LAW_TOOLS)}",
        }
    target = (url or mcp_url()).strip()
    clean_args = {k: v for k, v in (arguments or {}).items() if v is not None and v != ""}
    payload = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": action, "arguments": clean_args},
    }
    req = urllib.request.Request(
        target,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "User-Agent": USER_AGENT,
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = exc.read().decode("utf-8", errors="replace")[:300]
        except Exception:
            pass
        return {"ok": False, "tool": action, "error": f"HTTP {exc.code}: {detail or exc.reason}"}
    except Exception as exc:
        return {"ok": False, "tool": action, "error": f"{type(exc).__name__}: {exc}"}

    parsed: dict[str, Any] | None = None
    stripped = raw.strip()
    if stripped.startswith("{"):
        try:
            parsed = json.loads(stripped)
        except Exception as exc:
            return {"ok": False, "tool": action, "error": f"invalid JSON: {exc}"}
    else:
        for line in stripped.splitlines():
            if line.startswith("data:"):
                chunk = line[5:].strip()
                if chunk.startswith("{"):
                    try:
                        parsed = json.loads(chunk)
                    except Exception:
                        continue
    if not isinstance(parsed, dict):
        return {"ok": False, "tool": action, "error": "empty or unparseable MCP response"}
    if parsed.get("error"):
        err = parsed["error"]
        msg = err.get("message", str(err)) if isinstance(err, dict) else str(err)
        return {"ok": False, "tool": action, "error": msg}

    res = parsed.get("result") or {}
    texts = [
        str(item.get("text") or "").strip()
        for item in (res.get("content") or [])
        if isinstance(item, dict) and item.get("type") == "text" and str(item.get("text") or "").strip()
    ]
    text = "\n\n".join(texts).strip()
    structured = res.get("structuredContent")
    out_url = _extract_official_url(
        structured,
        str(clean_args.get("path") or ""),
        str(clean_args.get("date") or ""),
    )
    if res.get("isError"):
        return {
            "ok": False,
            "tool": action,
            "error": text or "global-law tool returned isError=true",
            "structured": structured,
        }
    return {
        "ok": True,
        "tool": action,
        "text": text,
        "structured": structured,
        "url": out_url,
    }


def extract_paths(result: dict[str, Any], limit: int = 8) -> list[str]:
    """Extract canonical provision paths (``country/.../*.md``) from a Global Law result."""
    paths: list[str] = []
    seen: set[str] = set()

    def _add(p: str) -> None:
        clean = (p or "").strip()
        if clean and clean.endswith(".md") and "/" in clean and clean not in seen:
            seen.add(clean)
            paths.append(clean)

    structured = result.get("structured")
    if isinstance(structured, dict):
        for key in ("matches", "results", "items", "provisions", "citations", "resolved"):
            rows = structured.get(key)
            if isinstance(rows, list):
                for row in rows:
                    if isinstance(row, dict):
                        for pk in ("path", "file", "provision_path"):
                            if isinstance(row.get(pk), str):
                                _add(row[pk])
                    elif isinstance(row, str):
                        _add(row)

    text = str(result.get("text") or "")
    for m in re.finditer(r"\b([a-z0-9-]+(?:/[a-z0-9._-]+)+\.md)\b", text):
        _add(m.group(1))
        if len(paths) >= limit:
            break
    return paths[:limit]


__all__ = [
    "DEFAULT_MCP_URL",
    "DEFAULT_REST_BASE",
    "GLOBAL_LAW_TOOLS",
    "call_global_law",
    "canonical_law_url",
    "extract_paths",
    "looks_legal_question",
    "mcp_url",
]
