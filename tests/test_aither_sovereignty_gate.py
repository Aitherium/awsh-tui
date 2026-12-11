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
