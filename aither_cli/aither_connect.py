"""Native AitherOS fleet & authentication connector for Aither TUI (awsh v4).

Replaces upstream Hermes's standalone ``hermes-gateway.service`` Discord/Telegram
bot daemon setup with sovereign AitherOS wiring:

- Reads ``~/.aither/auth.json`` written by ``adk login`` (flat or multi-profile).
- Probes live AitherOS inference endpoints (local MicroScheduler :8150, AitherMesh
  RTX 5090 :8150/:8126, and hosted ``https://api.aitherium.com/v1``).
- Checks the local ``adk-harness.service`` (:8362) instead of installing a competing
  ``hermes-gateway.service`` daemon.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any


AITHER_CANDIDATE_ENDPOINTS: tuple[tuple[str, str], ...] = (
    ("http://127.0.0.1:8150/v1", "Local Aither Router (:8150)"),
    ("http://100.64.0.2:8150/v1", "AitherMesh Router (5090 :8150)"),
    ("http://100.64.0.2:8126/v1", "AitherMesh AitherZeal-35B (5090 :8126)"),
    ("https://api.aitherium.com/v1", "Aitherium Cloud API (api.aitherium.com)"),
)


def read_aither_auth_json(path: Path | None = None) -> dict[str, str]:
    """Read ``~/.aither/auth.json`` (never logs or prints secret tokens).

    Supports both flat ``{access_token, token, base_url}`` and multi-profile
    ``{active_profile, profiles: {name: {access_token, token, base_url}}}``.
    """
    auth_path = path if path is not None else (Path.home() / ".aither" / "auth.json")
    empty = {"token": "", "base_url": "", "profile": ""}
    if not auth_path.is_file():
        return empty
    try:
        data: Any = json.loads(auth_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return empty
    if not isinstance(data, dict):
        return empty

    # Flat shape
    flat_tok = str(data.get("access_token") or data.get("token") or "").strip()
    if flat_tok:
        return {
            "token": flat_tok,
            "base_url": str(data.get("base_url") or data.get("api_url") or "").strip(),
            "profile": str(data.get("active_profile") or "default").strip(),
        }

    # Multi-profile shape
    profiles = data.get("profiles")
    if isinstance(profiles, dict):
        active = str(data.get("active_profile") or "").strip()
        order = ([active] if active in profiles else []) + [
            k for k in ("idp.aitherium.com", "api.aitherium.com", "cloud", "local") if k in profiles
        ] + list(profiles.keys())
        seen: set[str] = set()
        for name in order:
            if name in seen:
                continue
            seen.add(name)
            prof = profiles.get(name)
            if not isinstance(prof, dict):
                continue
            tok = str(prof.get("access_token") or prof.get("token") or "").strip()
            if tok:
                return {
                    "token": tok,
                    "base_url": str(prof.get("base_url") or prof.get("api_url") or "").strip(),
                    "profile": name,
                }
    return empty


def check_adk_harness_health(url: str = "http://127.0.0.1:8362/health", timeout: float = 1.2) -> bool:
    """Return True if the local ``adk-harness.service`` daemon responds 200."""
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "aither-tui/4.0"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return 200 <= resp.status < 300
    except Exception:
        return False


def probe_aither_endpoints(timeout: float = 1.5, auth_path: Path | None = None) -> list[dict[str, Any]]:
    """Probe local/AitherMesh/cloud AitherOS OpenAI-compatible ``/models`` endpoints."""
    auth = read_aither_auth_json(auth_path)
    headers = {"User-Agent": "aither-tui/4.0"}
    if auth["token"]:
        headers["Authorization"] = f"Bearer {auth['token']}"

    results: list[dict[str, Any]] = []
    for base_url, label in AITHER_CANDIDATE_ENDPOINTS:
        models: list[str] = []
        status = "unreachable"
        try:
            req = urllib.request.Request(f"{base_url.rstrip('/')}/models", headers=headers)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                if 200 <= resp.status < 300:
                    payload = json.loads(resp.read().decode("utf-8", errors="replace"))
                    items = payload.get("data") if isinstance(payload, dict) else []
                    if isinstance(items, list):
                        models = [str(m.get("id", "")) for m in items if isinstance(m, dict) and m.get("id")][:6]
                    status = "live"
        except urllib.error.HTTPError as exc:
            status = "auth_required" if exc.code in (401, 403) else f"http_{exc.code}"
        except Exception:
            status = "unreachable"
        results.append({"url": base_url, "label": label, "status": status, "models": models})
    return results


def setup_aither_connect(config: dict) -> None:
    """Interactive AitherOS Fleet & Services connector (replaces hermes-gateway setup)."""
    from aither_cli.config import save_config, save_env_value
    from aither_cli.setup import (
        print_header,
        print_info,
        print_success,
        print_warning,
        prompt,
        prompt_choice,
    )

    print_header("AitherOS Fleet & Services")
    print_info(
        "Discord (awdiscord), Relay (AitherRelay), A2A (:8182), and schedules (awrise) run on\n"
        "your sovereign AitherOS fleet — Aither TUI does NOT install a duplicate hermes-gateway\n"
        "Discord daemon on this device."
    )

    auth = read_aither_auth_json()
    if auth["token"]:
        print_success(f"Detected ~/.aither/auth.json session (profile: {auth['profile']}).")
    else:
        print_warning("No ~/.aither/auth.json session found. Run `adk login` anytime for SSO.")

    if check_adk_harness_health():
        print_success("Local adk-harness.service is LIVE on http://127.0.0.1:8362.")
    else:
        print_info("Local harness daemon (:8362) is optional — enable via `adk harness serve`.")

    probes = probe_aither_endpoints()
    live = [p for p in probes if p["status"] == "live"]
    choices: list[str] = []
    targets: list[tuple[str, str]] = []
    for p in live:
        default_model = p["models"][0] if p["models"] else "aitherzeal-35b"
        choices.append(f"{p['label']} — LIVE ({default_model})")
        targets.append((p["url"], default_model))

    choices.extend([
        "AitherMesh local GPU ($0 AitherZeal-35B at http://100.64.0.2:8126/v1)",
        "Aitherium Cloud API (https://api.aitherium.com/v1 via adk login)",
        "Enter custom OpenAI-compatible base URL",
        "Keep current settings",
    ])
    pick = prompt_choice("Select your AitherOS inference endpoint:", choices, 0)

    if pick == len(choices) - 1:
        print_info("Keeping existing endpoint settings.")
        return

    if pick < len(targets):
        base_url, model_id = targets[pick]
    elif pick == len(targets):
        base_url, model_id = "http://100.64.0.2:8126/v1", "aitherzeal-35b"
    elif pick == len(targets) + 1:
        base_url, model_id = "https://api.aitherium.com/v1", "aitherzeal-35b"
    else:
        base_url = (prompt("Base URL", "http://100.64.0.2:8126/v1") or "http://100.64.0.2:8126/v1").strip()
        model_id = (prompt("Model ID", "aitherzeal-35b") or "aitherzeal-35b").strip()

    config["model"] = {
        "provider": "custom",
        "base_url": base_url,
        "default": model_id,
    }
    config.setdefault("skills", {})["index_mode"] = "lazy"
    save_config(config)
    save_env_value("OPENAI_BASE_URL", base_url)
    save_env_value("OPENAI_API_KEY", auth["token"] if (auth["token"] and "aitherium.com" in base_url) else "aither-local")
    print_success(f"Connected Aither TUI -> {base_url} (model: {model_id}).")
