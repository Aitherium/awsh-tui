"""Live discovery of running local and user-enrolled AitherMesh LLM servers.

Probes well-known loopback OpenAI-compatible ports (``awzeal-d``, Aither Router
TLS, ``llama-server``, Ollama, LM Studio, generic local servers) and optional
remote peers enrolled by the user in ``~/.aither/fleet_nodes.json``.  No private
peer IPs are hardcoded: machines without ``~/.aither/fleet_nodes.json`` probe
only ``127.0.0.1``.

Used by the model picker inventory, ``/model`` provider/runtime resolution,
TLS/context-length lookup, and local-first zero-touch connect.
"""

from __future__ import annotations

import concurrent.futures
import json
import logging
import os
import re
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, Optional

from aither_cli.aither_connect import _ssl_context_for_url

logger = logging.getLogger(__name__)
_PROBE_ERRORS = (OSError, ValueError, urllib.error.URLError, json.JSONDecodeError)

_USER_AGENT = "AitherOS-awsh/1.0"
_CACHE_TTL_S = 15.0
_LOCAL_TCP_TIMEOUT_S = 0.12
_MESH_TCP_TIMEOUT_S = 0.35
_LOCAL_HTTP_TIMEOUT_S = 0.8
_MESH_HTTP_TIMEOUT_S = 1.2
_LOCAL_HEALTH_TIMEOUT_S = 0.25
_MESH_HEALTH_TIMEOUT_S = 0.5

_GENERIC_OWNED_BY = frozenset({"", "local", "openai", "user", "system", "organization-owner", "unknown"})
_PLACEHOLDER_LOCAL_KEYS = frozenset({"no-key-required", "aither-local", "not-needed", "lm-studio", "ollama"})
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


def is_placeholder_local_key(api_key: object, host: str | None) -> bool:
    """True when *api_key* is a no-auth sentinel targeting loopback (omit dummy Authorization header)."""
    return (
        isinstance(api_key, str)
        and api_key.strip().lower() in _PLACEHOLDER_LOCAL_KEYS
        and (host or "").strip().lower().strip("[]") in _LOOPBACK_HOSTS
    )

# (provider_key, default_label, scheme, port, kind, ssl_verify)
_LOCAL_SPECS: tuple[tuple[str, str, str, int, str, bool], ...] = (
    ("local-awzeal-10000", "Local · awzeal-d (:10000)", "http", 10000, "awzeal", True),
    ("local-router-8150", "Local · Aither Router (:8150)", "https", 8150, "router", False),
    ("local-awzeal-8126", "Local · awzeal-d (:8126)", "http", 8126, "awzeal", True),
    ("local-awzeal-8124", "Local · awzeal-d (:8124)", "http", 8124, "awzeal", True),
    ("local-llama-8080", "Local · llama-server (:8080)", "http", 8080, "openai", True),
    ("local-ollama-11434", "Local · Ollama (:11434)", "http", 11434, "ollama", True),
    ("local-server-8200", "Local · Server (:8200)", "http", 8200, "openai", True),
    ("local-lmstudio-1234", "Local · LM Studio (:1234)", "http", 1234, "lmstudio", True),
)

# (scheme, port, role_suffix, kind, ssl_verify)
_MESH_PORT_SPECS: tuple[tuple[str, int, str, str, bool], ...] = (
    ("https", 8150, "Router", "router", False),
    ("http", 8126, "", "awzeal", True),
    ("http", 8124, "", "awzeal", True),
    ("http", 8131, "", "awzeal", True),
    ("http", 10000, "", "awzeal", True),
)


@dataclass(frozen=True)
class DiscoveredEndpoint:
    """A live (or deterministically addressable) local or enrolled-mesh LLM server."""

    slug: str
    provider_key: str
    name: str
    base_url: str
    models: tuple[str, ...]
    port: int
    ssl_verify: bool = True
    context_length: Optional[int] = None
    scope: Literal["local", "mesh"] = "local"


@dataclass(frozen=True)
class _ProbeCandidate:
    provider_key: str
    label: str
    scheme: str
    host: str
    port: int
    kind: str
    ssl_verify: bool
    scope: Literal["local", "mesh"]

    @property
    def slug(self) -> str:
        return f"custom:{self.provider_key}"

    @property
    def root_url(self) -> str:
        return f"{self.scheme}://{self.host}:{self.port}"

    @property
    def base_url(self) -> str:
        return f"{self.root_url}/v1"


_CACHE_LOCK = threading.Lock()
_CACHE_ENTRIES: dict[bool, tuple[float, tuple[DiscoveredEndpoint, ...]]] = {}


def clear_local_discovery_cache() -> None:
    """Drop cached live discovery results so the next lookup re-probes immediately."""
    with _CACHE_LOCK:
        _CACHE_ENTRIES.clear()


def _discovery_disabled() -> bool:
    raw = os.environ.get("AITHER_DISABLE_LOCAL_DISCOVERY", "").strip().lower()
    if raw in {"1", "true", "yes", "on"}:
        return True
    if os.environ.get("HERMES_TEST_ISOLATION") == "1" or os.environ.get("PYTEST_CURRENT_TEST"):
        return True
    return False


def _norm_url(url: str) -> str:
    return str(url or "").strip().rstrip("/").lower()


def _sanitize_slug(raw: str) -> str:
    return re.sub(r"[^a-z0-9-]+", "-", str(raw or "").strip().lower()).strip("-")


def _is_local_interface_ip(host: str) -> bool:
    """True when *host* is loopback or an IP address assigned to a local interface on this machine."""
    h = str(host or "").strip().lower().strip("[]")
    if h in {"", "127.0.0.1", "localhost", "::1", "0.0.0.0"}:
        return True
    try:
        family = socket.AF_INET6 if ":" in h else socket.AF_INET
        with socket.socket(family, socket.SOCK_DGRAM) as sock:
            sock.setblocking(False)
            sock.connect((h, 9))
            return sock.getsockname()[0] == h
    except OSError:
        return False


def _fleet_nodes_path() -> Path:
    return Path.home() / ".aither" / "fleet_nodes.json"


def _enrolled_mesh_peers() -> list[tuple[str, str, str]]:
    """Return ``[(node_slug, label, host), ...]`` for remote peers in ``~/.aither/fleet_nodes.json``."""
    path = _fleet_nodes_path()
    if not path.is_file():
        return []
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    raw_nodes = doc.get("nodes") if isinstance(doc, dict) else None
    if not isinstance(raw_nodes, list):
        return []
    out: list[tuple[str, str, str]] = []
    seen_hosts: set[str] = set()
    for item in raw_nodes:
        if not isinstance(item, dict):
            continue
        url = str(item.get("url") or "").strip()
        host = (urllib.parse.urlparse(url).hostname or "").strip()
        if not host or host in seen_hosts or _is_local_interface_ip(host):
            continue
        seen_hosts.add(host)
        node_id = str(item.get("id") or "").strip()
        node_slug = _sanitize_slug(node_id or host)
        if not node_slug:
            continue
        label = str(item.get("label") or node_id or host).strip()
        out.append((node_slug, label, host))
    return out


def _build_candidates(*, include_mesh: bool) -> list[_ProbeCandidate]:
    cands = [
        _ProbeCandidate(
            provider_key=key,
            label=label,
            scheme=scheme,
            host="127.0.0.1",
            port=port,
            kind=kind,
            ssl_verify=ssl_verify,
            scope="local",
        )
        for key, label, scheme, port, kind, ssl_verify in _LOCAL_SPECS
    ]
    if not include_mesh:
        return cands
    for node_slug, node_label, host in _enrolled_mesh_peers():
        for scheme, port, role_suffix, kind, ssl_verify in _MESH_PORT_SPECS:
            role_part = f" {role_suffix}" if role_suffix else ""
            cands.append(
                _ProbeCandidate(
                    provider_key=f"mesh-{node_slug}-{port}",
                    label=f"AitherMesh · {node_label}{role_part} (:{port})",
                    scheme=scheme,
                    host=host,
                    port=port,
                    kind=kind,
                    ssl_verify=ssl_verify,
                    scope="mesh",
                )
            )
    return cands


def _tcp_open(host: str, port: int, timeout: float) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _http_get_json(url: str, *, timeout: float) -> Any:
    headers = {
        "Accept": "application/json",
        "User-Agent": _USER_AGENT,
        "X-Priority": "critical",
        "X-Caller-Priority": "0",
    }
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout, context=_ssl_context_for_url(url)) as resp:
        if not (200 <= resp.status < 300):
            return None
        return json.loads(resp.read().decode("utf-8", errors="replace"))


def _short_gpu_name(raw_name: Any) -> str:
    name = str(raw_name or "").strip()
    if not name:
        return ""
    for prefix in ("NVIDIA GeForce ", "NVIDIA ", "AMD Radeon "):
        if name.startswith(prefix):
            name = name[len(prefix):]
            break
    for suffix in (" Laptop GPU", " Desktop GPU"):
        if name.endswith(suffix):
            name = name[:-len(suffix)]
            break
    return name.strip()


def _parse_openai_models(payload: Any) -> tuple[list[str], set[str]]:
    """Extract live selectable chat model IDs and ``owned_by`` tags from ``/v1/models``."""
    raw_items = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(raw_items, list):
        return [], set()
    models: list[str] = []
    fallback: list[str] = []
    owners: set[str] = set()
    seen: set[str] = set()
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        mid = str(item.get("id") or "").strip()
        if not mid or item.get("accessible") is False:
            continue
        owner = str(item.get("owned_by") or "").strip()
        if owner:
            owners.add(owner)
        am = item.get("aither")
        if isinstance(am, dict):
            if am.get("available") is False or am.get("parked") or am.get("alias_of"):
                continue
            if str(am.get("role") or "").lower() == "embedding":
                continue
        if mid.startswith("or-") or "embed" in mid.lower():
            continue
        key = mid.lower()
        if key not in seen:
            seen.add(key)
            fallback.append(mid)
            if key != "default":
                models.append(mid)
    return (models or fallback), owners


def _parse_ollama_tags(payload: Any) -> list[str]:
    raw = payload.get("models") if isinstance(payload, dict) else None
    if not isinstance(raw, list):
        return []
    out: list[str] = []
    seen: set[str] = set()
    for item in raw:
        if not isinstance(item, dict):
            continue
        mid = str(item.get("model") or item.get("name") or "").strip()
        if mid and mid.lower() not in seen and "embed" not in mid.lower():
            seen.add(mid.lower())
            out.append(mid)
    return out


def _enrich_awzeal_endpoint(
    cand: _ProbeCandidate, models: list[str], health_timeout: float
) -> tuple[str, list[str], Optional[int]]:
    """Query ``/health`` on ``rust-awzeal-d`` to report the actual loaded model(s), GPU, and ``max_ctx``."""
    label = cand.label
    ctx_len: Optional[int] = None
    try:
        health = _http_get_json(f"{cand.root_url}/health", timeout=health_timeout)
    except _PROBE_ERRORS:
        return label, models, ctx_len
    if not isinstance(health, dict):
        return label, models, ctx_len
    raw_ctx = health.get("max_ctx")
    if isinstance(raw_ctx, int) and raw_ctx > 0:
        ctx_len = raw_ctx
    if str(health.get("runtime") or "").strip().lower() == "rust-awzeal-d":
        primary = str(health.get("model") or "").strip()
        if primary:
            # A single-GGUF awzeal-d daemon exposes one primary model plus optional :lora variants
            # and legacy --extra-aliases. Collapse bare compatibility aliases so /model reflects
            # what is actually loaded on the GPU.
            lora_variants = [m for m in models if ":" in m and m.lower() != primary.lower()]
            models = [primary, *lora_variants]
        if cand.scope == "local":
            gpu = health.get("gpu")
            gpu_short = _short_gpu_name(gpu.get("gpu_name") if isinstance(gpu, dict) else "")
            if gpu_short:
                label = f"Local · {gpu_short} (:{cand.port})"
    return label, models, ctx_len


def _probe_candidate(cand: _ProbeCandidate) -> Optional[DiscoveredEndpoint]:
    tcp_timeout = _LOCAL_TCP_TIMEOUT_S if cand.scope == "local" else _MESH_TCP_TIMEOUT_S
    if not _tcp_open(cand.host, cand.port, tcp_timeout):
        return None
    http_timeout = _LOCAL_HTTP_TIMEOUT_S if cand.scope == "local" else _MESH_HTTP_TIMEOUT_S
    models: list[str] = []
    owners: set[str] = set()
    if cand.kind == "ollama":
        try:
            tags = _http_get_json(f"{cand.root_url}/api/tags", timeout=http_timeout)
            models = _parse_ollama_tags(tags)
        except _PROBE_ERRORS:
            models = []
    if not models:
        try:
            payload = _http_get_json(f"{cand.base_url}/models", timeout=http_timeout)
            models, owners = _parse_openai_models(payload)
        except _PROBE_ERRORS:
            return None
    if not models:
        return None
    label = cand.label
    ctx_len: Optional[int] = None
    if cand.kind == "awzeal" or "aitherium-awzeal" in owners:
        health_timeout = _LOCAL_HEALTH_TIMEOUT_S if cand.scope == "local" else _MESH_HEALTH_TIMEOUT_S
        label, models, ctx_len = _enrich_awzeal_endpoint(cand, models, health_timeout)
    elif cand.kind == "openai" and len(owners) == 1:
        sole_owner = next(iter(owners))
        if sole_owner.lower() not in _GENERIC_OWNED_BY:
            label = f"Local · {sole_owner} (:{cand.port})"
    return DiscoveredEndpoint(
        slug=cand.slug,
        provider_key=cand.provider_key,
        name=label,
        base_url=cand.base_url,
        models=tuple(models),
        port=cand.port,
        ssl_verify=cand.ssl_verify,
        context_length=ctx_len,
        scope=cand.scope,
    )


def discover_live_local_endpoints(
    *,
    refresh: bool = False,
    include_mesh: bool = True,
    allow_in_tests: bool = False,
    candidates: Optional[list[_ProbeCandidate]] = None,
) -> list[DiscoveredEndpoint]:
    """Return currently reachable local (and optional enrolled AitherMesh) inference servers.

    Results are cached briefly (15s) unless *refresh* is True.  Returns ``[]`` under test
    isolation unless *allow_in_tests* is True so unrelated hermetic tests never pick up
    daemons running on the test host.
    """
    if not allow_in_tests and _discovery_disabled():
        return []
    use_cache = candidates is None
    now = time.monotonic()
    if use_cache and not refresh:
        with _CACHE_LOCK:
            cached = _CACHE_ENTRIES.get(include_mesh)
            if cached is not None and (now - cached[0]) < _CACHE_TTL_S:
                return list(cached[1])
    probe_list = list(candidates) if candidates is not None else _build_candidates(include_mesh=include_mesh)
    if not probe_list:
        return []
    workers = min(12, len(probe_list))
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers, thread_name_prefix="aither-local-disc") as pool:
        probed = list(pool.map(_probe_candidate, probe_list))
    live: list[DiscoveredEndpoint] = []
    seen_urls: set[str] = set()
    for ep in probed:
        if ep is None:
            continue
        url_key = _norm_url(ep.base_url)
        if url_key in seen_urls:
            continue
        seen_urls.add(url_key)
        live.append(ep)
    if use_cache:
        with _CACHE_LOCK:
            _CACHE_ENTRIES[include_mesh] = (time.monotonic(), tuple(live))
    return live


def _candidate_for_slug(raw_slug: str) -> Optional[_ProbeCandidate]:
    """Deterministic lookup for ``custom:local-*`` / ``custom:mesh-*`` without scanning offline peers."""
    key = str(raw_slug or "").strip().lower()
    if key.startswith("custom:"):
        key = key[len("custom:"):]
    if not key.startswith(("local-", "mesh-")):
        return None
    for cand in _build_candidates(include_mesh=key.startswith("mesh-")):
        if cand.provider_key.lower() == key:
            return cand
    return None


def resolve_discovered_endpoint(name_or_slug: str) -> Optional[DiscoveredEndpoint]:
    """Resolve a discovered provider slug (e.g. ``custom:local-awzeal-10000`` or ``custom:mesh-dgx-spark-8124``).

    Checks the warm discovery cache first; on a cold process start (such as reloading a saved
    ``config.yaml``), resolves the deterministic endpoint definition directly without blocking
    on unrelated offline peers.
    """
    raw = str(name_or_slug or "").strip().lower()
    if not raw:
        return None
    bare = raw[len("custom:"):] if raw.startswith("custom:") else raw
    if not bare.startswith(("local-", "mesh-")):
        return None
    with _CACHE_LOCK:
        for _ts, entries in _CACHE_ENTRIES.values():
            for ep in entries:
                if ep.provider_key.lower() == bare or ep.slug.lower() == raw:
                    return ep
    cand = _candidate_for_slug(bare)
    if cand is None:
        return None
    # Single-endpoint deterministic descriptor; no full-fleet network scan on startup/resume.
    return DiscoveredEndpoint(
        slug=cand.slug,
        provider_key=cand.provider_key,
        name=cand.label,
        base_url=cand.base_url,
        models=(),
        port=cand.port,
        ssl_verify=cand.ssl_verify,
        context_length=None,
        scope=cand.scope,
    )


def find_discovered_endpoint_by_url(base_url: str, *, cached_only: bool = False) -> Optional[DiscoveredEndpoint]:
    """Reverse-lookup a discovered endpoint by its normalized ``base_url``.

    ``cached_only=True`` matches only endpoints observed live in this process (used for
    identity healing so an unprobed bare-custom ``:8080`` / ``:11434`` test URL keeps its
    own identity); ``cached_only=False`` also checks the deterministic local/mesh candidate
    table (used for internal self-signed TLS ``:8150`` lookup across process restarts).
    """
    target = _norm_url(base_url)
    if not target:
        return None
    with _CACHE_LOCK:
        for _ts, entries in _CACHE_ENTRIES.values():
            for ep in entries:
                if _norm_url(ep.base_url) == target:
                    return ep
    if cached_only:
        return None
    for cand in _build_candidates(include_mesh=True):
        if _norm_url(cand.base_url) == target:
            return DiscoveredEndpoint(
                slug=cand.slug,
                provider_key=cand.provider_key,
                name=cand.label,
                base_url=cand.base_url,
                models=(),
                port=cand.port,
                ssl_verify=cand.ssl_verify,
                context_length=None,
                scope=cand.scope,
            )
    return None


def discovered_endpoint_to_custom_entry(ep: DiscoveredEndpoint) -> dict[str, Any]:
    """Convert a :class:`DiscoveredEndpoint` into a ``custom_providers``-shaped runtime dict."""
    models_map: dict[str, dict[str, Any]] = {}
    for mid in ep.models:
        models_map[mid] = {"context_length": ep.context_length} if ep.context_length else {}
    entry: dict[str, Any] = {
        "name": ep.name,
        "provider_key": ep.provider_key,
        "base_url": ep.base_url,
        "api_key": "no-key-required",
        "ssl_verify": ep.ssl_verify,
        "models": models_map,
        "models_discovered": True,
    }
    if ep.context_length:
        entry["context_length"] = ep.context_length
    return entry
