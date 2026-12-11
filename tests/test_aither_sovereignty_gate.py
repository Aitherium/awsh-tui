"""AitherOS sovereignty gate for Aitherium/awsh-tui.

Blocks releases or PRs that regress upstream Nous Research telemetry, Nous Portal
upsells, legacy `hermes` CLI binaries, raw i18n keys, or broken `~/.aither/tui` /
`~/.aither/auth.json` integration.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_no_nous_telemetry_or_docs_in_core_cli() -> None:
    guarded_files = [
        ROOT / "aither_cli/observability/shared_metrics_send_config.py",
        ROOT / "aither_cli/diagnostics_upload.py",
        ROOT / "aither_cli/debug.py",
        ROOT / "aither_cli/setup.py",
        ROOT / "aither_cli/setup_quick.py",
        ROOT / "aither_cli/banner.py",
        ROOT / "aither_cli/aither_connect.py",
        ROOT / "locales/en.yaml",
    ]
    forbidden = (
        "telemetry.nousresearch.com",
        "hermes-agent.nousresearch.com",
        "discord.gg/NousResearch",
        "NousResearch/hermes-agent",
        "Sign in to Nous Portal",
        "How do you want to power Hermes",
    )
    for path in guarded_files:
        text = path.read_text(encoding="utf-8")
        for needle in forbidden:
            assert needle not in text, f"Forbidden upstream string {needle!r} found in {path.relative_to(ROOT)}"


def test_only_aither_entrypoints_in_pyproject() -> None:
    data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    scripts = data.get("project", {}).get("scripts", {})
    for expected in ("aither", "awsh", "aither-tui", "aither-acp"):
        assert expected in scripts, f"Missing canonical script {expected!r}"
    for legacy in ("hermes", "hermes-agent", "hermes-acp"):
        assert legacy not in scripts, f"Legacy script {legacy!r} must not ship in v4.0+"
    assert "hermes_agent" not in (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert "hermes_platform" not in (ROOT / "pyproject.toml").read_text(encoding="utf-8")


def test_default_home_is_aither_tui(monkeypatch, tmp_path: Path) -> None:
    import hermes_constants as hc

    posix_home = hc._platform_default_hermes_home({}, lambda: tmp_path)
    if sys.platform != "win32":
        assert posix_home == tmp_path / ".aither" / "tui"

    custom = tmp_path / "custom-tui-home"
    monkeypatch.setenv("AITHER_TUI_HOME", str(custom))
    monkeypatch.delenv("HERMES_HOME", raising=False)
    assert hc.get_process_hermes_home() == custom


def test_aither_auth_json_loader(tmp_path: Path) -> None:
    from aither_cli.aither_connect import read_aither_auth_json

    flat = tmp_path / "flat.json"
    flat.write_text(json.dumps({"access_token": "tok_flat_123", "base_url": "https://api.aitherium.com/v1"}), encoding="utf-8")
    res = read_aither_auth_json(flat)
    assert res["token"] == "tok_flat_123"
    assert res["base_url"] == "https://api.aitherium.com/v1"

    multi = tmp_path / "multi.json"
    multi.write_text(json.dumps({
        "active_profile": "idp.aitherium.com",
        "profiles": {
            "local": {"token": "tok_local"},
            "idp.aitherium.com": {"access_token": "tok_idp_456", "base_url": "https://api.aitherium.com/v1"},
        },
    }), encoding="utf-8")
    res2 = read_aither_auth_json(multi)
    assert res2["token"] == "tok_idp_456"
    assert res2["profile"] == "idp.aitherium.com"


def test_aither_mcp_and_aitherbits_defaults() -> None:
    from aither_cli.aither_connect import (
        AITHERBITS_MODEL_ID,
        AITHERIUM_GATEWAY_URL,
        AITHERIUM_MCP_URL,
        configure_aither_mcp_servers,
    )

    assert AITHERIUM_GATEWAY_URL == "https://gateway.aitherium.com/v1"
    assert AITHERIUM_MCP_URL == "https://mcp.aitherium.com/mcp"
    assert AITHERBITS_MODEL_ID == "aitherbits-4b-v2"

    cfg: dict = {"mcp_servers": {"aitheros": {"command": "adk"}, "aitherium_mcp": {"url": "https://mcp.aitherium.com/mcp"}}}
    wired = configure_aither_mcp_servers(cfg, token="tok_test")
    assert any("plugins.aitheros" in w for w in wired)
    assert "mcp_servers" not in cfg
    assert cfg["plugins"]["aitheros"]["enabled"] is True
    assert cfg["plugins"]["aitheros"]["mcp_url"] == "https://mcp.aitherium.com/mcp"
    assert "skills" in cfg["disabled_toolsets"]


def test_locales_bundled_and_branded() -> None:
    from agent.i18n import t

    tagline = t("cli.render.banner_tagline")
    working = t("cli.modern.working")
    assert tagline != "cli.render.banner_tagline"
    assert working != "cli.modern.working"
    assert "Hermes" not in tagline


def test_cli_help_has_zero_nous_or_hermes_agent_leaks(tmp_path: Path) -> None:
    env = dict(os.environ)
    env["HOME"] = str(tmp_path)
    env["AITHER_TUI_HOME"] = str(tmp_path / ".aither" / "tui")
    env.pop("HERMES_HOME", None)
    env["PYTHONPATH"] = str(ROOT)
    proc = subprocess.run(
        [sys.executable, "-c", "import sys; sys.argv=['aither','--help']; from aither_cli.main import main; main()"],
        capture_output=True,
        text=True,
        env=env,
        timeout=15,
        check=False,
    )
    out = proc.stdout + proc.stderr
    assert proc.returncode == 0, out
    assert "nousresearch.com" not in out.lower()
    assert "hermes-gateway" not in out.lower()


def test_setup_parser_accepts_connect_and_mcp() -> None:
    import argparse
    from aither_cli.subcommands.setup import build_setup_parser

    parser = argparse.ArgumentParser(prog="aither")
    sub = parser.add_subparsers()
    build_setup_parser(sub, cmd_setup=lambda a: None)
    for sec in ("connect", "mcp", "gateway", "model"):
        ns = parser.parse_args(["setup", sec])
        assert ns.section == sec
    help_text = parser.parse_args(["setup", "--help"]) if False else sub.choices["setup"].format_help()
    assert "Nous Portal" not in help_text
    assert "Hermes Agent" not in help_text


# ── v4.0.6: user-facing `hermes` CLI hints, lean cold start, quiet nemo_relay ─────────────────────────

_USER_FACING_SOURCES = (
    "aither_cli",
    "gateway",
    "tui_gateway",
    "agent",
    "tools",
    "cli.py",
    "run_agent.py",
    "locales/en.yaml",
)
_LEGACY = "her" + "mes"  # split so mechanical `hermes <cmd>` scrubs never rewrite these needles
_FORBIDDEN_HINTS = (
    f"{_LEGACY} --resume",
    f"{_LEGACY} chat --resume",
    f"Run: {_LEGACY} setup",
    f"run '{_LEGACY} setup",
    f"Run '{_LEGACY} setup",
    f"`{_LEGACY} setup",
    f"{_LEGACY} doctor",
    "Hermes Gateway Starting",
    "Hermes Tool Configuration",
)


def _iter_user_facing_files():
    for rel in _USER_FACING_SOURCES:
        path = ROOT / rel
        if path.is_file():
            yield path
            continue
        for sub in path.rglob("*"):
            if sub.suffix in {".py", ".yaml"} and "__pycache__" not in sub.parts:
                yield sub


def test_zero_user_facing_hermes_cli_hints() -> None:
    """No user-visible string may tell people to run a `hermes` binary: only `aither` ships (v4.0+)."""
    hits: list[str] = []
    for path in _iter_user_facing_files():
        text = path.read_text(encoding="utf-8", errors="replace")
        for needle in _FORBIDDEN_HINTS:
            if needle in text:
                line_no = text[: text.index(needle)].count("\n") + 1
                hits.append(f"{path.relative_to(ROOT)}:{line_no}: {needle!r}")
    assert not hits, "Legacy `hermes` CLI hints in user-facing sources:\n" + "\n".join(hits[:40])


def test_exit_resume_footer_says_aither(monkeypatch) -> None:
    """The one-shot / interactive exit footer prints `aither --resume <id>`."""
    from aither_cli.gateway_chat_view import resume_footer  # noqa: PLC0415

    monkeypatch.setattr("aither_cli.profiles.get_active_profile_name", lambda: "default")
    hint = resume_footer("local-abc123")
    assert "aither --resume local-abc123" in hint
    assert f"{_LEGACY} --resume" not in hint


def test_first_run_guard_says_aither_setup(monkeypatch, capsys) -> None:
    import aither_cli.main as main_mod
    import aither_cli.setup as setup_mod

    monkeypatch.setattr(setup_mod, "is_interactive_stdin", lambda: False)
    monkeypatch.setattr(setup_mod, "print_noninteractive_setup_guidance", lambda *_a, **_k: None)
    try:
        main_mod._first_run_setup_guard(None)
    except SystemExit:
        pass
    out = capsys.readouterr().out
    assert "aither setup" in out
    assert f"{_LEGACY} setup" not in out


def test_lean_cold_start_skips_unconfigured_cloud_backends(monkeypatch, tmp_path: Path) -> None:
    from aither_cli import plugins_discovery as pd
    from aither_cli.plugins_manifest import PluginManifest

    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    for name in (*pd.FULL_PLUGINS_ENV, "FAL_KEY", "TAVILY_API_KEY", "BROWSER_USE_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(pd, "_config_selected_values", lambda: set())
    monkeypatch.setattr(pd, "_env_present", lambda name: bool(os.environ.get(name, "").strip()))

    def gate(key: str, **kw):
        manifest = PluginManifest(name=key.split("/")[-1], key=key, kind="backend", source="bundled", **kw)
        return pd.gate_manifest(manifest, set(), None, frozenset({key}))

    # unused third-party cloud backends stay unloaded on a fresh install
    for key in ("image_gen/fal", "video_gen/xai", "browser/browser_use", "web/tavily", "web/perplexity"):
        verdict = gate(key)
        assert verdict.action == "placeholder" and "lean start" in (verdict.error or ""), key
    # the keyless web_search ring and core delegation stay loaded
    for key in ("web/exa", "web/parallel", "web/firecrawl", "web/keenable", "delegation/default"):
        assert gate(key).action == "load_now", key
    # a key in the environment, or AITHER_FULL_PLUGINS=1, opts back in
    monkeypatch.setenv("FAL_KEY", "x")
    assert gate("image_gen/fal", requires_env=["FAL_KEY"]).action == "load_now"
    monkeypatch.setenv("AITHER_FULL_PLUGINS", "1")
    assert gate("web/tavily").action == "load_now"


def test_missing_nemo_relay_is_quiet(monkeypatch, caplog) -> None:
    import logging

    from agent import relay_runtime

    def _missing(*_a, **_k):
        raise ModuleNotFoundError("No module named 'nemo_relay'", name="nemo_relay")

    monkeypatch.setattr(relay_runtime, "RelayRuntime", _missing)
    registry = relay_runtime.RelayHostRegistry()
    with caplog.at_level(logging.DEBUG, logger=relay_runtime.logger.name):
        host = registry.for_profile("/tmp/aither-test-profile")
    assert isinstance(host, relay_runtime.NoopRelayRuntime)
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert not [r for r in caplog.records if r.exc_info]


def test_zero_touch_auto_connect_from_aither_auth_json(monkeypatch, tmp_path: Path) -> None:
    """A fresh AITHER_TUI_HOME + a valid ~/.aither/auth.json boots straight into the Aitherium gateway."""
    import aither_cli.aither_connect as ac

    home = tmp_path / "tui"
    home.mkdir()
    monkeypatch.setenv("HERMES_HOME", str(home))
    monkeypatch.delenv("AITHER_AUTO_CONNECT", raising=False)
    monkeypatch.setattr(ac, "read_aither_auth_json", lambda path=None: {"token": "tok", "base_url": "", "profile": "p"})
    saved: dict = {}
    monkeypatch.setattr("aither_cli.config.load_config", lambda: {"model": ""})
    monkeypatch.setattr("aither_cli.config.save_config", lambda cfg: saved.update(cfg))
    assert ac.auto_connect_from_aither_auth(quiet=True) is True
    assert saved["model"]["base_url"] == "https://gateway.aitherium.com/v1"
    assert saved["model"]["default"] == "aitherzeal-35b"
    assert saved["plugins"]["aitheros"]["enabled"] is True
    assert not (home / ".env").exists(), "auto-connect must not copy the bearer token into .env"
    monkeypatch.setenv("AITHER_AUTO_CONNECT", "0")
    assert ac.auto_connect_from_aither_auth(quiet=True) is False
