"""`/auth` rolodex: flip between pooled accounts (OAuth or API key) without leaving the TUI.

One numbered card per pooled credential across every provider. ``/auth <n>`` puts card *n* first in
its provider's pool (priority 0, so fill_first picks it) and, when the live session runs on that
provider, swaps the running agent onto it at once. ``/auth add <provider>`` runs the normal
``aither auth add`` login (browser OAuth for OAuth providers) in a child process.
"""

from __future__ import annotations

import subprocess
import sys
import time
from dataclasses import dataclass
from typing import Any, Callable, Optional

USAGE = (
    "  /auth                 show the rolodex (every pooled account, numbered)\n"
    "  /auth <n>             switch to card n (also: /auth use <n>)\n"
    "  /auth next            next account for the provider this session runs on\n"
    "  /auth add <provider>  sign in another account (e.g. /auth add google-ai-ultra)\n"
    "  /auth reset <n>       clear card n's exhausted/cooldown mark"
)


@dataclass(frozen=True)
class Card:
    number: int        # global 1-based rolodex position
    provider: str
    index: int         # 1-based position inside its provider pool
    entry: Any         # PooledCredential
    active: bool       # what the pool would pick next for this provider


def _providers_with_entries() -> list[str]:
    from aither_cli import auth as auth_mod

    pool = auth_mod._load_auth_store().get("credential_pool")
    return sorted(pool.keys()) if isinstance(pool, dict) else []


def build_cards(
    *, providers: Optional[list[str]] = None, loader: Optional[Callable[[str], Any]] = None,
) -> list[Card]:
    """Every pooled credential as a numbered card, grouped by provider."""
    if loader is None:
        from agent.credential_pool import load_pool as loader  # type: ignore[no-redef]
    cards: list[Card] = []
    for provider in providers if providers is not None else _providers_with_entries():
        try:
            pool = loader(provider)
            entries = list(pool.entries())
        except Exception:
            continue
        if not entries:
            continue
        try:
            current = pool.peek()
        except Exception:
            current = None
        current_id = getattr(current, "id", None)
        for idx, entry in enumerate(entries, start=1):
            cards.append(Card(len(cards) + 1, provider, idx, entry, entry.id == current_id))
    return cards


def _status_note(entry: Any, now: float) -> str:
    status = str(getattr(entry, "last_status", "") or "")
    if not status or status == "ok":
        return ""
    try:
        from agent.credential_pool import _parse_absolute_timestamp
        when = _parse_absolute_timestamp(getattr(entry, "last_error_reset_at", None))
    except Exception:
        when = None
    if when and when > now:
        return f"  [{status} until {time.strftime('%m-%d %H:%M', time.localtime(when))}]"
    return f"  [{status}]"


def render(cards: list[Card], *, session_provider: Optional[str] = None, now: Optional[float] = None) -> str:
    if not cards:
        return "  No pooled accounts yet. Add one: /auth add <provider>   (e.g. /auth add google-ai-ultra)"
    now = time.time() if now is None else now
    lines = ["  Accounts (rolodex):"]
    last_provider = None
    for card in cards:
        if card.provider != last_provider:
            here = "  ← this session" if card.provider == session_provider else ""
            lines.append(f"  {card.provider}{here}")
            last_provider = card.provider
        mark = "●" if card.active else "○"
        kind = getattr(card.entry, "auth_type", "") or ""
        label = getattr(card.entry, "label", "") or card.entry.id
        lines.append(f"    {mark} {card.number:>2}  {label}  ({kind}){_status_note(card.entry, now)}")
    lines.append("")
    lines.append("  /auth <n> to switch · /auth add <provider> to sign in another account")
    return "\n".join(lines)


def find_card(cards: list[Card], target: str) -> Optional[Card]:
    raw = (target or "").strip()
    if raw.isdigit():
        n = int(raw)
        return next((c for c in cards if c.number == n), None)
    low = raw.lower()
    hits = [c for c in cards if str(getattr(c.entry, "label", "")).lower() == low or c.entry.id == raw]
    return hits[0] if len(hits) == 1 else None


def switch_to(card: Card, agent: Any = None, *, loader: Optional[Callable[[str], Any]] = None) -> str:
    """Make *card* first in its pool; hot-swap the live agent when it runs on that provider."""
    if loader is None:
        from agent.credential_pool import load_pool as loader  # type: ignore[no-redef]
    pool = loader(card.provider)
    moved = pool.move_entry(card.entry.id, 0)
    if moved is None:
        return f"  Card {card.number} is gone from the {card.provider} pool; run /auth to refresh."
    label = getattr(moved, "label", "") or moved.id
    msg = f"  Switched {card.provider} to \"{label}\" (card {card.number})."
    if agent is not None and getattr(agent, "provider", None) == card.provider:
        try:
            agent._credential_pool = pool
            swap = getattr(agent, "_swap_credential", None)
            if callable(swap) and swap(moved):
                pool._current_id = moved.id
                return msg + " This session uses it from the next message."
            return msg + " This session's model can't run on that account; it applies to new sessions."
        except Exception as exc:  # the pool order is saved either way
            return msg + f" Live swap failed ({exc}); it applies from the next session."
    if agent is not None and getattr(agent, "provider", None):
        msg += f" This session runs on {agent.provider}; /model --provider {card.provider} to use it here."
    return msg


def next_card(cards: list[Card], provider: Optional[str]) -> Optional[Card]:
    same = [c for c in cards if c.provider == provider]
    if len(same) < 2:
        return None
    active = next((c for c in same if c.active), same[0])
    return same[(same.index(active) + 1) % len(same)]


def reset_card(card: Card, *, loader: Optional[Callable[[str], Any]] = None) -> str:
    if loader is None:
        from agent.credential_pool import load_pool as loader  # type: ignore[no-redef]
    pool = loader(card.provider)
    cleared = pool.reset_status(card.entry.id) if hasattr(pool, "reset_status") else None
    if cleared is None:
        pool.reset_statuses()
        return f"  Cleared exhaustion marks on every {card.provider} account."
    return f"  Cleared card {card.number}'s exhaustion mark."


def run_add(provider: str) -> int:
    """`aither auth add <provider>` in a child process: the browser OAuth flow owns the terminal."""
    cmd = [sys.executable, "-m", "aither_cli.main", "auth", "add", provider]
    return subprocess.run(cmd, check=False).returncode


def handle(arg: str, *, agent: Any = None, out: Callable[[str], None] = print,
           loader: Optional[Callable[[str], Any]] = None, add_runner: Callable[[str], int] = run_add,
           providers: Optional[list[str]] = None) -> None:
    words = (arg or "").split()
    verb = words[0].lower() if words else ""
    session_provider = getattr(agent, "provider", None) if agent is not None else None
    if verb in ("", "list", "ls"):
        out(render(build_cards(providers=providers, loader=loader), session_provider=session_provider))
        return
    if verb in ("help", "-h", "--help"):
        out(USAGE)
        return
    if verb == "add":
        if len(words) < 2:
            out("  Usage: /auth add <provider>   (e.g. /auth add google-ai-ultra)")
            return
        code = add_runner(words[1])
        out("  Added. /auth to see it." if code == 0 else f"  Sign-in did not finish (exit {code}).")
        return
    cards = build_cards(providers=providers, loader=loader)
    if verb == "next":
        card = next_card(cards, session_provider)
        out(switch_to(card, agent, loader=loader) if card else
            f"  Only one {session_provider or 'session'} account. /auth add {session_provider or '<provider>'} first.")
        return
    if verb == "reset":
        card = find_card(cards, words[1]) if len(words) > 1 else None
        out(reset_card(card, loader=loader) if card else "  Usage: /auth reset <n>")
        return
    target = words[1] if verb == "use" and len(words) > 1 else words[0]
    card = find_card(cards, target)
    if card is None:
        out(f"  No card \"{target}\".\n{render(cards, session_provider=session_provider)}")
        return
    out(switch_to(card, agent, loader=loader))
