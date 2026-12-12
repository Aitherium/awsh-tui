"""Tests for multi-session /resume, single-tab 3-pane Cockpit, live traces, and awdesk bridge."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from aither_cli.awdesk_bridge import TraceRing, get_trace_ring
from aither_cli.cli_cockpit import CockpitState, build_cockpit_application
from aither_cli.cli_commands_mixin import CLICommandsMixin, _parse_multi_resume_indices


def test_parse_multi_resume_indices():
    assert _parse_multi_resume_indices("2,3,4,5,6,7,8,9,10") == [2, 3, 4, 5, 6, 7, 8, 9, 10]
    assert _parse_multi_resume_indices("2-5") == [2, 3, 4, 5]
    assert _parse_multi_resume_indices("2, 4-6, 9, 4") == [2, 4, 5, 6, 9]
    assert _parse_multi_resume_indices("2 3 4") == [2, 3, 4]
    assert _parse_multi_resume_indices("2") is None
    assert _parse_multi_resume_indices("") is None
    assert _parse_multi_resume_indices("Add jason-garg laptop") is None
    assert _parse_multi_resume_indices("local-15cf3d164ee0") is None
    assert _parse_multi_resume_indices("5-2") is None


def test_handle_resume_multi_default_opens_single_tab_cockpit():
    sessions = [
        {"id": f"local-sess-{i}", "title": f"Session {i}", "cwd": "/tmp"}
        for i in range(1, 11)
    ]

    class _FakeCLI(CLICommandsMixin):
        def __init__(self):
            self._agent_running = False
            self._pending_resume_sessions = None
            self.session_id = "local-current"
            self._session_db = MagicMock()
            self._session_db.resolve_resume_session_id.side_effect = lambda sid: sid
            self._session_db.get_session.side_effect = lambda sid: next(
                (s for s in sessions if s["id"] == sid), None
            )

        def _list_recent_sessions(self, limit: int = 10):
            return sessions[:limit]

    cli = _FakeCLI()
    opened_with: list[list[str]] = []

    def _fake_cockpit(c, *, pinned_ids=None, focus_traces=False):
        opened_with.append(list(pinned_ids or []))

    with patch("aither_cli.cli_cockpit.open_cockpit", side_effect=_fake_cockpit), \
         patch("aither_cli.cli_commands_mixin._cp"):
        cli._handle_resume_command("/resume 2,3,4,5,6,7,8,9,10")

    expected = [f"local-sess-{i}" for i in range(2, 11)]
    assert opened_with == [expected]
    assert cli._cockpit_pinned_ids == expected


def test_handle_resume_multi_with_tabs_flag_opens_os_tabs():
    sessions = [
        {"id": f"local-sess-{i}", "title": f"Session {i}", "cwd": "/tmp"}
        for i in range(1, 6)
    ]

    class _FakeCLI(CLICommandsMixin):
        def __init__(self):
            self._agent_running = False
            self._pending_resume_sessions = None
            self.session_id = "local-current"
            self._session_db = MagicMock()
            self._session_db.resolve_resume_session_id.side_effect = lambda sid: sid
            self._session_db.get_session.side_effect = lambda sid: next(
                (s for s in sessions if s["id"] == sid), None
            )
            self.resumed_in_place: list[str] = []

        def _list_recent_sessions(self, limit: int = 10):
            return sessions[:limit]

        def _resolve_resume_target(self, target: str):
            self.resumed_in_place.append(target)
            return None

    cli = _FakeCLI()
    spawned: list[str] = []
    with patch("aither_cli.cli_commands_mixin._spawn_resume_tab", side_effect=lambda sid, **kw: (spawned.append(sid) or True, "Windows Terminal")), \
         patch("aither_cli.cli_commands_mixin._cp"):
        cli._handle_resume_command("/resume --tabs 2,3,4")

    assert cli.resumed_in_place == ["local-sess-2"]
    assert spawned == ["local-sess-3", "local-sess-4"]


def test_cockpit_state_and_application_build_with_traces_and_fleet():
    ring = TraceRing(maxlen=20)
    ring.record("tool.started", "read_file", "aither_cli/cli_cockpit.py", session_id="s1")
    ring.record("tool.completed", "read_file", "ok", session_id="s1", duration_s=0.12)
    assert len(ring.recent(10, session_id="s1")) == 2

    fake_cli = MagicMock()
    fake_cli.session_id = "s1"
    fake_cli.model = "aitherzeal-35b"
    fake_cli._agent_running = False
    fake_cli._cockpit_pinned_ids = ["s1", "s2"]
    fake_cli.conversation_history = [{"role": "user", "content": "status"}, {"role": "assistant", "content": "all green"}]
    fake_cli._list_recent_sessions.return_value = [
        {"id": "s1", "title": "Main", "cwd": "/repo", "preview": "status"},
        {"id": "s2", "title": "Quant job", "cwd": "/repo", "preview": "552B"},
    ]

    state = CockpitState(fake_cli, pinned_ids=["s1", "s2"])
    state.fleet_sessions = [{"id": "fleet-1", "title": "main-desktop-aither", "harness": "aither-tui", "status": "running"}]
    state.refresh_local_items()
    assert [i.id for i in state.items] == ["s1", "s2", "fleet-1"]

    get_trace_ring().record("tool.completed", "aither_gateway", "fleet_status", session_id="s1", duration_s=0.2)
    from prompt_toolkit.input.defaults import create_pipe_input
    from prompt_toolkit.output import DummyOutput
    with create_pipe_input() as inp:
        app = build_cockpit_application(state, input=inp, output=DummyOutput())
        assert app.full_screen is True
        lines = state.get_active_transcript_lines(80)
        rendered = "".join(t for _, t in lines)
        assert "Main" in rendered and "all green" in rendered


def test_top_level_upgrade_and_update_flags_parse():
    from aither_cli.main import _build_cli_parser

    parser, _ = _build_cli_parser()
    for argv in (["--upgrade"], ["--update"]):
        ns = parser.parse_args(argv)
        assert getattr(ns, "upgrade", False) is True
    ns_sub = parser.parse_args(["upgrade", "--check"])
    assert ns_sub.command == "upgrade"
    assert ns_sub.check is True
    for cmd in ("cockpit", "attach", "mux"):
        ns_c = parser.parse_args([cmd])
        assert ns_c.command == cmd


def test_awdesk_voice_state_schema_and_install_method_and_provider_order(tmp_path):
    from aither_cli.awdesk_bridge import _map_awdesk_voice_state, TraceEvent
    from aither_cli.cli_cockpit import CockpitState
    from aither_cli.config import detect_install_method
    from aither_cli.main_provider_setup import _build_provider_picker_rows

    # 1. awdesk bridge-server.cjs strict isVoiceState schema
    for raw, exp_phase, exp_act in (
        ("thinking", "active", "speaking"),
        ("working", "active", "speaking"),
        ("listening", "active", "listening"),
        ("idle", "inactive", "idle"),
    ):
        st = _map_awdesk_voice_state(raw)
        assert st["phase"] == exp_phase
        assert st["activity"] == exp_act
        assert isinstance(st["microphoneMuted"], bool) and isinstance(st["outputMuted"], bool)

    # 2. detect_install_method detects uv and pip instead of unknown
    uv_root = tmp_path / "uv" / "tools" / "awsh-tui" / "Lib" / "site-packages"
    uv_root.mkdir(parents=True)
    assert detect_install_method(uv_root) == "uv"
    pip_root = tmp_path / "venv" / "lib" / "site-packages"
    pip_root.mkdir(parents=True)
    assert detect_install_method(pip_root) == "pip"

    # 3. Aither Router / AitherZeal appear FIRST in provider picker (#1-#2), ahead of third parties & Nous
    ordered, _ = _build_provider_picker_rows(
        {}, "", {},
        {
            "custom:aither-router": {"name": "Aither Router", "base_url": "http://127.0.0.1:8150/v1", "model": "aitherzeal-35b"},
            "custom:aitherzeal": {"name": "AitherZeal-35B Local", "base_url": "http://127.0.0.1:8126/v1", "model": "aitherzeal-35b"},
        },
    )
    assert ordered[0][0] == "custom:aither-router"
    assert ordered[1][0] == "custom:aitherzeal"

    # 4. Cockpit scrollback + fleet traces
    class _MiniCLI:
        session_id = "s1"
        model = "aitherzeal-35b"
        conversation_history = [{"role": "user", "content": f"msg {i}"} for i in range(20)]
        _session_db = None
        _agent_running = False
        def _list_recent_sessions(self, limit=15):
            return [{"id": "s1", "title": "Main"}]

    cs = CockpitState(_MiniCLI())
    cs.scroll_transcript(10)
    assert cs.transcript_scroll == 10
    cs.scroll_transcript(-20)
    assert cs.transcript_scroll == 0
    cs.harness_traces["f1"] = [TraceEvent(ts="12:00:00", session_id="f1", kind="tool.completed", name="bash", detail="ok")]
    assert len(cs.harness_traces["f1"]) == 1
