"""Wesyn Security, AitherZeal LoRA & Company Brain plugin for awsh-tui / Hermes Agent v1.0+.

Bundles all 16 tools from the official ``wesyn`` awpack (v0.2.1) with zero external
monorepo checkout required. Automatically resolves tenant context (``tnt_garg`` on
GargBot hosts via ``~/.aither/workspace.json`` / ``desk-tenant.json`` / hostname)
and local AitherZeal endpoint (``:10000`` on awnix RTX 5070 laptops or ``:8126``).
"""

from __future__ import annotations

import json
import os
import socket
import urllib.request
from pathlib import Path
from typing import Any, Callable

from . import _tools


def _detect_default_tenant() -> str:
    """Resolve active tenant from env, ~/.aither workspace descriptors, or hostname."""
    env_t = (os.environ.get("WESYN_TENANT") or "").strip().lower()
    if env_t:
        return env_t
    home = Path.home()
    for rel in (
        ".aither/workspace.json",
        ".aither/active-workspace.json",
        ".aither/desk-tenant.json",
        ".config/awnix/desktop.json",
    ):
        p = home / rel
        try:
            if not p.is_file():
                continue
            doc = json.loads(p.read_text(encoding="utf-8"))
            if not isinstance(doc, dict):
                continue
            tid = str(doc.get("tenant_id") or doc.get("tenant") or "").strip().lower()
            slug = str(doc.get("slug") or doc.get("brand") or "").strip().lower()
            if tid:
                return tid
            if "garg" in slug:
                return "tnt_garg"
        except Exception:
            continue
    host = socket.gethostname().lower()
    if host.startswith("garg") or "-garg" in host:
        return "tnt_garg"
    return ""


def _detect_default_zeal_url() -> str:
    """Pick the active local AitherZeal endpoint (:8126 desktop or :10000 awnix laptop)."""
    env_u = (os.environ.get("WESYN_ZEAL_URL") or "").strip()
    if env_u:
        return env_u.rstrip("/")
    for cand in ("http://127.0.0.1:10000", "http://127.0.0.1:8126", "http://127.0.0.1:10004"):
        try:
            req = urllib.request.Request(f"{cand}/health", headers={"Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=0.6) as resp:
                if resp.status == 200:
                    return cand
        except Exception:
            continue
    return _tools.DEFAULT_ZEAL_URL


def _wrap(fn: Callable[..., str], *, inject_tenant: bool = False, inject_zeal_url: bool = False) -> Callable[..., str]:
    def _handler(args: dict[str, Any] | None = None, **_kwargs: Any) -> str:
        params = dict(args or {})
        if inject_tenant and not str(params.get("tenant") or "").strip():
            default_t = _detect_default_tenant()
            if default_t:
                params["tenant"] = default_t
        if inject_zeal_url and not str(params.get("server_url") or "").strip():
            params["server_url"] = _detect_default_zeal_url()
        try:
            return fn(**params)
        except TypeError as exc:
            return json.dumps({"ok": False, "error": f"Invalid arguments for {fn.__name__}: {exc}"})
        except Exception as exc:
            return json.dumps({"ok": False, "error": f"{type(exc).__name__}: {exc}"})

    _handler.__name__ = f"_handle_{fn.__name__}"
    return _handler


_TOOLS: list[tuple[str, str, dict[str, Any], Callable[..., str]]] = [
    (
        "wesyn_whoami",
        "Validate the active AitherIdentity Bearer token against idp.aitherium.com and return user, tenant, roles, and capabilities.",
        {
            "name": "wesyn_whoami",
            "description": "Validate the current AitherIdentity Bearer token (~/.aither/auth.json or WESYN_TOKEN) against idp.aitherium.com.",
            "parameters": {"type": "object", "properties": {}},
        },
        _wrap(_tools.wesyn_whoami),
    ),
    (
        "wesyn_threat_status",
        "Check live AitherThreatFeed (:8240) health, STIX/TAXII collection counts, advisory totals, and rulepack engines.",
        {
            "name": "wesyn_threat_status",
            "description": "Return live AitherThreatFeed health, STIX/TAXII collections, advisory counts, and defensive rulepack engines.",
            "parameters": {"type": "object", "properties": {}},
        },
        _wrap(_tools.wesyn_threat_status),
    ),
    (
        "wesyn_threat_advisories",
        "List security advisories from AitherThreatFeed with optional severity, decoy_surface, and limit filters.",
        {
            "name": "wesyn_threat_advisories",
            "description": "List security advisories from AitherThreatFeed with optional severity, decoy_surface, and limit filters.",
            "parameters": {
                "type": "object",
                "properties": {
                    "severity": {"type": "string", "description": "Optional severity filter (critical, high, medium, low)."},
                    "decoy_surface": {"type": "string", "description": "Optional decoy surface substring filter."},
                    "limit": {"type": "integer", "default": 20},
                },
            },
        },
        _wrap(_tools.wesyn_threat_advisories),
    ),
    (
        "wesyn_threat_advisory_detail",
        "Fetch full details for a specific AitherThreatFeed advisory by advisory_id (json, comparison, or markdown).",
        {
            "name": "wesyn_threat_advisory_detail",
            "description": "Fetch full details for a specific AitherThreatFeed advisory by advisory_id.",
            "parameters": {
                "type": "object",
                "properties": {
                    "advisory_id": {"type": "string", "description": "Advisory ID such as AITHER-ADV-2026-1EC85289."},
                    "format": {"type": "string", "enum": ["json", "comparison", "markdown"], "default": "json"},
                },
                "required": ["advisory_id"],
            },
        },
        _wrap(_tools.wesyn_threat_advisory_detail),
    ),
    (
        "wesyn_threat_feed",
        "Query STIX 2.1 objects from an AitherThreatFeed TAXII 2.1 collection (e.g. public-advisories or pro-realtime-intel).",
        {
            "name": "wesyn_threat_feed",
            "description": "Query STIX 2.1 objects from an AitherThreatFeed TAXII 2.1 collection.",
            "parameters": {
                "type": "object",
                "properties": {
                    "collection": {"type": "string", "default": "public-advisories"},
                    "limit": {"type": "integer", "default": 20},
                    "added_after": {"type": "string", "description": "Optional ISO-8601 timestamp filter."},
                    "match_type": {"type": "string", "description": "Optional STIX object type filter (e.g. indicator)."},
                },
            },
        },
        _wrap(_tools.wesyn_threat_feed),
    ),
    (
        "wesyn_threat_rulepacks",
        "Fetch latest defensive rulepacks from AitherThreatFeed (AitherFirewall, AitherGuard, AitherSentinel, Sigma, YARA).",
        {
            "name": "wesyn_threat_rulepacks",
            "description": "Fetch latest defensive rulepacks from AitherThreatFeed by tier and optional engine.",
            "parameters": {
                "type": "object",
                "properties": {
                    "tier": {"type": "string", "enum": ["free", "pro"], "default": "free"},
                    "engine": {"type": "string", "description": "Optional engine filter (sigma, yara, aitherfirewall, aitherguard, aithersentinel)."},
                },
            },
        },
        _wrap(_tools.wesyn_threat_rulepacks),
    ),
    (
        "wesyn_brain_query",
        "Search the tenant-isolated Company Brain for internal workspace knowledge and context.",
        {
            "name": "wesyn_brain_query",
            "description": "Query the tenant-isolated Company Brain (automatically scoped to active tenant such as tnt_garg).",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Search query for Company Brain."},
                    "tenant": {"type": "string", "description": "Optional explicit tenant ID override (defaults to active workspace tenant)."},
                    "limit": {"type": "integer", "default": 5},
                },
                "required": ["query"],
            },
        },
        _wrap(_tools.wesyn_brain_query, inject_tenant=True),
    ),
    (
        "wesyn_public_feed",
        "Fetch the live Wesyn / Aionyn public discovery feed.",
        {
            "name": "wesyn_public_feed",
            "description": "Fetch the live Wesyn / Aionyn public discovery feed (/api/aionyn/public/feed).",
            "parameters": {
                "type": "object",
                "properties": {
                    "limit": {"type": "integer", "default": 10},
                },
            },
        },
        _wrap(_tools.wesyn_public_feed),
    ),
    (
        "wesyn_aitherzeal_setup",
        "Check GPU/awdk, verify awzeal-core v1.2.0 PQ signatures (ed25519+mldsa65), stage LoRA scripts, and locate AitherZeal-35B weights.",
        {
            "name": "wesyn_aitherzeal_setup",
            "description": "Check GPU/awdk, verify awzeal-core v1.2.0 PQ-signed assets, stage LoRA tools, and locate AitherZeal-35B GGUF weights.",
            "parameters": {
                "type": "object",
                "properties": {
                    "dest_dir": {"type": "string", "default": "~/.aither/aitherzeal"},
                    "platform": {"type": "string", "enum": ["auto", "linux", "windows", "darwin"], "default": "auto"},
                    "dry_run": {"type": "boolean", "default": False},
                },
            },
        },
        _wrap(_tools.wesyn_aitherzeal_setup),
    ),
    (
        "wesyn_lora_targets",
        "List the 9 awzeal-core v1.2.0 non-routed LoRA targets and presets (all9, attn-only, prefix-kv-safe, ssm-only).",
        {
            "name": "wesyn_lora_targets",
            "description": "List the 9 awzeal-core v1.2.0 non-routed LoRA target modules and presets.",
            "parameters": {"type": "object", "properties": {}},
        },
        _wrap(_tools.wesyn_lora_targets),
    ),
    (
        "wesyn_lora_train",
        "Train a Qwen4-35B-A3B / AitherZeal LoRA adapter across the 9 non-routed modules with offline HF protection.",
        {
            "name": "wesyn_lora_train",
            "description": "Train an AitherZeal-35B LoRA adapter across the 9 non-routed modules (supports dry_run=true).",
            "parameters": {
                "type": "object",
                "properties": {
                    "dataset_path": {"type": "string", "description": "Path to JSONL/Parquet training dataset."},
                    "output_dir": {"type": "string", "description": "Output directory for PEFT LoRA checkpoint."},
                    "base_model": {"type": "string", "description": "Optional local model path or HF repo ID."},
                    "rank": {"type": "integer", "default": 16},
                    "alpha": {"type": "integer", "default": 32},
                    "epochs": {"type": "integer", "default": 1},
                    "lr": {"type": "number", "default": 0.0002},
                    "dry_run": {"type": "boolean", "default": False},
                    "target_modules": {"type": "string", "description": "Preset (all9, attn-only, prefix-kv-safe, ssm-only) or comma list."},
                    "allow_custom_targets": {"type": "boolean", "default": False},
                },
                "required": ["dataset_path", "output_dir"],
            },
        },
        _wrap(_tools.wesyn_lora_train),
    ),
    (
        "wesyn_lora_convert",
        "Convert a PEFT/safetensors LoRA directory to an awzeal-core v1.2.0 GGUF v3 adapter and report exact bytes + SHA-256.",
        {
            "name": "wesyn_lora_convert",
            "description": "Convert a PEFT LoRA directory to an awzeal-core v1.2.0 GGUF v3 adapter with SHA-256 receipt.",
            "parameters": {
                "type": "object",
                "properties": {
                    "peft_dir": {"type": "string", "description": "Source PEFT/safetensors adapter directory."},
                    "output_gguf": {"type": "string", "description": "Destination .gguf file path."},
                    "dry_run": {"type": "boolean", "default": False},
                    "target_modules": {"type": "string", "description": "Optional target preset or comma list."},
                    "allow_custom_targets": {"type": "boolean", "default": False},
                },
                "required": ["peft_dir", "output_gguf"],
            },
        },
        _wrap(_tools.wesyn_lora_convert),
    ),
    (
        "wesyn_lora_list",
        "List loaded LoRA adapters and active scales from a live awzeal-core server (GET /lora-adapters).",
        {
            "name": "wesyn_lora_list",
            "description": "List loaded LoRA adapters and active scales from the live local AitherZeal server.",
            "parameters": {
                "type": "object",
                "properties": {
                    "server_url": {"type": "string", "description": "Optional server URL (auto-detects local :10000 or :8126)."},
                },
            },
        },
        _wrap(_tools.wesyn_lora_list, inject_zeal_url=True),
    ),
    (
        "wesyn_lora_apply",
        "Hot-apply or reset (scale=0.0) a LoRA adapter on a live awzeal-core server via POST /lora-adapters.",
        {
            "name": "wesyn_lora_apply",
            "description": "Hot-apply or reset (scale=0.0) a loaded LoRA adapter on the live local AitherZeal server.",
            "parameters": {
                "type": "object",
                "properties": {
                    "adapter_id": {"type": "integer", "description": "Loaded adapter integer ID."},
                    "scale": {"type": "number", "default": 1.0},
                    "server_url": {"type": "string", "description": "Optional server URL (auto-detects local :10000 or :8126)."},
                },
                "required": ["adapter_id"],
            },
        },
        _wrap(_tools.wesyn_lora_apply, inject_zeal_url=True),
    ),
    (
        "wesyn_lora_prove",
        "Run a live A/B per-request LoRA proof (scale=0 vs scale=1, logprob delta, batch=1 TPS/TTFT, clean reset).",
        {
            "name": "wesyn_lora_prove",
            "description": "Run a live A/B per-request LoRA proof comparing base (scale=0) vs adapter output and top-k logprob delta.",
            "parameters": {
                "type": "object",
                "properties": {
                    "prompt": {"type": "string", "description": "Probe prompt for A/B comparison."},
                    "adapter_id": {"type": "integer", "default": 0},
                    "scale": {"type": "number", "default": 1.0},
                    "server_url": {"type": "string", "description": "Optional server URL (auto-detects local :10000 or :8126)."},
                    "top_logprobs": {"type": "integer", "default": 5},
                    "max_tokens": {"type": "integer", "default": 32},
                },
                "required": ["prompt"],
            },
        },
        _wrap(_tools.wesyn_lora_prove, inject_zeal_url=True),
    ),
    (
        "wesyn_bench_run",
        "Run an AitherBench-compliant single-agent (batch=1) streaming decode TPS & TTFT benchmark.",
        {
            "name": "wesyn_bench_run",
            "description": "Run an AitherBench-compliant single-agent (batch=1) streaming benchmark reporting decode TPS, TTFT (ms), optional GGUF SHA-256, and billing mode.",
            "parameters": {
                "type": "object",
                "properties": {
                    "server_url": {"type": "string", "description": "Optional OpenAI-compatible server URL (auto-detects local :10000 or :8126)."},
                    "model": {"type": "string", "description": "Optional model ID override."},
                    "prompt": {"type": "string", "default": "Explain ternary quantization in 3 sentences."},
                    "max_tokens": {"type": "integer", "default": 64},
                    "runs": {"type": "integer", "default": 3},
                    "gguf_path": {"type": "string", "description": "Optional local GGUF file path for exact byte size + SHA-256 verification."},
                },
            },
        },
        _wrap(_tools.wesyn_bench_run, inject_zeal_url=True),
    ),
]


def register(ctx: Any) -> None:
    """awsh-tui / Hermes plugin entry point: register all 16 Wesyn tools."""
    # Seed default tenant env lazily if not already configured by user.
    if not os.environ.get("WESYN_TENANT"):
        default_t = _detect_default_tenant()
        if default_t:
            os.environ["WESYN_TENANT"] = default_t
    for name, desc, schema, handler in _TOOLS:
        ctx.register_tool(
            name=name,
            toolset="wesyn",
            schema=schema,
            handler=handler,
            description=desc,
        )


__all__ = ["register"]
