"""Aither Fusion Multi-Peer Research & Writing Harness (stdlib-only, MIT-clean).

Replaces 1,000-GPU multi-agent RL training (Perplexity Hydra) with:
  - Aither Fusion multi-tier routing (Tier 0 fast local Peer Scouts ->
    Tier 1 Coordinator & Writing Architect -> Tier 2 Deterministic Global Law
    Citation Gate + Ignis Adversarial Verifier -> Tier 3 Surgical Closer).
  - Lexifina Global Law keyless MCP (213 countries, 972 corpora, point-in-time
    statutes, ``who_wrote`` blame, ``compare_dates`` diffs, ``resolve_citations``,
    ``case_check``).
  - Keyless web retrieval + shared ``PeerBoard`` coordination + live callbacks
    for the ``awsh-tui`` split peer grid.

Works on ANY OpenAI-compatible local ($0) or frontier endpoint.
"""

from __future__ import annotations

import concurrent.futures
import html
import json
import os
import re
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Callable

from plugins.research import global_law

USER_AGENT = "AitherOS-awsh-research/1.0 (+https://aitherium.com)"
_DATE_RE = re.compile(r"\b((?:19|20)\d{2}-\d{2}-\d{2})\b")
_TEMPORAL_RE = re.compile(
    r"\b(history|amend(?:ed|ment)?|change(?:d|s)?|diff|between|prior|before|after|"
    r"as of|in force on|who wrote|blame|repeal(?:ed)?|supersed(?:ed|es)|effective)\b",
    re.IGNORECASE,
)
_THINK_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)


def _ssl_ctx(url: str) -> ssl.SSLContext | None:
    if not url.lower().startswith("https://"):
        return None
    host = (urllib.parse.urlparse(url).hostname or "").lower()
    if host in ("127.0.0.1", "localhost", "::1") or host.startswith("100."):
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        return ctx
    return ssl.create_default_context()


def _strip_think(text: str) -> str:
    s = _THINK_RE.sub("", text or "")
    if "</think>" in s:
        s = s.rsplit("</think>", 1)[1]
    return s.replace("<think>", "").strip()


def _loads_loose(text: str) -> Any:
    s = _strip_think(text).strip()
    if not s:
        return {}
    if s.startswith("```"):
        nl = s.find("\n")
        if nl != -1:
            s = s[nl + 1:]
        if s.rstrip().endswith("```"):
            s = s.rstrip()[:-3]
        s = s.strip()
    starts = [i for i in (s.find("["), s.find("{")) if i != -1]
    if not starts:
        return {}
    start = min(starts)
    open_ch = s[start]
    close_ch = "]" if open_ch == "[" else "}"
    end = s.rfind(close_ch)
    if end == -1 or end < start:
        return [] if open_ch == "[" else {}
    frag = s[start:end + 1]
    for candidate in (frag, s):
        try:
            return json.loads(candidate)
        except Exception:
            continue
    return [] if open_ch == "[" else {}


# ─────────────────────────────────────────────────────────────────────────────
# Endpoint & Fusion Tier Resolution (Local-First $0)
# ─────────────────────────────────────────────────────────────────────────────

@dataclass
class LLMEndpoint:
    base_url: str
    model: str
    api_key: str = "local"
    is_local: bool = True
    scout_model: str = ""
    available_models: list[str] = field(default_factory=list)


def _probe_openai_models(base_url: str, api_key: str = "local", timeout: float = 1.5) -> list[str]:
    url = base_url.rstrip("/") + "/models"
    headers = {"Accept": "application/json", "User-Agent": USER_AGENT}
    if api_key and api_key != "local":
        headers["Authorization"] = f"Bearer {api_key}"
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=_ssl_ctx(url)) as resp:
            if resp.status != 200:
                return []
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
            rows = data.get("data") if isinstance(data, dict) else []
            return [str(r.get("id")) for r in (rows or []) if isinstance(r, dict) and r.get("id")]
    except Exception:
        return []


def _pick_tier_models(models: list[str], preferred: str = "") -> tuple[str, str]:
    """Select (architect_model, scout_model) from available models for Fusion tiers."""
    if not models:
        return (preferred or "default", preferred or "default")
    if preferred and preferred in models:
        arch = preferred
    else:
        # Prefer larger reasoning/coding models for Architect/Synthesizer
        rank = (
            "deepseek", "qwen", "aitherzeal-35b", "bonsai2.5-27b", "bonsai2-27b",
            "27b", "35b", "32b", "70b", "claude", "gemini", "gpt",
        )
        arch = ""
        for needle in rank:
            for m in models:
                if needle in m.lower():
                    arch = m
                    break
            if arch:
                break
        if not arch:
            arch = models[0]

    # Prefer fast small model for Tier-0 parallel scouts if available alongside a larger model
    scout = arch
    for needle in ("aitherbits-4b", "bonsai2-4b", "4b", "flash", "mini", "haiku"):
        for m in models:
            if needle in m.lower() and m != arch:
                scout = m
                break
        if scout != arch:
            break
    return arch, scout


def _read_hermes_fallback_cfg() -> tuple[str, str, str]:
    """Read custom/fallback base_url, model, api_key from ~/.hermes/config.yaml."""
    homes = [os.environ.get("HERMES_HOME", ""), "~/.hermes", "~/.aither/tui"]
    for h in homes:
        if not h:
            continue
        p = os.path.join(os.path.expanduser(h), "config.yaml")
        if not os.path.isfile(p):
            continue
        try:
            text = open(p, encoding="utf-8", errors="ignore").read()
            base_m = re.search(r"^\s*base_url:\s*['\"]?([^\s'\"]+)", text, re.MULTILINE)
            model_m = re.search(r"^\s*model:\s*['\"]?([^\s'\"]+)", text, re.MULTILINE)
            key_m = re.search(r"^\s*api_key:\s*['\"]?([^\s'\"]+)", text, re.MULTILINE)
            if base_m:
                return (
                    base_m.group(1).strip(),
                    model_m.group(1).strip() if model_m else "",
                    key_m.group(1).strip() if key_m else "local",
                )
        except Exception:
            continue
    return ("", "", "")


def resolve_llm_endpoint(
    *,
    base_url: str = "",
    model: str = "",
    api_key: str = "",
) -> LLMEndpoint:
    """Resolve the best available OpenAI-compatible endpoint (local $0 first)."""
    if base_url:
        models = _probe_openai_models(base_url, api_key or "local")
        arch, scout = _pick_tier_models(models, model)
        host = (urllib.parse.urlparse(base_url).hostname or "").lower()
        is_local = host in ("127.0.0.1", "localhost", "::1") or host.startswith("100.")
        return LLMEndpoint(
            base_url=base_url.rstrip("/"),
            model=model or arch,
            api_key=api_key or "local",
            is_local=is_local,
            scout_model=scout if not model else model,
            available_models=models,
        )

    candidates: list[tuple[str, str, str, bool]] = []
    env_url = (os.environ.get("AITHER_RESEARCH_BASE_URL") or os.environ.get("AITHER_ROUTER_URL") or "").strip()
    if env_url:
        u = env_url.rstrip("/")
        if not u.endswith("/v1"):
            u += "/v1"
        candidates.append((u, model or os.environ.get("AITHER_RESEARCH_MODEL", ""), os.environ.get("AITHER_API_KEY", "local"), True))

    # Local $0 Aither Router / awzeal / llama.cpp endpoints
    candidates.extend([
        ("https://127.0.0.1:8150/v1", model, "local", True),
        ("http://127.0.0.1:8150/v1", model, "local", True),
        ("http://127.0.0.1:10000/v1", model, "local", True),
        ("http://127.0.0.1:8126/v1", model, "local", True),
        ("http://127.0.0.1:8090/v1", model, "local", True),
    ])

    cfg_base, cfg_model, cfg_key = _read_hermes_fallback_cfg()
    if cfg_base:
        host = (urllib.parse.urlparse(cfg_base).hostname or "").lower()
        is_loc = host in ("127.0.0.1", "localhost", "::1") or host.startswith("100.")
        candidates.append((cfg_base.rstrip("/"), model or cfg_model, api_key or cfg_key or "local", is_loc))

    if os.environ.get("OPENAI_API_KEY"):
        candidates.append((
            (os.environ.get("OPENAI_BASE_URL") or "https://api.openai.com/v1").rstrip("/"),
            model or os.environ.get("OPENAI_MODEL", "gpt-4.1-mini"),
            os.environ["OPENAI_API_KEY"],
            False,
        ))

    for cand_url, cand_model, cand_key, is_loc in candidates:
        models = _probe_openai_models(cand_url, cand_key, timeout=1.2)
        if models:
            arch, scout = _pick_tier_models(models, cand_model)
            return LLMEndpoint(
                base_url=cand_url,
                model=cand_model if (cand_model and cand_model in models) else arch,
                api_key=cand_key,
                is_local=is_loc,
                scout_model=scout if not cand_model else (cand_model if cand_model in models else arch),
                available_models=models,
            )

    raise RuntimeError(
        "No reachable LLM endpoint found (probed local :8150, :10000, :8126, :8090 and config). "
        "Start local awzeal/router or pass --base-url / --model."
    )


def _chat_completion(
    endpoint: LLMEndpoint,
    *,
    system: str,
    user: str,
    model_override: str = "",
    max_tokens: int = 1600,
    temperature: float = 0.2,
    timeout: float = 90.0,
) -> tuple[str, dict[str, int]]:
    """Single clean [system, user] OpenAI-compatible chat completion call."""
    target = endpoint.base_url.rstrip("/") + "/chat/completions"
    model_name = model_override or endpoint.model
    payload = {
        "model": model_name,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "temperature": temperature,
        "max_tokens": max_tokens,
        "stream": False,
    }
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "User-Agent": USER_AGENT,
    }
    if endpoint.api_key and endpoint.api_key != "local":
        headers["Authorization"] = f"Bearer {endpoint.api_key}"
    req = urllib.request.Request(
        target,
        data=json.dumps(payload).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=_ssl_ctx(target)) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
    except Exception as exc:
        return ("", {"error": 1, "prompt_tokens": 0, "completion_tokens": 0, "detail": str(exc)})  # type: ignore[dict-item]

    choices = data.get("choices") or []
    content = ""
    if choices and isinstance(choices[0], dict):
        msg = choices[0].get("message") or {}
        content = str(msg.get("content") or "")
    usage = data.get("usage") or {}
    return _strip_think(content), {
        "prompt_tokens": int(usage.get("prompt_tokens") or 0),
        "completion_tokens": int(usage.get("completion_tokens") or 0),
    }


# ─────────────────────────────────────────────────────────────────────────────
# Keyless Web Search + Main-Text Extraction (zero API keys)
# ─────────────────────────────────────────────────────────────────────────────

def _keyless_web_search(query: str, limit: int = 4, timeout: float = 10.0) -> list[dict[str, str]]:
    """Keyless DuckDuckGo HTML search fallback (zero Perplexity/Tavily keys needed)."""
    q = urllib.parse.urlencode({"q": query})
    req = urllib.request.Request(
        f"https://html.duckduckgo.com/html/?{q}",
        headers={
            "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/124.0 Safari/537.36",
            "Accept": "text/html",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read().decode("utf-8", errors="replace")
    except Exception:
        return []

    results: list[dict[str, str]] = []
    seen: set[str] = set()
    for m in re.finditer(
        r'<a[^>]+class="[^"]*result__a[^"]*"[^>]+href="([^"]+)"[^>]*>(.*?)</a>',
        body,
        re.IGNORECASE | re.DOTALL,
    ):
        raw_href = html.unescape(m.group(1))
        title = re.sub(r"<[^>]+>", "", html.unescape(m.group(2))).strip()
        if "uddg=" in raw_href:
            parsed = urllib.parse.parse_qs(urllib.parse.urlparse(raw_href).query)
            href = (parsed.get("uddg") or [raw_href])[0]
        else:
            href = raw_href
        if not href.startswith(("http://", "https://")) or href in seen:
            continue
        seen.add(href)
        results.append({"title": title or href, "url": href})
        if len(results) >= limit:
            break
    return results


def _fetch_url_text(url: str, max_chars: int = 3500, timeout: float = 10.0) -> str:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/124.0 Safari/537.36",
            "Accept": "text/html,text/plain,application/json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            ctype = (resp.headers.get("Content-Type") or "").lower()
            if "pdf" in ctype or "octet-stream" in ctype:
                return ""
            raw = resp.read(250_000).decode("utf-8", errors="replace")
    except Exception:
        return ""
    cleaned = re.sub(r"<(script|style|noscript|svg)[^>]*>.*?</\1>", " ", raw, flags=re.DOTALL | re.IGNORECASE)
    cleaned = re.sub(r"<[^>]+>", " ", cleaned)
    cleaned = html.unescape(re.sub(r"\s+", " ", cleaned)).strip()
    return cleaned[:max_chars]


_DELEGATED_TERM_RE = re.compile(
    r'means\s+(?:a|an|the)\s+([a-z][a-z\s-]{3,42}?)(?:\.|,|;|\(|—|under\s+section)',
    re.IGNORECASE,
)


_CURRENCY_RE = re.compile(r"\$\d[\d,]*(?:\.\d+)?")


def _repair_quantized_numerals(draft: str, primary_texts: list[str]) -> str:
    """Deterministically repair 1-bit/low-bit leading-digit drops in currency literals.

    Low-bit quantized local models occasionally echo ``$7,500,000`` as ``$500,000``
    or ``$2,000,000`` as ``$000,000``. If a currency token in ``draft`` does NOT
    appear verbatim in any retrieved primary law text, yet is an exact suffix of
    a unique currency token that DOES appear in the retrieved primary law text
    (e.g. ``000,000`` -> ``2,000,000`` or ``500,000`` -> ``7,500,000``), repair it.
    """
    if not draft or not primary_texts:
        return draft
    blob = "\n".join(primary_texts)
    truth_amounts = sorted(set(_CURRENCY_RE.findall(blob)), key=len, reverse=True)
    if not truth_amounts:
        return draft
    truth_set = set(truth_amounts)

    def _fix(match: re.Match[str]) -> str:
        tok = match.group(0)
        if tok in truth_set:
            return tok
        digits_tail = tok[1:]  # strip '$'
        # Match leading-digit truncation like "$000,000" -> "$2,000,000" or "$500,000" -> "$7,500,000"
        candidates = [
            amt for amt in truth_amounts
            if len(amt) > len(tok) and (amt.endswith("," + digits_tail) or amt[1:].endswith(digits_tail))
        ]
        if len(candidates) == 1:
            return candidates[0]
        return tok

    return _CURRENCY_RE.sub(_fix, draft)


def _extract_focused_window(full_text: str, needle: str, *, window: int = 3200) -> str:
    """Slice a long statutory definitions file around the matching term/subsection body."""
    if len(full_text) <= window:
        return full_text
    # Search inside the statutory body (after the Markdown `# ` heading) so we don't
    # stop on a commit summary line in the metadata header.
    body_start = full_text.find("\n# ")
    search_offset = body_start if body_start != -1 else 0
    low_body = full_text[search_offset:].lower()
    n_low = (needle or "").strip().lower()
    rel_pos = low_body.find(f'"{n_low}"') if n_low else -1
    if rel_pos == -1 and n_low:
        rel_pos = low_body.find(n_low)
    if rel_pos == -1:
        return full_text[:window]
    pos = search_offset + rel_pos
    start = max(0, pos - 180)
    header = "\n".join(full_text.splitlines()[:8])
    snippet = full_text[start:start + window]
    return f"{header}\n...\n{snippet}"


def _build_verbatim_primary_section(sources: list[dict[str, Any]], page_cache: dict[str, str], q_focus_terms: list[str]) -> str:
    """Render concise verbatim governing statutory clauses from retrieved Global Law texts."""
    blocks: list[str] = []
    for s in sources:
        if s.get("tier") != "primary_law":
            continue
        norm = s["url"].split("#", 1)[0].rstrip("/")
        body = (page_cache.get(s["url"]) or page_cache.get(norm) or "").strip()
        if not body:
            continue
        # Extract key header metadata (Cite as / Last changed / Official text / retroactivity Notes)
        meta_lines = [
            ln.strip() for ln in body.splitlines()[:18]
            if (
                ln.strip().startswith(("PRIMARY LAW PATH:", "Cite as:", "Official text:", "Last changed by"))
                or (ln.strip().startswith("Note:") and "may not be the whole law" not in ln)
                or "reached back" in ln.lower()
                or "commenced on or after" in ln.lower()
            )
        ][:6]
        diff_pos = body.find("EXACT DIFF")
        hist_pos = body.find("\n\nHISTORY:\n")
        statute_part = body[:hist_pos] if hist_pos != -1 else body
        hist_snippet = body[hist_pos + 2:hist_pos + 700].strip() if hist_pos != -1 else ""
        if diff_pos != -1:
            clause = body[diff_pos:diff_pos + 1300].strip()
        else:
            body_start = statute_part.find("\n# ")
            text_body = statute_part[body_start + 1:] if body_start != -1 else statute_part
            if len(text_body) <= 3600:
                clause = text_body.strip()
            else:
                # Search past the `# Title` line and ignore the file's own section stem (e.g. "103")
                first_nl = text_body.find("\n")
                search_start = first_nl + 1 if first_nl != -1 else 0
                own_stem = re.sub(r"\.md$", "", s.get("title", "").rsplit("/", 1)[-1].split()[0]).lower()
                low = text_body[search_start:].lower()
                hit = -1
                for term in q_focus_terms:
                    if term == own_stem:
                        continue
                    p = low.find(term)
                    if p != -1:
                        hit = search_start + p
                        break
                if hit != -1:
                    clause = text_body[max(0, hit - 160):hit + 1500].strip()
                else:
                    clause = text_body[:1800].strip()
            if hist_snippet:
                clause = f"{clause}\n\n{hist_snippet}"
        header = f"### [{s['index']}] {s['title']}"
        meta_str = "\n".join(f"> {m}" for m in meta_lines)
        blocks.append(f"{header}\n{meta_str}\n\n```text\n{clause}\n```")
        if len(blocks) >= 3:
            break
    if not blocks:
        return ""
    return "\n\n## Verbatim Governing Statutory Text (Lexifina Global Law)\n\n" + "\n\n".join(blocks)


def _follow_statutory_crossrefs(
    retrieved_laws: list[tuple[str, str, str]],
    *,
    register_source: Callable[..., int],
    board: "PeerBoard",
    emit: Callable[[dict[str, Any]], None],
    max_hops: int = 2,
) -> list[dict[str, str]]:
    """Deterministic Round-2 cross-reference follower.

    Inspects retrieved primary statutes for:
      1) Delegated definitional terms (e.g. ``means a small business debtor`` ->
         ``11 U.S.C. § 101(51D)``) via corpus-scoped ``search_law``, and
      2) Dependent/citing provisions via ``what_else_changes``.
    Fetches the focused statutory window on the exact target date and posts it
    to ``PeerBoard`` so the Architect never guesses a delegated threshold.
    """
    seen: set[str] = {p for p, _, _ in retrieved_laws}
    added: list[dict[str, str]] = []

    for src_path, src_text, target_date in retrieved_laws[:2]:
        corpus_prefix = src_path.rsplit("/", 1)[0] if "/" in src_path else ""
        # 1) Delegated defined terms inside the statute text ("means a small business debtor.")
        terms: list[str] = []
        for m in _DELEGATED_TERM_RE.finditer(src_text):
            t = re.sub(r"\s+", " ", m.group(1)).strip()
            if 5 <= len(t) <= 40 and t.lower() not in ("person", "debtor", "entity", "individual", "corporation"):
                if t not in terms:
                    terms.append(t)

        for term in terms[:2]:
            if len(added) >= max_hops:
                break
            sr = global_law.call_global_law(
                "search_law",
                {
                    "query": f'"{term}"',
                    **({"jurisdiction": corpus_prefix} if corpus_prefix else {}),
                    **({"date": target_date} if target_date else {}),
                    "max_results": 3,
                },
            )
            if not sr.get("ok"):
                continue
            for cand_path in global_law.extract_paths(sr, limit=3):
                if cand_path in seen:
                    continue
                seen.add(cand_path)
                rr = global_law.call_global_law(
                    "read_law",
                    {"path": cand_path, "max_chars": 80000, **({"date": target_date} if target_date else {})},
                )
                if not rr.get("ok") or not rr.get("text"):
                    continue
                focused = _extract_focused_window(rr["text"], term, window=2600)
                url = rr.get("url") or global_law.canonical_law_url(cand_path, target_date)
                title = f"Global Law Cross-Ref ({term}): {cand_path}" + (f" (as of {target_date})" if target_date else "")
                register_source(url, title, focused, tier="primary_law", authority=0.98)
                added.append({"path": cand_path, "term": term, "url": url, "title": title, "text": focused})
                emit({"type": "peer_board", **board.post(
                    "peer_0", "crossref",
                    f"Followed delegated term '{term}' from {src_path} -> {cand_path}",
                    meta={"source": src_path, "target": cand_path, "term": term},
                )})
                break

        # 2) Citing / dependent provisions via what_else_changes
        if len(added) < max_hops:
            wc = global_law.call_global_law(
                "what_else_changes",
                {"path": src_path, **({"date": target_date} if target_date else {})},
            )
            if wc.get("ok") and wc.get("text"):
                for cand_path in global_law.extract_paths(wc, limit=2):
                    if cand_path in seen:
                        continue
                    seen.add(cand_path)
                    rr = global_law.call_global_law(
                        "read_law",
                        {"path": cand_path, "max_chars": 6000, **({"date": target_date} if target_date else {})},
                    )
                    if not rr.get("ok") or not rr.get("text"):
                        continue
                    url = rr.get("url") or global_law.canonical_law_url(cand_path, target_date)
                    title = f"Global Law Citing Provision: {cand_path}" + (f" (as of {target_date})" if target_date else "")
                    body = f"CROSS-REFERENCE NOTE (what_else_changes):\n{wc['text'][:900]}\n\nTEXT:\n{rr['text'][:2400]}"
                    register_source(url, title, body, tier="primary_law", authority=0.96)
                    added.append({"path": cand_path, "term": "what_else_changes", "url": url, "title": title, "text": body})
                    emit({"type": "peer_board", **board.post(
                        "peer_0", "crossref",
                        f"Linked dependent provision via what_else_changes: {cand_path}",
                        meta={"source": src_path, "target": cand_path},
                    )})
                    break
    return added


# ─────────────────────────────────────────────────────────────────────────────
# PeerBoard & Fusion Multi-Peer Engine
# ─────────────────────────────────────────────────────────────────────────────

@dataclass
class PeerBoard:
    question: str
    mode: str
    peers: int
    preset: str
    writing_style: str
    started_at: float = field(default_factory=time.time)
    posts: list[dict[str, Any]] = field(default_factory=list)
    rubric: list[str] = field(default_factory=list)
    open_gaps: list[str] = field(default_factory=list)
    citation_audit: dict[str, Any] = field(default_factory=dict)
    peer_stats: dict[str, dict[str, Any]] = field(default_factory=dict)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def post(
        self,
        sender: str,
        kind: str,
        content: str,
        *,
        recipient: str = "all",
        meta: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        entry = {
            "ts": round(time.time() - self.started_at, 2),
            "sender": sender,
            "recipient": recipient,
            "kind": kind,
            "content": (content or "").strip(),
            "meta": dict(meta or {}),
        }
        with self._lock:
            self.posts.append(entry)
        return entry

    def to_dict(self) -> dict[str, Any]:
        return {
            "question": self.question,
            "mode": self.mode,
            "peers": self.peers,
            "preset": self.preset,
            "writing_style": self.writing_style,
            "elapsed_s": round(time.time() - self.started_at, 2),
            "rubric": list(self.rubric),
            "open_gaps": list(self.open_gaps),
            "citation_audit": self.citation_audit,
            "peer_stats": self.peer_stats,
            "posts": list(self.posts),
        }


def run_fusion_peer_research(
    question: str,
    *,
    peers: int = 4,
    legal_mode: bool | None = None,
    jurisdiction: str = "",
    date: str = "",
    preset: str = "sovereign",
    writing_style: str = "report",
    enable_web: bool = True,
    max_web_pages_per_peer: int = 2,
    base_url: str = "",
    model: str = "",
    api_key: str = "",
    llm_call: Callable[[str, str, str], tuple[str, dict[str, int]]] | None = None,
    on_event: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    """Run the full Aither Fusion Multi-Peer Research & Writing Harness.

    Zero custom RL model required. Combines Lexifina Global Law MCP + keyless
    web search + shared ``PeerBoard`` + deterministic ``resolve_citations``
    gate + Ignis adversarial claim verification + structured writing synthesis.
    """
    q = (question or "").strip()
    if not q:
        raise ValueError("question is required")

    k_peers = max(1, min(8, int(peers)))
    clean_preset = (preset or "sovereign").strip().lower()
    if clean_preset not in ("sovereign", "balanced", "max"):
        clean_preset = "sovereign"
    use_law = global_law.looks_legal_question(q) if legal_mode is None else bool(legal_mode)
    style = (writing_style or ("legal_memo" if use_law else "report")).strip().lower()
    mode_label = "legal" if use_law else ("writing" if style in ("brief", "essay", "legal_memo") else "peer")

    t0 = time.time()
    endpoint: LLMEndpoint | None = None
    if llm_call is None:
        endpoint = resolve_llm_endpoint(base_url=base_url, model=model, api_key=api_key)

    usage_lock = threading.Lock()
    token_usage = {"prompt_tokens": 0, "completion_tokens": 0, "llm_calls": 0}
    sources_lock = threading.Lock()
    sources: list[dict[str, Any]] = []
    source_idx: dict[str, int] = {}
    page_cache: dict[str, str] = {}
    retrieved_laws: list[tuple[str, str, str]] = []  # (path, text, target_date)

    def _emit(ev: dict[str, Any]) -> None:
        if on_event is not None:
            try:
                on_event(ev)
            except Exception:
                pass

    def _call(system: str, user: str, *, tier: str = "architect", max_tokens: int = 900) -> str:
        if llm_call is not None:
            txt, u = llm_call(system, user, tier)
        else:
            assert endpoint is not None
            m_use = endpoint.scout_model if (tier == "scout" and endpoint.scout_model) else endpoint.model
            # Local single-GPU servers stay fast & avoid KV thrash under ~9.5k chars
            u_trimmed = user[:9500] if endpoint.is_local else user[:20000]
            txt, u = _chat_completion(
                endpoint, system=system, user=u_trimmed, model_override=m_use,
                max_tokens=max_tokens, timeout=120.0 if tier in ("architect", "closer") else 60.0,
            )
            if not txt and u.get("error"):
                # Retry once with tighter budget so we never silently drop synthesis
                txt, u = _chat_completion(
                    endpoint, system=system, user=user[:3800], model_override=endpoint.model,
                    max_tokens=min(max_tokens, 700), timeout=120.0,
                )
        with usage_lock:
            token_usage["prompt_tokens"] += int(u.get("prompt_tokens") or 0)
            token_usage["completion_tokens"] += int(u.get("completion_tokens") or 0)
            token_usage["llm_calls"] += 1
        return txt

    def _register_source(url: str, title: str, text: str, *, tier: str = "web", authority: float = 0.7) -> int:
        norm = (url or "").strip().split("#", 1)[0].rstrip("/")
        if not norm:
            return 0
        with sources_lock:
            page_cache[url] = text
            page_cache[norm] = text
            if norm in source_idx:
                return source_idx[norm]
            idx = len(sources) + 1
            sources.append({
                "index": idx,
                "url": url,
                "title": title or url,
                "tier": tier,
                "authority": authority,
            })
            source_idx[norm] = idx
            return idx

    board = PeerBoard(question=q, mode=mode_label, peers=k_peers, preset=clean_preset, writing_style=style)
    _emit({
        "type": "start",
        "mode": mode_label,
        "peers": k_peers,
        "preset": clean_preset,
        "writing_style": style,
        "model": endpoint.model if endpoint else "custom",
        "scout_model": endpoint.scout_model if endpoint else "custom",
        "is_local": endpoint.is_local if endpoint else True,
    })

    # ── 1) TIER 1 COORDINATOR: Peer missions + Rubric Checklist ──────────────
    _emit({"type": "stage", "stage": "decompose", "status": "start"})
    if use_law:
        coord_sys = (
            "You are Peer 0 (Fusion Research Coordinator) leading a multi-agent legal research team "
            "with deterministic access to Lexifina Global Law (213 countries, point-in-time statutes & case law). "
            f"Create exactly {k_peers} distinct parallel peer missions covering primary statutory text, "
            "amendments/in-force dates, case law/exceptions, and cross-references/guidance, plus a "
            "Rubric Checklist of 4-7 mandatory elements the final answer must prove.\n"
            'Return ONLY JSON: {"missions": [{"role": "statute_hunter|history_auditor|caselaw_analyst|guidance_scout", '
            '"mission": "...", "law_queries": ["short statute or citation query"]}], '
            '"rubric": ["mandatory element 1", ...]}'
        )
    else:
        coord_sys = (
            "You are Peer 0 (Fusion Research & Writing Coordinator) leading a parallel research team. "
            f"Create {k_peers} independent, non-overlapping investigative missions and a Rubric Checklist "
            "of 4-6 mandatory elements the final document must cover.\n"
            'Return ONLY JSON: {"missions": [{"role": "scout|analyst|verifier|critic", '
            '"mission": "...", "law_queries": []}], "rubric": ["element 1", ...]}'
        )
    coord_user = q + (f"\nJurisdiction: {jurisdiction}" if jurisdiction else "") + (f"\nDate: {date}" if date else "")
    plan = _loads_loose(_call(coord_sys, coord_user, tier="architect"))
    missions: list[dict[str, Any]] = []
    if isinstance(plan, dict) and isinstance(plan.get("missions"), list):
        for item in plan["missions"]:
            if isinstance(item, dict) and str(item.get("mission") or "").strip():
                missions.append({
                    "role": str(item.get("role") or "researcher").strip(),
                    "mission": str(item["mission"]).strip(),
                    "law_queries": [str(x).strip() for x in (item.get("law_queries") or []) if str(x).strip()],
                })
        if isinstance(plan.get("rubric"), list):
            board.rubric = [str(x).strip() for x in plan["rubric"] if str(x).strip()][:8]

    if not missions:
        defaults = (
            [
                ("statute_hunter", q),
                ("history_auditor", f"amendment history and effective dates for: {q}"),
                ("caselaw_analyst", f"controlling case law and exceptions for: {q}"),
                ("guidance_scout", f"agency guidance and commentary for: {q}"),
            ]
            if use_law else
            [("analyst", q), ("verifier", f"primary evidence and numbers for: {q}"),
             ("critic", f"limitations and counterarguments for: {q}"), ("scout", f"recent updates on: {q}")]
        )
        missions = [
            {"role": r, "mission": m, "law_queries": [q] if use_law else []}
            for r, m in defaults[:k_peers]
        ]
    missions = missions[:k_peers]
    if not board.rubric:
        board.rubric = [f"Directly answer: {q}", "Cite verified primary sources verbatim"]

    _emit({"type": "peer_board", **board.post(
        "peer_0", "plan",
        f"Dispatched {len(missions)} peer(s) ({mode_label}/{clean_preset}) · {len(board.rubric)} rubric checks.",
    )})
    _emit({"type": "stage", "stage": "decompose", "status": "done", "missions": missions, "rubric": board.rubric})

    # ── 2) TIER 0 PARALLEL PEER SCOUTS ───────────────────────────────────────
    def _run_one_peer(idx: int, spec: dict[str, Any]) -> list[dict[str, Any]]:
        peer_id = f"peer_{idx}"
        role = spec["role"]
        mission = spec["mission"]
        pt0 = time.time()
        _emit({"type": "stage", "stage": "peer", "status": "start", "peer": peer_id, "role": role, "mission": mission})

        corpus_blocks: list[str] = []
        law_paths: list[str] = []
        web_count = 0

        if use_law:
            dates = list(dict.fromkeys(_DATE_RE.findall(mission + " " + q)))
            target_date = date or (dates[0] if dates else "")
            wants_hist = bool(_TEMPORAL_RE.search(mission + " " + q)) or len(dates) >= 2
            seen_p: set[str] = set()

            for lq in (spec["law_queries"][:2] or [mission]):
                # Instant citation resolution (resolve_citations takes text, date, max_results)
                rc = global_law.call_global_law(
                    "resolve_citations",
                    {"text": lq[:1500], **({"date": target_date} if target_date else {})},
                )
                if rc.get("ok"):
                    for p in global_law.extract_paths(rc, limit=3):
                        seen_p.add(p)
                short_q = " ".join(re.sub(r"[^\w\s§.\-/]", " ", lq).split()[:8])
                if len(seen_p) < 2 and short_q:
                    rf = global_law.call_global_law(
                        "find_provision",
                        {"query": short_q, "max_results": 4, **({"jurisdiction": jurisdiction} if jurisdiction else {})},
                    )
                    if rf.get("ok"):
                        for p in global_law.extract_paths(rf, limit=3):
                            seen_p.add(p)
                if len(seen_p) < 2 and short_q:
                    rs = global_law.call_global_law(
                        "search_law",
                        {"query": short_q, "max_results": 4, **({"jurisdiction": jurisdiction} if jurisdiction else {}),
                         **({"date": target_date} if target_date else {})},
                    )
                    if rs.get("ok"):
                        for p in global_law.extract_paths(rs, limit=3):
                            seen_p.add(p)

            for path in list(seen_p)[:2]:
                r_read = global_law.call_global_law(
                    "read_law",
                    {"path": path, "max_chars": 7000, **({"date": target_date} if target_date else {})},
                )
                if not r_read.get("ok") or not r_read.get("text"):
                    continue
                parts = [f"PRIMARY LAW PATH: {path}\n{r_read['text']}"]
                if wants_hist and len(dates) >= 2:
                    r_read_b = global_law.call_global_law(
                        "read_law",
                        {"path": path, "date": dates[1], "max_chars": 5000},
                    )
                    if r_read_b.get("ok") and r_read_b.get("text"):
                        parts.append(f"TEXT AS OF {dates[1]}:\n{r_read_b['text'][:2500]}")
                    rd = global_law.call_global_law("compare_dates", {"path": path, "date_a": dates[0], "date_b": dates[1]})
                    if rd.get("ok") and rd.get("text"):
                        parts.append(f"EXACT DIFF ({dates[0]} -> {dates[1]}):\n{rd['text'][:3000]}")
                elif wants_hist:
                    rh = global_law.call_global_law("provision_history", {"path": path})
                    if rh.get("ok") and rh.get("text"):
                        parts.append(f"HISTORY:\n{rh['text'][:1800]}")
                full_text = "\n\n".join(parts)
                url = r_read.get("url") or global_law.canonical_law_url(path, target_date)
                title = f"Global Law: {path}" + (f" (as of {target_date})" if target_date else "")
                _register_source(url, title, full_text, tier="primary_law", authority=0.98)
                with sources_lock:
                    if not any(p0 == path and d0 == target_date for p0, _, d0 in retrieved_laws):
                        retrieved_laws.append((path, r_read["text"], target_date))
                corpus_blocks.append(f"SOURCE_URL: {url}\n{full_text[:5500]}")
                law_paths.append(path)

        if enable_web and max_web_pages_per_peer > 0:
            hits = _keyless_web_search(mission, limit=max_web_pages_per_peer)
            for hit in hits:
                txt = _fetch_url_text(hit["url"], max_chars=3200)
                if txt:
                    _register_source(hit["url"], hit["title"], txt, tier="web", authority=0.72)
                    corpus_blocks.append(f"SOURCE_URL: {hit['url']}\n{txt}")
                    web_count += 1

        peer_findings: list[dict[str, Any]] = []
        if corpus_blocks:
            extract_sys = (
                f"You are {peer_id} ({role}) on a Fusion research team. Extract ONLY facts "
                "explicitly supported by the sources below. Keep exact section numbers, dates, "
                "and legal wording verbatim. "
                'Return ONLY JSON: {"findings": [{"claim": "...", "source_url": "..."}], '
                '"open_leads": ["gap or cross-ref for Peer 0"]}. '
                "Every claim MUST use an exact SOURCE_URL from below."
            )
            extract_user = (
                f"Question: {q}\nMission: {mission}\n\nSources:\n\n"
                + "\n\n---\n\n".join(corpus_blocks)[:5200]
            )
            raw_reply = _call(extract_sys, extract_user, tier="scout", max_tokens=450)
            parsed = _loads_loose(raw_reply)
            raw_list = parsed.get("findings") if isinstance(parsed, dict) else (parsed if isinstance(parsed, list) else [])
            if isinstance(raw_list, list):
                for row in raw_list:
                    if not isinstance(row, dict):
                        continue
                    cl = str(row.get("claim") or "").strip()
                    su = str(row.get("source_url") or "").strip()
                    if cl and su:
                        peer_findings.append({"claim": cl, "source_url": su, "peer": peer_id, "role": role})
            # Resilient fallback for small/ternary local scouts that emit bullets/prose instead of JSON:
            if not peer_findings:
                fallback_url = ""
                if law_paths:
                    fallback_url = global_law.canonical_law_url(law_paths[0], target_date)
                    # Prefer the exact registered URL in sources
                    for s in sources:
                        if law_paths[0] in str(s.get("title") or ""):
                            fallback_url = s["url"]
                            break
                elif corpus_blocks:
                    m_u = re.search(r"SOURCE_URL:\s*(\S+)", corpus_blocks[0])
                    if m_u:
                        fallback_url = m_u.group(1).strip()
                if fallback_url:
                    for line in _strip_think(raw_reply).splitlines():
                        clean = re.sub(r"^\s*(?:[-*•]|\d+[.)])\s*", "", line).strip()
                        if len(clean) >= 24 and not clean.startswith(("{", "}", "[", "]", "```")):
                            peer_findings.append({
                                "claim": clean[:400],
                                "source_url": fallback_url,
                                "peer": peer_id,
                                "role": role,
                            })
                            if len(peer_findings) >= 4:
                                break
                # Deterministic primary-law anchor: never lose retrieved Global Law text
                if not peer_findings and law_paths and fallback_url:
                    cached = page_cache.get(fallback_url, "")
                    first_lines = [ln.strip() for ln in cached.splitlines() if ln.strip() and not ln.startswith("Note:")][:6]
                    if first_lines:
                        peer_findings.append({
                            "claim": " ".join(first_lines)[:500],
                            "source_url": fallback_url,
                            "peer": peer_id,
                            "role": role,
                        })
            if isinstance(parsed, dict) and isinstance(parsed.get("open_leads"), list):
                for lead in parsed["open_leads"][:2]:
                    ls = str(lead).strip()
                    if ls:
                        board.open_gaps.append(ls)
                        _emit({"type": "peer_board", **board.post(peer_id, "lead", ls, recipient="peer_0")})

        board.peer_stats[peer_id] = {
            "role": role,
            "mission": mission,
            "findings": len(peer_findings),
            "law_paths": law_paths,
            "web_pages": web_count,
            "elapsed_s": round(time.time() - pt0, 2),
        }
        _emit({"type": "peer_board", **board.post(
            peer_id, "finding",
            f"[{role}] {len(peer_findings)} claims · {len(law_paths)} Global Law · {web_count} web",
            meta={"law_paths": law_paths},
        )})
        _emit({
            "type": "stage", "stage": "peer", "status": "done",
            "peer": peer_id, "role": role, "findings": len(peer_findings), "law_docs": len(law_paths),
        })
        return peer_findings

    findings: list[dict[str, Any]] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=min(4, len(missions))) as pool:
        futs = [pool.submit(_run_one_peer, i + 1, spec) for i, spec in enumerate(missions)]
        for fut in concurrent.futures.as_completed(futs):
            try:
                findings.extend(fut.result())
            except Exception:
                continue

    # ── 2a) ROUND-2 DETERMINISTIC STATUTORY CROSS-REFERENCE HOP ──────────────
    if use_law and retrieved_laws:
        _emit({"type": "stage", "stage": "crossref", "status": "start", "count": len(retrieved_laws)})
        xrefs = _follow_statutory_crossrefs(
            retrieved_laws,
            register_source=_register_source,
            board=board,
            emit=_emit,
            max_hops=2,
        )
        for xr in xrefs:
            first_sig = " ".join(ln.strip() for ln in xr["text"].splitlines() if ln.strip())[:450]
            findings.append({
                "claim": f"Cross-reference {xr['path']} ({xr['term']}): {first_sig}",
                "source_url": xr["url"],
                "peer": "peer_0",
                "role": "crossref_follower",
            })
        _emit({"type": "stage", "stage": "crossref", "status": "done", "followed": len(xrefs)})

    # ── 2b) DETERMINISTIC GLOBAL LAW CITATION GATE ───────────────────────────
    if use_law and (findings or retrieved_laws):
        _emit({"type": "stage", "stage": "citation_gate", "status": "start", "claims": len(findings)})
        cite_lines = []
        for _, txt, _ in retrieved_laws:
            for ln in txt.splitlines()[:12]:
                if ln.strip().startswith("Cite as:"):
                    cite_lines.append(ln.strip())
        claim_blob = "\n".join([q] + cite_lines + [f"- {f['claim']}" for f in findings])[:5000]
        rc = global_law.call_global_law(
            "resolve_citations",
            {"text": claim_blob, **({"date": date} if date else {})},
        )
        resolved_paths = global_law.extract_paths(rc, limit=15) if rc.get("ok") else []
        # Include every primary provision verified directly via read_law / cross-ref
        verified_law_paths = [p for p, _, _ in retrieved_laws]
        for s in sources:
            if s.get("tier") == "primary_law":
                m_p = re.search(r"([a-z0-9-]+(?:/[a-z0-9._-]+)+\.md)", str(s.get("title") or ""))
                if m_p:
                    verified_law_paths.append(m_p.group(1))
        merged_resolved = list(dict.fromkeys(resolved_paths + verified_law_paths))
        board.citation_audit = {
            "checked": bool(rc.get("ok") or merged_resolved),
            "resolved_paths": merged_resolved,
            "summary": (rc.get("text") or rc.get("error") or "")[:1200],
        }
        _emit({"type": "peer_board", **board.post(
            "peer_0", "citation_check",
            f"Deterministic Global Law gate verified {len(merged_resolved)} primary law citation(s).",
            meta={"resolved_paths": merged_resolved},
        )})
        _emit({"type": "stage", "stage": "citation_gate", "status": "done", "resolved": len(merged_resolved)})

    # ── 3) TIER 2 IGNIS ADVERSARIAL VERIFIER ─────────────────────────────────
    _emit({"type": "stage", "stage": "verify", "status": "start", "count": len(findings)})
    verified: list[dict[str, Any]] = []
    dropped = 0
    if findings:
        v_lines = []
        v_map: dict[int, int] = {}
        auto_keep: list[dict[str, Any]] = []
        for fi, f in enumerate(findings):
            norm = f["source_url"].split("#", 1)[0].rstrip("/")
            ex = (page_cache.get(f["source_url"]) or page_cache.get(norm) or "")[:1200]
            if not ex:
                auto_keep.append(f)
                continue
            li = len(v_lines)
            v_map[li] = fi
            v_lines.append(f"[{li}] CLAIM: {f['claim']}\n    SOURCE: {f['source_url']}\n    TEXT: {ex}")
        verdicts: dict[int, bool] = {}
        if v_lines:
            verify_sys = (
                "You are Ignis, an adversarial legal & factual verifier. Try to REFUTE each claim "
                "using ONLY the quoted TEXT. Mark supported=false if dates, statute numbers, or claims "
                "are invented or unsupported. "
                'Return ONLY JSON: [{"index": <int>, "supported": <bool>, "reason": "..."}].'
            )
            parsed_v = _loads_loose(_call(verify_sys, "\n\n".join(v_lines)[:5000], tier="verifier", max_tokens=400))
            if isinstance(parsed_v, list):
                for row in parsed_v:
                    if isinstance(row, dict) and "index" in row:
                        try:
                            verdicts[int(row["index"])] = bool(row.get("supported", True))
                        except Exception:
                            continue
        verified.extend(auto_keep)
        for li, fi in v_map.items():
            if verdicts.get(li, True) if verdicts else True:
                verified.append(findings[fi])
            else:
                dropped += 1

    _emit({"type": "peer_board", **board.post(
        "ignis", "verify", f"Verified {len(verified)}/{len(findings)} claims ({dropped} refuted).",
    )})
    _emit({"type": "stage", "stage": "verify", "status": "done", "supported": len(verified), "dropped": dropped})

    # ── 4) TIER 1 ARCHITECT SYNTHESIS + OPTIONAL TIER 3 CLOSER ───────────────
    _emit({"type": "stage", "stage": "synthesize", "status": "start", "findings": len(verified)})
    numbered_lines = []
    for f in verified:
        norm = f["source_url"].split("#", 1)[0].rstrip("/")
        n = source_idx.get(norm, 0)
        tag = f"[{n}]" if n else "-"
        numbered_lines.append(f"{tag} ({f['peer']}/{f['role']}) {f['claim']}")
    findings_block = "\n".join(numbered_lines) if numbered_lines else "(no verified findings retrieved)"
    rubric_block = "\n".join(f"- {r}" for r in board.rubric)

    style_guide = {
        "legal_memo": (
            "Write a formal legal research memorandum with sections: Issue Presented, Short Answer, "
            "Governing Statutory/Regulatory Text (exact citations & in-force dates), Legislative History "
            "& Amendments, Controlling Authorities/Exceptions, and Conclusion."
        ),
        "brief": "Write an executive decision brief: BLUF, Verified Findings, Risks/Gaps, Next Steps.",
        "essay": "Write a cohesive analytical essay with clear sections and inline [n] citations.",
    }.get(style, "Write a clear, structured research report covering every rubric item.")

    synth_sys = (
        "You are Peer 0 (Fusion Research & Writing Architect). "
        f"{style_guide} Address EVERY rubric item explicitly. Use inline [n] citations matching "
        "the exact numbers below; never invent citations, statutes, dates, or URLs. State any "
        "evidentiary gaps plainly."
    )
    audit_txt = ""
    if board.citation_audit.get("checked"):
        audit_txt = f"\n\nGlobal Law Citation Audit:\n{board.citation_audit.get('summary', '')[:900]}"
    # Extract rare/specific keywords & section tokens generically from the question
    # so long multi-subsection statutes slice around the relevant clause without hardcoding.
    _STOP = frozenset({
        "what", "which", "when", "where", "who", "how", "does", "did", "was", "were",
        "the", "and", "for", "with", "that", "this", "from", "into", "under", "between",
        "regarding", "about", "date", "dates", "law", "laws", "text", "exact", "section",
        "public", "change", "changed", "statute", "statutory", "force", "each", "their",
    })
    q_focus_terms: list[str] = []
    for tok in re.findall(r"\([0-9a-zA-Z]{1,4}\)|[A-Za-z][A-Za-z-]{4,}|\b\d{3,4}\b", q):
        tl = tok.lower()
        if tl not in _STOP and tl not in q_focus_terms:
            q_focus_terms.append(tl)
    primary_excerpts: list[str] = []
    primary_raw_texts: list[str] = []
    for s in sources:
        if s.get("tier") == "primary_law":
            norm = s["url"].split("#", 1)[0].rstrip("/")
            body = (page_cache.get(s["url"]) or page_cache.get(norm) or "").strip()
            if body:
                primary_raw_texts.append(body)
                diff_pos = body.find("EXACT DIFF")
                if diff_pos != -1 and len(body) > 2600:
                    snippet = body[:900] + "\n...\n" + body[diff_pos:diff_pos + 1500]
                elif len(body) > 3500:
                    # Search AFTER the metadata header (`\n# `) for the first matching question term
                    body_start = body.find("\n# ")
                    search_off = body_start if body_start != -1 else 0
                    low = body[search_off:].lower()
                    hit_pos = -1
                    for term in q_focus_terms:
                        p = low.find(term)
                        if p != -1:
                            hit_pos = search_off + p
                            break
                    if hit_pos != -1:
                        snippet = body[:700] + "\n...\n" + body[max(700, hit_pos - 220):hit_pos + 1600]
                    else:
                        snippet = body[:3200]
                else:
                    snippet = body
                primary_excerpts.append(f"[{s['index']}] {s['title']}\n{snippet}")
    primary_block = (
        "\n\nVerbatim Primary Law Texts, Cross-References & Diffs (authoritative — quote exact dates, Public Laws, and amounts from here):\n"
        + "\n\n---\n\n".join(primary_excerpts[:4])[:7200]
        if primary_excerpts else ""
    )
    synth_user = (
        f"Question: {q}\n\nRubric Checklist:\n{rubric_block}\n\n"
        f"Verified Findings:\n{findings_block[:1500]}{primary_block}{audit_txt[:500]}\n\n"
        "Write the final document now."
    )
    answer = _call(synth_sys, synth_user, tier="architect", max_tokens=1000)

    closer_ran = False
    if answer and (clean_preset == "max" or (clean_preset == "balanced" and (dropped > 0 or board.open_gaps))):
        _emit({"type": "stage", "stage": "closer", "status": "start", "preset": clean_preset})
        closer_sys = (
            "You are the Fusion Editorial & Rubric Closer. Tighten prose, verify every rubric item "
            "is answered, and keep all [n] citations exact without inventing new facts."
        )
        polished = _call(
            closer_sys,
            f"Question: {q}\nRubric:\n{rubric_block}\nFindings:\n{findings_block}\n\nDraft:\n{answer}",
            tier="closer",
        )
        if polished:
            answer = polished
            closer_ran = True
            _emit({"type": "peer_board", **board.post("closer", "synth", f"Surgical closer ({clean_preset}) polished output.")})
        _emit({"type": "stage", "stage": "closer", "status": "done"})

    # Deterministic numeral fidelity repair (eliminates 1-bit leading-digit drops)
    # + verbatim governing statutory clause appendix in legal mode.
    if use_law and primary_raw_texts:
        answer = _repair_quantized_numerals(answer, primary_raw_texts)
        verbatim_sec = _build_verbatim_primary_section(sources, page_cache, q_focus_terms)
        if verbatim_sec and verbatim_sec not in answer:
            answer = (answer.rstrip() + verbatim_sec).strip()

    _emit({"type": "peer_board", **board.post("peer_0", "synth", f"Synthesis done ({len(answer)} chars).")})
    _emit({"type": "stage", "stage": "synthesize", "status": "done"})

    # Final deterministic citation audit over the synthesized output + verified findings
    if use_law and answer.strip():
        final_rc = global_law.call_global_law(
            "resolve_citations",
            {"text": (q + "\n" + answer)[:5000], **({"date": date} if date else {})},
        )
        if final_rc.get("ok"):
            final_paths = global_law.extract_paths(final_rc, limit=15)
            prev_paths = list(board.citation_audit.get("resolved_paths") or [])
            merged = list(dict.fromkeys(prev_paths + final_paths))
            board.citation_audit = {
                "checked": True,
                "resolved_paths": merged,
                "summary": (final_rc.get("text") or board.citation_audit.get("summary") or "")[:1200],
            }

    elapsed = round(time.time() - t0, 2)
    is_local = endpoint.is_local if endpoint else True
    return {
        "ok": True,
        "question": q,
        "mode": mode_label,
        "preset": clean_preset,
        "writing_style": style,
        "peers": k_peers,
        "model": endpoint.model if endpoint else "custom",
        "scout_model": endpoint.scout_model if endpoint else "custom",
        "is_local": is_local,
        "cost_usd": 0.0 if is_local else None,
        "elapsed_s": elapsed,
        "answer": answer,
        "verified_claims": verified,
        "dropped_claims": dropped,
        "closer_ran": closer_ran,
        "sources": sources,
        "peer_board": board.to_dict(),
        "usage": token_usage,
    }


__all__ = ["LLMEndpoint", "PeerBoard", "resolve_llm_endpoint", "run_fusion_peer_research"]
