"""Single-tab 3-pane AitherOS Multi-Session + Live Traces + awdesk Cockpit.

Eliminates juggling dozens of OS terminal tabs:
- Left rail:   Pinned local Aither sessions + live AitherOS harness fleet (:8363/:8362).
- Center pane: Full transcript of the active session + inline composer.
- Right pane:  Live chronological tool/reasoning traces + awdesk (:47931) & Decision Cards.

Opened via ``Ctrl+O``, ``F8``, ``/cockpit``, ``/mux``, ``/traces``, ``/desk``, or multi-session
``/resume 2,3,4...`` (which pins all selected sessions directly into this single-tab workspace).
"""

from __future__ import annotations

import asyncio
import os
import threading
import time
from dataclasses import dataclass, field
from typing import Any

from aither_cli.awdesk_bridge import (
    FleetNode,
    answer_decision,
    awdesk_health,
    broadcast_to_sessions,
    discover_fleet_nodes,
    end_harness_session,
    fetch_decisions,
    fetch_harness_events_structured,
    fetch_harness_status,
    fetch_harness_tail,
    fetch_unified_sessions,
    get_trace_ring,
    interrupt_harness_session,
    launch_fleet_swarm,
    ping_awdesk_desktop,
    send_to_harness_session,
    spawn_harness_session,
    sync_awdesk_activity,
)

SPAWN_HARNESS_CHOICES: tuple[str, ...] = ("aither-tui", "claude", "awdk", "terminal", "group")


@dataclass
class WorkspaceItem:
    id: str
    kind: str  # "local" | "harness"
    title: str
    status: str = "idle"
    harness: str = "aither"
    cwd: str = ""
    preview: str = ""
    pinned: bool = False
    node_id: str = "local"
    node_label: str = "Local"
    daemon_url: str = ""
    daemon_token: str = ""


class CockpitState:
    """Mutable state backing the 3-pane single-tab AitherOS Cockpit."""

    def __init__(self, cli: Any, *, pinned_ids: list[str] | None = None, focus_traces: bool = False) -> None:
        self.cli = cli
        self.pinned_ids: list[str] = list(getattr(cli, "_cockpit_pinned_ids", []) or [])
        if pinned_ids:
            for sid in pinned_ids:
                if sid and sid not in self.pinned_ids:
                    self.pinned_ids.append(sid)
        cur_sid = str(getattr(cli, "session_id", "") or "")
        if cur_sid and cur_sid not in self.pinned_ids:
            self.pinned_ids.insert(0, cur_sid)
        cli._cockpit_pinned_ids = self.pinned_ids

        self.items: list[WorkspaceItem] = []
        self.selected_idx: int = 0
        self.show_rail: bool = True
        self.show_traces: bool = True
        self.focus_pane: str = "traces" if focus_traces else "rail"  # "rail" | "transcript" | "composer" | "traces"
        self.notice: str = ""
        self.transcript_scroll: int = 0
        self.pending_switch_local_id: str | None = None
        self.pending_send_prompt: str | None = None

        # Live AitherOS / awdesk snapshot (refreshed off the UI thread)
        self.awdesk_info: dict[str, Any] = {"online": False, "url": "http://127.0.0.1:47931"}
        self.harness_info: dict[str, Any] = {"online": False, "url": "", "sessions": 0, "connected": False}
        self.fleet_nodes: list[FleetNode] = []
        self.target_node_idx: int = 0
        self.target_harness_idx: int = 0
        self.composer_mode: str = "steer"  # "steer" | "broadcast" | "swarm"
        self.fleet_sessions: list[dict[str, Any]] = []
        self.decisions: list[dict[str, Any]] = []
        self.selected_card_idx: int = 0
        self.harness_tails: dict[str, list[str]] = {}
        self.harness_traces: dict[str, list[Any]] = {}
        self._lock = threading.Lock()
        self.refresh_local_items()

    @property
    def online_nodes(self) -> list[FleetNode]:
        with self._lock:
            return [n for n in self.fleet_nodes if n.online]

    @property
    def target_node(self) -> FleetNode | None:
        nodes = self.online_nodes
        if not nodes:
            return None
        return nodes[self.target_node_idx % len(nodes)]

    @property
    def target_harness(self) -> str:
        return SPAWN_HARNESS_CHOICES[self.target_harness_idx % len(SPAWN_HARNESS_CHOICES)]

    def cycle_target_node(self) -> str:
        nodes = self.online_nodes
        if not nodes:
            return "no online nodes"
        self.target_node_idx = (self.target_node_idx + 1) % len(nodes)
        nd = nodes[self.target_node_idx]
        return f"target node -> {nd.label} ({nd.url})"

    def cycle_target_harness(self) -> str:
        self.target_harness_idx = (self.target_harness_idx + 1) % len(SPAWN_HARNESS_CHOICES)
        return f"spawn harness -> {self.target_harness}"

    @property
    def selected(self) -> WorkspaceItem | None:
        if not self.items:
            return None
        self.selected_idx = max(0, min(self.selected_idx, len(self.items) - 1))
        return self.items[self.selected_idx]

    def move_selection(self, delta: int) -> None:
        if not self.items:
            return
        self.selected_idx = (self.selected_idx + delta) % len(self.items)
        self.transcript_scroll = 0

    def refresh_local_items(self) -> None:
        """Rebuild the left rail: pinned local sessions first, then recent local, then live fleet."""
        cur_sid = str(getattr(self.cli, "session_id", "") or "")
        db = getattr(self.cli, "_session_db", None)
        recent_rows: list[dict[str, Any]] = []
        if hasattr(self.cli, "_list_recent_sessions"):
            try:
                recent_rows = list(self.cli._list_recent_sessions(limit=15) or [])
            except Exception:
                recent_rows = []
        by_id: dict[str, dict[str, Any]] = {str(r.get("id")): r for r in recent_rows if r.get("id")}

        built: list[WorkspaceItem] = []
        seen: set[str] = set()

        def _add_local(sid: str, *, pinned: bool) -> None:
            if not sid or sid in seen:
                return
            seen.add(sid)
            row = by_id.get(sid) or {}
            if not row and db is not None:
                try:
                    row = db.get_session(sid) or {}
                except Exception:
                    row = {}
            title = str(row.get("title") or ("Current session" if sid == cur_sid else sid[:14]))
            preview = str(row.get("preview") or "")
            status = "active" if sid == cur_sid else "ready"
            if sid == cur_sid and getattr(self.cli, "_agent_running", False):
                status = "running"
            built.append(WorkspaceItem(
                id=sid, kind="local", title=title, status=status,
                harness="aither", cwd=str(row.get("cwd") or ""), preview=preview, pinned=pinned,
            ))

        for sid in self.pinned_ids:
            _add_local(sid, pinned=True)
        for row in recent_rows[:10]:
            _add_local(str(row.get("id") or ""), pinned=False)

        with self._lock:
            fleet = list(self.fleet_sessions)
        for frow in fleet:
            fid = str(frow.get("id") or "")
            if not fid or fid in seen:
                continue
            seen.add(fid)
            built.append(WorkspaceItem(
                id=fid,
                kind="harness",
                title=str(frow.get("title") or fid[:14]),
                status=str(frow.get("status") or "idle"),
                harness=str(frow.get("harness") or "harness"),
                cwd=str(frow.get("cwd") or ""),
                preview=str(frow.get("summary") or ""),
                pinned=False,
                node_id=str(frow.get("node_id") or "local"),
                node_label=str(frow.get("node_label") or "Local"),
                daemon_url=str(frow.get("daemon_url") or ""),
                daemon_token=str(frow.get("daemon_token") or ""),
            ))

        prev_id = self.selected.id if self.items and 0 <= self.selected_idx < len(self.items) else cur_sid
        self.items = built
        for i, item in enumerate(self.items):
            if item.id == prev_id:
                self.selected_idx = i
                break

    def poll_remote_once(self) -> None:
        """Background poll of awdesk (:47931), ALL local + AitherMesh + Cloud harness nodes, and Decision Cards."""
        desk = awdesk_health()
        nodes = discover_fleet_nodes(include_cloud=True)
        hstat = fetch_harness_status()
        online_n = [n for n in nodes if n.online]
        if online_n and not hstat.get("online"):
            first = online_n[0]
            hstat = {
                "online": True,
                "url": first.url,
                "sessions": sum(n.sessions for n in online_n),
                "connected": any(n.connected for n in online_n),
                "harnesses": list(first.harnesses),
            }
        fleet = fetch_unified_sessions(limit=40, include_remote=True) if (hstat.get("online") or online_n) else []
        cards = fetch_decisions(limit=8) if hstat.get("online") else []
        sel = self.selected
        tail: list[str] = []
        ftraces: list[Any] = []
        if sel and sel.kind == "harness" and (hstat.get("online") or sel.daemon_url):
            tail = fetch_harness_tail(sel.id, limit=60, daemon_url=sel.daemon_url, token=sel.daemon_token)
            ftraces = fetch_harness_events_structured(sel.id, limit=30, daemon_url=sel.daemon_url, token=sel.daemon_token)
        with self._lock:
            self.awdesk_info = desk
            self.harness_info = hstat
            self.fleet_nodes = nodes
            self.fleet_sessions = fleet
            self.decisions = cards
            if cards:
                self.selected_card_idx = self.selected_card_idx % len(cards)
            else:
                self.selected_card_idx = 0
            if sel and sel.kind == "harness":
                if tail:
                    self.harness_tails[sel.id] = tail
                if ftraces:
                    self.harness_traces[sel.id] = ftraces
        self.refresh_local_items()

    def scroll_transcript(self, delta_lines: int) -> None:
        """Adjust scrollback offset from bottom (0 = auto-tailed to newest lines)."""
        self.transcript_scroll = max(0, self.transcript_scroll + delta_lines)

    def get_active_transcript_lines(self, width: int) -> list[tuple[str, str]]:
        """Render formatted transcript lines for whichever session is highlighted in the rail."""
        sel = self.selected
        if sel is None:
            return [("class:cockpit-dim", "  No sessions available. Press 'n' to start a new session.\n")]

        cur_sid = str(getattr(self.cli, "session_id", "") or "")
        out: list[tuple[str, str]] = []
        out.append(("class:cockpit-title", f" ◈ {sel.title}  "))
        node_tag = f"{sel.node_label} · " if sel.kind == "harness" and sel.node_label else ""
        out.append(("class:cockpit-dim", f"[{node_tag}{sel.harness} · {sel.status} · {sel.id[:16]}]\n"))
        if sel.cwd:
            out.append(("class:cockpit-dim", f"   cwd: {sel.cwd}\n"))
        out.append(("class:cockpit-rule", " " + "─" * max(12, width - 2) + "\n"))

        if sel.kind == "harness":
            with self._lock:
                lines = list(self.harness_tails.get(sel.id) or [])
            if not lines and sel.preview:
                lines = [sel.preview]
            if not lines:
                out.append(("class:cockpit-dim", "  (Waiting for harness output — press 'r' to refresh or 'i' to steer)\n"))
            for ln in lines[-80:]:
                out.append(("class:cockpit-text", f"  {ln}\n"))
            return out

        # Local Aither session: use live in-memory history for current session, else SessionDB.
        msgs: list[dict[str, Any]] = []
        if sel.id == cur_sid:
            msgs = list(getattr(self.cli, "conversation_history", None) or [])
        else:
            db = getattr(self.cli, "_session_db", None)
            if db is not None:
                try:
                    _, disp = db.get_resume_conversations(sel.id)
                    msgs = list(disp or [])
                except Exception:
                    try:
                        msgs = list(db.get_messages(sel.id) or [])
                    except Exception:
                        msgs = []

        if not msgs:
            out.append(("class:cockpit-dim", "  (Empty session — press Enter to attach or 'i' to send a message)\n"))
            return out

        for m in msgs[-36:]:
            role = str(m.get("role") or "")
            content = m.get("content")
            if isinstance(content, list):
                content = " ".join(p.get("text", "") for p in content if isinstance(p, dict) and p.get("type") == "text")
            text = str(content or "").strip()
            if role == "tool":
                tname = str(m.get("name") or "tool")
                snip = text.replace("\n", " ")[:90]
                out.append(("class:cockpit-tool", f"  ┊ ⟐ {tname}: {snip}\n"))
            elif role == "user":
                if not text:
                    continue
                out.append(("class:cockpit-user", f"\n ◈ You:\n"))
                for ln in text.splitlines()[:12]:
                    out.append(("class:cockpit-text", f"   {ln}\n"))
            elif role == "assistant":
                tcalls = m.get("tool_calls") or []
                if text:
                    out.append(("class:cockpit-aither", f"\n ◈ Aither:\n"))
                    for ln in text.splitlines()[:18]:
                        out.append(("class:cockpit-text", f"   {ln}\n"))
                elif tcalls:
                    out.append(("class:cockpit-dim", f"   [called {len(tcalls)} tool(s)]\n"))
        return out


def _clip(text: str, width: int) -> str:
    if width <= 1:
        return ""
    if len(text) <= width:
        return text
    return text[: max(1, width - 1)] + "…"


def build_cockpit_application(state: CockpitState, **kwargs):
    """Build the full-screen 3-pane prompt_toolkit Application."""
    from prompt_toolkit.application import Application
    from prompt_toolkit.buffer import Buffer
    from prompt_toolkit.filters import Condition
    from prompt_toolkit.key_binding import KeyBindings
    from prompt_toolkit.layout import ConditionalContainer, FormattedTextControl, HSplit, Layout, VSplit, Window
    from prompt_toolkit.layout.controls import BufferControl
    from prompt_toolkit.styles import Style

    composer_buf = Buffer(multiline=False)

    def _term_cols() -> int:
        try:
            return max(60, app.output.get_size().columns)
        except Exception:
            return 120

    def _header_fragments():
        cols = _term_cols()
        model = str(getattr(state.cli, "model", "") or "aither")
        with state._lock:
            desk_on = bool(state.awdesk_info.get("online"))
            h_on = bool(state.harness_info.get("online"))
            n_online_nodes = sum(1 for n in state.fleet_nodes if n.online)
            n_cards = len(state.decisions)
        desk_badge = ("class:cockpit-ok", "awdesk ●") if desk_on else ("class:cockpit-dim", "awdesk ○")
        tn = state.target_node
        t_label = tn.label if tn else "Local"
        h_badge = (
            ("class:cockpit-ok", f"fleet {max(1, n_online_nodes)}n ●")
            if (h_on or n_online_nodes > 0)
            else ("class:cockpit-dim", "fleet ○")
        )
        card_style = "class:cockpit-warn" if n_cards else "class:cockpit-dim"
        frags = [
            ("class:cockpit-header-brand", " ◈ AITHER WORKSTATION "),
            ("class:cockpit-header", f"· {model} · "),
            desk_badge,
            ("class:cockpit-header", " · "),
            h_badge,
            ("class:cockpit-header", f" · {len(state.items)}s · spawn:[{t_label}/{state.target_harness}] · "),
            (card_style, f"cards:{n_cards} "),
        ]
        used = sum(len(t) for _, t in frags)
        if used < cols:
            frags.append(("class:cockpit-header", " " * (cols - used)))
        return frags

    def _rail_fragments():
        rail_w = 28
        cur_sid = str(getattr(state.cli, "session_id", "") or "")
        frags: list[tuple[str, str]] = [("class:cockpit-pane-hdr", f" SESSIONS ({len(state.items)})\n")]
        frags.append(("class:cockpit-rule", " " + "─" * (rail_w - 2) + "\n"))
        shown_fleet_hdr = False
        for i, item in enumerate(state.items):
            if item.kind == "harness" and not shown_fleet_hdr:
                shown_fleet_hdr = True
                frags.append(("class:cockpit-pane-sub", "\n ── AitherOS Fleet ──\n"))
            is_sel = i == state.selected_idx
            is_cur = item.id == cur_sid
            marker = "▸" if is_sel else ("●" if is_cur else ("★" if item.pinned else " "))
            dot = "●" if item.status in {"active", "running", "working"} else "○"
            prefix = f"[{item.node_label[:6]}] " if (item.kind == "harness" and item.node_label and item.node_label != "Local") else ""
            label = _clip(prefix + item.title, rail_w - 7)
            row_text = f" {marker}{dot} {i + 1:>2} {label}\n"
            style = "class:cockpit-sel" if is_sel else ("class:cockpit-cur" if is_cur else "class:cockpit-text")
            frags.append((style, row_text))
        return frags

    def _term_rows() -> int:
        try:
            return max(12, app.output.get_size().rows)
        except Exception:
            return 34

    def _transcript_fragments():
        cols = _term_cols()
        used_side = (30 if state.show_rail else 0) + (38 if state.show_traces else 0)
        center_w = max(32, cols - used_side)
        all_frags = state.get_active_transcript_lines(center_w)
        # Split into visual lines so we auto-tail to the newest bottom lines (scroll=0)
        # and support smooth PgUp/PgDn/[/] scrollback without losing the header.
        lines_list: list[list[tuple[str, str]]] = [[]]
        for st, txt in all_frags:
            parts = txt.split("\n")
            for idx, part in enumerate(parts):
                if part:
                    lines_list[-1].append((st, part))
                if idx < len(parts) - 1:
                    lines_list.append([])
        if lines_list and not lines_list[-1]:
            lines_list.pop()
        if len(lines_list) <= 4:
            return all_frags
        hdr_lines = lines_list[:3]
        body_lines = lines_list[3:]
        viewport = max(6, _term_rows() - 7)
        max_off = max(0, len(body_lines) - viewport)
        off = min(state.transcript_scroll, max_off)
        state.transcript_scroll = off
        end = len(body_lines) - off
        start = max(0, end - viewport)
        visible = hdr_lines + body_lines[start:end]
        out: list[tuple[str, str]] = []
        for row_frags in visible:
            out.extend(row_frags)
            out.append(("", "\n"))
        if off > 0:
            out.append(("class:cockpit-warn", f"  ↑ scrolled back {off} lines (PgDn / G for live tail)\n"))
        return out

    def _traces_fragments():
        tw = 36
        sel = state.selected
        hdr_suffix = ""
        if sel and sel.kind == "harness":
            with state._lock:
                events = list(state.harness_traces.get(sel.id) or [])
            hdr_suffix = f" · {_clip(sel.harness, 12)}"
        else:
            events = get_trace_ring().recent(limit=45, session_id=sel.id if (sel and sel.kind == "local") else None)
            if not events:
                events = get_trace_ring().recent(limit=45)
        frags: list[tuple[str, str]] = [("class:cockpit-pane-hdr", f" LIVE TRACES{hdr_suffix}\n")]
        frags.append(("class:cockpit-rule", " " + "─" * (tw - 2) + "\n"))
        if not events:
            frags.append(("class:cockpit-dim", "  No live traces yet.\n  Tool calls, reasoning &\n  AitherOS events stream here.\n"))
        else:
            for ev in events[-18:]:
                glyph = "✗" if ev.is_error else ("✓" if ev.kind == "tool.completed" else ("▸" if ev.kind == "tool.started" else "◇"))
                st = "class:cockpit-err" if ev.is_error else ("class:cockpit-ok" if ev.kind == "tool.completed" else ("class:cockpit-accent" if ev.kind == "tool.started" else "class:cockpit-dim"))
                dur = f" {ev.duration_s:.1f}s" if ev.duration_s is not None else ""
                frags.append((st, f" {ev.ts} {glyph} {_clip(ev.name + dur, tw - 13)}\n"))
                if ev.detail:
                    frags.append(("class:cockpit-dim", f"   {_clip(ev.detail, tw - 4)}\n"))

        frags.append(("class:cockpit-pane-sub", "\n ── AitherOS · awdesk ──\n"))
        with state._lock:
            desk = dict(state.awdesk_info)
            hstat = dict(state.harness_info)
            cards = list(state.decisions)
            cidx = state.selected_card_idx
        d_st = "class:cockpit-ok" if desk.get("online") else "class:cockpit-dim"
        frags.append((d_st, f" awdesk  {'● online' if desk.get('online') else '○ offline'} (:47931)\n"))
        h_st = "class:cockpit-ok" if hstat.get("online") else "class:cockpit-dim"
        link_txt = "linked" if hstat.get("connected") else ("up" if hstat.get("online") else "offline")
        frags.append((h_st, f" harness {'●' if hstat.get('online') else '○'} {link_txt} ({hstat.get('sessions', 0)})\n"))
        if cards:
            active_card = cards[cidx % len(cards)]
            frags.append(("class:cockpit-warn", f"\n ◈ Card {(cidx % len(cards)) + 1}/{len(cards)} ('C' next)\n"))
            cid = str(active_card.get("id") or "")[:8]
            summary = _clip(str(active_card.get("summary") or active_card.get("question") or cid), tw - 4)
            frags.append(("class:cockpit-warn", f" • {summary}\n"))
            opts = active_card.get("options") or []
            if isinstance(opts, list) and opts:
                for oi, opt in enumerate(opts[:4], 1):
                    if isinstance(opt, dict):
                        olabel = str(opt.get("label") or opt.get("key") or oi)
                    else:
                        olabel = str(opt)
                    frags.append(("class:cockpit-accent", f"   [{oi}] {_clip(olabel, tw - 8)}\n"))
                frags.append(("class:cockpit-dim", "   Keys 1-4 pick · c recommend\n"))
            else:
                frags.append(("class:cockpit-dim", "   Press 'c' to approve card\n"))
        else:
            frags.append(("class:cockpit-dim", " cards   0 pending\n"))
        return frags

    def _footer_fragments():
        cols = _term_cols()
        mode = state.composer_mode.upper() if state.focus_pane == "composer" else state.focus_pane.upper()
        notice = f" · {state.notice}" if state.notice else ""
        bar = f" [{mode}] ↑↓ sel · Enter steer · N node · H harness · s spawn · B broadcast · M swarm · I int · K kill · 1-4 card · r ref · q exit{notice}"
        return [("class:cockpit-footer", _clip(bar, cols).ljust(cols))]

    rail_win = Window(FormattedTextControl(_rail_fragments), width=30, style="class:cockpit-rail")
    transcript_win = Window(FormattedTextControl(_transcript_fragments), wrap_lines=True, style="class:cockpit-center")
    traces_win = Window(FormattedTextControl(_traces_fragments), width=38, style="class:cockpit-traces")
    def _composer_prefix(line_no, wrap_count):
        if line_no != 0:
            return [("class:cockpit-dim", "   ")]
        if state.composer_mode == "broadcast":
            return [("class:cockpit-warn", " ⚡ ALL ▸ ")]
        if state.composer_mode == "swarm":
            return [("class:cockpit-ok", " ◈ SWARM ▸ ")]
        return [("class:cockpit-accent", " ◈ ")]

    composer_win = Window(
        BufferControl(buffer=composer_buf),
        height=1,
        style="class:cockpit-composer",
        get_line_prefix=_composer_prefix,
    )

    body = VSplit([
        ConditionalContainer(rail_win, filter=Condition(lambda: state.show_rail)),
        ConditionalContainer(Window(char="│", width=1, style="class:cockpit-rule"), filter=Condition(lambda: state.show_rail)),
        HSplit([
            transcript_win,
            Window(char="─", height=1, style="class:cockpit-rule"),
            composer_win,
        ]),
        ConditionalContainer(Window(char="│", width=1, style="class:cockpit-rule"), filter=Condition(lambda: state.show_traces)),
        ConditionalContainer(traces_win, filter=Condition(lambda: state.show_traces)),
    ])

    layout = Layout(
        HSplit([
            Window(FormattedTextControl(_header_fragments), height=1),
            body,
            Window(FormattedTextControl(_footer_fragments), height=1),
        ], style="class:cockpit-root"),
        focused_element=rail_win,
    )

    kb = KeyBindings()
    in_composer = Condition(lambda: state.focus_pane == "composer")
    not_composer = ~in_composer

    @kb.add("up", filter=not_composer)
    @kb.add("k", filter=not_composer)
    def _up(event):
        state.move_selection(-1)
        event.app.invalidate()

    @kb.add("down", filter=not_composer)
    @kb.add("j", filter=not_composer)
    def _down(event):
        state.move_selection(1)
        event.app.invalidate()

    @kb.add("tab", eager=True)
    def _cycle_focus(event):
        if state.focus_pane == "composer":
            state.focus_pane = "rail"
            event.app.layout.focus(rail_win)
        else:
            state.focus_pane = "composer"
            event.app.layout.focus(composer_win)
        event.app.invalidate()

    @kb.add("i", filter=not_composer)
    def _focus_composer(event):
        state.focus_pane = "composer"
        event.app.layout.focus(composer_win)
        event.app.invalidate()

    @kb.add("t", filter=not_composer)
    def _toggle_traces(event):
        state.show_traces = not state.show_traces
        state.notice = "traces shown" if state.show_traces else "traces hidden"
        event.app.invalidate()

    @kb.add("w", filter=not_composer)
    def _toggle_rail(event):
        state.show_rail = not state.show_rail
        state.notice = "sessions rail shown" if state.show_rail else "sessions rail hidden"
        event.app.invalidate()

    @kb.add("n", filter=not_composer)
    def _new_session(event):
        state.pending_switch_local_id = "__NEW__"
        state.notice = "creating new session..."
        event.app.exit()

    @kb.add("x", filter=not_composer)
    def _unpin(event):
        sel = state.selected
        if sel and sel.id in state.pinned_ids and sel.id != str(getattr(state.cli, "session_id", "") or ""):
            state.pinned_ids.remove(sel.id)
            state.refresh_local_items()
            state.notice = f"unpinned {sel.title[:20]}"
            event.app.invalidate()

    @kb.add("d", filter=not_composer)
    def _ping_desk(event):
        sel = state.selected
        ok, msg = ping_awdesk_desktop(f"Cockpit active: {sel.title if sel else 'Aither'}")
        state.notice = msg
        event.app.invalidate()

    @kb.add("pageup", filter=not_composer)
    @kb.add("[", filter=not_composer)
    def _scroll_up(event):
        state.scroll_transcript(10)
        event.app.invalidate()

    @kb.add("pagedown", filter=not_composer)
    @kb.add("]", filter=not_composer)
    def _scroll_down(event):
        state.scroll_transcript(-10)
        event.app.invalidate()

    @kb.add("G", filter=not_composer)
    def _scroll_bottom(event):
        state.transcript_scroll = 0
        event.app.invalidate()

    @kb.add("C", filter=not_composer)
    def _cycle_card(event):
        with state._lock:
            n = len(state.decisions)
        if n > 1:
            state.selected_card_idx = (state.selected_card_idx + 1) % n
            state.notice = f"card {state.selected_card_idx + 1}/{n}"
            event.app.invalidate()

    def _submit_card_option(opt_index: int | None, event) -> None:
        with state._lock:
            cards = list(state.decisions)
            cidx = state.selected_card_idx
        if not cards:
            state.notice = "no pending decision cards"
            event.app.invalidate()
            return
        card = cards[cidx % len(cards)]
        cid = str(card.get("id") or "")
        choice = str(card.get("recommended") or card.get("default") or "approve")
        if opt_index is not None:
            opts = card.get("options") or []
            if isinstance(opts, list) and 0 <= opt_index < len(opts):
                opt = opts[opt_index]
                choice = str(opt.get("key") or opt.get("label") or choice) if isinstance(opt, dict) else str(opt)
        ok, msg = answer_decision(cid, choice)
        state.notice = msg
        threading.Thread(target=state.poll_remote_once, daemon=True).start()
        event.app.invalidate()

    @kb.add("c", filter=not_composer)
    def _answer_top_card(event):
        _submit_card_option(None, event)

    for _digit in ("1", "2", "3", "4"):
        def _bind_digit(d: str):
            @kb.add(d, filter=not_composer)
            def _pick_card_opt(event, idx=int(d) - 1):
                _submit_card_option(idx, event)
        _bind_digit(_digit)

    @kb.add("r", filter=not_composer)
    def _refresh(event):
        state.notice = "refreshing AitherOS fleet..."
        def _bg():
            state.poll_remote_once()
            state.notice = "refreshed"
            if not app.is_done:
                app.invalidate()
        threading.Thread(target=_bg, daemon=True).start()
        event.app.invalidate()

    @kb.add("N", filter=not_composer)
    def _cycle_node(event):
        state.notice = state.cycle_target_node()
        event.app.invalidate()

    @kb.add("H", filter=not_composer)
    def _cycle_harness(event):
        state.notice = state.cycle_target_harness()
        event.app.invalidate()

    @kb.add("s", filter=not_composer)
    def _spawn_remote_or_local(event):
        tn = state.target_node
        harness = state.target_harness
        tlabel = tn.label if tn else "Local"
        turl = tn.url if tn else ""
        ttok = tn.token if tn else ""
        state.notice = f"spawning {harness} on {tlabel}..."
        def _bg():
            ok, sid, msg = spawn_harness_session(harness, title=f"{harness} ({tlabel})", daemon_url=turl, token=ttok)
            state.notice = f"{tlabel}: {msg}"
            if ok:
                state.poll_remote_once()
            if not app.is_done:
                app.invalidate()
        threading.Thread(target=_bg, daemon=True).start()
        event.app.invalidate()

    @kb.add("B", filter=not_composer)
    def _broadcast_mode(event):
        state.composer_mode = "broadcast"
        state.focus_pane = "composer"
        state.notice = "BROADCAST: prompt will coordinate ALL live local & remote sessions (Enter to send, Esc cancel)"
        event.app.layout.focus(composer_win)
        event.app.invalidate()

    @kb.add("M", filter=not_composer)
    def _swarm_mode(event):
        tn = state.target_node
        state.composer_mode = "swarm"
        state.focus_pane = "composer"
        state.notice = f"SWARM on {tn.label if tn else 'Local'}: enter shared goal (Enter to launch, Esc cancel)"
        event.app.layout.focus(composer_win)
        event.app.invalidate()

    @kb.add("I", filter=not_composer)
    def _interrupt_selected(event):
        sel = state.selected
        if not sel or sel.kind != "harness":
            state.notice = "select a fleet session to interrupt"
            event.app.invalidate()
            return
        ok, msg = interrupt_harness_session(sel.id, daemon_url=sel.daemon_url, token=sel.daemon_token)
        state.notice = f"{sel.node_label}: {msg}"
        threading.Thread(target=state.poll_remote_once, daemon=True).start()
        event.app.invalidate()

    @kb.add("K", filter=not_composer)
    def _kill_selected(event):
        sel = state.selected
        if not sel or sel.kind != "harness":
            state.notice = "select a fleet session to end"
            event.app.invalidate()
            return
        ok, msg = end_harness_session(sel.id, daemon_url=sel.daemon_url, token=sel.daemon_token)
        state.notice = f"{sel.node_label}: {msg}"
        threading.Thread(target=state.poll_remote_once, daemon=True).start()
        event.app.invalidate()

    @kb.add("enter", filter=not_composer)
    def _attach_selected(event):
        sel = state.selected
        if sel is None:
            return
        if sel.kind == "local":
            state.pending_switch_local_id = sel.id
            get_trace_ring().record("session", "switch", f"-> {sel.title}", session_id=sel.id)
            sync_awdesk_activity("listening", session_id=sel.id, detail=sel.title)
            event.app.exit()
        else:
            state.composer_mode = "steer"
            state.focus_pane = "composer"
            state.notice = f"steering [{sel.node_label}] {sel.harness}:{sel.title[:20]} (Enter to send)"
            event.app.layout.focus(composer_win)
            event.app.invalidate()

    @kb.add("enter", filter=in_composer)
    def _send_composer(event):
        text = composer_buf.text.strip()
        if not text:
            return
        composer_buf.reset()
        mode = state.composer_mode
        state.composer_mode = "steer"
        if mode == "broadcast":
            live_targets = [
                {"id": it.id, "daemon_url": it.daemon_url, "daemon_token": it.daemon_token}
                for it in state.items
                if it.kind == "harness" and it.status not in {"exited", "dead", "stopped", "failed"}
            ]
            sent, total, msg = broadcast_to_sessions(live_targets, text)
            state.notice = msg
            state.focus_pane = "rail"
            event.app.layout.focus(rail_win)
            threading.Thread(target=state.poll_remote_once, daemon=True).start()
            event.app.invalidate()
            return
        if mode == "swarm":
            tn = state.target_node
            ok, msg = launch_fleet_swarm(
                text,
                daemon_url=tn.url if tn else "",
                token=tn.token if tn else "",
            )
            state.notice = f"{tn.label if tn else 'Local'}: {msg}"
            state.focus_pane = "rail"
            event.app.layout.focus(rail_win)
            threading.Thread(target=state.poll_remote_once, daemon=True).start()
            event.app.invalidate()
            return
        sel = state.selected
        if sel is None:
            return
        if sel.kind == "harness":
            ok, msg = send_to_harness_session(sel.id, text, daemon_url=sel.daemon_url, token=sel.daemon_token)
            state.notice = f"[{sel.node_label}] {msg}"
            state.focus_pane = "rail"
            event.app.layout.focus(rail_win)
            threading.Thread(target=state.poll_remote_once, daemon=True).start()
            event.app.invalidate()
        else:
            state.pending_switch_local_id = sel.id
            state.pending_send_prompt = text
            get_trace_ring().record("session", "send", text[:100], session_id=sel.id)
            sync_awdesk_activity("thinking", session_id=sel.id, detail=text[:80])
            event.app.exit()

    @kb.add("escape", eager=True)
    def _escape(event):
        if state.focus_pane == "composer":
            state.composer_mode = "steer"
            state.focus_pane = "rail"
            event.app.layout.focus(rail_win)
            event.app.invalidate()
        else:
            event.app.exit()

    @kb.add("q", filter=not_composer)
    @kb.add("c-o", eager=True)
    @kb.add("f8", eager=True)
    @kb.add("c-c")
    def _exit(event):
        event.app.exit()

    style = Style.from_dict({
        "cockpit-root": "bg:#07080B #E5E7EB",
        "cockpit-header": "bg:#0C0E13 #94A3B8",
        "cockpit-header-brand": "bg:#0C0E13 #00E5FF bold",
        "cockpit-footer": "bg:#0C0E13 #94A3B8",
        "cockpit-rail": "bg:#090B10 #CBD5E1",
        "cockpit-center": "bg:#07080B #E5E7EB",
        "cockpit-traces": "bg:#090B10 #CBD5E1",
        "cockpit-composer": "bg:#0C0E13 #F8FAFC",
        "cockpit-pane-hdr": "#00E5FF bold",
        "cockpit-pane-sub": "#64748B bold",
        "cockpit-rule": "#1E293B",
        "cockpit-sel": "bg:#0E2A38 #00E5FF bold",
        "cockpit-cur": "#38BDF8 bold",
        "cockpit-title": "#F8FAFC bold",
        "cockpit-user": "#A78BFA bold",
        "cockpit-aither": "#00E5FF bold",
        "cockpit-tool": "#94A3B8",
        "cockpit-text": "#E2E8F0",
        "cockpit-dim": "#64748B",
        "cockpit-accent": "#00E5FF",
        "cockpit-ok": "#10B981 bold",
        "cockpit-warn": "#F59E0B bold",
        "cockpit-err": "#EF4444 bold",
    })

    app = Application(
        layout=layout,
        key_bindings=kb,
        style=style,
        full_screen=True,
        mouse_support=True,
        refresh_interval=1.0,
        **kwargs,
    )
    return app


def open_cockpit(cli: Any, *, pinned_ids: list[str] | None = None, focus_traces: bool = False) -> None:
    """Open the full-screen 3-pane AitherOS Cockpit cleanly from inside the running CLI."""
    if getattr(cli, "_cockpit_opening", False):
        return
    cli._cockpit_opening = True
    state = CockpitState(cli, pinned_ids=pinned_ids, focus_traces=focus_traces)

    stop_poll = threading.Event()
    app_ref: list[Any] = []

    def _poller() -> None:
        while not stop_poll.is_set():
            try:
                state.poll_remote_once()
                if app_ref and not app_ref[0].is_done:
                    app_ref[0].invalidate()
            except Exception:
                pass
            stop_poll.wait(3.0)

    def _apply_exit_action() -> None:
        target_id = state.pending_switch_local_id
        prompt_text = state.pending_send_prompt
        if target_id == "__NEW__":
            if hasattr(cli, "new_session"):
                cli.new_session()
            new_sid = str(getattr(cli, "session_id", "") or "")
            if new_sid and new_sid not in state.pinned_ids:
                state.pinned_ids.insert(0, new_sid)
        elif target_id and target_id != str(getattr(cli, "session_id", "") or ""):
            if hasattr(cli, "_handle_resume_command"):
                cli._handle_resume_command(f"/resume {target_id}")
        if prompt_text:
            # Execute immediately in the target session when the REPL queue is live; else prefill.
            try:
                q = getattr(cli, "_pending_input", None)
                if q is not None:
                    q.put(prompt_text)
                elif hasattr(cli, "_prefill_input_buffer"):
                    cli._prefill_input_buffer(prompt_text)
            except Exception:
                pass

    async def _run_in_terminal() -> None:
        from prompt_toolkit.application import in_terminal
        poller = threading.Thread(target=_poller, name="cockpit-poller", daemon=True)
        poller.start()
        try:
            async with in_terminal(render_cli_done=False):
                app = build_cockpit_application(state)
                app_ref.append(app)
                await app.run_async()
        finally:
            stop_poll.set()
            cli._cockpit_opening = False
        _apply_exit_action()


def run_standalone_cockpit(*, attach_id: str | None = None, focus_traces: bool = False) -> str | None:
    """Launch the 3-pane Cockpit directly from ``awsh cockpit`` / ``awsh attach``.

    Returns the local session ID (or ``"__NEW__"``) if the user pressed Enter to attach
    to a local session, or ``None`` if they simply exited after viewing/steering fleet sessions.
    """
    from aither_cli.session_db import SessionDB

    db = None
    try:
        db = SessionDB()
    except Exception:
        db = None

    class _StandaloneCLI:
        session_id = attach_id or ""
        model = "aither"
        conversation_history: list[dict[str, Any]] = []
        _session_db = db
        _agent_running = False
        _cockpit_pinned_ids = [attach_id] if attach_id else []

        def _list_recent_sessions(self, limit: int = 15):
            if db is None:
                return []
            try:
                return list(db.search_sessions("", limit=limit) or [])
            except Exception:
                try:
                    return list(db.list_sessions(limit=limit) or [])
                except Exception:
                    return []

    cli = _StandaloneCLI()
    state = CockpitState(cli, pinned_ids=[attach_id] if attach_id else None, focus_traces=focus_traces)
    stop_poll = threading.Event()
    app_ref: list[Any] = []

    def _poller() -> None:
        while not stop_poll.is_set():
            try:
                state.poll_remote_once()
                if app_ref and not app_ref[0].is_done:
                    app_ref[0].invalidate()
            except Exception:
                pass
            stop_poll.wait(3.0)

    poller = threading.Thread(target=_poller, name="cockpit-standalone-poller", daemon=True)
    poller.start()
    try:
        app = build_cockpit_application(state)
        app_ref.append(app)
        app.run()
    finally:
        stop_poll.set()
    return state.pending_switch_local_id

    try:
        loop = asyncio.get_running_loop()
        loop.create_task(_run_in_terminal())
    except RuntimeError:
        # Sync invocation (e.g. from /cockpit outside an active event loop or standalone test).
        poller = threading.Thread(target=_poller, name="cockpit-poller", daemon=True)
        poller.start()
        try:
            app = build_cockpit_application(state)
            app_ref.append(app)
            app.run()
        finally:
            stop_poll.set()
            cli._cockpit_opening = False
        _apply_exit_action()


def run_standalone_cockpit(*, attach_id: str | None = None, focus_traces: bool = False) -> str | None:
    """Launch the 3-pane Cockpit directly from ``awsh cockpit`` / ``awsh attach``.

    Returns the local session ID (or ``"__NEW__"``) if the user pressed Enter to attach
    to a local session, or ``None`` if they simply exited after viewing/steering fleet sessions.
    """
    from aither_cli.session_db import SessionDB

    db = None
    try:
        db = SessionDB()
    except Exception:
        db = None

    class _StandaloneCLI:
        session_id = attach_id or ""
        model = "aither"
        conversation_history: list[dict[str, Any]] = []
        _session_db = db
        _agent_running = False
        _cockpit_pinned_ids = [attach_id] if attach_id else []

        def _list_recent_sessions(self, limit: int = 15):
            if db is None:
                return []
            try:
                return list(db.search_sessions("", limit=limit) or [])
            except Exception:
                try:
                    return list(db.list_sessions(limit=limit) or [])
                except Exception:
                    return []

    cli = _StandaloneCLI()
    state = CockpitState(cli, pinned_ids=[attach_id] if attach_id else None, focus_traces=focus_traces)
    stop_poll = threading.Event()
    app_ref: list[Any] = []

    def _poller() -> None:
        while not stop_poll.is_set():
            try:
                state.poll_remote_once()
                if app_ref and not app_ref[0].is_done:
                    app_ref[0].invalidate()
            except Exception:
                pass
            stop_poll.wait(3.0)

    poller = threading.Thread(target=_poller, name="cockpit-standalone-poller", daemon=True)
    poller.start()
    try:
        app = build_cockpit_application(state)
        app_ref.append(app)
        app.run()
    finally:
        stop_poll.set()
    return state.pending_switch_local_id
