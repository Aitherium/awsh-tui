"""Agent-callable tools for Wesyn Security, AitherThreatFeed, Company Brain, and AitherIdentity."""

from __future__ import annotations

import hashlib
import importlib.metadata
import json
import os
import platform as _platform
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

DEFAULT_THREAT_URL = "http://127.0.0.1:8240"
DEFAULT_IDP_URL = "https://idp.aitherium.com/identity"
DEFAULT_AIONYN_URL = "https://aionyn.com"
DEFAULT_AIONYN_FALLBACK_URLS = (
    "https://api.aitherium.com",
    "http://127.0.0.1:3000",
)
DEFAULT_QDRANT_URL = "http://127.0.0.1:6333"
DEFAULT_ZEAL_URL = "http://127.0.0.1:8126"
DEFAULT_TIMEOUT = 10
USER_AGENT = "wesyn-pack/0.2.1"

AWZEAL_CORE_TAG = "v1.2.0"
AWZEAL_CORE_REPO = "Aitherium/awzeal-core"
AWZEAL_CORE_RELEASE_BASE = f"https://github.com/{AWZEAL_CORE_REPO}/releases/download/{AWZEAL_CORE_TAG}"
AWZEAL_CORE_RAW_BASE = f"https://raw.githubusercontent.com/{AWZEAL_CORE_REPO}/{AWZEAL_CORE_TAG}"
AITHERKVCACHE_RELEASES_URL = "https://github.com/Aitherium/aitherkvcache/releases"
MLDSA65_ROOT_PK_SHA256 = "05bccb066b21ba35c8094257c3284590ec5bfe9b93ae173a8b531ca6edf83085"

AWZEAL_V120_ASSETS: dict[str, dict[str, Any]] = {
    "libawzeal_qwen4_v2-win64-cuda12.9-sm89-sm120.dll": {
        "bytes": 6155264,
        "sha256": "bc9a3cf3a5282b3b19c828f7a5aee374038800771a0ab8a304245fb5b2e3a8d7",
    },
    "libawzeal_bonsai-win64-cpu.dll": {
        "bytes": 141442,
        "sha256": "9a3acd631a23589b91cec71a3de83bb7245e8e940761dfa726e6a9eac4244a9c",
    },
}

LORA_NON_ROUTED_TARGETS: tuple[str, ...] = (
    "attn_q",
    "attn_k",
    "attn_v",
    "attn_output",
    "ssm_qkv_gate",
    "ssm_out",
    "ffn_gate_shexp",
    "ffn_up_shexp",
    "ffn_down_shexp",
)

LORA_TARGET_PRESETS: dict[str, tuple[str, ...]] = {
    "all9": LORA_NON_ROUTED_TARGETS,
    "attn-only": ("attn_q", "attn_k", "attn_v", "attn_output"),
    "prefix-kv-safe": ("attn_output", "ffn_gate_shexp", "ffn_up_shexp", "ffn_down_shexp"),
    "ssm-only": ("ssm_qkv_gate", "ssm_out"),
}

_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")
_SAFE_TENANT_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,48}$")


def _threat_url() -> str:
    return (os.environ.get("WESYN_THREAT_URL") or DEFAULT_THREAT_URL).rstrip("/")


def _idp_url() -> str:
    return (os.environ.get("WESYN_IDP_URL") or DEFAULT_IDP_URL).rstrip("/")


def _aionyn_url() -> str:
    return (os.environ.get("WESYN_AIONYN_URL") or DEFAULT_AIONYN_URL).rstrip("/")


def _qdrant_url() -> str:
    return (os.environ.get("WESYN_QDRANT_URL") or DEFAULT_QDRANT_URL).rstrip("/")


def _auth_file_path() -> Path:
    override = os.environ.get("WESYN_AUTH_FILE")
    if override:
        return Path(override).expanduser()
    return Path.home() / ".aither" / "auth.json"


def _load_auth_context() -> dict[str, Any]:
    """Load Bearer token and profile metadata from env or ~/.aither/auth.json.

    Never returns tokens in public tool outputs; callers only use them in HTTP headers.
    """
    env_token = (os.environ.get("WESYN_TOKEN") or os.environ.get("AITHER_TOKEN") or "").strip()
    env_api_key = (os.environ.get("WESYN_API_KEY") or "").strip()

    profile_name = ""
    profile_data: dict[str, Any] = {}
    auth_path = _auth_file_path()
    file_token = ""
    if auth_path.exists():
        try:
            raw = json.loads(auth_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                profile_name = str(raw.get("active_profile") or "")
                profiles = raw.get("profiles")
                if isinstance(profiles, dict) and profile_name and isinstance(profiles.get(profile_name), dict):
                    profile_data = profiles[profile_name]
                elif isinstance(profiles, dict) and profiles:
                    first_key = next(iter(profiles))
                    if isinstance(profiles[first_key], dict):
                        profile_name = str(first_key)
                        profile_data = profiles[first_key]
                file_token = str(
                    profile_data.get("access_token")
                    or raw.get("access_token")
                    or raw.get("token")
                    or ""
                ).strip()
        except Exception:
            profile_data = {}

    token = env_token or file_token
    source = (
        "env:WESYN_TOKEN"
        if os.environ.get("WESYN_TOKEN")
        else "env:AITHER_TOKEN"
        if os.environ.get("AITHER_TOKEN")
        else (f"file:{auth_path}" if file_token else "none")
    )
    return {
        "token": token,
        "api_key": env_api_key,
        "source": source,
        "profile": profile_name,
        "profile_data": profile_data,
        "auth_file": str(auth_path),
    }


def _http_json(
    url: str,
    *,
    method: str = "GET",
    headers: dict[str, str] | None = None,
    body: dict[str, Any] | None = None,
    timeout: int = DEFAULT_TIMEOUT,
) -> tuple[int, Any, str]:
    """Perform an HTTP request expecting JSON. Returns (status_code, parsed_json_or_none, error_text)."""
    req_headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    if headers:
        req_headers.update(headers)
    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        req_headers.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=data, headers=req_headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            if not raw.strip():
                return resp.status, {}, ""
            try:
                return resp.status, json.loads(raw), ""
            except json.JSONDecodeError:
                return resp.status, None, f"Non-JSON response from {url} (HTTP {resp.status})"
    except urllib.error.HTTPError as exc:
        err_body = ""
        try:
            err_body = exc.read().decode("utf-8", errors="replace")[:300]
        except Exception:
            pass
        parsed = None
        try:
            parsed = json.loads(err_body)
        except Exception:
            pass
        return exc.code, parsed, err_body or f"HTTP {exc.code}"
    except Exception as exc:
        return 0, None, str(exc)[:240]


def _clamp_limit(limit: int, default: int = 20, maximum: int = 200) -> int:
    try:
        val = int(limit)
    except (TypeError, ValueError):
        return default
    return max(1, min(val, maximum))


def _resolve_tenant(tenant: str, auth_ctx: dict[str, Any]) -> str:
    candidate = (tenant or os.environ.get("WESYN_TENANT") or "").strip().lower()
    if not candidate:
        pdata = auth_ctx.get("profile_data") or {}
        user = pdata.get("user") if isinstance(pdata.get("user"), dict) else {}
        candidate = str(
            pdata.get("tenant_id")
            or pdata.get("tenant")
            or user.get("tenant_id")
            or user.get("tenant")
            or "tnt_aitherium"
        ).strip().lower()
    return candidate or "tnt_aitherium"


def wesyn_whoami() -> str:
    """Validate the current AitherIdentity Bearer token against idp.aitherium.com.

    Checks `~/.aither/auth.json` (or `WESYN_TOKEN` / `AITHER_TOKEN`) against
    `/oidc/userinfo` and `/auth/me`, returning email, username, tenant, roles,
    and capabilities. Fails soft with `adk login` guidance when not signed in.
    """
    auth = _load_auth_context()
    token = auth["token"]
    if not token:
        return json.dumps({
            "ok": False,
            "authenticated": False,
            "auth_source": auth["source"],
            "error": "No active AitherIdentity token found.",
            "hint": "Run `adk login` (or `wesyn login`) to authenticate, or set WESYN_TOKEN.",
        })

    base = _idp_url()
    headers = {"Authorization": f"Bearer {token}"}

    st_oid, data_oid, err_oid = _http_json(f"{base}/oidc/userinfo", headers=headers)
    st_me, data_me, err_me = _http_json(f"{base}/auth/me", headers=headers)

    merged: dict[str, Any] = {}
    endpoints_ok: list[str] = []
    if st_oid == 200 and isinstance(data_oid, dict):
        merged.update(data_oid)
        endpoints_ok.append("/oidc/userinfo")
    if st_me == 200 and isinstance(data_me, dict):
        merged.update(data_me)
        endpoints_ok.append("/auth/me")

    if not endpoints_ok:
        return json.dumps({
            "ok": False,
            "authenticated": False,
            "idp_url": base,
            "auth_source": auth["source"],
            "profile": auth["profile"],
            "oidc_userinfo_status": st_oid,
            "auth_me_status": st_me,
            "error": err_me or err_oid or "Token validation failed.",
            "hint": "Your token may be expired or invalid. Run `adk login` to refresh credentials.",
        })

    email = merged.get("email") or ""
    username = merged.get("username") or merged.get("preferred_username") or merged.get("sub") or merged.get("id") or ""
    tenant = (
        merged.get("tenant_id")
        or merged.get("tenant")
        or merged.get("org_id")
        or _resolve_tenant("", auth)
    )
    roles = merged.get("roles") if isinstance(merged.get("roles"), list) else []
    capabilities = merged.get("capabilities") or merged.get("scopes") or []
    if not isinstance(capabilities, list):
        capabilities = [str(capabilities)]

    return json.dumps({
        "ok": True,
        "authenticated": True,
        "idp_url": base,
        "verified_via": endpoints_ok,
        "auth_source": auth["source"],
        "profile": auth["profile"],
        "id": merged.get("id") or merged.get("sub") or username,
        "username": username,
        "display_name": merged.get("display_name") or merged.get("name") or username,
        "email": email,
        "tenant": tenant,
        "roles": roles,
        "account_tier": merged.get("account_tier") or merged.get("tier") or "",
        "account_type": merged.get("account_type") or merged.get("type") or "",
        "capabilities": capabilities,
    })


def wesyn_threat_status() -> str:
    """Return live AitherThreatFeed (:8240) health, STIX/TAXII collection counts,
    advisory totals, rulepack engines, and remediation catalog statistics.
    """
    base = _threat_url()
    status, data, err = _http_json(f"{base}/health")
    if status != 200 or not isinstance(data, dict):
        return json.dumps({
            "ok": False,
            "threat_url": base,
            "http_status": status,
            "error": err or f"Unexpected response from {base}/health",
            "hint": "Ensure AitherThreatFeed is running on :8240 or set WESYN_THREAT_URL.",
        })
    return json.dumps({
        "ok": data.get("status") == "healthy",
        "threat_url": base,
        "service": data.get("service", "AitherThreatFeed"),
        "version": data.get("version"),
        "status": data.get("status"),
        "stix_version": data.get("stix_version"),
        "taxii_media_type": data.get("taxii_media_type"),
        "advisory_hub": data.get("advisory_hub"),
        "collections": data.get("collections", {}),
        "advisory_count": data.get("advisory_count", 0),
        "rulepack_engines": data.get("rulepack_engines", []),
        "remediation_catalog": data.get("remediation_catalog", {}),
    })


def wesyn_threat_advisories(
    severity: str = "",
    decoy_surface: str = "",
    limit: int = 20,
) -> str:
    """List security advisories from AitherThreatFeed with optional severity,
    decoy_surface, and limit filters.
    """
    base = _threat_url()
    lim = _clamp_limit(limit, default=20, maximum=200)
    params: dict[str, str] = {"limit": str(lim)}
    if severity.strip():
        params["severity"] = severity.strip().lower()
    if decoy_surface.strip():
        params["decoy_surface"] = decoy_surface.strip()

    url = f"{base}/advisories?{urllib.parse.urlencode(params)}"
    status, data, err = _http_json(url)
    if status != 200 or not isinstance(data, dict):
        return json.dumps({
            "ok": False,
            "threat_url": base,
            "http_status": status,
            "error": err or "Failed to fetch advisories.",
            "hint": "Check AitherThreatFeed (:8240) availability or WESYN_THREAT_URL.",
        })

    items = data.get("advisories")
    if not isinstance(items, list):
        items = []

    sev_filter = severity.strip().lower()
    decoy_filter = decoy_surface.strip().lower()
    filtered = []
    for adv in items:
        if not isinstance(adv, dict):
            continue
        if sev_filter and str(adv.get("severity") or "").lower() != sev_filter:
            continue
        if decoy_filter:
            surface_val = str(adv.get("decoy_surface_id") or adv.get("decoy_surface") or "").lower()
            if decoy_filter not in surface_val:
                continue
        filtered.append(adv)
        if len(filtered) >= lim:
            break

    return json.dumps({
        "ok": True,
        "threat_url": base,
        "hub_url": data.get("hub_url", ""),
        "total_count": data.get("count", len(items)),
        "returned": len(filtered),
        "filters": {
            "severity": sev_filter,
            "decoy_surface": decoy_filter,
            "limit": lim,
        },
        "advisories": filtered,
    })


def wesyn_threat_advisory_detail(
    advisory_id: str,
    format: str = "json",
) -> str:
    """Fetch full details for a specific AitherThreatFeed advisory by `advisory_id`.

    Supports `format="json"` (default), `format="comparison"` (also fetches
    `/advisories/{advisory_id}/comparison`), and `format="markdown"` (includes a
    formatted Markdown summary).
    """
    adv_id = (advisory_id or "").strip()
    if not adv_id or not _SAFE_ID_RE.match(adv_id):
        return json.dumps({
            "ok": False,
            "error": f"Invalid advisory_id: {advisory_id!r}",
            "hint": "Provide an advisory ID such as AITHER-ADV-2026-1EC85289.",
        })

    base = _threat_url()
    fmt = (format or "json").strip().lower()
    encoded_id = urllib.parse.quote(adv_id, safe="")
    status, data, err = _http_json(f"{base}/advisories/{encoded_id}")
    if status != 200 or not isinstance(data, dict):
        return json.dumps({
            "ok": False,
            "advisory_id": adv_id,
            "http_status": status,
            "error": err or f"Advisory {adv_id} not found.",
        })

    result: dict[str, Any] = {
        "ok": True,
        "advisory_id": adv_id,
        "format": fmt,
        "advisory": data,
    }

    if fmt in ("comparison", "compare"):
        cmp_st, cmp_data, cmp_err = _http_json(f"{base}/advisories/{encoded_id}/comparison")
        if cmp_st == 200 and isinstance(cmp_data, dict):
            result["comparison"] = cmp_data
        else:
            result["comparison_error"] = cmp_err or f"HTTP {cmp_st}"
    elif fmt in ("markdown", "md"):
        lines = [
            f"# {data.get('title') or adv_id}",
            f"- **Advisory ID**: `{data.get('advisory_id', adv_id)}`",
            f"- **Severity**: `{data.get('severity', 'unknown')}`",
            f"- **Status**: `{data.get('status', 'unknown')}`",
            f"- **Published (UTC)**: `{data.get('published_utc', '')}`",
            f"- **Decoy Surface**: `{data.get('decoy_surface_id', '')}`",
        ]
        if data.get("canonical_url"):
            lines.append(f"- **URL**: {data['canonical_url']}")
        if data.get("summary"):
            lines.append("")
            lines.append(str(data["summary"]))
        result["markdown"] = "\n".join(lines)

    return json.dumps(result)


def wesyn_threat_feed(
    collection: str = "public-advisories",
    limit: int = 20,
    added_after: str = "",
    match_type: str = "",
) -> str:
    """Query STIX 2.1 objects from an AitherThreatFeed TAXII 2.1 collection.

    Defaults to `public-advisories`. Automatically forwards Bearer token or
    `WESYN_API_KEY` (`X-API-Key`) when available (required for `pro-realtime-intel`).
    """
    col = (collection or "public-advisories").strip()
    if not _SAFE_ID_RE.match(col):
        return json.dumps({"ok": False, "error": f"Invalid collection id: {collection!r}"})

    base = _threat_url()
    lim = _clamp_limit(limit, default=20, maximum=200)
    params: dict[str, str] = {"limit": str(lim)}
    if added_after.strip():
        params["added_after"] = added_after.strip()
    if match_type.strip():
        params["match[type]"] = match_type.strip()

    headers = {"Accept": "application/taxii+json;version=2.1"}
    auth = _load_auth_context()
    if auth["token"]:
        headers["Authorization"] = f"Bearer {auth['token']}"
    if auth["api_key"]:
        headers["X-API-Key"] = auth["api_key"]

    encoded_col = urllib.parse.quote(col, safe="")
    url = f"{base}/taxii2/api1/collections/{encoded_col}/objects/?{urllib.parse.urlencode(params)}"
    status, data, err = _http_json(url, headers=headers)
    if status != 200 or not isinstance(data, dict):
        hint = "Check AitherThreatFeed (:8240) availability or WESYN_THREAT_URL."
        if status in (401, 403):
            hint = (
                f"Collection '{col}' requires authorization. Run `adk login` or set "
                "WESYN_TOKEN / WESYN_API_KEY."
            )
        return json.dumps({
            "ok": False,
            "collection": col,
            "http_status": status,
            "error": err or f"TAXII query failed (HTTP {status}).",
            "hint": hint,
        })

    objs = data.get("objects")
    if not isinstance(objs, list):
        objs = []

    return json.dumps({
        "ok": True,
        "collection": col,
        "more": bool(data.get("more", False)),
        "returned": len(objs),
        "objects": objs[:lim],
    })


def wesyn_threat_rulepacks(
    tier: str = "free",
    engine: str = "",
) -> str:
    """Fetch the latest defensive rulepacks from AitherThreatFeed for engines such as
    AitherFirewall, AitherGuard, AitherSentinel, Sigma, and YARA.
    """
    base = _threat_url()
    tier_clean = (tier or "free").strip().lower()
    params = {"tier": tier_clean}
    headers: dict[str, str] = {}
    auth = _load_auth_context()
    if auth["token"]:
        headers["Authorization"] = f"Bearer {auth['token']}"
    if auth["api_key"]:
        headers["X-API-Key"] = auth["api_key"]

    url = f"{base}/rulepacks/latest?{urllib.parse.urlencode(params)}"
    status, data, err = _http_json(url, headers=headers)
    if status != 200 or not isinstance(data, dict):
        return json.dumps({
            "ok": False,
            "tier": tier_clean,
            "engine": engine,
            "http_status": status,
            "error": err or f"Failed to fetch rulepacks (HTTP {status}).",
            "hint": "Use tier='free' for public rulepacks, or sign in with `adk login` for pro.",
        })

    rulepacks = data.get("rulepacks")
    if not isinstance(rulepacks, list):
        rulepacks = []

    eng_filter = (engine or "").strip().lower()
    if eng_filter:
        rulepacks = [
            rp for rp in rulepacks
            if isinstance(rp, dict) and str(rp.get("engine") or "").lower() == eng_filter
        ]

    return json.dumps({
        "ok": True,
        "tier": data.get("tier", tier_clean),
        "release_channel": data.get("release_channel", ""),
        "published_utc": data.get("published_utc", ""),
        "available_engines": data.get("engines", []),
        "engine_filter": engine.strip(),
        "count": len(rulepacks),
        "rulepacks": rulepacks,
    })


def _query_qdrant_company_brain(
    tenant_id: str,
    query: str,
    limit: int,
) -> dict[str, Any] | None:
    """Query the live Qdrant `company_brain_<tenant>` collection via scroll + keyword match."""
    qbase = _qdrant_url()
    collection = f"company_brain_{tenant_id}"
    st_info, info, err_info = _http_json(f"{qbase}/collections/{urllib.parse.quote(collection, safe='')}", timeout=4)
    if st_info != 200 or not isinstance(info, dict):
        return None

    points_count = ((info.get("result") or {}).get("points_count")) or 0
    if points_count == 0:
        return {
            "ok": True,
            "backend": "qdrant",
            "tenant": tenant_id,
            "collection": collection,
            "points_count": 0,
            "hit_count": 0,
            "hits": [],
            "note": f"Collection '{collection}' is live in Qdrant but currently has 0 indexed points.",
        }

    st_scroll, scroll_data, _ = _http_json(
        f"{qbase}/collections/{urllib.parse.quote(collection, safe='')}/points/scroll",
        method="POST",
        body={"limit": 200, "with_payload": True, "with_vector": False},
        timeout=5,
    )
    if st_scroll != 200 or not isinstance(scroll_data, dict):
        return None

    points = ((scroll_data.get("result") or {}).get("points")) or []
    tokens = [tok for tok in re.findall(r"[a-z0-9_]+", query.lower()) if len(tok) > 1]
    scored: list[tuple[int, dict[str, Any]]] = []
    for pt in points:
        payload = pt.get("payload") if isinstance(pt, dict) else None
        if not isinstance(payload, dict):
            continue
        if payload.get("tenant_id") and str(payload.get("tenant_id")).lower() != tenant_id:
            continue
        text = str(payload.get("content") or payload.get("text") or "")
        low = text.lower()
        score = sum(1 for t in tokens if t in low) if tokens else 1
        if score > 0:
            scored.append((score, {
                "record_id": payload.get("record_id") or pt.get("id"),
                "source": payload.get("source", ""),
                "channel_name": payload.get("channel_name", ""),
                "content": text,
                "allowed_groups": payload.get("allowed_groups", []),
                "score": score,
            }))
    scored.sort(key=lambda item: item[0], reverse=True)
    hits = [item[1] for item in scored[:limit]]
    return {
        "ok": True,
        "backend": "qdrant",
        "tenant": tenant_id,
        "collection": collection,
        "points_count": points_count,
        "hit_count": len(hits),
        "hits": hits,
    }


def wesyn_brain_query(
    query: str,
    tenant: str = "",
    limit: int = 5,
) -> str:
    """Query the tenant-isolated Company Brain for internal knowledge and workspace context.

    Checks `WESYN_BRAIN_URL` (if configured), then live Qdrant `company_brain_<tenant>`
    (`WESYN_QDRANT_URL`, default `http://127.0.0.1:6333`), then local `TenantCompanyBrain`
    in-process store, failing soft with clear guidance if unreachable.
    """
    q = (query or "").strip()
    if not q:
        return json.dumps({"ok": False, "error": "Query must be non-empty."})

    auth = _load_auth_context()
    tenant_id = _resolve_tenant(tenant, auth)
    if not _SAFE_TENANT_RE.match(tenant_id):
        return json.dumps({
            "ok": False,
            "error": f"Invalid tenant id: {tenant_id!r}",
            "hint": "Tenant IDs must match ^[a-z0-9][a-z0-9_-]{1,48}$ (e.g. tnt_aitherium).",
        })

    lim = _clamp_limit(limit, default=5, maximum=50)
    collection = f"company_brain_{tenant_id}"

    # 1. Optional remote/HTTP Company Brain endpoint
    brain_url = (os.environ.get("WESYN_BRAIN_URL") or "").strip().rstrip("/")
    if brain_url:
        headers: dict[str, str] = {}
        if auth["token"]:
            headers["Authorization"] = f"Bearer {auth['token']}"
        st, data, err = _http_json(
            f"{brain_url}/query",
            method="POST",
            headers=headers,
            body={"tenant_id": tenant_id, "query": q, "limit": lim},
        )
        if st == 200 and isinstance(data, dict):
            hits = data.get("hits") if isinstance(data.get("hits"), list) else []
            return json.dumps({
                "ok": True,
                "backend": "http",
                "brain_url": brain_url,
                "tenant": tenant_id,
                "collection": data.get("collection", collection),
                "hit_count": len(hits),
                "hits": hits[:lim],
            })
        return json.dumps({
            "ok": False,
            "backend": "http",
            "brain_url": brain_url,
            "tenant": tenant_id,
            "http_status": st,
            "error": err or f"Company Brain HTTP query failed (HTTP {st}).",
        })

    # 2. Live Qdrant tenant-isolated collection (`company_brain_<tenant>`)
    qdrant_res = _query_qdrant_company_brain(tenant_id, q, lim)
    if qdrant_res is not None:
        return json.dumps(qdrant_res)

    # 3. Local TenantCompanyBrain fallback (matches core.appliance-ops)
    for root in (
        Path("/var/mnt/e/AitherOS-Fresh/AitherOS"),
        Path("/var/mnt/c/AitherOS-Fresh/AitherOS"),
    ):
        if root.exists() and str(root) not in sys.path:
            sys.path.insert(0, str(root))
    try:
        from lib.workspace.discord_company_brain import TenantCompanyBrain

        brain = TenantCompanyBrain(tenant_id, qdrant_url=_qdrant_url())
        hits = brain.query_for_principal(
            caller_tenant_id=tenant_id,
            caller_groups=["creators", "admin", "operators"],
            query=q,
            limit=lim,
        )
        return json.dumps({
            "ok": True,
            "backend": "local_tenant_brain",
            "tenant": tenant_id,
            "collection": brain.collection,
            "hit_count": len(hits),
            "hits": [
                {
                    "record_id": h.record_id,
                    "source": h.source,
                    "channel_name": h.channel_name,
                    "content": h.content,
                    "allowed_groups": list(h.allowed_groups),
                }
                for h in hits
            ],
        })
    except Exception as exc:
        return json.dumps({
            "ok": False,
            "tenant": tenant_id,
            "collection": collection,
            "error": f"Company Brain unavailable: {str(exc)[:200]}",
            "hint": "Ensure Qdrant (:6333) is running with collection "
                    f"'{collection}', or set WESYN_BRAIN_URL.",
        })


def wesyn_public_feed(limit: int = 10) -> str:
    """Fetch the live Wesyn / Aionyn public discovery feed (`/api/aionyn/public/feed`).

    Uses `WESYN_AIONYN_URL` (default `https://aionyn.com`) and falls back to
    `https://api.aitherium.com` if the primary host does not serve the JSON API.
    """
    lim = _clamp_limit(limit, default=10, maximum=100)
    primary = _aionyn_url()
    candidates = [primary]
    if not os.environ.get("WESYN_AIONYN_URL"):
        for fb in DEFAULT_AIONYN_FALLBACK_URLS:
            if fb not in candidates:
                candidates.append(fb)

    last_err = ""
    last_status = 0
    for base in candidates:
        url = f"{base}/api/aionyn/public/feed?limit={lim}"
        st, data, err = _http_json(url)
        if st == 200 and isinstance(data, dict):
            items = data.get("items") if isinstance(data.get("items"), list) else []
            return json.dumps({
                "ok": True,
                "source_url": url,
                "schema": data.get("schema", ""),
                "generated_at": data.get("generated_at", ""),
                "sources": data.get("sources", {}),
                "count": len(items[:lim]),
                "items": items[:lim],
            })
        last_status = st
        last_err = err or f"HTTP {st}"

    return json.dumps({
        "ok": False,
        "aionyn_url": primary,
        "http_status": last_status,
        "error": last_err or "Failed to fetch Wesyn/Aionyn public feed.",
        "hint": "Set WESYN_AIONYN_URL to a reachable Aionyn/AitherOS API host (e.g. https://api.aitherium.com).",
    })


# ---------------------------------------------------------------------------
# AitherZeal-35B (awzeal-core v1.2.0) Setup & Per-Request LoRA Tools
# ---------------------------------------------------------------------------


def _zeal_url(server_url: str = "") -> str:
    return (server_url or os.environ.get("WESYN_ZEAL_URL") or DEFAULT_ZEAL_URL).rstrip("/")


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _parse_semver(ver: str) -> tuple[int, int, int]:
    m = re.match(r"^\s*(\d+)\.(\d+)\.(\d+)", ver or "")
    if not m:
        return (0, 0, 0)
    return (int(m.group(1)), int(m.group(2)), int(m.group(3)))


def _probe_gpus() -> list[dict[str, Any]]:
    smi = shutil.which("nvidia-smi")
    if not smi:
        return []
    try:
        res = subprocess.run(
            [smi, "--query-gpu=name,memory.total,compute_cap", "--format=csv,noheader"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if res.returncode != 0:
            return []
        gpus: list[dict[str, Any]] = []
        for line in res.stdout.splitlines():
            parts = [p.strip() for p in line.split(",")]
            if len(parts) >= 3:
                cc = parts[2].replace(".", "")
                sm = f"sm_{cc}" if cc.isdigit() else parts[2]
                gpus.append({
                    "name": parts[0],
                    "memory_total": parts[1],
                    "compute_cap": parts[2],
                    "arch": sm,
                    "supported_sm89_sm120": sm in ("sm_89", "sm_120") or (parts[2].replace(".", "").isdigit() and int(parts[2].replace(".", "")) >= 89),
                })
        return gpus
    except Exception:
        return []


def _check_awdk_and_pq_root() -> dict[str, Any]:
    info: dict[str, Any] = {
        "awdk_version": "",
        "awdk_ok": False,
        "mldsa65_root_baked": False,
        "expected_mldsa65_pk_sha256": MLDSA65_ROOT_PK_SHA256,
    }
    try:
        ver = importlib.metadata.version("awdk")
        info["awdk_version"] = ver
        info["awdk_ok"] = _parse_semver(ver) >= (4, 1, 2)
    except Exception:
        info["awdk_version"] = ""
    try:
        import adk.licensing as lic

        keys = getattr(lic, "TRUSTED_LICENSE_MLDSA65_PUBLIC_KEYS_PEM", ()) or ()
        info["mldsa65_root_baked"] = bool(keys)
        info["mldsa65_root_count"] = len(keys)
    except Exception:
        pass
    return info


def _locate_aitherzeal_weights() -> list[str]:
    found: list[str] = []
    env_path = (os.environ.get("AITHERZEAL_MODEL_PATH") or "").strip()
    if env_path and Path(env_path).expanduser().exists():
        found.append(str(Path(env_path).expanduser()))
    search_dirs = [
        Path.home() / ".aither" / "models",
        Path("/opt/awzeal/models"),
        Path("/var/lib/aither/models"),
        Path.home() / "models",
    ]
    for d in search_dirs:
        if not d.exists() or not d.is_dir():
            continue
        try:
            for p in d.glob("*AitherZeal*.gguf"):
                sp = str(p)
                if sp not in found:
                    found.append(sp)
            for p in d.glob("*aitherzeal*.gguf"):
                sp = str(p)
                if sp not in found:
                    found.append(sp)
        except Exception:
            continue
    return found


def _locate_awzeal_tool_script(script_name: str, dest_dir: Path | None = None) -> Path | None:
    candidates: list[Path] = []
    if dest_dir is not None:
        candidates.append(dest_dir / "tools" / script_name)
    env_core = (os.environ.get("AWZEAL_CORE_DIR") or "").strip()
    if env_core:
        candidates.append(Path(env_core).expanduser() / "tools" / script_name)
    candidates.extend([
        Path.home() / ".aither" / "aitherzeal" / "tools" / script_name,
        Path("/opt/awzeal/tools") / script_name,
        Path("/var/mnt/e/AitherOS-Fresh/awzeal-core/tools") / script_name,
        Path("/var/mnt/c/AitherOS-Fresh/awzeal-core/tools") / script_name,
    ])
    for c in candidates:
        if c.exists() and c.is_file():
            return c
    return None


def _http_bytes(url: str, timeout: int = 20) -> tuple[int, bytes, str]:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read(), ""
    except urllib.error.HTTPError as exc:
        return exc.code, b"", f"HTTP {exc.code}"
    except Exception as exc:
        return 0, b"", str(exc)[:240]


def _verify_hybrid_sums_signature(sums_bytes: bytes, sig_doc: dict[str, Any]) -> dict[str, Any]:
    alg = str(sig_doc.get("alg") or "")
    out: dict[str, Any] = {
        "alg": alg,
        "alg_ok": alg == "ed25519+mldsa65",
        "has_mldsa_sig": bool(sig_doc.get("signature_mldsa")),
        "has_ed25519_sig": bool(sig_doc.get("signature_ed25519") or sig_doc.get("signature")),
        "verified_ed25519": False,
        "verified_mldsa65": False,
        "verified": False,
    }
    try:
        import adk.licensing as lic

        sig_ed = sig_doc.get("signature_ed25519") or sig_doc.get("signature") or ""
        sig_ml = sig_doc.get("signature_mldsa") or ""
        if sig_ed and hasattr(lic, "_verify_signature"):
            try:
                out["verified_ed25519"] = bool(lic._verify_signature(sums_bytes, sig_ed))
            except Exception:
                out["verified_ed25519"] = False
        if sig_ml and hasattr(lic, "_verify_mldsa65_signature"):
            try:
                out["verified_mldsa65"] = bool(lic._verify_mldsa65_signature(sums_bytes, sig_ml))
            except Exception:
                out["verified_mldsa65"] = False
        out["verified"] = bool(out["alg_ok"] and out["verified_ed25519"] and out["verified_mldsa65"])
    except Exception as exc:
        out["verify_note"] = f"awdk licensing verifier unavailable: {str(exc)[:120]}"
    return out


def wesyn_aitherzeal_setup(
    dest_dir: str = "~/.aither/aitherzeal",
    platform: str = "auto",
    dry_run: bool = False,
) -> str:
    """Check GPU/Python/awdk >= 4.1.2, verify Aitherium/awzeal-core@v1.2.0 PQ-signed
    release assets (`ed25519+mldsa65`), stage LoRA training/conversion scripts, and
    locate local or mirror `AitherZeal-35B` weights.
    """
    dest = Path(dest_dir).expanduser()
    plat = (platform or "auto").strip().lower()
    if plat == "auto":
        sys_name = _platform.system().lower()
        plat = "windows" if "win" in sys_name else ("darwin" if "darwin" in sys_name else "linux")

    gpus = _probe_gpus()
    awdk_info = _check_awdk_and_pq_root()
    local_weights = _locate_aitherzeal_weights()

    sums_url = f"{AWZEAL_CORE_RELEASE_BASE}/SHA256SUMS-windows.txt"
    sig_url = f"{AWZEAL_CORE_RELEASE_BASE}/SHA256SUMS-windows.txt.sig.json"
    train_script_url = f"{AWZEAL_CORE_RAW_BASE}/tools/train_qwen4_lora.py"
    convert_script_url = f"{AWZEAL_CORE_RAW_BASE}/tools/convert_lora_to_awzeal_gguf.py"

    existing_train = _locate_awzeal_tool_script("train_qwen4_lora.py", dest)
    existing_convert = _locate_awzeal_tool_script("convert_lora_to_awzeal_gguf.py", dest)

    result: dict[str, Any] = {
        "ok": True,
        "dry_run": bool(dry_run),
        "dest_dir": str(dest),
        "platform": plat,
        "release_tag": AWZEAL_CORE_TAG,
        "release_url": f"https://github.com/{AWZEAL_CORE_REPO}/releases/tag/{AWZEAL_CORE_TAG}",
        "environment": {
            "python": sys.version.split()[0],
            "gpus": gpus,
            "gpu_ready": any(g.get("supported_sm89_sm120") for g in gpus),
            **awdk_info,
        },
        "lora_targets": list(LORA_NON_ROUTED_TARGETS),
        "pinned_assets": AWZEAL_V120_ASSETS,
        "weights": {
            "local_found": local_weights,
            "mirror_releases": AITHERKVCACHE_RELEASES_URL,
            "recommended_model": "AitherZeal-35B-v2-PTQ1_0-MoTE.gguf",
        },
        "scripts": {
            "train_qwen4_lora.py": str(existing_train) if existing_train else train_script_url,
            "convert_lora_to_awzeal_gguf.py": str(existing_convert) if existing_convert else convert_script_url,
        },
        "pq_release_urls": {
            "sha256sums": sums_url,
            "signature": sig_url,
            "mldsa65_root_pk_sha256": MLDSA65_ROOT_PK_SHA256,
        },
    }

    if dry_run:
        result["planned_actions"] = [
            f"Create {dest}/tools and {dest}/releases/{AWZEAL_CORE_TAG}",
            f"Fetch & verify {sums_url} + {sig_url} (ed25519+mldsa65 against {MLDSA65_ROOT_PK_SHA256[:12]}...)",
            f"Stage tools/train_qwen4_lora.py and tools/convert_lora_to_awzeal_gguf.py into {dest}/tools/",
            "Verify local AitherZeal-35B GGUF weights or instruct download from Aitherium/aitherkvcache",
        ]
        return json.dumps(result)

    tools_dir = dest / "tools"
    rel_dir = dest / "releases" / AWZEAL_CORE_TAG
    tools_dir.mkdir(parents=True, exist_ok=True)
    rel_dir.mkdir(parents=True, exist_ok=True)

    # Fetch and verify SHA256SUMS + PQ signature
    st_sums, sums_bytes, err_sums = _http_bytes(sums_url)
    st_sig, sig_bytes, err_sig = _http_bytes(sig_url)
    pq_status: dict[str, Any] = {
        "sums_http": st_sums,
        "sig_http": st_sig,
    }
    if st_sums == 200 and sums_bytes:
        (rel_dir / "SHA256SUMS-windows.txt").write_bytes(sums_bytes)
    else:
        pq_status["sums_error"] = err_sums
    if st_sig == 200 and sig_bytes:
        (rel_dir / "SHA256SUMS-windows.txt.sig.json").write_bytes(sig_bytes)
        try:
            sig_doc = json.loads(sig_bytes.decode("utf-8"))
            if sums_bytes:
                pq_status["verification"] = _verify_hybrid_sums_signature(sums_bytes, sig_doc)
        except Exception as exc:
            pq_status["sig_parse_error"] = str(exc)[:160]
    else:
        pq_status["sig_error"] = err_sig
    result["pq_verification"] = pq_status

    # Stage training & conversion scripts
    staged: dict[str, str] = {}
    for fname, url, existing in (
        ("train_qwen4_lora.py", train_script_url, existing_train),
        ("convert_lora_to_awzeal_gguf.py", convert_script_url, existing_convert),
    ):
        target = tools_dir / fname
        if existing and existing.resolve() != target.resolve():
            shutil.copy2(existing, target)
            staged[fname] = str(target)
        elif not target.exists():
            st_sc, sc_bytes, err_sc = _http_bytes(url)
            if st_sc == 200 and sc_bytes:
                target.write_bytes(sc_bytes)
                staged[fname] = str(target)
            else:
                staged[fname] = f"unavailable ({err_sc or st_sc})"
        else:
            staged[fname] = str(target)
    result["staged_scripts"] = staged

    return json.dumps(result)


def _resolve_lora_targets(
    target_modules: str = "",
    allow_custom_targets: bool = False,
) -> tuple[list[str], str | None]:
    """Resolve target_modules (comma list or preset name) against the 9 non-routed targets."""
    raw = (target_modules or "").strip()
    if not raw:
        return list(LORA_NON_ROUTED_TARGETS), None
    if raw.lower() in LORA_TARGET_PRESETS:
        return list(LORA_TARGET_PRESETS[raw.lower()]), None

    parsed = [t.strip() for t in raw.split(",") if t.strip()]
    if not parsed:
        return list(LORA_NON_ROUTED_TARGETS), None

    unknown = [t for t in parsed if t not in LORA_NON_ROUTED_TARGETS]
    if unknown and not allow_custom_targets:
        return [], (
            f"Rejected non-standard / routed PTQ1_0 target(s): {', '.join(unknown)}. "
            f"Allowed awzeal-core v1.2.0 non-routed targets: {', '.join(LORA_NON_ROUTED_TARGETS)} "
            "(or presets: all9, attn-only, prefix-kv-safe, ssm-only). "
            "Pass allow_custom_targets=True / --allow-custom-targets to override explicitly."
        )
    return parsed, None


def wesyn_lora_targets() -> str:
    """List the 9 `awzeal-core v1.2.0` non-routed LoRA targets, named presets
    (`all9`, `attn-only`, `prefix-kv-safe`, `ssm-only`), and why routed `PTQ1_0`
    experts are rejected by default unless `--allow-custom-targets` is set.
    """
    return json.dumps({
        "ok": True,
        "release_tag": AWZEAL_CORE_TAG,
        "non_routed_targets": {
            "full_attention": ["attn_q", "attn_k", "attn_v", "attn_output"],
            "delta_net": ["ssm_qkv_gate", "ssm_out"],
            "shared_expert_mlp": ["ffn_gate_shexp", "ffn_up_shexp", "ffn_down_shexp"],
        },
        "all_targets": list(LORA_NON_ROUTED_TARGETS),
        "presets": {
            "all9": {
                "modules": list(LORA_TARGET_PRESETS["all9"]),
                "description": "All 9 non-routed awzeal-core v1.2.0 targets (full attention + Delta-Net + shared expert).",
            },
            "attn-only": {
                "modules": list(LORA_TARGET_PRESETS["attn-only"]),
                "description": "Full-attention Q/K/V/O projections only.",
            },
            "prefix-kv-safe": {
                "modules": list(LORA_TARGET_PRESETS["prefix-kv-safe"]),
                "description": "attn_output + shared expert MLP only, keeping K/V and Delta-Net state untouched so Prefix-KV stays shared.",
            },
            "ssm-only": {
                "modules": list(LORA_TARGET_PRESETS["ssm-only"]),
                "description": "Delta-Net recurrent state projections (ssm_qkv_gate, ssm_out) only.",
            },
        },
        "routed_expert_policy": (
            "Routed PTQ1_0 ternary experts are rejected by default because awzeal-core v1.2.0 applies "
            "pre-Hadamard LoRA deltas y += (alpha/r) * B(A*x) strictly to the 9 dense non-routed projections; "
            "pass allow_custom_targets=True (--allow-custom-targets) only for experimental custom kernels."
        ),
    })


def wesyn_lora_train(
    dataset_path: str,
    output_dir: str,
    base_model: str = "",
    rank: int = 16,
    alpha: int = 32,
    epochs: int = 1,
    lr: float = 2e-4,
    dry_run: bool = False,
    target_modules: str = "",
    allow_custom_targets: bool = False,
) -> str:
    """Train a Qwen4-35B-A3B / AitherZeal LoRA adapter using `awzeal-core`'s
    `tools/train_qwen4_lora.py` across the 9 non-routed modules (or a preset/custom
    subset via `target_modules`). Sets `HF_HUB_OFFLINE=1` when `base_model` is local.
    """
    resolved_targets, target_err = _resolve_lora_targets(target_modules, allow_custom_targets)
    if target_err:
        return json.dumps({"ok": False, "error": target_err})

    ds = Path(dataset_path).expanduser()
    out = Path(output_dir).expanduser()
    if not dry_run and not ds.exists():
        return json.dumps({
            "ok": False,
            "error": f"Dataset path not found: {ds}",
            "hint": "Provide an existing JSONL/Parquet training dataset path.",
        })

    script = _locate_awzeal_tool_script("train_qwen4_lora.py")
    script_str = str(script) if script else str(Path.home() / ".aither" / "aitherzeal" / "tools" / "train_qwen4_lora.py")

    resolved_base = (base_model or "").strip()
    local_weights = _locate_aitherzeal_weights()
    if not resolved_base and local_weights:
        resolved_base = local_weights[0]
    if not resolved_base:
        resolved_base = "Qwen/Qwen4-35B-A3B"

    offline = Path(resolved_base).expanduser().exists()
    cmd = [
        sys.executable,
        script_str,
        "--dataset", str(ds),
        "--output-dir", str(out),
        "--base-model", resolved_base,
        "--rank", str(int(rank)),
        "--alpha", str(int(alpha)),
        "--epochs", str(int(epochs)),
        "--lr", str(float(lr)),
        "--target-modules", ",".join(resolved_targets),
    ]
    if allow_custom_targets:
        cmd.append("--allow-custom-targets")

    if dry_run:
        return json.dumps({
            "ok": True,
            "dry_run": True,
            "script": script_str,
            "script_present": script is not None,
            "base_model": resolved_base,
            "hf_hub_offline": offline,
            "target_modules": resolved_targets,
            "allow_custom_targets": bool(allow_custom_targets),
            "command": cmd,
        })

    if script is None:
        return json.dumps({
            "ok": False,
            "error": "tools/train_qwen4_lora.py not found locally.",
            "hint": "Run `wesyn zeal setup` first (or set AWZEAL_CORE_DIR to your awzeal-core v1.2.0 checkout).",
            "planned_command": cmd,
        })

    out.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    if offline:
        env["HF_HUB_OFFLINE"] = "1"
    try:
        proc = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=3600)
        return json.dumps({
            "ok": proc.returncode == 0,
            "returncode": proc.returncode,
            "output_dir": str(out),
            "base_model": resolved_base,
            "hf_hub_offline": offline,
            "target_modules": resolved_targets,
            "allow_custom_targets": bool(allow_custom_targets),
            "stdout_tail": (proc.stdout or "")[-800:],
            "stderr_tail": (proc.stderr or "")[-800:],
        })
    except Exception as exc:
        return json.dumps({"ok": False, "error": str(exc)[:240], "command": cmd})


def wesyn_lora_convert(
    peft_dir: str,
    output_gguf: str,
    dry_run: bool = False,
    target_modules: str = "",
    allow_custom_targets: bool = False,
) -> str:
    """Convert a PEFT/safetensors LoRA directory to an `awzeal-core v1.2.0` GGUF v3
    adapter (`general.type=adapter`, arch `qwen4`, strict 9 non-routed target validation
    unless `allow_custom_targets=True`) and report exact byte size and SHA-256.
    """
    resolved_targets, target_err = _resolve_lora_targets(target_modules, allow_custom_targets)
    if target_err:
        return json.dumps({"ok": False, "error": target_err})

    src = Path(peft_dir).expanduser()
    dst = Path(output_gguf).expanduser()
    if not dry_run and not src.exists():
        return json.dumps({
            "ok": False,
            "error": f"PEFT directory not found: {src}",
            "hint": "Run `wesyn lora train` first or pass a valid PEFT adapter directory.",
        })

    script = _locate_awzeal_tool_script("convert_lora_to_awzeal_gguf.py")
    script_str = str(script) if script else str(Path.home() / ".aither" / "aitherzeal" / "tools" / "convert_lora_to_awzeal_gguf.py")
    cmd = [
        sys.executable,
        script_str,
        "--peft-dir", str(src),
        "--output", str(dst),
        "--arch", "qwen4",
    ]
    if target_modules.strip():
        cmd.extend(["--target-modules", ",".join(resolved_targets)])
    if allow_custom_targets:
        cmd.append("--allow-custom-targets")

    if dry_run:
        return json.dumps({
            "ok": True,
            "dry_run": True,
            "script": script_str,
            "script_present": script is not None,
            "peft_dir": str(src),
            "output_gguf": str(dst),
            "expected_arch": "qwen4",
            "expected_general_type": "adapter",
            "allowed_targets": resolved_targets,
            "allow_custom_targets": bool(allow_custom_targets),
            "command": cmd,
        })

    if script is None:
        return json.dumps({
            "ok": False,
            "error": "tools/convert_lora_to_awzeal_gguf.py not found locally.",
            "hint": "Run `wesyn zeal setup` first (or set AWZEAL_CORE_DIR to your awzeal-core v1.2.0 checkout).",
            "planned_command": cmd,
        })

    dst.parent.mkdir(parents=True, exist_ok=True)
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
        res: dict[str, Any] = {
            "ok": proc.returncode == 0 and dst.exists(),
            "returncode": proc.returncode,
            "peft_dir": str(src),
            "output_gguf": str(dst),
            "allowed_targets": resolved_targets,
            "allow_custom_targets": bool(allow_custom_targets),
            "stdout_tail": (proc.stdout or "")[-600:],
            "stderr_tail": (proc.stderr or "")[-600:],
        }
        if dst.exists():
            res["bytes"] = dst.stat().st_size
            res["sha256"] = _sha256_file(dst)
        return json.dumps(res)
    except Exception as exc:
        return json.dumps({"ok": False, "error": str(exc)[:240], "command": cmd})


def wesyn_lora_list(server_url: str = DEFAULT_ZEAL_URL) -> str:
    """List loaded LoRA adapters and active scales from a live `awzeal-core v1.2.0`
    server (`GET /lora-adapters`).
    """
    base = _zeal_url(server_url)
    st, data, err = _http_json(f"{base}/lora-adapters", timeout=6)
    if st == 200 and data is not None:
        adapters = data if isinstance(data, list) else (data.get("adapters") if isinstance(data, dict) else [])
        return json.dumps({
            "ok": True,
            "server_url": base,
            "count": len(adapters) if isinstance(adapters, list) else 0,
            "adapters": adapters,
        })

    # Fail-soft: probe /health so operator sees what engine is listening on server_url
    h_st, h_data, _ = _http_json(f"{base}/health", timeout=4)
    hint = "Start awzeal-core v1.2.0 (`awzeal_qwen4_v2_serve.py`) with `--lora` or `--lora-init-without-apply`."
    if st == 404 and h_st == 200:
        hint = (
            f"Server at {base} is healthy ({h_data.get('engine', 'unknown')} / {h_data.get('gguf', '')}) "
            "but does not expose `/lora-adapters`. Upgrade to awzeal-core v1.2.0 and launch with `--lora-init-without-apply`."
        )
    return json.dumps({
        "ok": False,
        "server_url": base,
        "http_status": st,
        "error": err or f"GET /lora-adapters failed (HTTP {st})",
        "server_health": h_data if (h_st == 200 and isinstance(h_data, dict)) else None,
        "hint": hint,
    })


def wesyn_lora_apply(
    adapter_id: int,
    scale: float = 1.0,
    server_url: str = DEFAULT_ZEAL_URL,
) -> str:
    """Hot-apply or reset (`scale=0.0`) a LoRA adapter on a live `awzeal-core v1.2.0`
    server via `POST /lora-adapters` (`[{"id": adapter_id, "scale": scale}]`).
    """
    base = _zeal_url(server_url)
    payload = [{"id": int(adapter_id), "scale": float(scale)}]
    st, data, err = _http_json(f"{base}/lora-adapters", method="POST", body=payload, timeout=8)
    if st == 200:
        return json.dumps({
            "ok": True,
            "server_url": base,
            "applied": payload[0],
            "response": data,
        })
    return json.dumps({
        "ok": False,
        "server_url": base,
        "requested": payload[0],
        "http_status": st,
        "error": err or f"POST /lora-adapters failed (HTTP {st})",
        "hint": "Ensure awzeal-core v1.2.0 is running with `--lora` / `--lora-init-without-apply` and adapter_id is loaded.",
    })


def _extract_choice_text_and_logprobs(resp: dict[str, Any]) -> tuple[str, list[dict[str, float]], int]:
    choices = resp.get("choices") or []
    if not choices or not isinstance(choices[0], dict):
        return "", [], 0
    ch = choices[0]
    text = ""
    if isinstance(ch.get("message"), dict):
        text = str(ch["message"].get("content") or "")
    else:
        text = str(ch.get("text") or "")

    token_top_maps: list[dict[str, float]] = []
    lp = ch.get("logprobs")
    if isinstance(lp, dict):
        content_lps = lp.get("content")
        if isinstance(content_lps, list):
            for entry in content_lps:
                if not isinstance(entry, dict):
                    continue
                tmap: dict[str, float] = {}
                if entry.get("token") is not None and entry.get("logprob") is not None:
                    tmap[str(entry["token"])] = float(entry["logprob"])
                for top in entry.get("top_logprobs") or []:
                    if isinstance(top, dict) and top.get("token") is not None and top.get("logprob") is not None:
                        tmap[str(top["token"])] = float(top["logprob"])
                if tmap:
                    token_top_maps.append(tmap)
        elif isinstance(lp.get("top_logprobs"), list):
            for entry in lp["top_logprobs"]:
                if isinstance(entry, dict):
                    token_top_maps.append({str(k): float(v) for k, v in entry.items()})

    usage = resp.get("usage") if isinstance(resp.get("usage"), dict) else {}
    completion_tokens = int(usage.get("completion_tokens") or len(token_top_maps) or max(1, len(text.split())))
    return text, token_top_maps, completion_tokens


def _compute_logprob_deltas(
    base_lps: list[dict[str, float]],
    adap_lps: list[dict[str, float]],
) -> tuple[float, float, int]:
    deltas: list[float] = []
    for b_map, a_map in zip(base_lps, adap_lps):
        shared = set(b_map.keys()) & set(a_map.keys())
        if shared:
            for tok in shared:
                deltas.append(abs(a_map[tok] - b_map[tok]))
        else:
            b_top = max(b_map.values()) if b_map else 0.0
            a_top = max(a_map.values()) if a_map else 0.0
            deltas.append(abs(a_top - b_top))
    if not deltas:
        return 0.0, 0.0, 0
    return max(deltas), sum(deltas) / len(deltas), len(deltas)


def wesyn_lora_prove(
    prompt: str,
    adapter_id: int = 0,
    scale: float = 1.0,
    server_url: str = DEFAULT_ZEAL_URL,
    top_logprobs: int = 5,
    max_tokens: int = 32,
) -> str:
    """Run a live A/B per-request LoRA proof on `awzeal-core v1.2.0`:
    (1) apply `scale=0.0` and capture base output + `top_logprobs`,
    (2) apply `scale=<scale>` and capture adapter output + `top_logprobs`,
    (3) reset `scale=0.0` cleanly, and return base vs adapter output, max/mean
    top-k logprob delta, single-agent `batch=1` TPS & TTFT (ms), and `proven`.
    """
    if not (prompt or "").strip():
        return json.dumps({"ok": False, "error": "Prompt must be non-empty."})

    base = _zeal_url(server_url)
    aid = int(adapter_id)
    sc = float(scale)
    top_k = _clamp_limit(top_logprobs, default=5, maximum=20)
    max_tok = _clamp_limit(max_tokens, default=32, maximum=512)

    def _run_completion() -> tuple[int, dict[str, Any] | None, str, float]:
        body = {
            "messages": [{"role": "user", "content": prompt}],
            "max_tokens": max_tok,
            "temperature": 0.0,
            "logprobs": True,
            "top_logprobs": top_k,
        }
        t0 = time.perf_counter()
        st, data, err = _http_json(f"{base}/v1/chat/completions", method="POST", body=body, timeout=60)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        if st == 404:
            comp_body = {
                "prompt": prompt,
                "max_tokens": max_tok,
                "temperature": 0.0,
                "logprobs": top_k,
            }
            t0 = time.perf_counter()
            st, data, err = _http_json(f"{base}/v1/completions", method="POST", body=comp_body, timeout=60)
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
        return st, (data if isinstance(data, dict) else None), err, elapsed_ms

    # Step 1: set scale=0.0
    st0, _, err0 = _http_json(
        f"{base}/lora-adapters",
        method="POST",
        body=[{"id": aid, "scale": 0.0}],
        timeout=8,
    )
    if st0 != 200:
        return json.dumps({
            "ok": False,
            "server_url": base,
            "stage": "reset_base_scale",
            "http_status": st0,
            "error": err0 or f"POST /lora-adapters (scale=0.0) failed (HTTP {st0})",
            "hint": "Ensure awzeal-core v1.2.0 is running on server_url with `--lora` / `--lora-init-without-apply`.",
        })

    reset_ok = False
    try:
        b_st, b_data, b_err, b_ms = _run_completion()
        if b_st != 200 or b_data is None:
            return json.dumps({
                "ok": False,
                "server_url": base,
                "stage": "base_inference",
                "http_status": b_st,
                "error": b_err or f"Base inference failed (HTTP {b_st})",
            })

        # Step 2: apply adapter scale
        st1, _, err1 = _http_json(
            f"{base}/lora-adapters",
            method="POST",
            body=[{"id": aid, "scale": sc}],
            timeout=8,
        )
        if st1 != 200:
            return json.dumps({
                "ok": False,
                "server_url": base,
                "stage": "apply_adapter_scale",
                "http_status": st1,
                "error": err1 or f"POST /lora-adapters (scale={sc}) failed (HTTP {st1})",
            })

        a_st, a_data, a_err, a_ms = _run_completion()
        if a_st != 200 or a_data is None:
            return json.dumps({
                "ok": False,
                "server_url": base,
                "stage": "adapter_inference",
                "http_status": a_st,
                "error": a_err or f"Adapter inference failed (HTTP {a_st})",
            })
    finally:
        # Step 3: always reset scale=0.0
        st_rst, _, _ = _http_json(
            f"{base}/lora-adapters",
            method="POST",
            body=[{"id": aid, "scale": 0.0}],
            timeout=8,
        )
        reset_ok = st_rst == 200

    b_text, b_lps, b_toks = _extract_choice_text_and_logprobs(b_data)
    a_text, a_lps, a_toks = _extract_choice_text_and_logprobs(a_data)
    max_delta, mean_delta, compared = _compute_logprob_deltas(b_lps, a_lps)

    b_timings = b_data.get("timings") if isinstance(b_data.get("timings"), dict) else {}
    a_timings = a_data.get("timings") if isinstance(a_data.get("timings"), dict) else {}

    b_tps = float(b_timings.get("predicted_per_second") or (b_toks / max(b_ms / 1000.0, 1e-6)))
    a_tps = float(a_timings.get("predicted_per_second") or (a_toks / max(a_ms / 1000.0, 1e-6)))
    b_ttft = float(b_timings.get("prompt_ms") or b_ms)
    a_ttft = float(a_timings.get("prompt_ms") or a_ms)

    proven = (b_text != a_text) or (max_delta > 1e-4)
    return json.dumps({
        "ok": True,
        "server_url": base,
        "adapter_id": aid,
        "scale": sc,
        "reset_scale_zero_ok": reset_ok,
        "proven": proven,
        "base_output": b_text,
        "adapter_output": a_text,
        "outputs_differ": b_text != a_text,
        "logprob_delta": {
            "compared_positions": compared,
            "max_abs_delta": round(max_delta, 6),
            "mean_abs_delta": round(mean_delta, 6),
        },
        "batch_1_metrics": {
            "base_tps": round(b_tps, 2),
            "adapter_tps": round(a_tps, 2),
            "base_ttft_ms": round(b_ttft, 2),
            "adapter_ttft_ms": round(a_ttft, 2),
            "base_total_ms": round(b_ms, 2),
            "adapter_total_ms": round(a_ms, 2),
        },
    })


def _is_self_hosted_url(url: str) -> bool:
    host = (urllib.parse.urlparse(url).hostname or "").lower()
    if host in ("127.0.0.1", "localhost", "::1", "0.0.0.0"):
        return True
    if host.startswith(("192.168.", "10.", "100.64.", "172.16.", "172.17.", "172.18.", "172.19.", "172.2", "172.30.", "172.31.")):
        return True
    return host.endswith(".local") or host.endswith(".lan")


def _stream_chat_completion(
    base_url: str,
    *,
    model: str,
    prompt: str,
    max_tokens: int,
    headers: dict[str, str],
    timeout: int = 120,
) -> dict[str, Any]:
    """Run one batch=1 streaming /v1/chat/completions request measuring TTFT (ms) and decode TPS."""
    body: dict[str, Any] = {
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": max_tokens,
        "temperature": 0.0,
        "stream": True,
    }
    if model:
        body["model"] = model

    req_headers = {
        "User-Agent": USER_AGENT,
        "Content-Type": "application/json",
        "Accept": "text/event-stream",
        **headers,
    }
    req = urllib.request.Request(
        f"{base_url}/v1/chat/completions",
        data=json.dumps(body).encode("utf-8"),
        headers=req_headers,
        method="POST",
    )

    t0 = time.perf_counter()
    first_tok_t: float | None = None
    chunks = 0
    completion_tokens = 0
    text_parts: list[str] = []
    server_tps: float | None = None
    server_ttft_ms: float | None = None

    with urllib.request.urlopen(req, timeout=timeout) as resp:
        for raw_line in resp:
            line = raw_line.decode("utf-8", errors="replace").strip()
            if not line or not line.startswith("data:"):
                continue
            payload_str = line[5:].strip()
            if payload_str == "[DONE]":
                break
            try:
                ev = json.loads(payload_str)
            except json.JSONDecodeError:
                continue
            if not isinstance(ev, dict):
                continue
            choices = ev.get("choices") or []
            if choices and isinstance(choices[0], dict):
                delta = choices[0].get("delta") or {}
                piece = delta.get("content") or delta.get("reasoning_content") or ""
                if piece:
                    if first_tok_t is None:
                        first_tok_t = time.perf_counter()
                    chunks += 1
                    text_parts.append(str(piece))
            usage = ev.get("usage")
            if isinstance(usage, dict) and usage.get("completion_tokens"):
                completion_tokens = int(usage["completion_tokens"])
            timings = ev.get("timings")
            if isinstance(timings, dict):
                if timings.get("predicted_per_second"):
                    server_tps = float(timings["predicted_per_second"])
                if timings.get("prompt_ms"):
                    server_ttft_ms = float(timings["prompt_ms"])

    t_end = time.perf_counter()
    total_ms = (t_end - t0) * 1000.0
    ttft_ms = ((first_tok_t - t0) * 1000.0) if first_tok_t is not None else total_ms
    if server_ttft_ms is not None and first_tok_t is None:
        ttft_ms = server_ttft_ms

    tok_count = completion_tokens or chunks
    decode_s = (t_end - first_tok_t) if first_tok_t is not None else (total_ms / 1000.0)
    if tok_count > 1 and decode_s > 1e-6:
        decode_tps = (tok_count - 1) / decode_s
    elif tok_count == 1 and total_ms > 0:
        decode_tps = 1.0 / (total_ms / 1000.0)
    else:
        decode_tps = 0.0
    if server_tps is not None and decode_tps <= 0.0:
        decode_tps = server_tps

    return {
        "tokens": tok_count,
        "ttft_ms": round(ttft_ms, 2),
        "total_ms": round(total_ms, 2),
        "decode_tps": round(decode_tps, 2),
        "server_tps": round(server_tps, 2) if server_tps is not None else None,
        "output_preview": "".join(text_parts)[:160],
    }


def wesyn_bench_run(
    server_url: str = DEFAULT_ZEAL_URL,
    model: str = "",
    prompt: str = "Explain ternary quantization in 3 sentences.",
    max_tokens: int = 64,
    runs: int = 3,
    gguf_path: str = "",
) -> str:
    """Run an AitherBench-compliant single-agent (`batch=1`) streaming benchmark
    measuring decode TPS and TTFT (ms), optional exact GGUF byte size + SHA-256,
    and explicit `billing: self-hosted ($0.00)` vs `hosted` labeling.
    """
    base = _zeal_url(server_url)
    n_runs = _clamp_limit(runs, default=3, maximum=20)
    max_tok = _clamp_limit(max_tokens, default=64, maximum=1024)
    billing = "self-hosted ($0.00)" if _is_self_hosted_url(base) else "hosted"

    headers: dict[str, str] = {}
    auth = _load_auth_context()
    if auth["token"] and not _is_self_hosted_url(base):
        headers["Authorization"] = f"Bearer {auth['token']}"

    # Probe /health to resolve model name if omitted
    resolved_model = (model or "").strip()
    health_info: dict[str, Any] | None = None
    h_st, h_data, _ = _http_json(f"{base}/health", timeout=4)
    if h_st == 200 and isinstance(h_data, dict):
        health_info = {
            "engine": h_data.get("engine"),
            "model": h_data.get("model"),
            "gguf": h_data.get("gguf"),
        }
        if not resolved_model:
            resolved_model = str(h_data.get("model") or h_data.get("gguf") or "")

    gguf_info: dict[str, Any] | None = None
    if (gguf_path or "").strip():
        gp = Path(gguf_path).expanduser()
        if gp.exists() and gp.is_file():
            gguf_info = {
                "path": str(gp),
                "bytes": gp.stat().st_size,
                "sha256": _sha256_file(gp),
            }
        else:
            gguf_info = {"path": str(gp), "exists": False, "error": "GGUF file not found"}

    run_results: list[dict[str, Any]] = []
    for idx in range(1, n_runs + 1):
        try:
            r = _stream_chat_completion(
                base,
                model=resolved_model,
                prompt=prompt,
                max_tokens=max_tok,
                headers=headers,
            )
            r["run"] = idx
            run_results.append(r)
        except Exception as exc:
            return json.dumps({
                "ok": False,
                "benchmark": "AitherBench",
                "batch_size": 1,
                "server_url": base,
                "billing": billing,
                "completed_runs": len(run_results),
                "error": f"Run {idx} failed: {str(exc)[:240]}",
                "hint": "Ensure an OpenAI-compatible streaming server (e.g. awzeal-core on :8126) is reachable.",
            })

    tps_vals = [float(r["decode_tps"]) for r in run_results]
    ttft_vals = [float(r["ttft_ms"]) for r in run_results]
    return json.dumps({
        "ok": True,
        "benchmark": "AitherBench",
        "batch_size": 1,
        "streaming": True,
        "billing": billing,
        "server_url": base,
        "model": resolved_model,
        "server_health": health_info,
        "gguf_artifact": gguf_info,
        "max_tokens": max_tok,
        "runs": n_runs,
        "summary": {
            "mean_decode_tps": round(sum(tps_vals) / len(tps_vals), 2),
            "max_decode_tps": round(max(tps_vals), 2),
            "mean_ttft_ms": round(sum(ttft_vals) / len(ttft_vals), 2),
            "min_ttft_ms": round(min(ttft_vals), 2),
        },
        "results": run_results,
    })
