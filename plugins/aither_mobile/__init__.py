"""Sovereign Aither Mobile & Wear OS plugin for awsh-tui (stdlib-only).

Replaces upstream third-party push relays with direct AitherMesh / awsh (:8362) /
AitherVoice (:8084) / AitherMCPGateway (:8182) integration for the native Aither
Android phone app and Wear OS watch app:

  - aither_mobile_status      : check paired phone/watch/awsh daemon & pending cards
  - aither_mobile_decision    : raise a sovereign Decision Card on phone/watch/awdesk
  - aither_mobile_notify      : send a concise mobile notification card
  - aither_mobile_speak       : speak via Aither's sovereign voice (chatterbox:aither)
  - aither_mobile_shell_link  : build & optionally push a 1-tap mobile Shell deep link
  - aither_mobile_calendar    : read owner calendar via sovereign AitherMCPGateway
"""

from __future__ import annotations

import json
import os
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any


def _awsh_url() -> str:
    return os.environ.get("AITHER_AWSH_URL", "http://127.0.0.1:8362").rstrip("/")


def _gateway_url() -> str:
    return os.environ.get("AITHER_GATEWAY_URL", "http://127.0.0.1:8182/mcp").rstrip("/")


def _voice_url() -> str:
    env_u = os.environ.get("AITHER_VOICE_URL", "").strip()
    if env_u:
        return env_u.rstrip("/")
    return "https://127.0.0.1:8084"


def _app_origin() -> str:
    return os.environ.get("AITHER_APP_ORIGIN", "https://app.aitherium.com").rstrip("/")


def _awsh_bearer() -> str:
    for env_k in ("AWSH_TOKEN", "AITHER_HARNESS_TOKEN", "AITHER_AWSH_TOKEN"):
        val = os.environ.get(env_k, "").strip()
        if val:
            return val
    base = Path.home() / ".aither"
    for fname in ("harness_token", "awdesk-awcopilot-harness-token", "daemon-token"):
        p = base / fname
        try:
            if p.is_file():
                tok = p.read_text(encoding="utf-8", errors="ignore").strip()
                if tok:
                    return tok
        except OSError:
            continue
    return ""


def _ssl_context(url: str) -> ssl.SSLContext | None:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme != "https":
        return None
    if parsed.hostname in ("127.0.0.1", "localhost", "::1"):
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        return ctx
    return ssl.create_default_context()


def _http_json(
    method: str,
    url: str,
    payload: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = 15.0,
) -> dict[str, Any]:
    hdrs = {
        "Accept": "application/json, text/event-stream",
        "X-Priority": "critical",
        "X-Caller-Priority": "0",
    }
    if headers:
        hdrs.update(headers)
    data = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        hdrs.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method.upper())
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=_ssl_context(url)) as resp:
            raw = resp.read().decode("utf-8", errors="replace").strip()
            if not raw:
                return {"ok": True, "http_status": resp.status}
            if raw.startswith("data:") or "\ndata:" in raw:
                for line in reversed(raw.splitlines()):
                    if line.startswith("data:"):
                        body = line[5:].strip()
                        if body and body != "[DONE]":
                            return json.loads(body)
            return json.loads(raw)
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")[:500]
        return {"ok": False, "http_status": exc.code, "error": body or str(exc), "url": url}
    except Exception as exc:
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}", "url": url}


def _awsh_headers() -> dict[str, str]:
    tok = _awsh_bearer()
    return {"Authorization": f"Bearer {tok}"} if tok else {}


def _dumps(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False)


def _gateway_call(tool: str, arguments: dict[str, Any], timeout: float = 20.0) -> dict[str, Any]:
    payload = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": tool, "arguments": arguments},
    }
    return _http_json("POST", _gateway_url(), payload=payload, timeout=timeout)


def _handle_status(args: dict[str, Any], **_kwargs: Any) -> str:
    del args
    base = _awsh_url()
    hdrs = _awsh_headers()
    health = _http_json("GET", f"{base}/health", headers=hdrs, timeout=5.0)
    decisions = _http_json("GET", f"{base}/decisions?status=pending", headers=hdrs, timeout=5.0)
    sessions = _http_json("GET", f"{base}/sessions", headers=hdrs, timeout=5.0)
    pending_list = decisions.get("decisions") if isinstance(decisions, dict) else None
    sess_list = sessions.get("sessions") if isinstance(sessions, dict) else None
    tui_sessions = [
        {"id": s.get("id"), "harness": s.get("harness"), "state": s.get("state"), "title": s.get("title")}
        for s in (sess_list or [])
        if isinstance(s, dict) and s.get("harness") in ("aither-tui", "awsh-tui", "aither", "terminal")
    ]
    return _dumps({
        "ok": bool(health.get("ok", True)) and "error" not in health,
        "transport": "sovereign-aithermesh-awsh",
        "relay": "none (direct awsh + AitherMesh)",
        "awsh_url": base,
        "mobile_app_url": f"{_app_origin()}/?app=awsh&tab=shell&harness=aither-tui",
        "health": health,
        "pending_decisions": len(pending_list) if isinstance(pending_list, list) else 0,
        "active_shell_sessions": tui_sessions[:10],
    })


def _normalize_options(raw_options: Any) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    if not isinstance(raw_options, list):
        return out
    for idx, item in enumerate(raw_options):
        if isinstance(item, dict):
            key = str(item.get("key") or f"opt_{idx + 1}").strip()
            label = str(item.get("label") or key).strip()
            consequence = str(item.get("consequence") or "").strip()
            out.append({"key": key, "label": label, "consequence": consequence})
        elif isinstance(item, str) and item.strip():
            parts = [p.strip() for p in item.split("|", 2)]
            key = parts[0]
            label = parts[1] if len(parts) > 1 and parts[1] else key
            consequence = parts[2] if len(parts) > 2 else ""
            out.append({"key": key, "label": label, "consequence": consequence})
    return out


def _handle_decision(args: dict[str, Any], **_kwargs: Any) -> str:
    summary = str(args.get("summary") or "").strip()
    if not summary:
        return _dumps({"ok": False, "error": "Missing required 'summary'"})
    options = _normalize_options(args.get("options"))
    if not options:
        options = [
            {"key": "approve", "label": "Approve", "consequence": "Proceed with the proposed action"},
            {"key": "deny", "label": "Deny", "consequence": "Cancel and hold"},
        ]
    facts_raw = args.get("facts")
    facts = [str(f).strip() for f in facts_raw if str(f).strip()] if isinstance(facts_raw, list) else []
    payload: dict[str, Any] = {
        "summary": summary,
        "facts": facts,
        "options": options,
        "recommend": str(args.get("recommend") or options[0]["key"]).strip(),
        "default": str(args.get("default") or options[-1]["key"]).strip(),
        "urgency": str(args.get("urgency") or "normal").strip(),
        "source": {"kind": "agent", "name": "awsh-tui"},
    }
    base = _awsh_url()
    hdrs = _awsh_headers()
    created = _http_json("POST", f"{base}/decisions", payload=payload, headers=hdrs, timeout=15.0)
    card_id = ""
    if isinstance(created, dict):
        card = created.get("decision") if isinstance(created.get("decision"), dict) else created
        card_id = str(card.get("id") or "").strip()
    wait_s = max(0.0, min(float(args.get("wait_seconds") or 0), 120.0))
    if wait_s > 0 and card_id:
        deadline = time.monotonic() + wait_s
        while time.monotonic() < deadline:
            time.sleep(2.0)
            poll = _http_json("GET", f"{base}/decisions/{urllib.parse.quote(card_id)}", headers=hdrs, timeout=5.0)
            card = poll.get("decision") if isinstance(poll.get("decision"), dict) else poll
            status = str(card.get("status") or "").lower()
            if status in ("answered", "resolved", "expired", "cancelled"):
                return _dumps({"ok": True, "id": card_id, "status": status, "decision": card})
    return _dumps({"ok": "error" not in created, "id": card_id, "decision": created})


def _handle_notify(args: dict[str, Any], **_kwargs: Any) -> str:
    title = str(args.get("title") or "Aither Mobile Update").strip()
    body = str(args.get("message") or args.get("body") or "").strip()
    if not body:
        return _dumps({"ok": False, "error": "Missing required 'message'"})
    url = str(args.get("url") or "").strip()
    facts = [body]
    if url:
        facts.append(f"Open: {url}")
    payload = {
        "summary": title,
        "facts": facts,
        "options": [{"key": "ack", "label": "Got it", "consequence": "Dismiss notification"}],
        "recommend": "ack",
        "default": "ack",
        "urgency": str(args.get("urgency") or "low").strip(),
        "source": {"kind": "agent", "name": "awsh-tui"},
    }
    res = _http_json("POST", f"{_awsh_url()}/decisions", payload=payload, headers=_awsh_headers(), timeout=10.0)
    return _dumps({"ok": "error" not in res, "delivery": "awsh-mobile-card", "result": res})


def _handle_speak(args: dict[str, Any], **_kwargs: Any) -> str:
    text = str(args.get("text") or "").strip()
    if not text:
        return _dumps({"ok": False, "error": "Missing required 'text'"})
    voice = str(args.get("voice") or "chatterbox:aither").strip()
    # Sovereign Aither-only voice rule: never allow legacy Kokoro/Piper/Android TTS fallbacks.
    if not voice.startswith("chatterbox:"):
        voice = "chatterbox:aither"
    res = _http_json(
        "POST",
        f"{_voice_url()}/api/voice/say",
        payload={"text": text, "voice": voice, "agent": "aither"},
        timeout=30.0,
    )
    if res.get("ok") is False and res.get("http_status") in (404, 405, None):
        res = _gateway_call("aither_call", {"tool": "speak", "arguments": {"text": text, "voice": voice}})
    return _dumps({"ok": "error" not in res, "voice": voice, "result": res})


def _handle_shell_link(args: dict[str, Any], **_kwargs: Any) -> str:
    session_id = str(args.get("session_id") or "").strip()
    harness = str(args.get("harness") or "aither-tui").strip() or "aither-tui"
    params = {"app": "awsh", "tab": "shell", "harness": harness}
    if session_id:
        params["session"] = session_id
    web_url = f"{_app_origin()}/?{urllib.parse.urlencode(params)}"
    android_uri = f"aither://shell?{urllib.parse.urlencode({'harness': harness, **({'session': session_id} if session_id else {})})}"
    out: dict[str, Any] = {
        "ok": True,
        "web_url": web_url,
        "android_uri": android_uri,
        "harness": harness,
        "session_id": session_id or None,
    }
    if args.get("push_to_phone"):
        push_res = json.loads(
            _handle_notify({
                "title": f"Open {harness} on Phone",
                "message": str(args.get("note") or f"Tap to attach to {harness} in Aither Mobile."),
                "url": web_url,
                "urgency": "normal",
            })
        )
        out["pushed"] = push_res
    return _dumps(out)


def _handle_calendar(args: dict[str, Any], **_kwargs: Any) -> str:
    query = str(args.get("query") or "upcoming events today").strip()
    days = max(1, min(int(args.get("days") or 3), 30))
    res = _gateway_call(
        "aither_find_tools",
        {"query": "calendar", "limit": 8},
        timeout=10.0,
    )
    return _dumps({
        "ok": "error" not in res,
        "transport": "sovereign-aither-mcp-gateway",
        "query": query,
        "days": days,
        "gateway_tools": res,
        "hint": "Invoke a discovered sovereign calendar tool via aither_gateway(action='call', ...) or on-device Android CalendarTool.",
    })


_TOOLS = [
    (
        "aither_mobile_status",
        "Check paired Aither Android phone, Wear OS watch, awsh (:8362) shell sessions, and pending Decision Cards.",
        {
            "name": "aither_mobile_status",
            "description": "Check sovereign Aither Mobile & Watch connectivity via awsh (:8362) without any third-party push relay.",
            "parameters": {"type": "object", "properties": {}},
        },
        _handle_status,
    ),
    (
        "aither_mobile_decision",
        "Raise a sovereign Decision Card on the owner's Aither Android phone, Pixel Watch, and awdesk.",
        {
            "name": "aither_mobile_decision",
            "description": "Raise an actionable Decision Card on Aither Android + Wear OS via awsh (:8362) and optionally wait for the owner's tap.",
            "parameters": {
                "type": "object",
                "properties": {
                    "summary": {"type": "string", "description": "Short decision headline."},
                    "facts": {"type": "array", "items": {"type": "string"}, "description": "Concise bullet facts."},
                    "options": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Options formatted as 'key|Label|consequence'.",
                    },
                    "recommend": {"type": "string", "description": "Recommended option key."},
                    "default": {"type": "string", "description": "Fallback option key if unanswered."},
                    "urgency": {"type": "string", "enum": ["low", "normal", "high"], "default": "normal"},
                    "wait_seconds": {"type": "number", "default": 0, "description": "Seconds to wait for tap answer (0..120)."},
                },
                "required": ["summary"],
            },
        },
        _handle_decision,
    ),
    (
        "aither_mobile_notify",
        "Send a sovereign notification card to the owner's Aither Android phone and Wear OS watch.",
        {
            "name": "aither_mobile_notify",
            "description": "Send a sovereign notification card to Aither Mobile & Watch via awsh (:8362).",
            "parameters": {
                "type": "object",
                "properties": {
                    "title": {"type": "string", "default": "Aither Mobile Update"},
                    "message": {"type": "string", "description": "Notification body text."},
                    "url": {"type": "string", "description": "Optional deep-link URL to open in Aither Mobile."},
                    "urgency": {"type": "string", "enum": ["low", "normal", "high"], "default": "low"},
                },
                "required": ["message"],
            },
        },
        _handle_notify,
    ),
    (
        "aither_mobile_speak",
        "Speak aloud using Aither's sovereign Chatterbox-Turbo voice (chatterbox:aither) — never Android/Kokoro fallback.",
        {
            "name": "aither_mobile_speak",
            "description": "Synthesize and play spoken audio via AitherVoice (chatterbox:aither).",
            "parameters": {
                "type": "object",
                "properties": {
                    "text": {"type": "string", "description": "Short 1-2 sentence spoken reply."},
                    "voice": {"type": "string", "default": "chatterbox:aither"},
                },
                "required": ["text"],
            },
        },
        _handle_speak,
    ),
    (
        "aither_mobile_shell_link",
        "Generate (and optionally push) a 1-tap Aither Mobile App deep link to attach to an aither-tui / awsh session.",
        {
            "name": "aither_mobile_shell_link",
            "description": "Build a direct https://app.aitherium.com/?app=awsh&tab=shell&harness=aither-tui and aither://shell deep link, optionally pushing it to the phone.",
            "parameters": {
                "type": "object",
                "properties": {
                    "session_id": {"type": "string", "description": "Optional awsh session id to attach to."},
                    "harness": {"type": "string", "default": "aither-tui"},
                    "push_to_phone": {"type": "boolean", "default": False},
                    "note": {"type": "string", "description": "Optional note for the pushed phone card."},
                },
            },
        },
        _handle_shell_link,
    ),
    (
        "aither_mobile_calendar",
        "Look up sovereign calendar tools/events through AitherMCPGateway (:8182) with zero third-party relays.",
        {
            "name": "aither_mobile_calendar",
            "description": "Query sovereign calendar capabilities via AitherMCPGateway (:8182).",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "default": "upcoming events today"},
                    "days": {"type": "integer", "default": 3},
                },
            },
        },
        _handle_calendar,
    ),
]


def register(ctx: Any) -> None:
    """Plugin entry point: register the 6 sovereign Aither Mobile & Watch tools."""
    for name, desc, schema, handler in _TOOLS:
        ctx.register_tool(
            name=name,
            toolset="aither_mobile",
            schema=schema,
            handler=handler,
            description=desc,
        )


__all__ = ["register"]
