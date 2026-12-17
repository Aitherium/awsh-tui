"""Behavior contracts for live local & enrolled AitherMesh LLM discovery."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


class _StubServer:
    def __init__(self, routes: dict[str, tuple[int, dict]]):
        self.routes = routes
        parent = self

        class _Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                status, body = parent.routes.get(self.path, (404, {"error": "not found"}))
                raw = json.dumps(body).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def log_message(self, format: str, *args: object) -> None:
                pass

        self._srv = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self.port = self._srv.server_port
        self._thread = threading.Thread(target=self._srv.serve_forever, daemon=True)
        self._thread.start()

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}/v1"

    def close(self) -> None:
        self._srv.shutdown()
        self._srv.server_close()


def test_probe_awzeal_collapses_extra_aliases_keeps_loras_and_reads_health():
    from aither_cli.local_discovery import _ProbeCandidate, discover_live_local_endpoints

    srv = _StubServer({
        "/v1/models": (200, {
            "object": "list",
            "data": [
                {"id": "aitherbits-4b-v3-omni", "owned_by": "aitherium-awzeal"},
                {"id": "aitherbits-4b-v3-omni:ignis", "owned_by": "aitherium-awzeal"},
                {"id": "aitherbits-4b", "owned_by": "aitherium-awzeal"},
                {"id": "bonsai2.5-27b-5070", "owned_by": "aitherium-awzeal"},
                {"id": "default", "owned_by": "aitherium-awzeal"},
            ],
        }),
        "/health": (200, {
            "ok": True,
            "runtime": "rust-awzeal-d",
            "model": "aitherbits-4b-v3-omni",
            "max_ctx": 8192,
            "gpu": {"gpu_name": "NVIDIA GeForce RTX 5070 Laptop GPU"},
        }),
    })
    try:
        cand = _ProbeCandidate(
            provider_key=f"local-awzeal-{srv.port}",
            label=f"Local · awzeal-d (:{srv.port})",
            scheme="http",
            host="127.0.0.1",
            port=srv.port,
            kind="awzeal",
            ssl_verify=True,
            scope="local",
        )
        eps = discover_live_local_endpoints(allow_in_tests=True, candidates=[cand])
        assert len(eps) == 1
        ep = eps[0]
        assert ep.slug == f"custom:local-awzeal-{srv.port}"
        assert ep.name == f"Local · RTX 5070 (:{srv.port})"
        assert ep.models == ("aitherbits-4b-v3-omni", "aitherbits-4b-v3-omni:ignis")
        assert ep.context_length == 8192
    finally:
        srv.close()


def test_probe_generic_and_ollama_servers_filter_embeddings_and_default():
    from aither_cli.local_discovery import _ProbeCandidate, discover_live_local_endpoints

    generic = _StubServer({
        "/v1/models": (200, {
            "object": "list",
            "data": [
                {"id": "gemma3npc-1b", "owned_by": "xybrid-local"},
                {"id": "llama-3.2-1b", "owned_by": "xybrid-local"},
                {"id": "text-embed-small", "owned_by": "xybrid-local"},
                {"id": "default", "owned_by": "xybrid-local"},
            ],
        }),
    })
    ollama = _StubServer({
        "/api/tags": (200, {
            "models": [
                {"name": "qwen3:8b", "model": "qwen3:8b"},
                {"name": "nomic-embed-text:latest", "model": "nomic-embed-text:latest"},
            ],
        }),
    })
    try:
        cands = [
            _ProbeCandidate("local-server-test", "Local · Server", "http", "127.0.0.1", generic.port, "openai", True, "local"),
            _ProbeCandidate("local-ollama-test", "Local · Ollama", "http", "127.0.0.1", ollama.port, "ollama", True, "local"),
        ]
        eps = discover_live_local_endpoints(allow_in_tests=True, candidates=cands)
        by_key = {e.provider_key: e for e in eps}
        assert by_key["local-server-test"].name == f"Local · xybrid-local (:{generic.port})"
        assert by_key["local-server-test"].models == ("gemma3npc-1b", "llama-3.2-1b")
        assert by_key["local-ollama-test"].models == ("qwen3:8b",)
    finally:
        generic.close()
        ollama.close()


def test_enrolled_mesh_peers_read_from_fleet_nodes_and_skip_local(tmp_path: Path, monkeypatch):
    from aither_cli import local_discovery as ld

    aither_dir = tmp_path / ".aither"
    aither_dir.mkdir()
    (aither_dir / "fleet_nodes.json").write_text(json.dumps({
        "nodes": [
            {"id": "local-self", "label": "Self", "url": "http://127.0.0.1:8362"},
            {"id": "my-box", "label": "My Box", "url": "http://198.51.100.10:8362"},
            {"id": "spark-box", "label": "DGX Spark", "url": "http://198.51.100.20:8362"},
        ]
    }), encoding="utf-8")
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setattr(ld, "_is_local_interface_ip", lambda h: h in {"127.0.0.1", "198.51.100.10"})

    peers = ld._enrolled_mesh_peers()
    assert peers == [("spark-box", "DGX Spark", "198.51.100.20")]


def test_inventory_injects_live_local_rows_dedups_and_labels_gateway(tmp_path: Path, monkeypatch):
    import aither_cli.inventory as inv
    import aither_cli.local_discovery as ld
    import aither_cli.providers as providers_mod

    monkeypatch.setenv("HERMES_HOME", str(tmp_path / ".aither" / "tui"))
    monkeypatch.setattr("agent.models_dev.fetch_models_dev", dict)
    monkeypatch.setattr(providers_mod, "HERMES_OVERLAYS", {})
    monkeypatch.setattr("aither_cli.models.fetch_api_models", lambda *_a, **_kw: [])
    monkeypatch.setattr("aither_cli.models.cached_fetch_api_models", lambda *_a, **_kw: None)

    live_ep = ld.DiscoveredEndpoint(
        slug="custom:local-awzeal-10000",
        provider_key="local-awzeal-10000",
        name="Local · RTX 5070 (:10000)",
        base_url="http://127.0.0.1:10000/v1",
        models=("aitherbits-4b-v3-omni",),
        port=10000,
        ssl_verify=True,
        context_length=8192,
        scope="local",
    )
    monkeypatch.setattr(ld, "discover_live_local_endpoints", lambda **_kw: [live_ep])

    ctx = inv.ConfigContext(
        current_provider="custom",
        current_model="aitherzeal-35b",
        current_base_url="https://gateway.aitherium.com/v1",
        user_providers={},
        custom_providers=[],
        excluded_providers=[],
    )
    payload = inv.build_models_payload(ctx, explicit_only=True)
    rows = payload["providers"]
    by_slug = {r["slug"]: r for r in rows}

    assert "custom" in by_slug
    assert by_slug["custom"]["name"] == "Aitherium Gateway (Cloud API)"
    assert by_slug["custom"]["is_current"] is True

    assert "custom:local-awzeal-10000" in by_slug
    local_row = by_slug["custom:local-awzeal-10000"]
    assert local_row["name"] == "Local · RTX 5070 (:10000)"
    assert local_row["models"] == ["aitherbits-4b-v3-omni"]
    assert local_row["is_current"] is False
    assert local_row["source"] == "local-runtime"

    # When current session is bare `custom` pointing directly at the live local URL,
    # the live local row owns is_current and the duplicate bare `custom` row is removed.
    ctx_on_local = inv.ConfigContext(
        current_provider="custom",
        current_model="aitherbits-4b-v3-omni",
        current_base_url="http://127.0.0.1:10000/v1",
        user_providers={},
        custom_providers=[],
        excluded_providers=[],
    )
    rows_local = inv.build_models_payload(ctx_on_local, explicit_only=True)["providers"]
    assert "custom" not in [r["slug"] for r in rows_local]
    assert rows_local[0]["slug"] == "custom:local-awzeal-10000"
    assert rows_local[0]["is_current"] is True


def test_switch_runtime_persist_tls_and_context_length_for_discovered_endpoint(tmp_path: Path, monkeypatch):
    from aither_cli import config_providers as cp
    from aither_cli import local_discovery as ld
    from aither_cli.model_switch import persist_model_selection, switch_model
    from aither_cli.runtime_provider import resolve_runtime_provider

    home = tmp_path / ".aither" / "tui"
    home.mkdir(parents=True)
    (home / "config.yaml").write_text(
        "model:\n  provider: custom\n  base_url: https://gateway.aitherium.com/v1\n  default: aitherzeal-35b\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("HERMES_HOME", str(home))
    ld.clear_local_discovery_cache()

    srv = _StubServer({
        "/v1/models": (200, {
            "object": "list",
            "data": [{"id": "aitherbits-4b-v3-omni", "owned_by": "aitherium-awzeal"}],
        }),
        "/health": (200, {
            "ok": True,
            "runtime": "rust-awzeal-d",
            "model": "aitherbits-4b-v3-omni",
            "max_ctx": 8192,
            "gpu": {"gpu_name": "NVIDIA GeForce RTX 5070 Laptop GPU"},
        }),
    })
    try:
        ep = ld.DiscoveredEndpoint(
            slug="custom:local-awzeal-10000",
            provider_key="local-awzeal-10000",
            name="Local · RTX 5070 (:10000)",
            base_url=srv.base_url,
            models=("aitherbits-4b-v3-omni",),
            port=srv.port,
            ssl_verify=True,
            context_length=8192,
            scope="local",
        )
        # Seed warm cache as a real picker open does
        with ld._CACHE_LOCK:
            ld._CACHE_ENTRIES[True] = (1e18, (ep,))

        res = switch_model(
            raw_input="aitherbits-4b-v3-omni",
            current_provider="custom",
            current_model="aitherzeal-35b",
            current_base_url="https://gateway.aitherium.com/v1",
            current_api_key="tok",
            is_global=True,
            explicit_provider="custom:local-awzeal-10000",
            user_providers={},
            custom_providers=[],
        )
        assert res.success is True, res.error_message
        assert res.target_provider == "custom:local-awzeal-10000"
        assert res.base_url == srv.base_url
        assert res.new_model == "aitherbits-4b-v3-omni"
        assert res.provider_label == "Local · RTX 5070 (:10000)"

        # Live context length propagated from /health
        assert cp.get_custom_provider_context_length("aitherbits-4b-v3-omni", srv.base_url, []) == 8192

        # Persist to config.yaml, clear cache to simulate cold restart, and re-resolve runtime
        persist_model_selection(res, config_path=home / "config.yaml")
        ld.clear_local_discovery_cache()

        rt = resolve_runtime_provider(requested="custom:local-awzeal-10000")
        assert rt["provider"] == "custom"
        assert rt["base_url"] == "http://127.0.0.1:10000/v1"
        assert rt["api_key"] == "no-key-required"

        # Internal TLS router (:8150) resolves ssl_verify=False without manual config
        assert cp.get_custom_provider_tls_settings("https://127.0.0.1:8150/v1", []) == {"ssl_verify": False}
    finally:
        ld.clear_local_discovery_cache()
        srv.close()


def test_auto_connect_prefers_live_local_server_over_cloud(tmp_path: Path, monkeypatch):
    import aither_cli.aither_connect as ac
    import aither_cli.local_discovery as ld

    home = tmp_path / "tui"
    home.mkdir()
    monkeypatch.setenv("HERMES_HOME", str(home))
    monkeypatch.delenv("AITHER_AUTO_CONNECT", raising=False)
    monkeypatch.setattr(ac, "read_aither_auth_json", lambda path=None: {"token": "tok", "base_url": "", "profile": "p"})

    live_ep = ld.DiscoveredEndpoint(
        slug="custom:local-awzeal-10000",
        provider_key="local-awzeal-10000",
        name="Local · RTX 5070 (:10000)",
        base_url="http://127.0.0.1:10000/v1",
        models=("aitherbits-4b-v3-omni",),
        port=10000,
        ssl_verify=True,
        context_length=8192,
        scope="local",
    )
    monkeypatch.setattr(ld, "discover_live_local_endpoints", lambda **_kw: [live_ep])
    saved: dict = {}
    monkeypatch.setattr("aither_cli.config.load_config", lambda: {"model": ""})
    monkeypatch.setattr("aither_cli.config.save_config", lambda cfg: saved.update(cfg))

    assert ac.auto_connect_from_aither_auth(quiet=True) is True
    assert saved["model"]["provider"] == "custom:local-awzeal-10000"
    assert saved["model"]["base_url"] == "http://127.0.0.1:10000/v1"
    assert saved["model"]["default"] == "aitherbits-4b-v3-omni"
    assert saved["model"]["context_length"] == 8192


def test_auto_connect_uses_running_local_server_without_any_aither_login(tmp_path: Path, monkeypatch):
    """A non-technical user running Ollama / LM Studio / local GPU connects with zero login."""
    import aither_cli.aither_connect as ac
    import aither_cli.local_discovery as ld

    home = tmp_path / "tui"
    home.mkdir()
    monkeypatch.setenv("HERMES_HOME", str(home))
    monkeypatch.delenv("AITHER_AUTO_CONNECT", raising=False)
    monkeypatch.setattr(ac, "read_aither_auth_json", lambda path=None: {"token": "", "base_url": "", "profile": ""})

    live_ep = ld.DiscoveredEndpoint(
        slug="custom:local-ollama-11434",
        provider_key="local-ollama-11434",
        name="Local · Ollama (:11434)",
        base_url="http://127.0.0.1:11434/v1",
        models=("llama3.2",),
        port=11434,
        ssl_verify=True,
        context_length=32768,
        scope="local",
    )
    monkeypatch.setattr(ld, "discover_live_local_endpoints", lambda **_kw: [live_ep])
    saved: dict = {}
    monkeypatch.setattr("aither_cli.config.load_config", lambda: {"model": ""})
    monkeypatch.setattr("aither_cli.config.save_config", lambda cfg: saved.update(cfg))

    assert ac.auto_connect_from_aither_auth(quiet=True) is True
    assert saved["model"]["provider"] == "custom:local-ollama-11434"
    assert saved["model"]["base_url"] == "http://127.0.0.1:11434/v1"
    assert saved["model"]["default"] == "llama3.2"
    assert "plugins" not in saved
    assert not (home / ".env").exists()


def test_first_run_power_rows_surface_local_detected_and_auto_download(monkeypatch):
    import aither_cli.local_discovery as ld
    import aither_cli.model_setup_flows_local as mfl
    import aither_cli.setup_quick as sq

    live_ep = ld.DiscoveredEndpoint(
        slug="custom:local-ollama-11434",
        provider_key="local-ollama-11434",
        name="Local · Ollama (:11434)",
        base_url="http://127.0.0.1:11434/v1",
        models=("qwen3:8b",),
        port=11434,
        ssl_verify=True,
        context_length=32768,
        scope="local",
    )
    monkeypatch.setattr(ld, "discover_live_local_endpoints", lambda **_kw: [live_ep])
    monkeypatch.setattr(mfl, "local_models_available", lambda: True)

    rows = sq.first_run_power_rows({})
    keys = [k for k, _ in rows]
    assert keys[:4] == ["local_detected", "local_download", "aither", "own"]
    assert "Local · Ollama (:11434) (qwen3:8b)" in rows[0][1]

    cfg: dict = {}
    sq._setup_detected_local(cfg)
    assert cfg["model"] == {
        "provider": "custom:local-ollama-11434",
        "base_url": "http://127.0.0.1:11434/v1",
        "default": "qwen3:8b",
        "context_length": 32768,
    }


def test_probe_api_models_omits_placeholder_auth_header_on_loopback():
    from aither_cli.models import probe_api_models

    seen_auth: list[str | None] = []

    class _HeaderRecordingHandler(BaseHTTPRequestHandler):
        def do_GET(self):
            seen_auth.append(self.headers.get("Authorization"))
            body = json.dumps({"object": "list", "data": [{"id": "gemma3npc-1b"}]}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: object) -> None:
            return None

    server = ThreadingHTTPServer(("127.0.0.1", 0), _HeaderRecordingHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        base_url = f"http://127.0.0.1:{server.server_port}/v1"
        r1 = probe_api_models("no-key-required", base_url, timeout=2.0)
        assert r1["models"] == ["gemma3npc-1b"]
        assert seen_auth[-1] is None

        r2 = probe_api_models("sk-real-secret", base_url, timeout=2.0)
        assert r2["models"] == ["gemma3npc-1b"]
        assert seen_auth[-1] == "Bearer sk-real-secret"
    finally:
        server.shutdown()
        server.server_close()
