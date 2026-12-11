"""AitherOS thin-orchestrator plugin for Hermes Agent v1.0+ (stdlib-only).

Registers 5 low-token orchestration tools under toolset ``aitheros`` so Hermes can
run as a fast, $0-cloud local dispatcher driving Aither, awdk, AitherOS Fusion,
Genesis, and Aitherium without dumping 60+ raw MCP schemas into local context.
"""

from __future__ import annotations

import json
import os
import ssl
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

def _resolve_awzeal_url() -> str:
    env_u = os.environ.get("AITHER_AWZEAL_URL", "").strip()
    if env_u:
        return env_u.rstrip("/")
    for cand in ("http://127.0.0.1:8126", "http://127.0.0.1:10000", "http://127.0.0.1:10004"):
        try:
            req = urllib.request.Request(f"{cand}/health", headers={"Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=0.5) as resp:
                if resp.status == 200:
                    return cand
        except Exception:
            continue
    return "http://127.0.0.1:8126"


_ROUTER_URL = lambda: os.environ.get("AITHER_ROUTER_URL", "https://127.0.0.1:8150").rstrip("/")
_AWZEAL_URL = _resolve_awzeal_url
_AWSH_URL = lambda: os.environ.get("AITHER_AWSH_URL", "http://127.0.0.1:8362").rstrip("/")
_GATEWAY_URL = lambda: os.environ.get("AITHER_GATEWAY_URL", "http://127.0.0.1:8182/mcp").rstrip("/")


def _ssl_context(url: str) -> ssl.SSLContext | None:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme != "https":
        return None
    if parsed.hostname in ("127.0.0.1", "localhost", "::1"):
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        return ctx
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
    payload = {
        "task": task,
        "preset": preset,
        "mode": str(args.get("mode") or "code_edit"),
        "workspace_dir": str(args.get("workspace_dir") or os.getcwd()),
        "budget_seconds": float(args.get("budget_seconds") or 600),
    }
    res = _http_json("POST", f"{_ROUTER_URL()}/v1/fusion/run", payload=payload, timeout=180.0)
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
        plane1_base = os.environ.get("AITHER_AWZEAL_PLANE1_URL", "http://127.0.0.1:8098").rstrip("/")
        compute_base = os.environ.get("AITHER_COMPUTE_URL", "https://127.0.0.1:8168").rstrip("/")
        iris_base = os.environ.get("AITHER_IRIS_URL", "https://127.0.0.1:8786").rstrip("/")
        spark_host = os.environ.get("AITHER_SPARK_HOST", "100.64.0.1").strip() or "100.64.0.1"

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
        spark_embed = _http_json("GET", f"http://{spark_host}:8229/health", timeout=2.0)
        spark_35b = _http_json("GET", f"http://{spark_host}:8124/health", timeout=2.0)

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
    base = _AWSH_URL()
    tok = _awsh_bearer()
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
        # Real awsh (:8362) has no /solve HTTP endpoint — spawn a bounded awdk session, wait for idle, and return its events.
        prompt_text = str(args.get("prompt") or "").strip()
        if not prompt_text:
            return _dumps({"ok": False, "error": "prompt required for solve"})
        wait_s = max(10, min(300, int(args.get("timeout") or 90)))
        spawn_payload: dict[str, Any] = {
            "harness": str(args.get("harness") or "awdk"),
            "cwd": str(args.get("cwd") or os.getcwd()),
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
        return _dumps({"ok": True, "session_id": sid, "wait": wait_res, "events": ev_res})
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


def _handle_gateway(args: dict[str, Any], **_kwargs: Any) -> str:
    action = str(args.get("action") or "find").strip().lower()
    url = _GATEWAY_URL()
    tok = _gateway_bearer()
    hdrs = {"Authorization": f"Bearer {tok}"} if tok else None
    if action == "health":
        health_url = url[:-4] + "/health" if url.endswith("/mcp") else f"{url}/health"
        return _dumps(_http_json("GET", health_url, headers=hdrs, timeout=8.0))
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
    res = _http_json("POST", f"{_AWZEAL_URL()}/v1/chat/completions", payload=payload, timeout=45.0)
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
                    "mode": {"type": "string", "default": "code_edit"},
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
        "Control local awsh (:8362) harnesses (awdk, aither, terminal), sessions (spawn/send/status/wait/events/interrupt/end), swarms, solve runs, and decision cards.",
        {
            "name": "aither_awsh",
            "description": "Control local awsh (:8362): health/sessions/decisions/swarms, spawn awdk/aither harnesses, send input (/input), wait for idle, read events, interrupt/end, or run bounded solve.",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["health", "sessions", "decisions", "swarms", "spawn", "send", "status", "wait", "events", "interrupt", "end", "solve"],
                        "default": "health",
                    },
                    "harness": {"type": "string", "default": "awdk"},
                    "session_id": {"type": "string"},
                    "prompt": {"type": "string"},
                    "cwd": {"type": "string"},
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
    """Hermes plugin entry point: register the 5 thin AitherOS orchestration tools."""
    for name, desc, schema, handler in _TOOLS:
        ctx.register_tool(
            name=name,
            toolset="aitheros",
            schema=schema,
            handler=handler,
            description=desc,
        )


__all__ = ["register"]
