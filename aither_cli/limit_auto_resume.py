"""Resume a session that stopped on a usage limit once the provider's stated reset passes.

The turn failure already carries ``failure_resets_at`` (agent/turn_recovery.py ``_stamp_limit_reset``).
When it does, this arms one timer per session. At the reset (plus a small margin) it queues the
resume prompt, unless the user has typed since the failure or a turn is already running.

Config (config.yaml)::

    auto_resume:
      enabled: true          # default on
      prompt: "continue"
      max_wait_hours: 24     # longer waits (monthly allowances) are not armed; a process rarely lives that long
"""

from __future__ import annotations

import logging
import threading
import time
from typing import Any, Optional

logger = logging.getLogger(__name__)

MARGIN_SECONDS = 20
DEFAULT_PROMPT = "continue"
DEFAULT_MAX_WAIT_HOURS = 24.0


def _settings() -> dict[str, Any]:
    try:
        from aither_cli.config import load_config_readonly
        cfg = (load_config_readonly() or {}).get("auto_resume")
    except Exception:
        logger.warning("auto_resume: config unreadable; using defaults", exc_info=True)
        cfg = None
    return cfg if isinstance(cfg, dict) else {}


def plan(resets_at: Any, *, now: Optional[float] = None, settings: Optional[dict] = None) -> Optional[float]:
    """Seconds to wait before resuming, or None when auto-resume should not arm."""
    settings = _settings() if settings is None else settings
    if settings.get("enabled", True) is False:
        return None
    try:
        when = float(resets_at)
    except (TypeError, ValueError):
        return None
    now = time.time() if now is None else now
    delay = max(0.0, when - now) + MARGIN_SECONDS
    max_wait = float(settings.get("max_wait_hours", DEFAULT_MAX_WAIT_HOURS)) * 3600
    return delay if delay <= max_wait else None


def _say(cli: Any, text: str) -> None:
    try:
        from aither_cli.cli_commands_session_tools import _cp
        _cp(text)
    except Exception:
        pass


def arm_from_result(cli: Any, result: Optional[dict]) -> Optional[float]:
    """Arm (or re-arm) the session's resume timer from a failed turn result. Returns the delay."""
    if not isinstance(result, dict):
        return None
    resets_at = result.get("failure_resets_at")
    if resets_at is None:
        return None
    settings = _settings()
    delay = plan(resets_at, settings=settings)
    if delay is None:
        return None
    previous = getattr(cli, "_auto_resume_timer", None)
    if previous is not None:
        previous.cancel()
    prompt = str(settings.get("prompt") or DEFAULT_PROMPT)
    token = object()
    cli._auto_resume_token = token
    cli._auto_resume_inputs = getattr(cli, "_user_turn_count", None)

    def fire() -> None:
        if getattr(cli, "_auto_resume_token", None) is not token:
            return  # superseded
        if getattr(cli, "_should_exit", False) or getattr(cli, "_agent_running", False):
            return
        if not getattr(cli, "_last_turn_failed", False):
            return  # a later turn succeeded: nothing to resume
        queue = getattr(cli, "_pending_input", None)
        if queue is None:
            return
        _say(cli, f"  ◈ Limit reset passed; resuming with \"{prompt}\".")
        queue.put(prompt)

    timer = threading.Timer(delay, fire)
    timer.daemon = True
    timer.name = "auto-resume-on-limit-reset"
    cli._auto_resume_timer = timer
    timer.start()
    at = time.strftime("%H:%M", time.localtime(time.time() + delay))
    _say(cli, f"  ◈ Auto-resume armed: sends \"{prompt}\" at {at}. /auth to switch accounts now instead.")
    return delay
