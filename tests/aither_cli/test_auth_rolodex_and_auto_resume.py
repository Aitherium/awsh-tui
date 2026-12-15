"""/auth rolodex switching and auto-resume on a limit reset."""

from __future__ import annotations

import queue
import time
from dataclasses import dataclass, replace
from types import SimpleNamespace

from aither_cli import auth_rolodex, limit_auto_resume


@dataclass(frozen=True)
class _Entry:
    id: str
    label: str
    auth_type: str = "oauth"
    priority: int = 0
    last_status: str | None = None
    last_error_reset_at: float | None = None


class _Pool:
    def __init__(self, provider, entries):
        self.provider = provider
        self._entries = list(entries)
        self._current_id = None

    def entries(self):
        return list(self._entries)

    def peek(self):
        return self._entries[0] if self._entries else None

    def move_entry(self, cid, priority):
        hit = next((e for e in self._entries if e.id == cid), None)
        if hit is None:
            return None
        rest = [e for e in self._entries if e.id != cid]
        rest.insert(priority, hit)
        self._entries = [replace(e, priority=i) for i, e in enumerate(rest)]
        return self._entries[priority]

    def reset_status(self, cid):
        return next((e for e in self._entries if e.id == cid), None)


def _loader(pools):
    return lambda provider: pools[provider]


def _pools():
    return {
        "google-ai-ultra": _Pool("google-ai-ultra", [_Entry("a1", "one@gmail.com"), _Entry("b2", "two@gmail.com")]),
        "huggingface": _Pool("huggingface", [_Entry("h1", "HF_TOKEN", "api_key")]),
    }


def test_cards_number_globally_and_mark_active():
    pools = _pools()
    cards = auth_rolodex.build_cards(providers=sorted(pools), loader=_loader(pools))
    assert [(c.number, c.provider, c.entry.label, c.active) for c in cards] == [
        (1, "google-ai-ultra", "one@gmail.com", True),
        (2, "google-ai-ultra", "two@gmail.com", False),
        (3, "huggingface", "HF_TOKEN", True),
    ]
    text = auth_rolodex.render(cards, session_provider="google-ai-ultra")
    assert "← this session" in text and "two@gmail.com" in text


def test_switch_reorders_pool_and_hot_swaps_live_agent():
    pools = _pools()
    swapped = []
    agent = SimpleNamespace(provider="google-ai-ultra", _credential_pool=None,
                            _swap_credential=lambda e: swapped.append(e.id) or True)
    out = []
    auth_rolodex.handle("2", agent=agent, out=out.append, loader=_loader(pools), providers=sorted(pools))
    assert pools["google-ai-ultra"].peek().id == "b2"
    assert swapped == ["b2"]
    assert "next message" in out[-1]


def test_next_cycles_within_session_provider():
    pools = _pools()
    agent = SimpleNamespace(provider="google-ai-ultra", _swap_credential=lambda e: True)
    auth_rolodex.handle("next", agent=agent, out=lambda _: None, loader=_loader(pools), providers=sorted(pools))
    assert pools["google-ai-ultra"].peek().id == "b2"
    auth_rolodex.handle("next", agent=agent, out=lambda _: None, loader=_loader(pools), providers=sorted(pools))
    assert pools["google-ai-ultra"].peek().id == "a1"


def test_switch_on_other_provider_does_not_touch_live_agent():
    pools = _pools()
    agent = SimpleNamespace(provider="google-ai-ultra", _swap_credential=lambda e: (_ for _ in ()).throw(AssertionError))
    out = []
    auth_rolodex.handle("use 3", agent=agent, out=out.append, loader=_loader(pools), providers=sorted(pools))
    assert "/model --provider huggingface" in out[-1]


def test_add_runs_login_child_and_unknown_card_lists_rolodex():
    pools = _pools()
    ran, out = [], []
    auth_rolodex.handle("add google-ai-ultra", out=out.append, loader=_loader(pools), providers=sorted(pools),
                        add_runner=lambda p: ran.append(p) or 0)
    assert ran == ["google-ai-ultra"]
    auth_rolodex.handle("9", out=out.append, loader=_loader(pools), providers=sorted(pools))
    assert 'No card "9"' in out[-1]


def test_plan_respects_disable_and_max_wait():
    now = 1_000_000.0
    assert limit_auto_resume.plan(now + 60, now=now, settings={}) == 60 + limit_auto_resume.MARGIN_SECONDS
    assert limit_auto_resume.plan(now + 60, now=now, settings={"enabled": False}) is None
    assert limit_auto_resume.plan(now + 30 * 86400, now=now, settings={}) is None
    assert limit_auto_resume.plan(None, now=now, settings={}) is None


def test_armed_timer_queues_prompt_only_while_still_failed(monkeypatch):
    monkeypatch.setattr(limit_auto_resume, "MARGIN_SECONDS", 0)
    monkeypatch.setattr(limit_auto_resume, "_settings", lambda: {"prompt": "continue"})
    cli = SimpleNamespace(_pending_input=queue.Queue(), _last_turn_failed=True, _agent_running=False)
    delay = limit_auto_resume.arm_from_result(cli, {"failed": True, "failure_resets_at": time.time()})
    assert delay is not None
    cli._auto_resume_timer.join(2)
    assert cli._pending_input.get_nowait() == "continue"

    cli2 = SimpleNamespace(_pending_input=queue.Queue(), _last_turn_failed=True, _agent_running=False)
    limit_auto_resume.arm_from_result(cli2, {"failed": True, "failure_resets_at": time.time() + 0.3})
    cli2._last_turn_failed = False  # the user typed and the next turn succeeded
    cli2._auto_resume_timer.join(2)
    assert cli2._pending_input.empty()


def test_no_reset_time_means_no_timer():
    cli = SimpleNamespace(_pending_input=queue.Queue())
    assert limit_auto_resume.arm_from_result(cli, {"failed": True}) is None
    assert not hasattr(cli, "_auto_resume_timer")
