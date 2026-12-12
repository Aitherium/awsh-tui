"""Tests for multi-session /resume (e.g. /resume 2,3,4,5,6,7,8,9,10 or /resume 2-10)."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from aither_cli.cli_commands_mixin import CLICommandsMixin, _parse_multi_resume_indices


def test_parse_multi_resume_indices():
    assert _parse_multi_resume_indices("2,3,4,5,6,7,8,9,10") == [2, 3, 4, 5, 6, 7, 8, 9, 10]
    assert _parse_multi_resume_indices("2-5") == [2, 3, 4, 5]
    assert _parse_multi_resume_indices("2, 4-6, 9, 4") == [2, 4, 5, 6, 9]
    assert _parse_multi_resume_indices("2 3 4") == [2, 3, 4]
    # Must NOT match single numbers, titles, or session IDs.
    assert _parse_multi_resume_indices("2") is None
    assert _parse_multi_resume_indices("") is None
    assert _parse_multi_resume_indices("Add jason-garg laptop") is None
    assert _parse_multi_resume_indices("local-15cf3d164ee0") is None
    assert _parse_multi_resume_indices("5-2") is None


def test_handle_resume_multi_opens_extra_tabs_and_resumes_first_in_place():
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
            self.resumed_in_place: list[str] = []

        def _list_recent_sessions(self, limit: int = 10):
            return sessions[:limit]

        def _resolve_resume_target(self, target: str):
            self.resumed_in_place.append(target)
            return None  # stop after verifying first target passed to in-place resume

    cli = _FakeCLI()
    spawned: list[tuple[str, str]] = []

    def _fake_spawn(sid: str, title: str = "", cwd: str = ""):
        spawned.append((sid, title))
        return True, "Windows Terminal"

    with patch("aither_cli.cli_commands_mixin._spawn_resume_tab", side_effect=_fake_spawn), \
         patch("aither_cli.cli_commands_mixin._cp") as mock_cp:
        cli._handle_resume_command("/resume 2,3,4,5,6,7,8,9,10")

    assert cli.resumed_in_place == ["local-sess-2"]
    assert [sid for sid, _ in spawned] == [f"local-sess-{i}" for i in range(3, 11)]
    printed = " ".join(str(a) for call in mock_cp.call_args_list for a in call.args)
    assert "Opened 8 session tab(s) in Windows Terminal" in printed
