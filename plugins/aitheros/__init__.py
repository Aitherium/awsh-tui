"""AitherOS thin-orchestrator plugin for Hermes Agent v1.0+ (stdlib-only).

Registers 5 low-token orchestration tools under toolset ``aitheros`` so Hermes can
run as a fast, $0-cloud local dispatcher driving Aither, awdk, AitherOS Fusion,
Genesis, and Aitherium without dumping 60+ raw MCP schemas into local context.
"""

from __future__ import annotations

import ast
import importlib.util
import ipaddress
import json
import os
import shutil
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

_MESH_NET = ipaddress.ip_network("100.64.0.0/10")
_USER_AGENT = "AitherOS-awsh/1.0"
_PROBE_CACHE: dict[str, tuple[float, str]] = {}
_PROBE_TTL_S = 60.0


def _read_tui_plugin_cfg() -> dict[str, Any]:
    """Read plugins.aitheros.{gateway_url,mcp_url} from active awsh-tui config.yaml (stdlib-only)."""
    homes = []
    for env_k in ("HERMES_HOME", "AITHER_TUI_HOME"):
        v = os.environ.get(env_k, "").strip()
        if v:
            homes.append(v)
    homes.extend(["~/.aither/tui", "~/.hermes"])
    for h in homes:
        cfg_p = os.path.join(os.path.expanduser(h), "config.yaml")
        if not os.path.isfile(cfg_p):
            continue
        try:
            out: dict[str, Any] = {}
            in_aitheros = False
            aitheros_indent = -1
            for raw in open(cfg_p, encoding="utf-8", errors="ignore"):
                stripped = raw.strip()
                if not stripped or stripped.startswith("#"):
                    continue
                indent = len(raw) - len(raw.lstrip(" "))
                if stripped == "aitheros:":
                    in_aitheros = True
                    aitheros_indent = indent
                    continue
                if in_aitheros:
                    if indent <= aitheros_indent:
                        break
                    if ":" in stripped:
                        k, v = stripped.split(":", 1)
                        out[k.strip()] = v.strip().strip("'\"")
            if out:
                return out
        except Exception:
            continue
    return {}


def _cloud_auth_bearer() -> str:
    for k in ("AITHER_AUTH_TOKEN", "AITHER_ACCESS_TOKEN", "AITHER_GATEWAY_TOKEN"):
        v = os.environ.get(k, "").strip()
        if v:
            return v
    try:
        p = os.path.expanduser("~/.aither/auth.json")
        if os.path.isfile(p):
            raw = json.loads(open(p, encoding="utf-8").read())
            if isinstance(raw, dict):
                for k in ("access_token", "token", "bearer", "api_key"):
                    if raw.get(k):
                        return str(raw[k]).strip()
                profs = raw.get("profiles") if isinstance(raw.get("profiles"), dict) else {}
                order = [raw.get("active_profile"), "api.aitherium.com", "local", "cloud"] + list(profs.keys())
                for pname in order:
                    pobj = profs.get(pname) if isinstance(pname, str) else None
                    if isinstance(pobj, dict):
                        for k in ("access_token", "token", "bearer", "api_key"):
                            if pobj.get(k):
                                return str(pobj[k]).strip()
    except Exception:
        pass
    return ""


def _probe_ok(url: str, timeout: float = 0.8) -> bool:
    try:
        req = urllib.request.Request(
            url,
            headers={"Accept": "application/json", "User-Agent": _USER_AGENT},
        )
        with urllib.request.urlopen(req, timeout=timeout, context=_ssl_context(url)) as resp:
            return resp.status == 200
    except Exception:
        return False


def _fleet_peer_hosts() -> list[tuple[str, str]]:
    """Return [(node_id, host), ...] from local user-enrolled ~/.aither/fleet_nodes.json (empty on non-mesh customer machines)."""
    p = os.path.expanduser("~/.aither/fleet_nodes.json")
    if not os.path.isfile(p):
        return []
    try:
        data = json.loads(open(p, encoding="utf-8").read())
        out: list[tuple[str, str]] = []
        seen: set[str] = set()
        for item in (data.get("nodes") if isinstance(data, dict) else []) or []:
            if not isinstance(item, dict):
                continue
            nid = str(item.get("id") or "").strip().lower()
            host = (urllib.parse.urlparse(str(item.get("url") or "")).hostname or "").strip()
            if host and host not in ("127.0.0.1", "localhost") and host not in seen:
                seen.add(host)
                out.append((nid, host))
        return out
    except Exception:
        return []


def _resolve_awzeal_url() -> str:
    env_u = os.environ.get("AITHER_AWZEAL_URL", "").strip()
    if env_u:
        return env_u.rstrip("/")
    now = time.monotonic()
    cached = _PROBE_CACHE.get("awzeal")
    if cached and (now - cached[0]) < _PROBE_TTL_S:
        return cached[1]
    cfg = _read_tui_plugin_cfg()
    cands: list[str] = ["http://127.0.0.1:10000", "http://127.0.0.1:8126"]
    cfg_awzeal = str(cfg.get("awzeal_url") or "").strip().rstrip("/")
    if cfg_awzeal and cfg_awzeal not in cands:
        cands.append(cfg_awzeal)
    mesh_host = os.environ.get("AITHER_MESH_ROUTER_HOST", "").strip()
    if mesh_host:
        u = f"http://{mesh_host}:8126"
        if u not in cands:
            cands.append(u)
    for nid, host in _fleet_peer_hosts():
        port = 8124 if "spark" in nid else 8126
        u = f"http://{host}:{port}"
        if u not in cands:
            cands.append(u)
    cfg_gw = str(cfg.get("gateway_url") or "").strip().rstrip("/")
    for cloud_fb in (cfg_gw, "https://gateway.aitherium.com"):
        if cloud_fb and cloud_fb not in cands:
            cands.append(cloud_fb)
    for cand in cands:
        timeout = 2.0 if cand.startswith("https://") else 0.5
        if _probe_ok(f"{cand}/health", timeout=timeout):
            _PROBE_CACHE["awzeal"] = (now, cand)
            return cand
    return cfg_gw or "https://gateway.aitherium.com"


def _resolve_router_url() -> str:
    env_u = os.environ.get("AITHER_ROUTER_URL", "").strip()
    if env_u:
        return env_u.rstrip("/")
    now = time.monotonic()
    cached = _PROBE_CACHE.get("router")
    if cached and (now - cached[0]) < _PROBE_TTL_S:
        return cached[1]
    cfg = _read_tui_plugin_cfg()
    cands: list[str] = ["https://127.0.0.1:8150"]
    cfg_router = str(cfg.get("router_url") or "").strip().rstrip("/")
    if cfg_router and cfg_router not in cands:
        cands.append(cfg_router)
    mesh_host = os.environ.get("AITHER_MESH_ROUTER_HOST", "").strip()
    if mesh_host:
        u = f"https://{mesh_host}:8150"
        if u not in cands:
            cands.append(u)
    for _nid, host in _fleet_peer_hosts():
        u = f"https://{host}:8150"
        if u not in cands:
            cands.append(u)
    cfg_gw = str(cfg.get("gateway_url") or "").strip().rstrip("/")
    for cloud_fb in (cfg_gw, "https://gateway.aitherium.com", "https://fusion.a30.services"):
        if cloud_fb and cloud_fb not in cands:
            cands.append(cloud_fb)
    for cand in cands:
        timeout = 2.0 if cand.startswith("https://") and "127.0.0.1" not in cand and not _is_mesh_host(cand) else 0.6
        if _probe_ok(f"{cand}/health", timeout=timeout):
            _PROBE_CACHE["router"] = (now, cand)
            return cand
    return cfg_gw or "https://gateway.aitherium.com"


def _is_mesh_host(url: str) -> bool:
    host = (urllib.parse.urlparse(url).hostname or "").strip().strip("[]")
    try:
        return ipaddress.ip_address(host) in _MESH_NET
    except ValueError:
        return False


def _resolve_gateway_url() -> str:
    """Resolve AitherMCPGateway URL: env override -> local :8182 -> config mcp_url -> mcp.aitherium.com -> local awnix-hub :10003."""
    env_u = os.environ.get("AITHER_GATEWAY_URL", "").strip()
    if env_u:
        return env_u.rstrip("/")
    now = time.monotonic()
    cached = _PROBE_CACHE.get("gateway")
    if cached and (now - cached[0]) < _PROBE_TTL_S:
        return cached[1]
    cfg = _read_tui_plugin_cfg()
    cfg_mcp = str(cfg.get("mcp_url") or "").strip().rstrip("/")
    cands: list[str] = ["http://127.0.0.1:8182/mcp"]
    if cfg_mcp:
        cands.append(cfg_mcp)
    for fallback in ("https://mcp.aitherium.com/mcp", "http://127.0.0.1:10003/mcp"):
        if fallback not in cands:
            cands.append(fallback)
    for cand in cands:
        health_u = cand[:-4] + "/health" if cand.endswith("/mcp") else f"{cand}/health"
        timeout = 2.0 if cand.startswith("https://") else 0.6
        if _probe_ok(health_u, timeout=timeout):
            _PROBE_CACHE["gateway"] = (now, cand)
            return cand
    return cfg_mcp or "https://mcp.aitherium.com/mcp"


def _resolve_awsh_url() -> str:
    env_u = os.environ.get("AITHER_AWSH_URL", "").strip()
    if env_u:
        return env_u.rstrip("/")
    cands = (
        ("http://127.0.0.1:8363", "http://127.0.0.1:8362")
        if os.name == "nt"
        else ("http://127.0.0.1:8362", "http://127.0.0.1:10002", "http://127.0.0.1:8363")
    )
    for cand in cands:
        try:
            req = urllib.request.Request(f"{cand}/health", headers={"Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=0.5) as resp:
                if resp.status == 200:
                    return cand
        except Exception:
            continue
    return cands[0]


_ROUTER_URL = _resolve_router_url
_AWZEAL_URL = _resolve_awzeal_url
_AWSH_URL = _resolve_awsh_url
_GATEWAY_URL = _resolve_gateway_url


def _ssl_context(url: str) -> ssl.SSLContext | None:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme != "https":
        return None
    host = (parsed.hostname or "").strip().lower().strip("[]")
    if host in ("127.0.0.1", "localhost", "::1"):
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        return ctx
    try:
        if ipaddress.ip_address(host) in _MESH_NET:
            ctx = ssl.create_default_context()
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
            return ctx
    except ValueError:
        pass
    return ssl.create_default_context()


def _http_json(
    method: str,
    url: str,
    payload: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = 30.0,
) -> dict[str, Any]:
    hdrs = {
        "Accept": "application/json, text/event-stream",
        "User-Agent": _USER_AGENT,
        "X-Priority": "critical",
        "X-Caller-Priority": "0",
    }
    if headers:
        hdrs.update(headers)
    data = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        hdrs.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method.upper())
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=_ssl_context(url)) as resp:
            raw = resp.read().decode("utf-8", errors="replace").strip()
            if not raw:
                return {"ok": True, "http_status": resp.status}
            # Support SSE-framed JSON-RPC responses from Streamable HTTP MCP
            if raw.startswith("data:") or "\ndata:" in raw:
                for line in reversed(raw.splitlines()):
                    if line.startswith("data:"):
                        body = line[5:].strip()
                        if body and body != "[DONE]":
                            return json.loads(body)
            return json.loads(raw)
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")[:500]
        return {"ok": False, "http_status": exc.code, "error": body or str(exc), "url": url}
    except Exception as exc:
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}", "url": url}


def _dumps(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False)


def _handle_fusion(args: dict[str, Any], **_kwargs: Any) -> str:
    task = str(args.get("task") or "").strip()
    if not task:
        return _dumps({"ok": False, "error": "Missing required 'task'"})
    preset = str(args.get("preset") or "sovereign").strip().lower()
    if preset not in ("sovereign", "balanced", "max"):
        preset = "sovereign"
    mode = str(args.get("mode") or "code_edit").strip().lower()
    if mode in ("research", "writing", "legal_research", "legal"):
        try:
            from plugins.research import peer_harness
            res = peer_harness.run_fusion_peer_research(
                task,
                peers=int(args.get("peers") or 4),
                legal_mode=True if mode in ("legal_research", "legal") else (False if mode == "writing" else None),
                jurisdiction=str(args.get("jurisdiction") or ""),
                date=str(args.get("date") or ""),
                preset=preset,
                writing_style=str(args.get("writing_style") or ("legal_memo" if mode in ("legal_research", "legal") else ("essay" if mode == "writing" else "report"))),
            )
            return _dumps(res)
        except Exception as exc:
            return _dumps({"ok": False, "error": f"Fusion {mode} failed: {type(exc).__name__}: {exc}"})
    payload = {
        "task": task,
        "preset": preset,
        "mode": mode,
        "workspace_dir": str(args.get("workspace_dir") or os.getcwd()),
        "budget_seconds": float(args.get("budget_seconds") or 600),
    }
    router_base = _ROUTER_URL()
    hdrs: dict[str, str] = {}
    if "fusion.a30.services" in router_base or "aitherium.com" in router_base:
        bt = _cloud_auth_bearer()
        if bt:
            hdrs["Authorization"] = f"Bearer {bt}"
    res = _http_json("POST", f"{router_base}/v1/fusion/run", payload=payload, headers=hdrs or None, timeout=180.0)
    if not res.get("ok", True) and res.get("http_status") == 500:
        # Clean fallback hint to awsh_solve when Fusion Center is unavailable
        res["fallback_hint"] = "Call aither_awsh(action='solve', prompt=...) or aither_awsh(action='spawn', harness='awdk', prompt=...)"
    return _dumps(res)


def _awsh_bearer() -> str:
    for env_k in ("AWSH_TOKEN", "AITHER_HARNESS_TOKEN", "AITHER_AWSH_TOKEN"):
        val = os.environ.get(env_k, "").strip()
        if val:
            return val
    for fname in ("harness_token", "awdesk-awcopilot-harness-token", "daemon-token"):
        p = os.path.expanduser(f"~/.aither/{fname}")
        try:
            if os.path.isfile(p):
                raw = open(p, encoding="utf-8").read().strip()
                if raw:
                    return raw
        except Exception:
            continue
    return ""


def _handle_router(args: dict[str, Any], **_kwargs: Any) -> str:
    action = str(args.get("action") or "health").strip().lower()
    base = _ROUTER_URL()
    if action == "models":
        res = _http_json("GET", f"{base}/v1/models", timeout=10.0)
        if isinstance(res.get("data"), list):
            models = []
            embeddings = []
            for m in res["data"]:
                mid = str(m.get("id") or "")
                am = m.get("aither") if isinstance(m, dict) else None
                if isinstance(am, dict):
                    if am.get("available") is False or am.get("parked") or am.get("alias_of"):
                        continue
                    if mid.startswith("or-"):
                        continue
                entry = {
                    "id": mid,
                    "owned_by": m.get("owned_by"),
                    "max_model_len": m.get("max_model_len"),
                }
                if "embed" in mid.lower() or (isinstance(am, dict) and str(am.get("role") or "").lower() == "embedding"):
                    embeddings.append(entry)
                else:
                    models.append(entry)
            return _dumps({
                "ok": True,
                "count": len(models),
                "models": models,
                "embedding_count": len(embeddings),
                "embeddings": embeddings,
            })
        return _dumps(res)
    if action == "posture":
        # Unified GPU-wide posture view: LLMs + Embeddings + Voice (Plane-1 Chatterbox) + Image/Video + TRT/3D + Leases + Render Collision Guard
        cfg = _read_tui_plugin_cfg()
        router_host = urllib.parse.urlparse(base).hostname or "127.0.0.1"
        gpu_host = router_host if router_host not in ("fusion.a30.services", "gateway.aitherium.com") else "127.0.0.1"
        plane1_base = os.environ.get("AITHER_AWZEAL_PLANE1_URL", f"http://{gpu_host}:8098").rstrip("/")
        compute_base = os.environ.get("AITHER_COMPUTE_URL", f"https://{gpu_host}:8168").rstrip("/")
        iris_base = os.environ.get("AITHER_IRIS_URL", f"https://{gpu_host}:8786").rstrip("/")
        spark_host = (os.environ.get("AITHER_SPARK_HOST", "") or str(cfg.get("spark_host") or "")).strip()
        if not spark_host:
            for nid, host in _fleet_peer_hosts():
                if "spark" in nid:
                    spark_host = host
                    break

        models_raw = _http_json("GET", f"{base}/v1/models", timeout=5.0)
        llms: list[str] = []
        embeds: list[str] = []
        if isinstance(models_raw, dict) and isinstance(models_raw.get("data"), list):
            for m in models_raw["data"]:
                mid = str(m.get("id") or "")
                am = m.get("aither") if isinstance(m, dict) else None
                if isinstance(am, dict) and (am.get("available") is False or am.get("parked") or am.get("alias_of")):
                    continue
                if mid.startswith("or-"):
                    continue
                if "embed" in mid.lower() or (isinstance(am, dict) and str(am.get("role") or "").lower() == "embedding"):
                    embeds.append(mid)
                else:
                    llms.append(mid)

        plane1 = _http_json("GET", f"{plane1_base}/v1/plane1/status", timeout=3.5)
        chatterbox = _http_json("GET", f"{plane1_base}/v1/chatterbox/status", timeout=3.5)
        compute = _http_json("GET", f"{compute_base}/gpu/lease/status", timeout=3.5)
        plane = _http_json("GET", f"{compute_base}/gpu/plane", timeout=3.5)
        iris = _http_json("GET", f"{iris_base}/status", timeout=4.0)
        spark_embed = _http_json("GET", f"http://{spark_host}:8229/health", timeout=2.0) if spark_host else {}
        spark_35b = _http_json("GET", f"http://{spark_host}:8124/health", timeout=2.0) if spark_host else {}

        posture_name = None
        units_map: dict[str, Any] = {}
        if isinstance(plane, dict) and isinstance(plane.get("state"), dict):
            posture_name = plane["state"].get("posture")
            units_map = plane["state"].get("units") if isinstance(plane["state"].get("units"), dict) else {}

        hosts = compute.get("hosts") if isinstance(compute, dict) and isinstance(compute.get("hosts"), dict) else {}
        h5090 = hosts.get("local-5090") if isinstance(hosts.get("local-5090"), dict) else {}
        hspark = hosts.get("dgx-spark") if isinstance(hosts.get("dgx-spark"), dict) else {}
        pressure = h5090.get("pressure") if isinstance(h5090.get("pressure"), dict) else {}

        guard = iris.get("gpu_guard") if isinstance(iris, dict) and isinstance(iris.get("gpu_guard"), dict) else None
        carts = plane1.get("cartridges") if isinstance(plane1, dict) and isinstance(plane1.get("cartridges"), dict) else {}
        cart_summary = {
            k: {
                "loaded": bool(v.get("loaded")),
                "plan_tier": v.get("plan_tier"),
                "vram_mib": v.get("vram_mib", 0.0),
            }
            for k, v in carts.items()
            if isinstance(v, dict) and k in ("sana", "acestep", "kimodo", "a2f", "spatial", "rerank", "guard", "stems")
        }

        by_modality: dict[str, list[dict[str, Any]]] = {
            "LLM": [
                {"name": mid, "host": "fleet-router", "live": "active"} for mid in llms
            ],
            "Embeddings": [
                {
                    "name": "aither-code-embed (awzeal-embed-cuda)",
                    "host": f"spark ({spark_host}:8229)",
                    "live": "active" if (isinstance(spark_embed, dict) and (spark_embed.get("ok") or spark_embed.get("status") == "ok")) else "unknown",
                    "vram_mib": spark_embed.get("vram_mb") if isinstance(spark_embed, dict) else None,
                },
                *[{"name": mid, "host": "fleet-router", "live": "active"} for mid in embeds],
            ],
            "Voice": [
                {
                    "name": "plane1:chatterbox-turbo",
                    "host": "rtx5090 (aither-awzeal-plane1:8098)",
                    "live": "active" if (isinstance(chatterbox, dict) and chatterbox.get("ready")) else "inactive",
                    "loaded": bool(chatterbox.get("loaded")) if isinstance(chatterbox, dict) else False,
                    "vram_mib": chatterbox.get("vram_mb", 0.0) if isinstance(chatterbox, dict) else 0.0,
                    "voices_count": chatterbox.get("voices_count") if isinstance(chatterbox, dict) else 0,
                    "synth_count": chatterbox.get("synth_count") if isinstance(chatterbox, dict) else 0,
                }
            ],
            "Image/Video": [
                {"name": "plane1:sana-sprint", "host": "rtx5090", "live": "active" if carts.get("sana", {}).get("so_present") else "inactive", "loaded": bool(carts.get("sana", {}).get("loaded")), "vram_mib": carts.get("sana", {}).get("vram_mib", 0.0)},
                {"name": "aither-comfyui", "host": "rtx5090", "live": (units_map.get("aither-comfyui") or {}).get("live", "on_demand")},
                {"name": "aither-sana", "host": "rtx5090", "live": (units_map.get("aither-sana") or {}).get("live", "on_demand")},
                {"name": "aither-ltx-video", "host": "spark", "live": (units_map.get("aither-ltx-video") or {}).get("live", "on_demand")},
            ],
            "TRT/3D": [
                {
                    "name": "aither-awzeal-plane1",
                    "host": "rtx5090 (:8098)",
                    "live": "active" if (isinstance(plane1, dict) and plane1.get("ok")) else "inactive",
                    "cartridges": plane1.get("cartridge_count") if isinstance(plane1, dict) else 0,
                    "vram_mib": plane1.get("total_vram_mib", 0.0) if isinstance(plane1, dict) else 0.0,
                    "key_cartridges": cart_summary,
                }
            ],
        }

        out: dict[str, Any] = {
            "ok": True,
            "posture": posture_name or "awzeal-fusion",
            "by_modality": by_modality,
            "rtx5090": {
                "total_mib": h5090.get("total_mb"),
                "free_mib": h5090.get("free_mb"),
                "leased_mib": h5090.get("leased_mb"),
                "active_leases": h5090.get("leases") or [],
                "host_commit_pct": pressure.get("commit_pct"),
                "host_commit_used_gb": round(float(pressure["commit_used_mb"]) / 1024.0, 1) if pressure.get("commit_used_mb") is not None else None,
                "host_commit_limit_gb": round(float(pressure["commit_limit_mb"]) / 1024.0, 1) if pressure.get("commit_limit_mb") is not None else None,
                "admitting": pressure.get("admitting"),
            },
            "dgx_spark": {
                "host": spark_host,
                "total_mib": hspark.get("total_mb"),
                "free_mib": hspark.get("free_mb"),
                "awzeal_35b_live": bool(isinstance(spark_35b, dict) and (spark_35b.get("ok") or spark_35b.get("status") == "ok")),
                "code_embed_live": bool(isinstance(spark_embed, dict) and (spark_embed.get("ok") or spark_embed.get("status") == "ok")),
                "code_embed_vram_mib": spark_embed.get("vram_mb") if isinstance(spark_embed, dict) else None,
            },
            "plane1_chatterbox": {
                k: chatterbox.get(k) for k in ("ready", "loaded", "vram_mb", "synth_count", "voices_count", "idle_unload_s")
            } if isinstance(chatterbox, dict) and chatterbox.get("ok") else None,
            "gpu_busy_unleased": bool(guard.get("gpu_busy_unleased")) if isinstance(guard, dict) else False,
            "render_guard": guard,
        }
        return _dumps(out)
    if action == "local_models":
        return _dumps(_http_json("GET", f"{_AWZEAL_URL()}/v1/models", timeout=8.0))
    if action == "policy":
        return _dumps(_http_json("GET", f"{base}/v1/fusion/policy", timeout=10.0))
    if action == "usage":
        return _dumps(_http_json("GET", f"{base}/v1/fusion/usage", timeout=10.0))
    return _dumps(_http_json("GET", f"{base}/health", timeout=8.0))


def _handle_awsh(args: dict[str, Any], **_kwargs: Any) -> str:
    action = str(args.get("action") or "health").strip().lower()
    node_arg = str(args.get("node") or "").strip()
    base = _AWSH_URL()
    tok = _awsh_bearer()
    if action in ("nodes", "sessions_all", "broadcast", "swarm_launch") or node_arg:
        try:
            from aither_cli import awdesk_bridge as _ab
            if action == "nodes":
                nodes = _ab.discover_fleet_nodes(force=True)
                return _dumps({
                    "ok": True,
                    "nodes": [
                        {"id": n.id, "label": n.label, "url": n.url, "kind": n.kind,
                         "online": n.online, "sessions": n.sessions, "harnesses": list(n.harnesses)}
                        for n in nodes
                    ],
                })
            if action == "sessions_all":
                return _dumps({"ok": True, "sessions": _ab.fetch_unified_sessions(limit=50, include_remote=True)})
            if action == "broadcast":
                text = str(args.get("prompt") or args.get("text") or "").strip()
                if not text:
                    return _dumps({"ok": False, "error": "prompt (or text) required for broadcast"})
                all_s = _ab.fetch_unified_sessions(limit=40, include_remote=True)
                live = [s for s in all_s if s.get("status") not in ("exited", "dead", "stopped", "failed")]
                sent, total, msg = _ab.broadcast_to_sessions(live, text)
                return _dumps({"ok": sent > 0, "sent": sent, "total": total, "message": msg})
            if action == "swarm_launch":
                goal = str(args.get("prompt") or args.get("goal") or "").strip()
                if not goal:
                    return _dumps({"ok": False, "error": "prompt (or goal) required for swarm_launch"})
                t_url, t_tok = base, tok
                if node_arg:
                    for n in _ab.discover_fleet_nodes():
                        if n.online and (n.id == node_arg or n.label.lower() == node_arg.lower()):
                            t_url, t_tok = n.url, n.token
                            break
                ok, msg = _ab.launch_fleet_swarm(goal, daemon_url=t_url, token=t_tok)
                return _dumps({"ok": ok, "message": msg, "target": t_url})
            if node_arg:
                for n in _ab.discover_fleet_nodes():
                    if n.online and (n.id == node_arg or n.label.lower() == node_arg.lower() or node_arg in n.url):
                        base, tok = n.url, n.token
                        break
        except Exception:
            pass
    hdrs = {"Authorization": f"Bearer {tok}"} if tok else None
    if action == "health":
        return _dumps(_http_json("GET", f"{base}/health", headers=hdrs, timeout=8.0))
    if action == "sessions":
        return _dumps(_http_json("GET", f"{base}/sessions", headers=hdrs, timeout=10.0))
    if action == "decisions":
        return _dumps(_http_json("GET", f"{base}/decisions", headers=hdrs, timeout=10.0))
    if action == "swarms":
        return _dumps(_http_json("GET", f"{base}/swarms", headers=hdrs, timeout=10.0))
    if action == "status":
        sid = str(args.get("session_id") or "").strip()
        if not sid:
            return _dumps({"ok": False, "error": "session_id required for status"})
        return _dumps(_http_json("GET", f"{base}/sessions/{urllib.parse.quote(sid, safe='')}", headers=hdrs, timeout=15.0))
    if action == "events":
        sid = str(args.get("session_id") or "").strip()
        if not sid:
            return _dumps({"ok": False, "error": "session_id required for events"})
        after = int(args.get("after") or 0)
        limit = max(1, min(200, int(args.get("limit") or 50)))
        return _dumps(_http_json("GET", f"{base}/sessions/{urllib.parse.quote(sid, safe='')}/events?after={after}&limit={limit}", headers=hdrs, timeout=15.0))
    if action == "wait":
        sid = str(args.get("session_id") or "").strip()
        if not sid:
            return _dumps({"ok": False, "error": "session_id required for wait"})
        until = urllib.parse.quote(str(args.get("until") or "idle"), safe="")
        wait_s = max(5, min(300, int(args.get("timeout") or 60)))
        return _dumps(_http_json("GET", f"{base}/sessions/{urllib.parse.quote(sid, safe='')}/wait?until={until}&timeout={wait_s}", headers=hdrs, timeout=float(wait_s + 15)))
    if action == "interrupt":
        sid = str(args.get("session_id") or "").strip()
        if not sid:
            return _dumps({"ok": False, "error": "session_id required for interrupt"})
        return _dumps(_http_json("POST", f"{base}/sessions/{urllib.parse.quote(sid, safe='')}/interrupt", payload={}, headers=hdrs, timeout=15.0))
    if action == "end":
        sid = str(args.get("session_id") or "").strip()
        if not sid:
            return _dumps({"ok": False, "error": "session_id required for end"})
        return _dumps(_http_json("DELETE", f"{base}/sessions/{urllib.parse.quote(sid, safe='')}", headers=hdrs, timeout=20.0))
    if action == "spawn":
        payload: dict[str, Any] = {
            "harness": str(args.get("harness") or "awdk"),
            "cwd": str(args.get("cwd") or os.getcwd()),
        }
        prompt_text = str(args.get("prompt") or "").strip()
        if prompt_text:
            payload["prompt"] = prompt_text
        if args.get("model_profile"):
            payload["model_profile"] = str(args["model_profile"])
        res = _http_json("POST", f"{base}/sessions", payload=payload, headers=hdrs, timeout=30.0)
        # If the daemon started the session idle at turn 0 without consuming prompt, deliver it via /input
        sid = str(res.get("session_id") or res.get("id") or "").strip() if isinstance(res, dict) else ""
        if sid and prompt_text and res.get("turns", 0) == 0 and res.get("state") in ("idle", "ready", None):
            inp = _http_json("POST", f"{base}/sessions/{urllib.parse.quote(sid, safe='')}/input", payload={"text": prompt_text}, headers=hdrs, timeout=20.0)
            res["input_delivered"] = inp
        return _dumps(res)
    if action == "send":
        sid = str(args.get("session_id") or "").strip()
        if not sid:
            return _dumps({"ok": False, "error": "session_id required for send"})
        text = str(args.get("prompt") or args.get("text") or "").strip()
        if not text:
            return _dumps({"ok": False, "error": "prompt (or text) required for send"})
        return _dumps(_http_json("POST", f"{base}/sessions/{urllib.parse.quote(sid, safe='')}/input", payload={"text": text}, headers=hdrs, timeout=30.0))
    if action == "solve":
        prompt_text = str(args.get("prompt") or "").strip()
        if not prompt_text:
            return _dumps({"ok": False, "error": "prompt required for solve"})
        wait_s = max(10, min(600, int(args.get("timeout") or 90)))
        cwd_val = str(args.get("cwd") or os.getcwd())
        harness_val = str(args.get("harness") or "awdk")
        solve_payload: dict[str, Any] = {
            "prompt": prompt_text,
            "cwd": cwd_val,
            "harness": harness_val,
            "timeout": wait_s,
        }
        if args.get("model_profile"):
            solve_payload["model_profile"] = str(args["model_profile"])
        if args.get("verify_cmd"):
            solve_payload["verify_cmd"] = str(args["verify_cmd"])
        # Try native POST /solve on :8362 first; fall back to spawning an awdk session on older daemons (404/405/501).
        direct = _http_json(
            "POST",
            f"{base}/solve",
            payload=solve_payload,
            headers=hdrs,
            timeout=float(wait_s + 15),
        )
        if isinstance(direct, dict) and direct.get("http_status") not in (404, 405, 501):
            return _dumps(direct)
        spawn_payload: dict[str, Any] = {
            "harness": harness_val,
            "cwd": cwd_val,
            "prompt": prompt_text,
        }
        if args.get("model_profile"):
            spawn_payload["model_profile"] = str(args["model_profile"])
        sp = _http_json("POST", f"{base}/sessions", payload=spawn_payload, headers=hdrs, timeout=30.0)
        sid = str(sp.get("session_id") or sp.get("id") or "").strip() if isinstance(sp, dict) else ""
        if not sid:
            return _dumps(sp)
        if sp.get("turns", 0) == 0 and sp.get("state") in ("idle", "ready", None):
            _http_json("POST", f"{base}/sessions/{urllib.parse.quote(sid, safe='')}/input", payload={"text": prompt_text}, headers=hdrs, timeout=20.0)
        wait_res = _http_json("GET", f"{base}/sessions/{urllib.parse.quote(sid, safe='')}/wait?until=idle&timeout={wait_s}", headers=hdrs, timeout=float(wait_s + 15))
        ev_res = _http_json("GET", f"{base}/sessions/{urllib.parse.quote(sid, safe='')}/events?after=0&limit=50", headers=hdrs, timeout=15.0)
        return _dumps({
            "ok": True,
            "fallback": "spawn_awdk_session",
            "session_id": sid,
            "wait": wait_res,
            "events": ev_res,
        })
    return _dumps({"ok": False, "error": f"Unknown awsh action: {action}"})


def _gateway_bearer() -> str:
    for env_k in ("AITHER_GATEWAY_TOKEN", "AITHER_API_KEY", "AITHER_LOCAL_TOKEN"):
        val = os.environ.get(env_k, "").strip()
        if val:
            return val
    for p in (os.path.expanduser("~/.aither/auth.json"), os.path.expanduser("~/.aither/gateway_token")):
        try:
            if not os.path.isfile(p):
                continue
            raw = open(p, encoding="utf-8").read().strip()
            if p.endswith(".json"):
                d = json.loads(raw)
                # Direct top-level token fields
                for k in ("access_token", "token", "gateway_token", "api_key", "bearer"):
                    if d.get(k):
                        return str(d[k]).strip()
                # Profile-scoped auth.json (version 2: profiles.{active,local,api.aitherium.com,...})
                profs = d.get("profiles") if isinstance(d.get("profiles"), dict) else {}
                order = [d.get("active_profile"), "local", "api.aitherium.com", "cloud"] + list(profs.keys())
                for pname in order:
                    pobj = profs.get(pname) if isinstance(pname, str) else None
                    if isinstance(pobj, dict):
                        for k in ("access_token", "token", "gateway_token", "api_key", "bearer"):
                            if pobj.get(k):
                                return str(pobj[k]).strip()
            elif raw:
                return raw
        except Exception:
            continue
    return ""


def _mcp_rpc(url: str, method: str, params: dict[str, Any], headers: dict[str, str] | None = None, timeout: float = 30.0) -> dict[str, Any]:
    """Streamable HTTP MCP JSON-RPC 2.0 call with automatic initialize -> Mcp-Session-Id handshake."""
    base_hdrs = {
        "Accept": "application/json, text/event-stream",
        "Content-Type": "application/json",
        "User-Agent": _USER_AGENT,
    }
    if headers:
        base_hdrs.update(headers)
    init_body = json.dumps({
        "jsonrpc": "2.0",
        "id": 0,
        "method": "initialize",
        "params": {
            "protocolVersion": "2025-03-26",
            "capabilities": {},
            "clientInfo": {"name": "hermes-aitheros", "version": "1.0.0"},
        },
    }).encode("utf-8")
    sess_id = ""
    try:
        req = urllib.request.Request(url, data=init_body, headers=base_hdrs, method="POST")
        with urllib.request.urlopen(req, timeout=min(10.0, timeout), context=_ssl_context(url)) as resp:
            sess_id = resp.headers.get("mcp-session-id") or resp.headers.get("Mcp-Session-Id") or ""
            resp.read()
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")[:500]
        return {"ok": False, "http_status": exc.code, "error": body or str(exc), "url": url}
    except Exception as exc:
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}", "url": url}

    call_hdrs = dict(base_hdrs)
    if sess_id:
        call_hdrs["Mcp-Session-Id"] = sess_id
    return _http_json("POST", url, payload={"jsonrpc": "2.0", "id": 1, "method": method, "params": params}, headers=call_hdrs, timeout=timeout)


def _gateway_headers(url: str) -> dict[str, str]:
    hdrs: dict[str, str] = {"User-Agent": _USER_AGENT}
    if ":10003" in url:
        hub_p = os.path.expanduser("~/.aither/aw-hub/token")
        try:
            if os.path.isfile(hub_p):
                ht = open(hub_p, encoding="utf-8").read().strip()
                if ht:
                    hdrs["X-Aw-Hub-Token"] = ht
                    return hdrs
        except Exception:
            pass
    tok = _gateway_bearer()
    if tok:
        hdrs["Authorization"] = f"Bearer {tok}"
    return hdrs


def _handle_gateway(args: dict[str, Any], **_kwargs: Any) -> str:
    action = str(args.get("action") or "find").strip().lower()
    url = _GATEWAY_URL()
    hdrs = _gateway_headers(url)
    if action == "health":
        health_url = url[:-4] + "/health" if url.endswith("/mcp") else f"{url}/health"
        res = _http_json("GET", health_url, headers=hdrs, timeout=8.0)
        if isinstance(res, dict):
            res.setdefault("resolved_url", url)
        return _dumps(res)
    if action == "find":
        query = str(args.get("query") or "").strip().lower()
        limit = max(1, min(25, int(args.get("limit") or 12)))
        rpc = _mcp_rpc(url, "tools/list", {}, headers=hdrs, timeout=15.0)
        tools = ((rpc.get("result") or {}).get("tools") or []) if isinstance(rpc, dict) else []
        if not tools and rpc.get("ok") is False:
            return _dumps(rpc)
        tokens = [tok for tok in query.replace("_", " ").replace("-", " ").split() if tok]
        scored: list[tuple[int, dict[str, Any]]] = []
        for t in tools:
            name = str(t.get("name") or "")
            desc = str(t.get("description") or "")
            nl, dl = name.lower(), desc.lower()
            if not tokens:
                score = 1
            else:
                score = 0
                if query in nl:
                    score += 10
                elif query in dl:
                    score += 5
                for tok in tokens:
                    if tok in nl:
                        score += 3
                    elif tok in dl:
                        score += 1
            if score > 0:
                schema = t.get("inputSchema") if isinstance(t.get("inputSchema"), dict) else {}
                props = schema.get("properties") if isinstance(schema.get("properties"), dict) else {}
                req_fields = schema.get("required") if isinstance(schema.get("required"), list) else []
                entry: dict[str, Any] = {"name": name, "description": desc[:140]}
                if props:
                    entry["params"] = list(props.keys())[:10]
                if req_fields:
                    entry["required"] = req_fields[:8]
                scored.append((score, entry))
        scored.sort(key=lambda item: (-item[0], item[1]["name"]))
        matched = [item[1] for item in scored[:limit]]
        return _dumps({"ok": True, "query": query, "total_tools": len(tools), "matches": matched})
    if action == "call":
        tool_name = str(args.get("tool") or "").strip()
        if not tool_name:
            return _dumps({"ok": False, "error": "Missing required 'tool' for gateway call"})
        tool_args = args.get("arguments") if isinstance(args.get("arguments"), dict) else {}
        rpc = _mcp_rpc(url, "tools/call", {"name": tool_name, "arguments": tool_args}, headers=hdrs, timeout=60.0)
        return _dumps(rpc)
    return _dumps({"ok": False, "error": f"Unknown gateway action: {action}"})


def _handle_ask(args: dict[str, Any], **_kwargs: Any) -> str:
    agent = str(args.get("agent") or "aither").strip().lower()
    prompt = str(args.get("prompt") or "").strip()
    if not prompt:
        return _dumps({"ok": False, "error": "Missing required 'prompt'"})
    # Route through local $0 awzeal-d (:8126) with specialist persona framing
    personas = {
        "aither": "You are Aither, Prime Spirit & Executive Orchestrator of AitherOS. Be sharp, direct, concise, and factual.",
        "demi": "You are Demiurge, Code Architect of AitherOS. Give exact code, paths, and verification commands.",
        "atlas": "You are Atlas, Systems Planner of AitherOS. Return a concise ordered execution plan.",
        "lyra": "You are Lyra, Research Lead of AitherOS. Synthesize strictly grounded technical analysis.",
        "genesis": "You are GenesisAgent, Infrastructure Architect of AitherOS. Focus on services, containers, and live verification.",
    }
    sys_prompt = personas.get(agent, personas["aither"])
    payload = {
        "model": str(args.get("model") or "aitherzeal-35b"),
        "messages": [
            {"role": "system", "content": sys_prompt},
            {"role": "user", "content": prompt},
        ],
        "max_tokens": min(1024, max(64, int(args.get("max_tokens") or 384))),
        "temperature": 0.2,
        "priority": "interactive",
        "chat_template_kwargs": {"enable_thinking": False},
    }
    awzeal_base = _AWZEAL_URL()
    ask_hdrs: dict[str, str] | None = None
    if awzeal_base.startswith("https://") and not any(h in awzeal_base for h in ("127.0.0.1", "localhost")):
        bt = _cloud_auth_bearer()
        if bt:
            ask_hdrs = {"Authorization": f"Bearer {bt}"}
    res = _http_json("POST", f"{awzeal_base}/v1/chat/completions", payload=payload, headers=ask_hdrs, timeout=45.0)
    if isinstance(res, dict) and res.get("choices"):
        msg = (res["choices"][0].get("message") or {})
        return _dumps({
            "ok": True,
            "agent": agent,
            "model": res.get("model", payload["model"]),
            "reply": str(msg.get("content") or "").strip(),
            "usage": res.get("usage") or {},
        })
    return _dumps(res)


def _aw_cli_exec(
    binary: str,
    argv: list[str],
    *,
    cwd: str | None = None,
    timeout: float = 30.0,
    module_fallback: str | None = None,
) -> dict[str, Any]:
    """Execute a native ``aw*`` CLI (no shell) and return structured JSON output."""
    exe = shutil.which(binary)
    cmd: list[str]
    if exe:
        cmd = [exe, *argv]
    elif module_fallback and importlib.util.find_spec(module_fallback.split(".")[0]) is not None:
        cmd = [sys.executable, "-m", module_fallback, *argv]
    else:
        return {
            "ok": False,
            "tool": binary,
            "error": f"{binary!r} CLI is not installed on PATH",
            "hint": f"Install {binary} or ensure it is on PATH.",
        }
    try:
        proc = subprocess.run(
            cmd,
            cwd=cwd or None,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=max(2.0, min(180.0, float(timeout))),
            check=False,
        )
    except subprocess.TimeoutExpired:
        return {"ok": False, "tool": binary, "error": f"{binary} timed out after {timeout}s", "exit_code": 124}
    except OSError as exc:
        return {"ok": False, "tool": binary, "error": f"{type(exc).__name__}: {exc}"}

    stdout = (proc.stdout or "").strip()
    stderr = (proc.stderr or "").strip()
    parsed: Any = None
    if stdout and stdout[0] in "{[":
        try:
            parsed = json.loads(stdout)
        except ValueError:
            parsed = None
    out: dict[str, Any] = {
        "ok": proc.returncode == 0,
        "tool": binary,
        "exit_code": proc.returncode,
    }
    if parsed is not None:
        out["data"] = parsed
    elif stdout:
        out["stdout"] = stdout[:12000]
    if stderr:
        out["stderr"] = stderr[:4000]
    return out


def _diagnose_paths_inproc(paths: list[str], cwd: str) -> dict[str, Any]:
    """Fast zero-subprocess syntax/AST/symbol diagnostics for one or more file paths."""
    try:
        from tools.file_operations_lint import diagnose_file_inproc
    except Exception:
        diagnose_file_inproc = None

    results: list[dict[str, Any]] = []
    all_ok = True
    for raw in paths:
        full = raw if os.path.isabs(raw) else os.path.join(cwd, raw)
        if diagnose_file_inproc is not None:
            item = diagnose_file_inproc(full)
        else:
            # Minimal stdlib fallback when running standalone without tools package
            try:
                src = open(full, "r", encoding="utf-8", errors="surrogateescape").read()
                if full.endswith(".py"):
                    ast.parse(src.encode("utf-8", "surrogateescape"), filename=full)
                elif full.endswith(".json"):
                    json.loads(src)
                item = {"ok": True, "path": full}
            except Exception as exc:
                item = {"ok": False, "path": full, "error": f"{type(exc).__name__}: {exc}"}
        if not item.get("ok", True):
            all_ok = False
        results.append(item)
    return {"ok": all_ok, "tool": "awgraph", "action": "diagnose", "files": results}


def _handle_aw(args: dict[str, Any], **_kwargs: Any) -> str:
    """Unified low-token bridge to the native AitherOS ``aw*`` toolchain."""
    tool = str(args.get("tool") or "").strip().lower()
    action = str(args.get("action") or "").strip().lower()
    target = str(args.get("target") or "").strip()
    raw_paths = args.get("paths")
    paths = [str(p).strip() for p in raw_paths if str(p).strip()] if isinstance(raw_paths, list) else []
    extra = args.get("args") if isinstance(args.get("args"), dict) else {}
    cwd = str(extra.get("cwd") or args.get("cwd") or os.getcwd())
    timeout = float(extra.get("timeout") or 30.0)

    if tool == "awgraph":
        act = action or "query"
        if act == "diagnose":
            diag_paths = list(paths)
            if target and target not in diag_paths:
                diag_paths.insert(0, target)
            if not diag_paths:
                return _dumps({"ok": False, "error": "Provide 'target' or 'paths' for awgraph diagnose"})
            return _dumps(_diagnose_paths_inproc(diag_paths, cwd))
        if act == "query":
            if not target:
                return _dumps({"ok": False, "error": "Provide 'target' query text for awgraph query"})
            argv = ["query", target, "--json", "--path", cwd]
            if extra.get("k") is not None:
                argv.extend(["-k", str(int(extra["k"]))])
            if extra.get("hints"):
                argv.extend(["--hints", str(extra["hints"])])
            if extra.get("local"):
                argv.append("--local")
            return _dumps(_aw_cli_exec("awgraph", argv, cwd=cwd, timeout=timeout, module_fallback="awgraph.cli"))
        if act in ("callers", "calls"):
            if not target:
                return _dumps({"ok": False, "error": f"Provide 'target' symbol name for awgraph {act}"})
            return _dumps(_aw_cli_exec("awgraph", [act, target, "--json", "--path", cwd], cwd=cwd, timeout=timeout, module_fallback="awgraph.cli"))
        if act == "stats":
            return _dumps(_aw_cli_exec("awgraph", ["stats", "--json", "--path", cwd], cwd=cwd, timeout=timeout, module_fallback="awgraph.cli"))
        if act == "index":
            return _dumps(_aw_cli_exec("awgraph", ["index", "--path", cwd], cwd=cwd, timeout=max(timeout, 60.0), module_fallback="awgraph.cli"))
        return _dumps({"ok": False, "error": f"Unknown awgraph action: {act}"})

    if tool == "awgit":
        act = action or "state"
        if act in ("state", "status", "lease-check", "oplog"):
            return _dumps(_aw_cli_exec("awgit", [act], cwd=cwd, timeout=timeout, module_fallback="awgit.cli"))
        if act in ("lease", "lease-acquire", "lease-release", "lease-list"):
            if act == "lease-list" or (act == "lease" and not paths and not target):
                return _dumps(_aw_cli_exec("awgit", ["lease", "list"], cwd=cwd, timeout=timeout, module_fallback="awgit.cli"))
            sub = "release" if act == "lease-release" else str(extra.get("subaction") or "acquire")
            lease_targets = list(paths) + ([target] if target and target not in paths else [])
            if sub in ("acquire", "release", "heartbeat") and not lease_targets:
                return _dumps({"ok": False, "error": f"Provide 'paths' for awgit lease {sub}"})
            return _dumps(_aw_cli_exec("awgit", ["lease", sub, *lease_targets], cwd=cwd, timeout=timeout, module_fallback="awgit.cli"))
        if act == "blob-commit":
            commit_paths = list(paths)
            if not commit_paths:
                return _dumps({"ok": False, "error": "Provide non-empty 'paths' for awgit blob-commit"})
            msg = str(extra.get("message") or target or "").strip()
            if not msg:
                return _dumps({"ok": False, "error": "Provide commit message in 'target' or args.message"})
            argv = ["blob-commit", "-m", msg]
            if extra.get("base"):
                argv.extend(["--base", str(extra["base"])])
            if extra.get("branch"):
                argv.extend(["--branch", str(extra["branch"])])
            if extra.get("advance"):
                argv.append("--advance")
            if extra.get("advance_retries") is not None:
                argv.extend(["--advance-retries", str(int(extra["advance_retries"]))])
            if extra.get("push"):
                argv.append("--push")
            argv.extend(commit_paths)
            return _dumps(_aw_cli_exec("awgit", argv, cwd=cwd, timeout=max(timeout, 60.0), module_fallback="awgit.cli"))
        if act == "diff":
            argv = ["diff"] + ([target] if target else []) + paths
            return _dumps(_aw_cli_exec("awgit", argv, cwd=cwd, timeout=timeout, module_fallback="awgit.cli"))
        return _dumps({"ok": False, "error": f"Unknown awgit action: {act}"})

    if tool == "awflow":
        act = action or "status"
        if act == "self-test":
            return _dumps(_aw_cli_exec("awflow", ["--self-test"], cwd=cwd, timeout=timeout, module_fallback="awflow"))
        if act == "status":
            spec = importlib.util.find_spec("awflow")
            journal_dir = os.path.expanduser(str(extra.get("journal_dir") or "~/.aither/awflow"))
            journals: list[str] = []
            if os.path.isdir(journal_dir):
                try:
                    journals = sorted(os.listdir(journal_dir))[-20:]
                except OSError:
                    journals = []
            return _dumps({
                "ok": spec is not None or shutil.which("awflow") is not None,
                "tool": "awflow",
                "installed": spec is not None or shutil.which("awflow") is not None,
                "cli": shutil.which("awflow") or "",
                "journal_dir": journal_dir,
                "recent_journals": journals,
            })
        if act == "run":
            if not target:
                return _dumps({"ok": False, "error": "Provide workflow script path in 'target' for awflow run"})
            script = target if os.path.isabs(target) else os.path.join(cwd, target)
            if not os.path.isfile(script):
                return _dumps({"ok": False, "error": f"Workflow script not found: {script}"})
            run_args = [str(a) for a in (extra.get("argv") or [])] if isinstance(extra.get("argv"), list) else []
            return _dumps(_aw_cli_exec(sys.executable, [script, *run_args], cwd=cwd, timeout=max(timeout, 120.0)))
        return _dumps({"ok": False, "error": f"Unknown awflow action: {act}"})

    if tool == "awgov":
        act = action or "check"
        if act == "self-test":
            return _dumps(_aw_cli_exec("awgov", ["--self-test"], cwd=cwd, timeout=timeout, module_fallback="awgov"))
        if act == "proposals":
            return _dumps(_aw_cli_exec("awgov", ["proposals"], cwd=cwd, timeout=timeout, module_fallback="awgov"))
        if act in ("check", "status"):
            argv = ["check"]
            tool_name = str(extra.get("tool_name") or target or "").strip()
            if tool_name:
                argv.append(tool_name)
            if isinstance(extra.get("tool_input"), dict):
                argv.extend(["--input", json.dumps(extra["tool_input"])])
            res = _aw_cli_exec("awgov", argv, cwd=cwd, timeout=timeout, module_fallback="awgov")
            if not res.get("ok") and "not installed" in str(res.get("error") or ""):
                res["action"] = act
            return _dumps(res)
        return _dumps({"ok": False, "error": f"Unknown awgov action: {act}"})

    if tool == "awwall":
        act = action or "check"
        policy_prefix = ["--policy-file", str(extra["policy_file"])] if extra.get("policy_file") else []
        if act in ("check", "explain"):
            if not target:
                return _dumps({"ok": False, "error": f"Provide host/URL in 'target' for awwall {act}"})
            return _dumps(_aw_cli_exec("awwall", [*policy_prefix, act, target], cwd=cwd, timeout=timeout, module_fallback="awwall.cli"))
        if act == "list":
            return _dumps(_aw_cli_exec("awwall", [*policy_prefix, "list"], cwd=cwd, timeout=timeout, module_fallback="awwall.cli"))
        if act == "emit":
            fmt = str(extra.get("format") or target or "json").strip()
            return _dumps(_aw_cli_exec("awwall", [*policy_prefix, "emit", fmt], cwd=cwd, timeout=timeout, module_fallback="awwall.cli"))
        return _dumps({"ok": False, "error": f"Unknown awwall action: {act}"})

    if tool == "awtoll":
        act = action or "scan"
        if act == "report":
            act = "scan"
        if act not in ("scan", "repeats", "check", "trend"):
            return _dumps({"ok": False, "error": f"Unknown awtoll action: {act}"})
        argv = [act]
        if target:
            argv.append(target)
        return _dumps(_aw_cli_exec("awtoll", argv, cwd=cwd, timeout=timeout, module_fallback="awtoll.cli"))

    if tool == "awrun":
        act = action or "queue"
        if act in ("queue", "ps", "capacity"):
            return _dumps(_aw_cli_exec("awrun", [act], cwd=cwd, timeout=timeout, module_fallback="awrun.cli"))
        if act in ("status", "cancel"):
            if not target:
                if act == "status":
                    return _dumps(_aw_cli_exec("awrun", ["queue"], cwd=cwd, timeout=timeout, module_fallback="awrun.cli"))
                return _dumps({"ok": False, "error": "Provide run_id in 'target' for awrun cancel"})
            return _dumps(_aw_cli_exec("awrun", [act, target], cwd=cwd, timeout=timeout, module_fallback="awrun.cli"))
        if act == "submit":
            kind = str(extra.get("kind") or "agent").strip()
            argv = ["submit", "--json", "--kind", kind]
            task_str = str(extra.get("task") or target or "").strip()
            if task_str:
                argv.extend(["--task", task_str])
            if extra.get("priority") is not None:
                argv.extend(["--priority", str(extra["priority"])])
            if paths:
                argv.extend(["--paths", *paths])
            return _dumps(_aw_cli_exec("awrun", argv, cwd=cwd, timeout=timeout, module_fallback="awrun.cli"))
        return _dumps({"ok": False, "error": f"Unknown awrun action: {act}"})

    if tool == "awseal":
        act = action or "verify"
        if act == "pubkey":
            return _dumps(_aw_cli_exec("awseal", ["pubkey"], cwd=cwd, timeout=timeout, module_fallback="awseal.cli"))
        if act == "verify":
            verify_target = target or cwd
            argv = ["verify", verify_target]
            if extra.get("key"):
                argv.extend(["--key", str(extra["key"])])
            return _dumps(_aw_cli_exec("awseal", argv, cwd=cwd, timeout=timeout, module_fallback="awseal.cli"))
        if act == "sign":
            sign_target = target or cwd
            argv = ["sign", sign_target]
            if extra.get("subject"):
                argv.extend(["--subject", str(extra["subject"])])
            return _dumps(_aw_cli_exec("awseal", argv, cwd=cwd, timeout=timeout, module_fallback="awseal.cli"))
        return _dumps({"ok": False, "error": f"Unknown awseal action: {act}"})

    if tool == "awdive":
        opts: dict[str, Any] = extra if isinstance(extra, dict) else {}
        act = (action or "status").strip().lower()
        dive_base = os.environ.get("AWDIVE_URL") or f"http://127.0.0.1:{os.environ.get('AWDIVE_PORT', '9452')}"
        dive_base = dive_base.rstrip("/")
        if act in ("health", "status", "integrations"):
            return _dumps(_http_json("GET", f"{dive_base}/{act}", timeout=10.0))
        if act == "observe":
            inc = "1" if opts.get("include_image", False) else "0"
            fresh = "1" if opts.get("fresh", False) else "0"
            max_el = int(opts.get("max_elements") or 40)
            return _dumps(
                _http_json(
                    "GET",
                    f"{dive_base}/observe?include_image={inc}&fresh={fresh}&max_elements={max_el}",
                    timeout=15.0,
                )
            )
        if act == "omnivision":
            if opts.get("push") or target:
                return _dumps(
                    _http_json(
                        "POST",
                        f"{dive_base}/omnivision",
                        payload={
                            "push": True,
                            "kind": str(opts.get("kind") or "observation"),
                            "summary": str(opts.get("summary") or target),
                        },
                        timeout=10.0,
                    )
                )
            lim = int(opts.get("limit") or 5)
            return _dumps(_http_json("GET", f"{dive_base}/omnivision?limit={lim}", timeout=10.0))
        if act in ("run", "guide", "background"):
            goal_str = str(opts.get("goal") or target or "").strip()
            if not goal_str:
                return _dumps({"ok": False, "error": f"Provide goal in 'target' for awdive {act}"})
            payload_d: dict[str, Any] = {"goal": goal_str}
            if opts.get("sandbox"):
                payload_d["sandbox"] = True
            if opts.get("dry_run"):
                payload_d["dry_run"] = True
            return _dumps(_http_json("POST", f"{dive_base}/{act}", payload=payload_d, timeout=30.0))
        if act == "annotate":
            shapes = opts.get("shapes")
            if shapes is None and target:
                try:
                    shapes = json.loads(target)
                except ValueError:
                    return _dumps({"ok": False, "error": "Provide shapes array in args.shapes or JSON in target"})
            if isinstance(shapes, dict):
                shapes = [shapes]
            if not isinstance(shapes, list):
                return _dumps({"ok": False, "error": "Provide shapes list in args.shapes for awdive annotate"})
            return _dumps(_http_json("POST", f"{dive_base}/annotate", payload={"shapes": shapes}, timeout=10.0))
        if act == "instant":
            cmd_str = str(opts.get("command") or target or "").strip()
            if not cmd_str:
                return _dumps({"ok": False, "error": "Provide command phrase in 'target' for awdive instant"})
            payload_i: dict[str, Any] = {"command": cmd_str}
            if opts.get("dry_run"):
                payload_i["dry_run"] = True
            return _dumps(_http_json("POST", f"{dive_base}/instant", payload=payload_i, timeout=10.0))
        if act == "swarm":
            goal_str = str(opts.get("goal") or target or "").strip()
            if not goal_str:
                return _dumps({"ok": False, "error": "Provide goal in 'target' for awdive swarm"})
            payload_s: dict[str, Any] = {
                "goal": goal_str,
                "route": str(opts.get("route") or "auto"),
            }
            if opts.get("spirit"):
                payload_s["spirit"] = str(opts["spirit"])
            if opts.get("mode"):
                payload_s["mode"] = str(opts["mode"])
            return _dumps(_http_json("POST", f"{dive_base}/swarm", payload=payload_s, timeout=45.0))
        if act in ("stop", "clear", "toggle", "show", "hide"):
            return _dumps(_http_json("POST", f"{dive_base}/{act}", payload={}, timeout=10.0))
        return _dumps({"ok": False, "error": f"Unknown awdive action: {act}"})

    return _dumps({"ok": False, "error": f"Unknown aw* tool: {tool}. Expected one of awgraph, awgit, awflow, awgov, awwall, awtoll, awrun, awseal, awdive."})


_AW_STACK_TOOLS: list[tuple[str, str, dict[str, Any], Any]] = [
    (
        "aither_aw",
        "Run native AitherOS aw* toolchain ops: awgraph (query/callers/calls/stats/diagnose), awgit (state/status/lease/blob-commit), awflow (status/run), awgov (check), awwall (check/explain/list), awtoll (scan/check), awrun (queue/status/submit), awseal (verify/pubkey), awdive (status/observe/guide/annotate/run/background/instant/omnivision/swarm/stop/clear).",
        {
            "name": "aither_aw",
            "description": "Unified native AitherOS aw* toolchain: awgraph (AST/symbol query + fast diagnose), awgit (safe lease + blob-commit), awflow (workflow status/run), awgov + awwall (policy & egress), awtoll (context cost), awrun (queue/submit), awseal (artifact verify), awdive (real-time voice/vision desktop agent: status/observe/guide/annotate/run/background/instant/omnivision/swarm/stop/clear).",
            "parameters": {
                "type": "object",
                "properties": {
                    "tool": {
                        "type": "string",
                        "enum": ["awgraph", "awgit", "awflow", "awgov", "awwall", "awtoll", "awrun", "awseal", "awdive"],
                    },
                    "action": {
                        "type": "string",
                        "description": "Sub-action (e.g. query/callers/diagnose, state/lease/blob-commit, status/run, check/explain/list, scan, queue/submit, verify, observe/guide/annotate/background/instant/omnivision/swarm/stop).",
                    },
                    "target": {"type": "string", "description": "Query, symbol, path, host, run_id, or commit message."},
                    "paths": {"type": "array", "items": {"type": "string"}, "description": "File paths for diagnose, lease, blob-commit, or submit."},
                    "args": {"type": "object", "description": "Optional structured options (cwd, base, branch, push, kind, k, hints, key, format)."},
                },
                "required": ["tool"],
            },
        },
        _handle_aw,
    ),
]


_TOOLS: list[tuple[str, str, dict[str, Any], Any]] = [
    (
        "aither_fusion",
        "Delegate a coding, refactor, build, or QA task to AitherOS Fusion ($0 local sovereign preset by default).",
        {
            "name": "aither_fusion",
            "description": "Delegate a coding, refactor, build, or QA task to AitherOS Fusion (default preset='sovereign', $0 local RTX 5090 + DGX Spark + Ignis).",
            "parameters": {
                "type": "object",
                "properties": {
                    "task": {"type": "string", "description": "Clear engineering or QA task description."},
                    "preset": {"type": "string", "enum": ["sovereign", "balanced", "max"], "default": "sovereign"},
                    "mode": {"type": "string", "enum": ["code_edit", "qa", "clean_room", "research", "legal_research", "writing"], "default": "code_edit"},
                    "workspace_dir": {"type": "string", "description": "Target repo/workspace directory."},
                },
                "required": ["task"],
            },
        },
        _handle_fusion,
    ),
    (
        "aither_router",
        "Inspect Aither Router (:8150), local awzeal-d (:8126), and GPU-wide posture (LLMs, embeddings, Plane-1 Chatterbox/SANA/Kimodo, leases, and render collision guard).",
        {
            "name": "aither_router",
            "description": "Inspect Aither Router (:8150), local awzeal-d (:8126), or full GPU-wide model posture (action='posture': LLMs, embeddings, Plane-1 voice/SANA/Kimodo, active leases, and unleased CUDA collision guard).",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["health", "models", "posture", "local_models", "policy", "usage"], "default": "health"},
                },
            },
        },
        _handle_router,
    ),
    (
        "aither_awsh",
        "Control local and remote awsh fleet nodes (:8363/:8362/AitherMesh/Cloud): discover nodes, list unified sessions across all machines, spawn/steer/interrupt/end sessions locally or remotely, broadcast directives across sessions, launch swarms, and answer decision cards.",
        {
            "name": "aither_awsh",
            "description": "Control local & remote awsh fleet: health/nodes/sessions/sessions_all/decisions/swarms/swarm_launch/broadcast, spawn awdk/aither/claude/group harnesses on any node, send input (/input), wait for idle, read events, interrupt/end, or run bounded solve.",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["health", "nodes", "sessions", "sessions_all", "decisions", "swarms", "swarm_launch", "broadcast", "spawn", "send", "status", "wait", "events", "interrupt", "end", "solve"],
                        "default": "health",
                    },
                    "node": {"type": "string", "description": "Optional target fleet node id or label (e.g. local, pc-win, pc-wsl, onyx-zero, dgx-spark, cloud:<id>)"},
                    "harness": {"type": "string", "default": "awdk"},
                    "session_id": {"type": "string"},
                    "prompt": {"type": "string"},
                    "cwd": {"type": "string"},
                    "model_profile": {"type": "string"},
                    "verify_cmd": {"type": "string"},
                    "timeout": {"type": "integer", "default": 60},
                    "after": {"type": "integer", "default": 0},
                    "limit": {"type": "integer", "default": 50},
                },
                "required": ["action"],
            },
        },
        _handle_awsh,
    ),
    (
        "aither_gateway",
        "Discover and call ANY AitherOS, Genesis, Aitherium, fleet (fleet_runtime_status, fleet_unit_logs, fleet_runtime_action), awrise, awdesk, or tool-pack capability via AitherMCPGateway (:8182).",
        {
            "name": "aither_gateway",
            "description": "Discover (`action='find'`, `query='fleet logs'`, returns exact parameter names) or invoke (`action='call'`, `tool='fleet_unit_logs'`, `arguments={...}`) tools on AitherMCPGateway (:8182).",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["health", "find", "call"], "default": "find"},
                    "query": {"type": "string", "description": "Space-separated keyword filter for action='find' (e.g. 'fleet logs', 'genesis', 'mail', 'deploy')."},
                    "tool": {"type": "string", "description": "Exact tool name for action='call' (e.g. 'fleet_runtime_status', 'fleet_unit_logs')."},
                    "arguments": {"type": "object", "description": "JSON arguments for action='call'."},
                    "limit": {"type": "integer", "default": 12},
                },
                "required": ["action"],
            },
        },
        _handle_gateway,
    ),
    (
        "aither_ask",
        "Ask a specialist AitherOS spirit (aither, demi, atlas, lyra, genesis) on $0 local AitherZeal-35B silicon.",
        {
            "name": "aither_ask",
            "description": "Ask a specialist AitherOS spirit (aither, demi, atlas, lyra, genesis) on $0 local AitherZeal-35B silicon.",
            "parameters": {
                "type": "object",
                "properties": {
                    "agent": {"type": "string", "enum": ["aither", "demi", "atlas", "lyra", "genesis"], "default": "aither"},
                    "prompt": {"type": "string", "description": "Question or brief for the specialist spirit."},
                },
                "required": ["prompt"],
            },
        },
        _handle_ask,
    ),
]


def register(ctx: Any) -> None:
    """Register the 5 thin AitherOS orchestration tools (toolset ``aitheros``)
    plus the unified low-token ``aither_aw`` bridge (toolset ``aw_stack``)."""
    for name, desc, schema, handler in _TOOLS:
        ctx.register_tool(
            name=name,
            toolset="aitheros",
            schema=schema,
            handler=handler,
            description=desc,
        )
    for name, desc, schema, handler in _AW_STACK_TOOLS:
        ctx.register_tool(
            name=name,
            toolset="aw_stack",
            schema=schema,
            handler=handler,
            description=desc,
        )


__all__ = ["register"]
