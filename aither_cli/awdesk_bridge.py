"""Native AitherOS, AitherDesktop (awdesk :47931), and Harness Daemon (:8363/:8362) bridge.

Provides:
- Non-blocking avatar/activity state mirroring to ``awdesk`` (:47931/events) with dead-endpoint cooldown.
- Auto-discovery of the local AitherOS harness daemon (:8363 on Windows, :8362 on Linux/WSL).
- Unified multi-harness session listing, tail reading, steering/sending, and Decision Card answering.
- Thread-safe live ``TraceRing`` capturing tool calls, durations, errors, reasoning, and AitherOS events
  for the Cockpit's right-hand Traces pane.
"""

from __future__ import annotations

import concurrent.futures
import ipaddress
import json
import os
import ssl
import threading
import time
import urllib.error
import urllib.parse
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
_fleet_nodes_cache: tuple[float, list["FleetNode"]] = (0.0, [])
_lock = threading.Lock()
_AITHERMESH_NET = ipaddress.ip_network("100.64.0.0/10")


@dataclass(frozen=True)
class FleetNode:
    id: str
    label: str
    url: str
    token: str = ""
    kind: str = "local"  # "local" | "mesh" | "cloud"
    online: bool = False
    sessions: int = 0
    harnesses: tuple[str, ...] = ()
    connected: bool = False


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


def _ssl_context_for(url: str) -> ssl.SSLContext | None:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme.lower() != "https":
        return None
    host = (parsed.hostname or "").strip().lower().strip("[]")
    if host in ("127.0.0.1", "localhost", "::1"):
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        return ctx
    try:
        if ipaddress.ip_address(host) in _AITHERMESH_NET:
            ctx = ssl.create_default_context()
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
            return ctx
    except ValueError:
        pass
    return ssl.create_default_context()


def _cloud_auth_token() -> str:
    env_tok = (os.environ.get("AITHER_AUTH_TOKEN") or os.environ.get("AITHER_ACCESS_TOKEN") or "").strip()
    if env_tok:
        return env_tok
    try:
        raw = json.loads((Path.home() / ".aither" / "auth.json").read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            return str(raw.get("access_token") or raw.get("token") or "").strip()
    except Exception:
        pass
    return ""


def _http_json(
    url: str,
    *,
    method: str = "GET",
    body: dict[str, Any] | None = None,
    token: str = "",
    timeout: float = 1.5,
) -> tuple[int, dict[str, Any] | None]:
    headers = {"Accept": "application/json", "User-Agent": "awsh-tui/4.4"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=_ssl_context_for(url)) as resp:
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
    """Resolve the active local AitherOS harness daemon (:8363 on Windows, :8362/:10002 on Linux/WSL/awnix)."""
    global _harness_url_cache
    env_url = (os.environ.get("AITHER_HARNESS_URL") or "").strip().rstrip("/")
    if env_url:
        return env_url
    now = time.monotonic()
    with _lock:
        ts, cached = _harness_url_cache
        if not force and cached and (now - ts) < 20.0:
            return cached
    awnix_port = (os.environ.get("AWNIX_HARNESS_PORT") or "").strip()
    candidates = (
        ["http://127.0.0.1:8363", "http://127.0.0.1:8362"]
        if os.name == "nt"
        else [
            *([] if not awnix_port else [f"http://127.0.0.1:{awnix_port}"]),
            "http://127.0.0.1:8362",
            "http://127.0.0.1:10002",
            "http://127.0.0.1:8363",
        ]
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


def _load_configured_fleet_nodes() -> list[dict[str, str]]:
    """Load optional user-declared remote harness nodes from ~/.aither/fleet_nodes.json."""
    cfg_path = Path.home() / ".aither" / "fleet_nodes.json"
    if not cfg_path.is_file():
        return []
    try:
        raw = json.loads(cfg_path.read_text(encoding="utf-8"))
    except Exception:
        return []
    items = raw.get("nodes") if isinstance(raw, dict) else raw
    if not isinstance(items, list):
        return []
    out: list[dict[str, str]] = []
    for row in items:
        if not isinstance(row, dict):
            continue
        url = str(row.get("url") or "").strip().rstrip("/")
        if not url:
            continue
        nid = str(row.get("id") or row.get("name") or url).strip()
        label = str(row.get("label") or row.get("name") or nid).strip()
        tok = str(row.get("token") or "").strip()
        kind = str(row.get("kind") or ("local" if "127.0.0.1" in url or "localhost" in url else "mesh")).strip()
        out.append({"id": nid, "label": label, "url": url, "token": tok, "kind": kind})
    return out


def discover_fleet_nodes(*, force: bool = False, include_cloud: bool = True) -> list[FleetNode]:
    """Concurrently probe local, AitherMesh, user-configured, and signed-in Cloud Tunnel harness nodes."""
    global _fleet_nodes_cache
    now = time.monotonic()
    with _lock:
        ts, cached = _fleet_nodes_cache
        if not force and cached and (now - ts) < 12.0:
            return list(cached)

    local_tok = harness_token()
    cloud_tok = _cloud_auth_token()
    candidates: list[dict[str, str]] = []
    seen_urls: set[str] = set()

    def _add(nid: str, label: str, url: str, token: str, kind: str) -> None:
        clean = url.strip().rstrip("/")
        if not clean or clean in seen_urls:
            return
        seen_urls.add(clean)
        candidates.append({"id": nid, "label": label, "url": clean, "token": token, "kind": kind})

    # 1. Local daemons (Windows :8363, Linux/WSL :8362, awnix per-user :10002)
    primary = resolve_harness_url(force=force)
    _add("local", "Local", primary, local_tok, "local")
    if os.name == "nt":
        _add("local-wsl", "Local WSL", "http://127.0.0.1:8362", local_tok, "local")
    else:
        _add("local-8362", "Local :8362", "http://127.0.0.1:8362", local_tok, "local")
        _add("local-awnix", "Local awnix", "http://127.0.0.1:10002", local_tok, "local")
        wsl_ip = _wsl_host_ip()
        if wsl_ip:
            _add("win-host", "PC Windows", f"http://{wsl_ip}:8363", local_tok, "local")

    # 2. User-configured fleet nodes (~/.aither/fleet_nodes.json)
    for cfg_node in _load_configured_fleet_nodes():
        _add(cfg_node["id"], cfg_node["label"], cfg_node["url"], cfg_node["token"] or local_tok, cfg_node["kind"])

    # 3. Canonical AitherMesh fleet peers
    if os.environ.get("AITHER_FLEET_MESH_PROBE", "1").strip().lower() not in {"0", "false", "no", "off"}:
        _add("pc-win", "PC 5090 Win", "http://100.64.0.8:8363", local_tok, "mesh")
        _add("pc-wsl", "PC 5090 WSL", "http://100.64.0.2:8362", local_tok, "mesh")
        _add("onyx-zero", "Onyx Zero", "http://100.64.0.3:8362", local_tok, "mesh")
        _add("dgx-spark", "DGX Spark", "http://100.64.0.1:8362", local_tok, "mesh")

    # 4. Signed-in Cloud Tunnel enrolled nodes (works over 5G / away from home LAN)
    if include_cloud and cloud_tok:
        portal = (os.environ.get("AITHER_APP_ORIGIN") or "https://app.aitherium.com").strip().rstrip("/")
        st_n, ndata = _http_json(f"{portal}/api/nodes", token=cloud_tok, timeout=2.0)
        if st_n == 200 and isinstance(ndata, dict):
            endpoints = ndata.get("endpoints") or ndata.get("nodes") or []
            if isinstance(endpoints, list):
                for ep in endpoints:
                    if not isinstance(ep, dict):
                        continue
                    nid = str(ep.get("node_id") or ep.get("id") or "").strip()
                    if not nid:
                        continue
                    if str(ep.get("status") or "").lower() == "offline":
                        continue
                    hname = str(ep.get("hostname") or ep.get("label") or nid[:14]).strip()
                    _add(f"cloud:{nid}", f"Cloud · {hname}", f"{portal}/api/harness/{nid}", cloud_tok, "cloud")

    def _probe(c: dict[str, str]) -> FleetNode:
        st, data = _http_json(f"{c['url']}/health", token=c["token"], timeout=0.95)
        if st == 200 and isinstance(data, dict) and data.get("ok"):
            nl = data.get("node_link") if isinstance(data.get("node_link"), dict) else {}
            return FleetNode(
                id=c["id"],
                label=c["label"],
                url=c["url"],
                token=c["token"],
                kind=c["kind"],
                online=True,
                sessions=int(data.get("sessions") or 0),
                harnesses=tuple(str(h) for h in (data.get("harnesses_installed") or [])),
                connected=bool(nl.get("connected")),
            )
        return FleetNode(
            id=c["id"], label=c["label"], url=c["url"], token=c["token"], kind=c["kind"], online=False,
        )

    probed: list[FleetNode] = []
    if candidates:
        with concurrent.futures.ThreadPoolExecutor(max_workers=min(8, len(candidates))) as pool:
            futs = [pool.submit(_probe, c) for c in candidates]
            for fut in futs:
                try:
                    probed.append(fut.result())
                except Exception:
                    continue

    # Deduplicate same local daemon reachable via both loopback/WSL-bridge and Tailscale IP (keep local first)
    online_raw = [n for n in probed if n.online]
    local_sigs = {
        (urllib.parse.urlparse(n.url).port, n.harnesses)
        for n in online_raw
        if n.kind == "local"
    }
    online_nodes: list[FleetNode] = []
    for n in online_raw:
        sig = (urllib.parse.urlparse(n.url).port, n.harnesses)
        if n.kind == "mesh" and sig in local_sigs:
            continue
        online_nodes.append(n)
    offline_nodes = [n for n in probed if not n.online]
    ordered = online_nodes + offline_nodes
    with _lock:
        _fleet_nodes_cache = (now, ordered)
    return list(ordered)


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


def fetch_unified_sessions(limit: int = 40, *, include_remote: bool = True) -> list[dict[str, Any]]:
    """Return live unified harness sessions across local AND remote AitherMesh / Cloud fleet nodes."""
    nodes = [n for n in discover_fleet_nodes(include_cloud=include_remote) if n.online]
    if not include_remote:
        nodes = [n for n in nodes if n.kind == "local"]
    if not nodes:
        url = resolve_harness_url()
        nodes = [FleetNode(id="local", label="Local", url=url, token=harness_token(), kind="local", online=True)]

    def _fetch_one(node: FleetNode) -> list[dict[str, Any]]:
        status, data = _http_json(f"{node.url}/sessions/unified", token=node.token, timeout=1.5)
        if status != 200 or not isinstance(data, dict):
            status, data = _http_json(f"{node.url}/sessions", token=node.token, timeout=1.5)
        if status != 200 or not isinstance(data, dict):
            return []
        rows = data.get("sessions")
        if not isinstance(rows, list):
            return []
        items: list[dict[str, Any]] = []
        for row in rows[:limit]:
            if not isinstance(row, dict):
                continue
            sid = str(row.get("id") or "")
            if not sid:
                continue
            items.append({
                "id": sid,
                "title": str(row.get("title") or row.get("name") or sid[:14]),
                "harness": str(row.get("harness_label") or row.get("harness") or "harness"),
                "status": str(row.get("status") or row.get("state") or "idle").lower(),
                "cwd": str(row.get("cwd") or ""),
                "summary": str(row.get("last_activity_summary") or row.get("last_prompt") or ""),
                "origin": str(row.get("origin") or "harness"),
                "node_id": node.id,
                "node_label": node.label,
                "daemon_url": node.url,
                "daemon_token": node.token,
                "node_kind": node.kind,
            })
        return items

    out: list[dict[str, Any]] = []
    seen_sids: set[str] = set()
    with concurrent.futures.ThreadPoolExecutor(max_workers=min(6, len(nodes))) as pool:
        for batch in pool.map(_fetch_one, nodes):
            for row in batch:
                sid = row["id"]
                if sid in seen_sids:
                    continue
                seen_sids.add(sid)
                out.append(row)
                if len(out) >= limit:
                    return out
    return out


def fetch_harness_tail(
    session_id: str,
    limit: int = 40,
    *,
    daemon_url: str = "",
    token: str = "",
) -> list[str]:
    """Fetch recent output lines/events from a live local or remote harness session."""
    url = (daemon_url or resolve_harness_url()).rstrip("/")
    tok = token if daemon_url else harness_token()
    status, data = _http_json(f"{url}/sessions/{session_id}/events?limit={limit}", token=tok, timeout=1.8)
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
    status, detail = _http_json(f"{url}/sessions/{session_id}", token=tok, timeout=1.8)
    if status == 200 and isinstance(detail, dict):
        out = detail.get("tail") or detail.get("output") or detail.get("last_output") or ""
        if isinstance(out, str) and out.strip():
            return out.strip().splitlines()[-limit:]
        summary = detail.get("last_activity_summary") or detail.get("last_prompt") or ""
        if summary:
            return [str(summary)]
    return []


def send_to_harness_session(
    session_id: str,
    text: str,
    *,
    daemon_url: str = "",
    token: str = "",
) -> tuple[bool, str]:
    """Deliver a prompt/message to a live local or remote harness daemon session."""
    url = (daemon_url or resolve_harness_url()).rstrip("/")
    tok = token if daemon_url else harness_token()
    status = 0
    for path, payload in (
        (f"/sessions/{session_id}/input", {"text": text}),
        (f"/sessions/{session_id}/send", {"text": text, "message": text}),
    ):
        status, data = _http_json(f"{url}{path}", method="POST", body=payload, token=tok, timeout=3.5)
        if 200 <= status < 300:
            _TRACE_RING.record("session", f"steer:{session_id[:8]}", text[:100], session_id=session_id)
            return True, f"Sent to {session_id[:12]}"
    return False, f"Harness refused send (HTTP {status or 'offline'})"


def spawn_harness_session(
    harness: str = "aither-tui",
    *,
    title: str = "",
    prompt: str = "",
    cwd: str = "",
    daemon_url: str = "",
    token: str = "",
) -> tuple[bool, str, str]:
    """Spawn a new session on any local or remote harness daemon; returns (ok, session_id, message)."""
    url = (daemon_url or resolve_harness_url()).rstrip("/")
    tok = token if daemon_url else harness_token()
    candidates = [harness] if harness != "aither-tui" else ["aither-tui", "awsh", "awdk", "terminal"]
    last_status = 0
    last_err = ""
    for cand in candidates:
        payload: dict[str, Any] = {"harness": cand}
        if title:
            payload["title"] = title
        if cwd:
            payload["cwd"] = cwd
        if prompt:
            payload["prompt"] = prompt
        status, data = _http_json(f"{url}/sessions", method="POST", body=payload, token=tok, timeout=6.0)
        last_status = status
        if 200 <= status < 300 and isinstance(data, dict):
            sid = str(data.get("id") or data.get("session_id") or "")
            if sid and prompt and data.get("turns", 0) == 0:
                _http_json(f"{url}/sessions/{sid}/input", method="POST", body={"text": prompt}, token=tok, timeout=3.0)
            _TRACE_RING.record("session", f"spawn:{cand}", f"{sid[:10]} @ {url}", session_id=sid)
            return True, sid, f"Spawned {cand} ({sid[:10]})"
        last_err = str((data or {}).get("detail") or (data or {}).get("error") or f"HTTP {status or 'offline'}")
        if status != 400:
            break
    return False, "", f"Spawn failed ({last_err or f'HTTP {last_status}'})"


def interrupt_harness_session(
    session_id: str,
    *,
    daemon_url: str = "",
    token: str = "",
) -> tuple[bool, str]:
    """Interrupt a running local or remote harness session."""
    url = (daemon_url or resolve_harness_url()).rstrip("/")
    tok = token if daemon_url else harness_token()
    status, data = _http_json(f"{url}/sessions/{session_id}/interrupt", method="POST", body={}, token=tok, timeout=3.0)
    if 200 <= status < 300:
        _TRACE_RING.record("session", f"interrupt:{session_id[:8]}", url, session_id=session_id)
        return True, f"Interrupted {session_id[:10]}"
    err = str((data or {}).get("detail") or (data or {}).get("error") or f"HTTP {status or 'offline'}")
    return False, f"Interrupt failed ({err})"


def end_harness_session(
    session_id: str,
    *,
    daemon_url: str = "",
    token: str = "",
) -> tuple[bool, str]:
    """Terminate/close a local or remote harness session."""
    url = (daemon_url or resolve_harness_url()).rstrip("/")
    tok = token if daemon_url else harness_token()
    status, data = _http_json(f"{url}/sessions/{session_id}", method="DELETE", token=tok, timeout=4.0)
    if 200 <= status < 300:
        _TRACE_RING.record("session", f"end:{session_id[:8]}", url, session_id=session_id)
        return True, f"Ended {session_id[:10]}"
    err = str((data or {}).get("detail") or (data or {}).get("error") or f"HTTP {status or 'offline'}")
    return False, f"End failed ({err})"


def broadcast_to_sessions(targets: list[dict[str, Any]], text: str) -> tuple[int, int, str]:
    """Coordinate multiple live local & remote sessions by delivering one directive concurrently."""
    if not targets or not text.strip():
        return 0, 0, "No live target sessions to coordinate"

    def _deliver(t: dict[str, Any]) -> bool:
        ok, _ = send_to_harness_session(
            str(t.get("id") or ""),
            text,
            daemon_url=str(t.get("daemon_url") or ""),
            token=str(t.get("daemon_token") or ""),
        )
        return ok

    sent = 0
    with concurrent.futures.ThreadPoolExecutor(max_workers=min(8, len(targets))) as pool:
        for ok in pool.map(_deliver, targets):
            if ok:
                sent += 1
    _TRACE_RING.record("session", "swarm:broadcast", f"{sent}/{len(targets)} sessions: {text[:80]}")
    return sent, len(targets), f"Coordinated {sent}/{len(targets)} live session(s)"


def launch_fleet_swarm(
    goal: str,
    *,
    daemon_url: str = "",
    token: str = "",
    harnesses: list[str] | None = None,
) -> tuple[bool, str]:
    """Launch a coordinated multi-agent swarm (or group session fallback) on any local or remote daemon."""
    url = (daemon_url or resolve_harness_url()).rstrip("/")
    tok = token if daemon_url else harness_token()
    payload: dict[str, Any] = {
        "goal": goal,
        "title": goal[:60],
        "harnesses": harnesses or ["aither", "awdk"],
    }
    status, data = _http_json(f"{url}/swarms", method="POST", body=payload, token=tok, timeout=6.0)
    if 200 <= status < 300 and isinstance(data, dict):
        sw_id = str(data.get("id") or data.get("swarm_id") or "swarm")
        _TRACE_RING.record("session", "swarm:launch", f"{sw_id[:12]} @ {url}: {goal[:80]}")
        return True, f"Launched swarm {sw_id[:12]} on {url}"
    # Clean fallback: spawn a multi-agent `group` session on the target daemon
    ok, sid, msg = spawn_harness_session("group", title=f"Swarm: {goal[:40]}", prompt=goal, daemon_url=url, token=tok)
    if ok:
        return True, f"Launched group swarm ({sid[:10]})"
    return False, f"Swarm launch failed ({msg})"


def fetch_harness_events_structured(
    session_id: str,
    limit: int = 30,
    *,
    daemon_url: str = "",
    token: str = "",
) -> list[TraceEvent]:
    """Fetch structured trace events for a highlighted local or remote fleet session."""
    url = (daemon_url or resolve_harness_url()).rstrip("/")
    tok = token if daemon_url else harness_token()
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


def fetch_decisions(limit: int = 10, *, daemon_url: str = "", token: str = "") -> list[dict[str, Any]]:
    """Fetch open Decision Cards from the local or target harness daemon."""
    url = (daemon_url or resolve_harness_url()).rstrip("/")
    tok = token if daemon_url else harness_token()
    status, data = _http_json(f"{url}/decisions?status=open", token=tok, timeout=1.0)
    if status != 200 or not isinstance(data, dict):
        return []
    cards = data.get("decisions") or data.get("cards") or []
    if not isinstance(cards, list):
        return []
    return [c for c in cards[:limit] if isinstance(c, dict)]


def answer_decision(
    card_id: str,
    choice: str,
    note: str = "",
    *,
    daemon_url: str = "",
    token: str = "",
) -> tuple[bool, str]:
    """Answer an open Decision Card directly from the terminal cockpit."""
    url = (daemon_url or resolve_harness_url()).rstrip("/")
    tok = token if daemon_url else harness_token()
    body: dict[str, Any] = {"choice": choice}
    if note:
        body["note"] = note
    status, data = _http_json(f"{url}/decisions/{card_id}/answer", method="POST", body=body, token=tok, timeout=3.0)
    if 200 <= status < 300:
        _TRACE_RING.record("decision", f"card:{card_id[:8]}", f"answered -> {choice}")
        return True, f"Answered card {card_id[:10]} -> {choice}"
    err = (data or {}).get("detail") or (data or {}).get("error") or f"HTTP {status or 'offline'}"
    return False, f"Failed to answer card: {err}"
