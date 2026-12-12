"""Native AitherOS, AitherDesktop (awdesk :47931), and Harness Daemon (:8363/:8362) bridge.

Provides:
- Non-blocking avatar/activity state mirroring to ``awdesk`` (:47931/events) with dead-endpoint cooldown.
- Auto-discovery of the local AitherOS harness daemon (:8363 on Windows, :8362 on Linux/WSL).
- Unified multi-harness session listing, tail reading, steering/sending, and Decision Card answering.
- Thread-safe live ``TraceRing`` capturing tool calls, durations, errors, reasoning, and AitherOS events
  for the Cockpit's right-hand Traces pane.
"""

from __future__ import annotations

import json
import os
import threading
import time
import urllib.error
import urllib.request
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

_AWDESK_COOLDOWN_S = 20.0
_awdesk_dead_until = 0.0
_awdesk_url_cache: tuple[float, str] = (0.0, "")
_harness_url_cache: tuple[float, str] = (0.0, "")
_lock = threading.Lock()


@dataclass(frozen=True)
class TraceEvent:
    ts: str
    session_id: str
    kind: str  # tool.started | tool.completed | reasoning | session | awdesk | decision | error
    name: str
    detail: str = ""
    duration_s: float | None = None
    is_error: bool = False


class TraceRing:
    """Thread-safe chronological ring buffer of live agent, tool, and AitherOS trace events."""

    def __init__(self, maxlen: int = 300) -> None:
        self._buf: deque[TraceEvent] = deque(maxlen=maxlen)
        self._lock = threading.Lock()
        self._seq = 0

    @property
    def seq(self) -> int:
        return self._seq

    def record(
        self,
        kind: str,
        name: str,
        detail: str = "",
        *,
        session_id: str = "",
        duration_s: float | None = None,
        is_error: bool = False,
    ) -> TraceEvent:
        ev = TraceEvent(
            ts=datetime.now().strftime("%H:%M:%S"),
            session_id=session_id or "",
            kind=kind,
            name=name or kind,
            detail=(detail or "").replace("\r", " ").replace("\n", " ").strip()[:160],
            duration_s=duration_s,
            is_error=is_error,
        )
        with self._lock:
            self._buf.append(ev)
            self._seq += 1
        return ev

    def recent(self, limit: int = 80, *, session_id: str | None = None) -> list[TraceEvent]:
        with self._lock:
            items = list(self._buf)
        if session_id:
            items = [e for e in items if not e.session_id or e.session_id == session_id]
        return items[-limit:]


_TRACE_RING = TraceRing()


def get_trace_ring() -> TraceRing:
    return _TRACE_RING


def _awdesk_enabled() -> bool:
    raw = os.environ.get("AITHERSHELL_AWDESK", os.environ.get("AITHERSHELL_PERSONA", "1"))
    return str(raw).strip().lower() not in {"0", "false", "no", "off"}


def _wsl_host_ip() -> str:
    """Return Windows host IP from inside WSL2 (where awdesk binds a secondary listener on :47931)."""
    if os.name == "nt":
        return ""
    try:
        proc_ver = Path("/proc/version").read_text(encoding="utf-8", errors="ignore").lower()
        if "microsoft" not in proc_ver and "wsl" not in proc_ver:
            return ""
        # Default gateway from /proc/net/route is the exact vEthernet (WSL) Windows host IP.
        for line in Path("/proc/net/route").read_text(encoding="utf-8", errors="ignore").splitlines()[1:]:
            cols = line.split()
            if len(cols) >= 3 and cols[1] == "00000000":
                gw_hex = cols[2]
                if len(gw_hex) == 8:
                    octets = [str(int(gw_hex[i:i + 2], 16)) for i in (6, 4, 2, 0)]
                    return ".".join(octets)
    except OSError:
        pass
    return ""


def awdesk_base_url(*, force: bool = False) -> str:
    global _awdesk_url_cache
    env = (os.environ.get("AITHERSHELL_AWDESK_URL") or os.environ.get("AITHERSHELL_PERSONA_URL") or "").strip()
    if env:
        return env.removesuffix("/events").rstrip("/")
    now = time.monotonic()
    with _lock:
        ts, cached = _awdesk_url_cache
        if not force and cached and (now - ts) < 25.0:
            return cached
    candidates = ["http://127.0.0.1:47931"]
    wsl_ip = _wsl_host_ip()
    if wsl_ip:
        candidates.append(f"http://{wsl_ip}:47931")
    chosen = candidates[0]
    for cand in candidates:
        status, data = _http_json(f"{cand}/health", timeout=0.45)
        if status == 200 and isinstance(data, dict) and data.get("ok"):
            chosen = cand
            break
    with _lock:
        _awdesk_url_cache = (now, chosen)
    return chosen


def harness_token() -> str:
    tok = (os.environ.get("AITHER_HARNESS_TOKEN") or "").strip()
    if tok:
        return tok
    try:
        return (Path.home() / ".aither" / "harness_token").read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def _http_json(
    url: str,
    *,
    method: str = "GET",
    body: dict[str, Any] | None = None,
    token: str = "",
    timeout: float = 1.5,
) -> tuple[int, dict[str, Any] | None]:
    headers = {"Accept": "application/json", "User-Agent": "awsh-tui/4.1"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return resp.status, (json.loads(raw) if raw.strip() else {})
    except urllib.error.HTTPError as exc:
        try:
            raw = exc.read().decode("utf-8", errors="replace")
            return exc.code, (json.loads(raw) if raw.strip() else {"error": str(exc)})
        except Exception:
            return exc.code, {"error": str(exc)}
    except Exception:
        return 0, None


def resolve_harness_url(*, force: bool = False) -> str:
    """Resolve the active local AitherOS harness daemon (:8363 on Windows, :8362 on Linux/WSL)."""
    global _harness_url_cache
    env_url = (os.environ.get("AITHER_HARNESS_URL") or "").strip().rstrip("/")
    if env_url:
        return env_url
    now = time.monotonic()
    with _lock:
        ts, cached = _harness_url_cache
        if not force and cached and (now - ts) < 20.0:
            return cached
    candidates = (
        ["http://127.0.0.1:8363", "http://127.0.0.1:8362"]
        if os.name == "nt"
        else ["http://127.0.0.1:8362", "http://127.0.0.1:8363"]
    )
    chosen = candidates[0]
    for cand in candidates:
        status, data = _http_json(f"{cand}/health", timeout=0.7)
        if status == 200 and isinstance(data, dict) and data.get("ok"):
            chosen = cand
            break
    with _lock:
        _harness_url_cache = (now, chosen)
    return chosen


def awdesk_health() -> dict[str, Any]:
    """Probe local AitherDesktop / awdesk (:47931/health). Never raises."""
    global _awdesk_dead_until
    base = awdesk_base_url()
    if not _awdesk_enabled():
        return {"online": False, "url": base, "reason": "disabled"}
    status, data = _http_json(f"{base}/health", timeout=0.6)
    if status == 200 and isinstance(data, dict) and data.get("ok"):
        _awdesk_dead_until = 0.0
        stage = data.get("stage") if isinstance(data.get("stage"), dict) else {}
        return {
            "online": True,
            "url": base,
            "room": bool(stage.get("room")),
            "speaking": bool(stage.get("speaking")),
            "queued": int(stage.get("queued") or 0),
            "avatar": data.get("avatar") or "aither",
        }
    _awdesk_dead_until = time.monotonic() + _AWDESK_COOLDOWN_S
    return {"online": False, "url": base, "reason": f"http_{status}" if status else "offline"}


def _map_awdesk_voice_state(activity: str) -> dict[str, Any]:
    """Map CLI lifecycle activities onto awdesk bridge-server.cjs's exact isVoiceState schema.

    bridge-server.cjs accepts ONLY:
      phase:    'inactive' | 'starting' | 'active' | 'stopping'
      activity: 'idle' | 'listening' | 'speaking'
      microphoneMuted: boolean, outputMuted: boolean
    """
    act = (activity or "idle").strip().lower()
    if act in {"thinking", "working", "speaking"}:
        return {"phase": "active", "activity": "speaking", "microphoneMuted": True, "outputMuted": False}
    if act in {"listening", "active", "starting"}:
        return {"phase": "active", "activity": "listening", "microphoneMuted": True, "outputMuted": False}
    return {"phase": "inactive", "activity": "idle", "microphoneMuted": True, "outputMuted": False}


def sync_awdesk_activity(
    activity: str,
    *,
    session_id: str = "",
    detail: str = "",
) -> None:
    """Fire-and-forget state update to awdesk (:47931/events) so the desktop avatar reflects CLI work."""
    global _awdesk_dead_until
    if not _awdesk_enabled():
        return
    if time.monotonic() < _awdesk_dead_until:
        return

    payload: dict[str, Any] = {
        "type": "state",
        "state": _map_awdesk_voice_state(activity),
        "source": "awsh-tui",
    }
    if session_id:
        payload["sessionId"] = session_id
    if detail:
        payload["detail"] = detail[:120]

    def _send() -> None:
        global _awdesk_dead_until
        status, _ = _http_json(f"{awdesk_base_url()}/events", method="POST", body=payload, timeout=0.5)
        if status == 0:
            _awdesk_dead_until = time.monotonic() + _AWDESK_COOLDOWN_S

    threading.Thread(target=_send, name="awdesk-sync", daemon=True).start()


def ping_awdesk_desktop(note: str = "Aither Cockpit active") -> tuple[bool, str]:
    """Send a valid state + greet reaction event to awdesk (:47931) or report offline cleanly."""
    base = awdesk_base_url(force=True)
    if not _awdesk_enabled():
        return False, "awdesk sync disabled (AITHERSHELL_AWDESK=0)"
    status, _ = _http_json(
        f"{base}/events",
        method="POST",
        body={
            "type": "state",
            "state": _map_awdesk_voice_state("listening"),
            "source": "awsh-tui",
            "detail": note,
        },
        timeout=1.0,
    )
    if 200 <= status < 300:
        # Also trigger a visible greeting reaction on the desktop avatar stage.
        _http_json(f"{base}/events", method="POST", body={"type": "react", "emotion": "greet"}, timeout=0.6)
        _TRACE_RING.record("awdesk", "awdesk:ping", f"synced with {base}")
        return True, f"Synced with awdesk ({base})"
    return False, f"awdesk not reachable at {base} (HTTP {status or 'offline'})"


def fetch_harness_status() -> dict[str, Any]:
    url = resolve_harness_url()
    status, data = _http_json(f"{url}/health", timeout=1.0)
    if status == 200 and isinstance(data, dict) and data.get("ok"):
        nl = data.get("node_link") if isinstance(data.get("node_link"), dict) else {}
        return {
            "online": True,
            "url": url,
            "sessions": int(data.get("sessions") or 0),
            "connected": bool(nl.get("connected")),
            "harnesses": list(data.get("harnesses_installed") or []),
        }
    return {"online": False, "url": url, "sessions": 0, "connected": False, "harnesses": []}


def fetch_unified_sessions(limit: int = 25) -> list[dict[str, Any]]:
    """Return live unified harness sessions from :8363/:8362 (Antigravity, Claude, Codex, Aither TUI)."""
    url = resolve_harness_url()
    tok = harness_token()
    status, data = _http_json(f"{url}/sessions/unified", token=tok, timeout=1.5)
    if status != 200 or not isinstance(data, dict):
        status, data = _http_json(f"{url}/sessions", token=tok, timeout=1.5)
    if status != 200 or not isinstance(data, dict):
        return []
    rows = data.get("sessions")
    if not isinstance(rows, list):
        return []
    out: list[dict[str, Any]] = []
    for row in rows[:limit]:
        if not isinstance(row, dict):
            continue
        sid = str(row.get("id") or "")
        if not sid:
            continue
        out.append({
            "id": sid,
            "title": str(row.get("title") or row.get("name") or sid[:14]),
            "harness": str(row.get("harness_label") or row.get("harness") or "harness"),
            "status": str(row.get("status") or row.get("state") or "idle").lower(),
            "cwd": str(row.get("cwd") or ""),
            "summary": str(row.get("last_activity_summary") or row.get("last_prompt") or ""),
            "origin": str(row.get("origin") or "harness"),
        })
    return out


def fetch_harness_tail(session_id: str, limit: int = 40) -> list[str]:
    """Fetch recent output lines/events from a live harness session."""
    url = resolve_harness_url()
    tok = harness_token()
    status, data = _http_json(f"{url}/sessions/{session_id}/events?limit={limit}", token=tok, timeout=1.5)
    if status == 200 and isinstance(data, dict):
        events = data.get("events") or data.get("items") or []
        if isinstance(events, list) and events:
            lines: list[str] = []
            for ev in events[-limit:]:
                if isinstance(ev, dict):
                    kind = ev.get("kind") or ev.get("type") or ""
                    text = ev.get("text") or ev.get("content") or ev.get("summary") or ev.get("line") or ""
                    if text:
                        prefix = f"[{kind}] " if kind else ""
                        lines.append(f"{prefix}{str(text).strip()}")
                elif ev:
                    lines.append(str(ev))
            if lines:
                return lines
    status, detail = _http_json(f"{url}/sessions/{session_id}", token=tok, timeout=1.5)
    if status == 200 and isinstance(detail, dict):
        out = detail.get("tail") or detail.get("output") or detail.get("last_output") or ""
        if isinstance(out, str) and out.strip():
            return out.strip().splitlines()[-limit:]
        summary = detail.get("last_activity_summary") or detail.get("last_prompt") or ""
        if summary:
            return [str(summary)]
    return []


def send_to_harness_session(session_id: str, text: str) -> tuple[bool, str]:
    """Deliver a prompt/message to a live harness daemon session."""
    url = resolve_harness_url()
    tok = harness_token()
    for path, payload in (
        (f"/sessions/{session_id}/input", {"text": text}),
        (f"/sessions/{session_id}/send", {"text": text, "message": text}),
    ):
        status, data = _http_json(f"{url}{path}", method="POST", body=payload, token=tok, timeout=3.0)
        if 200 <= status < 300:
            _TRACE_RING.record("session", f"steer:{session_id[:8]}", text[:100], session_id=session_id)
            return True, f"Sent to {session_id[:12]}"
    return False, f"Harness refused send (HTTP {status or 'offline'})"


def fetch_harness_events_structured(session_id: str, limit: int = 30) -> list[TraceEvent]:
    """Fetch structured trace events for a highlighted :8363/:8362 fleet session."""
    url = resolve_harness_url()
    tok = harness_token()
    status, data = _http_json(f"{url}/sessions/{session_id}/events?limit={limit}", token=tok, timeout=1.5)
    if status != 200 or not isinstance(data, dict):
        return []
    events = data.get("events") or data.get("items") or []
    if not isinstance(events, list):
        return []
    out: list[TraceEvent] = []
    for ev in events[-limit:]:
        if not isinstance(ev, dict):
            continue
        raw_kind = str(ev.get("kind") or ev.get("type") or "event")
        ts_raw = ev.get("ts") or ev.get("timestamp") or ev.get("at") or ""
        ts = datetime.now().strftime("%H:%M:%S")
        if isinstance(ts_raw, (int, float)) and ts_raw > 1_000_000_000:
            ts = datetime.fromtimestamp(ts_raw / 1000.0 if ts_raw > 1e12 else ts_raw).strftime("%H:%M:%S")
        elif isinstance(ts_raw, str) and len(ts_raw) >= 19 and "T" in ts_raw:
            ts = ts_raw[11:19]
        name = str(ev.get("tool") or ev.get("name") or raw_kind)
        detail = str(ev.get("summary") or ev.get("text") or ev.get("content") or ev.get("line") or "").replace("\n", " ").strip()[:120]
        is_err = "err" in raw_kind.lower() or "fail" in raw_kind.lower() or bool(ev.get("is_error"))
        norm_kind = "tool.completed" if ("done" in raw_kind.lower() or "result" in raw_kind.lower()) else (
            "tool.started" if "tool" in raw_kind.lower() else raw_kind
        )
        out.append(TraceEvent(ts=ts, session_id=session_id, kind=norm_kind, name=name, detail=detail, is_error=is_err))
    return out


def fetch_decisions(limit: int = 10) -> list[dict[str, Any]]:
    """Fetch open Decision Cards from the local harness daemon."""
    url = resolve_harness_url()
    tok = harness_token()
    status, data = _http_json(f"{url}/decisions?status=open", token=tok, timeout=1.0)
    if status != 200 or not isinstance(data, dict):
        return []
    cards = data.get("decisions") or data.get("cards") or []
    if not isinstance(cards, list):
        return []
    return [c for c in cards[:limit] if isinstance(c, dict)]


def answer_decision(card_id: str, choice: str, note: str = "") -> tuple[bool, str]:
    """Answer an open Decision Card directly from the terminal cockpit."""
    url = resolve_harness_url()
    tok = harness_token()
    body: dict[str, Any] = {"choice": choice}
    if note:
        body["note"] = note
    status, data = _http_json(f"{url}/decisions/{card_id}/answer", method="POST", body=body, token=tok, timeout=3.0)
    if 200 <= status < 300:
        _TRACE_RING.record("decision", f"card:{card_id[:8]}", f"answered -> {choice}")
        return True, f"Answered card {card_id[:10]} -> {choice}"
    err = (data or {}).get("detail") or (data or {}).get("error") or f"HTTP {status or 'offline'}"
    return False, f"Failed to answer card: {err}"
