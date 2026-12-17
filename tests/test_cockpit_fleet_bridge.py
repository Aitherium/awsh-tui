"""Tests for v4.4.0 multi-node Aither Workstation Cockpit, remote spawn, interrupt/end, broadcast & swarm."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import patch

from aither_cli import awdesk_bridge as bridge
from aither_cli.cli_cockpit import CockpitState


def test_discover_and_fetch_unified_across_multiple_nodes():
    nodes = [
        bridge.FleetNode(id="local", label="Local", url="http://127.0.0.1:8363", token="t1", kind="local", online=True, sessions=1, harnesses=("aither-tui", "claude")),
        bridge.FleetNode(id="dgx-spark", label="DGX Spark", url="http://100.64.0.1:8362", token="t2", kind="mesh", online=True, sessions=1, harnesses=("aither", "awdk")),
        bridge.FleetNode(id="onyx-zero", label="Onyx Zero", url="http://100.64.0.3:8362", token="t3", kind="mesh", online=False),
    ]

    def fake_http(url, *, method="GET", body=None, token="", timeout=1.5):
        if url.startswith("http://127.0.0.1:8363/sessions/unified"):
            return 200, {"sessions": [{"id": "s-win-1", "title": "Win Session", "harness": "claude", "status": "working"}]}
        if url.startswith("http://100.64.0.1:8362/sessions/unified"):
            return 200, {"sessions": [{"id": "s-spark-1", "title": "Spark Session", "harness": "awdk", "status": "idle"}]}
        return 404, None

    with patch.object(bridge, "discover_fleet_nodes", return_value=nodes), \
         patch.object(bridge, "_http_json", side_effect=fake_http):
        rows = bridge.fetch_unified_sessions(limit=20, include_remote=True)

    assert len(rows) == 2
    by_id = {r["id"]: r for r in rows}
    assert by_id["s-win-1"]["node_label"] == "Local"
    assert by_id["s-win-1"]["daemon_url"] == "http://127.0.0.1:8363"
    assert by_id["s-spark-1"]["node_label"] == "DGX Spark"
    assert by_id["s-spark-1"]["daemon_url"] == "http://100.64.0.1:8362"


def test_remote_spawn_interrupt_end_broadcast_and_swarm():
    calls = []

    def fake_http(url, *, method="GET", body=None, token="", timeout=1.5):
        calls.append((method, url, body, token))
        if method == "POST" and url.endswith("/sessions"):
            return 200, {"id": "sess-remote-99", "turns": 0}
        if method == "POST" and url.endswith("/input"):
            return 200, {"ok": True}
        if method == "POST" and url.endswith("/interrupt"):
            return 200, {"ok": True}
        if method == "DELETE" and "/sessions/" in url:
            return 200, {"ok": True}
        if method == "POST" and url.endswith("/swarms"):
            return 200, {"id": "swarm-42"}
        return 404, {"error": "not found"}

    with patch.object(bridge, "_http_json", side_effect=fake_http):
        ok, sid, _ = bridge.spawn_harness_session(
            "aither-tui", title="Remote Aither", prompt="check status",
            daemon_url="http://100.64.0.3:8362", token="tok-onyx",
        )
        assert ok and sid == "sess-remote-99"

        ok_i, _ = bridge.interrupt_harness_session("sess-remote-99", daemon_url="http://100.64.0.3:8362", token="tok-onyx")
        assert ok_i

        ok_e, _ = bridge.end_harness_session("sess-remote-99", daemon_url="http://100.64.0.3:8362", token="tok-onyx")
        assert ok_e

        sent, total, _ = bridge.broadcast_to_sessions(
            [
                {"id": "s1", "daemon_url": "http://127.0.0.1:8363", "daemon_token": "t1"},
                {"id": "s2", "daemon_url": "http://100.64.0.1:8362", "daemon_token": "t2"},
            ],
            "sync tests now",
        )
        assert (sent, total) == (2, 2)

        ok_sw, msg_sw = bridge.launch_fleet_swarm("fix mobile UI", daemon_url="http://100.64.0.1:8362", token="t2")
        assert ok_sw and "swarm-42" in msg_sw

    assert any(u == "http://100.64.0.3:8362/sessions" and tok == "tok-onyx" for _, u, _, tok in calls)
    assert any(u == "http://100.64.0.1:8362/sessions/s2/input" for _, u, _, _ in calls)


def test_cockpit_state_cycles_nodes_and_harnesses():
    cli = SimpleNamespace(session_id="local-1", model="aither-fusion-sovereign", conversation_history=[])
    st = CockpitState(cli)
    st.fleet_nodes = [
        bridge.FleetNode(id="local", label="Local", url="http://127.0.0.1:8363", online=True),
        bridge.FleetNode(id="onyx-zero", label="Onyx Zero", url="http://100.64.0.3:8362", online=True),
        bridge.FleetNode(id="offline-n", label="Offline", url="http://100.64.0.9:8362", online=False),
    ]
    assert st.target_node is not None and st.target_node.id == "local"
    assert "Onyx Zero" in st.cycle_target_node()
    assert st.target_node.id == "onyx-zero"
    assert "Local" in st.cycle_target_node()
    assert st.target_harness == "aither-tui"
    assert "claude" in st.cycle_target_harness()


def test_open_cockpit_actually_runs_and_resets_guard(monkeypatch):
    """Regression: duplicate run_standalone_cockpit() inside open_cockpit() made Ctrl+O / F8 / /cockpit a no-op."""
    from aither_cli import cli_cockpit

    ran = []

    class _FakeApp:
        is_done = False

        def run(self):
            ran.append("sync")

        def invalidate(self):
            pass

    monkeypatch.setattr(cli_cockpit, "build_cockpit_application", lambda state: _FakeApp())
    monkeypatch.setattr(cli_cockpit.CockpitState, "poll_remote_once", lambda self: None)

    cli = SimpleNamespace(
        session_id="sess-test",
        model="aitherzeal-35b",
        conversation_history=[],
        _cockpit_pinned_ids=[],
        _list_recent_sessions=lambda limit=15: [],
    )
    cli_cockpit.open_cockpit(cli)
    assert ran == ["sync"]
    assert cli._cockpit_opening is False

