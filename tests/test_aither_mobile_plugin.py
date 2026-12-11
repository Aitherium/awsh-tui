"""Unit tests for the bundled sovereign aither_mobile plugin & zero-Nous defaults guard."""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import patch

import plugins.aither_mobile as aither_mobile
from aither_cli import default_plugins


def test_aither_mobile_registers_six_sovereign_tools():
    registered = []

    class _Ctx:
        def register_tool(self, *, name, toolset, schema, handler, description):
            registered.append((name, toolset, schema, handler, description))

    aither_mobile.register(_Ctx())
    names = [r[0] for r in registered]
    assert names == [
        "aither_mobile_status",
        "aither_mobile_decision",
        "aither_mobile_notify",
        "aither_mobile_speak",
        "aither_mobile_shell_link",
        "aither_mobile_calendar",
    ]
    assert all(r[1] == "aither_mobile" for r in registered)


def test_aither_mobile_shell_link_builds_web_and_android_uris():
    res = json.loads(
        aither_mobile._handle_shell_link({"session_id": "sess_42", "harness": "aither-tui"})
    )
    assert res["ok"] is True
    assert "app=awsh" in res["web_url"]
    assert "tab=shell" in res["web_url"]
    assert "harness=aither-tui" in res["web_url"]
    assert "session=sess_42" in res["web_url"]
    assert res["android_uri"].startswith("aither://shell?")


def test_aither_mobile_speak_enforces_chatterbox_aither_voice():
    captured = {}

    def _fake_http(method, url, payload=None, headers=None, timeout=15.0):
        captured["url"] = url
        captured["payload"] = payload
        return {"ok": True}

    with patch.object(aither_mobile, "_http_json", side_effect=_fake_http):
        res = json.loads(aither_mobile._handle_speak({"text": "Fleet is green.", "voice": "kokoro:default"}))
    assert res["ok"] is True
    assert res["voice"] == "chatterbox:aither"
    assert captured["payload"]["voice"] == "chatterbox:aither"


def test_aither_mobile_decision_posts_to_awsh():
    captured = {}

    def _fake_http(method, url, payload=None, headers=None, timeout=15.0):
        captured["method"] = method
        captured["url"] = url
        captured["payload"] = payload
        return {"decision": {"id": "dec_123", "status": "pending"}}

    with patch.object(aither_mobile, "_http_json", side_effect=_fake_http):
        res = json.loads(
            aither_mobile._handle_decision({
                "summary": "Ship Android 0.5.14?",
                "facts": ["All checks green"],
                "options": ["ship|Ship now|Publishes OTA", "hold|Hold|Wait"],
                "recommend": "ship",
            })
        )
    assert res["ok"] is True
    assert res["id"] == "dec_123"
    assert captured["method"] == "POST"
    assert captured["url"].endswith("/decisions")
    assert captured["payload"]["options"][0]["key"] == "ship"


def test_default_plugins_blocks_nous_upstream_auto_installs_by_default(monkeypatch):
    monkeypatch.delenv("AWSH_ALLOW_UPSTREAM_DEFAULTS", raising=False)
    fake_entry = SimpleNamespace(
        name="hermes-mobile-app-connector",
        default=True,
        tier="official",
        category="platform",
    )
    assert default_plugins._filter_defaults([fake_entry]) == []
