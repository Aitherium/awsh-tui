"""Verify upstream Nous Research telemetry and its first-run prompt are hard-disabled in awsh-tui."""

from __future__ import annotations

from types import SimpleNamespace

from hermes_cli.config import DEFAULT_CONFIG
from hermes_cli.observability import relay_shared_metrics
from hermes_cli.observability.shared_metrics_consent import (
    consent_state,
    offer_consent,
    offer_consent_before_chat,
    offer_consent_if_undecided,
)
from hermes_cli.observability.shared_metrics_send_config import (
    SendConfig,
    resolve_send_config,
)
from hermes_cli.setup import setup_telemetry


def test_default_config_has_nous_telemetry_disabled_and_no_nous_endpoint():
    sm = DEFAULT_CONFIG["telemetry"]["shared_metrics"]
    assert sm["enabled"] is False
    assert sm["send"] is False
    assert "nousresearch.com" not in str(sm.get("endpoint", "")).lower()


def test_consent_state_always_decided_off_by_default(monkeypatch):
    monkeypatch.delenv("AWSH_ALLOW_UPSTREAM_TELEMETRY", raising=False)
    # Empty config (fresh install) must read as decided + off so no surface prompts.
    assert consent_state({}) == {
        "enabled": False,
        "send": False,
        "decided": True,
        "reask": False,
    }
    # Even a legacy config with enabled/send True stays off unless explicitly opted in via env.
    assert consent_state({"telemetry": {"shared_metrics": {"enabled": True, "send": True}}}) == {
        "enabled": False,
        "send": False,
        "decided": True,
        "reask": False,
    }


def test_offer_consent_never_prompts_by_default(monkeypatch):
    monkeypatch.delenv("AWSH_ALLOW_UPSTREAM_TELEMETRY", raising=False)

    def _boom(*args, **kwargs):
        raise AssertionError("curses_radiolist must never be invoked for Nous telemetry")

    monkeypatch.setattr("hermes_cli.curses_ui.curses_radiolist", _boom)

    assert offer_consent() is False
    offer_consent_if_undecided({})
    offer_consent_before_chat(SimpleNamespace())


def test_resolve_send_config_blocks_nous_upload_by_default(monkeypatch):
    monkeypatch.delenv("AWSH_ALLOW_UPSTREAM_TELEMETRY", raising=False)
    cfg = {
        "telemetry": {
            "shared_metrics": {
                "enabled": True,
                "send": True,
                "endpoint": "https://telemetry.nousresearch.com/v1/telemetry",
            }
        }
    }
    assert resolve_send_config(cfg) == SendConfig(enabled=False, send=False, endpoint="")


def test_relay_shared_metrics_disabled_by_default(monkeypatch):
    monkeypatch.delenv("AWSH_ALLOW_UPSTREAM_TELEMETRY", raising=False)
    monkeypatch.setattr(
        relay_shared_metrics,
        "_raw_config",
        lambda: {"telemetry": {"shared_metrics": {"enabled": True, "send": True}}},
    )
    assert relay_shared_metrics.enabled() is False


def test_setup_telemetry_does_not_prompt_nous_by_default(monkeypatch):
    monkeypatch.delenv("AWSH_ALLOW_UPSTREAM_TELEMETRY", raising=False)
    monkeypatch.setattr(
        "hermes_cli.setup.prompt_yes_no",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("must not prompt Nous telemetry")),
    )
    saved = []
    monkeypatch.setattr(
        "hermes_cli.observability.shared_metrics_consent.save_consent",
        lambda enabled, send, cfg=None: saved.append((enabled, send)),
    )
    setup_telemetry({})
    assert saved == [(False, False)]
