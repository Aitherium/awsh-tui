"""Comprehensive unit tests for Aitherium/awsh-tui v4.3.0 upgrades (Track 1).

Covers:
1. Router HTTPS (:8150 TLS) & DGX Spark (100.64.0.1:8124) auto-probe.
2. Unified low-token `aither_aw` toolset (`aw_stack`), `aither_awsh(action='solve')`
   POST /solve + graceful fallback, and zero-subprocess post-edit AST/TS diagnostics.
3. `auth.lock` jittered backoff, Windows offset-1 PID stamping, stale-PID recovery,
   and unlocked fresh-token read fast paths.
4. Resumed-session native core toolset (`terminal`, `file`) preservation across
   policy, refresh, tool_snapshot pin restore, and CLI `/resume`.
5. Smart 5-choice Aither-first provider picker + stray Hermes/Nous Portal scrub.
"""

from __future__ import annotations

import io
import json
import os
import ssl
import threading
import time
import tomllib
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]


# ── 1. Router HTTPS & DGX Spark auto-probe ──────────────────────────────────────────────────────────

class TestRouterHttpsAndSparkProbe:
    def test_mesh_endpoints_include_tls_router_and_spark(self, tmp_path, monkeypatch):
        from aither_cli import aither_connect as ac

        urls = [url for url, _ in ac.AITHER_MESH_ENDPOINTS]
        assert "https://127.0.0.1:8150/v1" in urls
        assert "https://fusion.a30.services/v1" in urls
        assert "http://127.0.0.1:10000/v1" in urls
        assert "http://127.0.0.1:8126/v1" in urls
        # Plain HTTP on TLS-only :8150 and hardcoded private peer IPs must not appear
        assert not any(u.startswith("http://") and ":8150" in u for u in urls)
        for private_ip in ("100.64.0.1", "100.64.0.2", "100.64.0.3", "100.64.0.8"):
            assert all(private_ip not in u for u in urls)

        aither_dir = tmp_path / ".aither"
        aither_dir.mkdir()
        (aither_dir / "fleet_nodes.json").write_text(
            json.dumps({
                "nodes": [
                    {"id": "peer-gpu", "label": "Peer GPU", "url": "http://198.51.100.30:8362"},
                ]
            }),
            encoding="utf-8",
        )
        monkeypatch.setattr(Path, "home", lambda: tmp_path)
        monkeypatch.setenv("AITHER_SPARK_HOST", "198.51.100.21")
        monkeypatch.setenv("AITHER_ROUTER_HOST", "198.51.100.22")

        probed_urls: list[str] = []

        def _fake_probe(candidates, token="", timeout=1.8):
            probed_urls.extend(url for url, _ in candidates)
            return [{"url": url, "label": lbl, "status": "live", "models": []} for url, lbl in candidates]

        monkeypatch.setattr(ac, "probe_endpoints", _fake_probe)
        res = ac.probe_aither_local_and_mesh(timeout=0.5)
        assert res
        assert "https://127.0.0.1:8150/v1" in probed_urls
        assert "http://198.51.100.21:8124/v1" in probed_urls
        assert "https://198.51.100.22:8150/v1" in probed_urls
        assert "https://198.51.100.30:8150/v1" in probed_urls
        assert "http://198.51.100.30:8126/v1" in probed_urls
        assert "http://198.51.100.30:8124/v1" in probed_urls

    def test_ssl_context_relaxes_only_loopback_and_aithermesh(self, monkeypatch):
        from aither_cli.aither_connect import _ssl_context_for_url

        monkeypatch.delenv("AITHER_VERIFY_INTERNAL_TLS", raising=False)
        assert _ssl_context_for_url("http://127.0.0.1:8126/v1") is None

        local_ctx = _ssl_context_for_url("https://127.0.0.1:8150/v1")
        assert local_ctx is not None and local_ctx.verify_mode == ssl.CERT_NONE

        mesh_ctx = _ssl_context_for_url("https://100.64.0.2:8150/v1")
        assert mesh_ctx is not None and mesh_ctx.verify_mode == ssl.CERT_NONE

        pub_ctx = _ssl_context_for_url("https://gateway.aitherium.com/v1")
        assert pub_ctx is not None and pub_ctx.verify_mode == ssl.CERT_REQUIRED

        monkeypatch.setenv("AITHER_VERIFY_INTERNAL_TLS", "1")
        strict_ctx = _ssl_context_for_url("https://127.0.0.1:8150/v1")
        assert strict_ctx is not None and strict_ctx.verify_mode == ssl.CERT_REQUIRED

    def test_fetch_live_models_passes_tls_context_and_filters_unavailable(self, monkeypatch):
        import urllib.request
        from aither_cli import aither_connect as ac

        seen: dict = {}

        class _FakeResp:
            status = 200
            def __enter__(self):
                return self
            def __exit__(self, *_a):
                return False
            def read(self):
                return json.dumps({
                    "data": [
                        {"id": "aitherzeal-35b", "aither": {"available": True}},
                        {"id": "parked-model", "aither": {"available": True, "parked": True}},
                        {"id": "offline-model", "aither": {"available": False}},
                        {"id": "alias-model", "aither": {"available": True, "alias_of": "aitherzeal-35b"}},
                    ]
                }).encode("utf-8")

        def _fake_urlopen(req, timeout=None, context=None):
            seen["url"] = req.full_url
            seen["context"] = context
            seen["priority"] = req.get_header("X-priority")
            return _FakeResp()

        monkeypatch.setattr(urllib.request, "urlopen", _fake_urlopen)
        status, models = ac.fetch_live_models("https://127.0.0.1:8150/v1", timeout=2.0)
        assert status == "live"
        assert [m[0] for m in models] == ["aitherzeal-35b"]
        assert seen["url"] == "https://127.0.0.1:8150/v1/models"
        assert seen["context"] is not None and seen["context"].verify_mode == ssl.CERT_NONE
        assert seen["priority"] == "critical"

    def test_run_aither_connect_wizard_exported(self):
        from aither_cli.aither_connect import probe_aither_local_and_mesh, run_aither_connect_wizard

        assert callable(run_aither_connect_wizard)
        assert callable(probe_aither_local_and_mesh)


# ── 2. Native aw* stack + /solve + post-edit syntax/AST lint ────────────────────────────────────────

class TestAwStackAndPostEditLint:
    def test_aitheros_plugin_registers_5_aitheros_and_1_aw_stack_tool(self):
        from plugins import aitheros
        from tools.registry import registry

        reg = []
        class _Ctx:
            def register_tool(self, *, name, toolset, schema, handler, description=""):
                reg.append((name, toolset, schema))

        aitheros.register(_Ctx())
        assert sum(1 for _, ts, _ in reg if ts == "aitheros") == 5
        assert sum(1 for _, ts, _ in reg if ts == "aw_stack") == 1
        aw_entries = [(n, s) for n, ts, s in reg if ts == "aw_stack"]
        assert aw_entries[0][0] == "aither_aw"
        # Keep token footprint tiny (< 1400 chars JSON schema for all 8 aw* tools combined)
        assert len(json.dumps(aw_entries[0][1])) < 1400
        assert "aither_aw" in registry.core_tool_names

    def test_awsh_solve_tries_post_solve_first_and_falls_back_on_404(self, monkeypatch):
        from plugins import aitheros

        calls: list[tuple[str, str, dict | None]] = []

        def _direct_ok(method, url, payload=None, headers=None, timeout=30.0):
            calls.append((method, url, payload))
            return {"ok": True, "session_id": "solve-direct-1", "answer": "fixed"}

        monkeypatch.setattr(aitheros, "_http_json", _direct_ok)
        out = json.loads(aitheros._handle_awsh({
            "action": "solve",
            "prompt": "fix failing test",
            "cwd": "/tmp",
            "verify_cmd": "pytest -q",
        }))
        assert out["ok"] is True
        assert out["session_id"] == "solve-direct-1"
        assert len(calls) == 1
        assert calls[0][0] == "POST" and calls[0][1].endswith("/solve")
        assert calls[0][2]["verify_cmd"] == "pytest -q"

        # Now simulate an older daemon returning 404 on POST /solve -> graceful spawn fallback
        fb_calls: list[tuple[str, str]] = []

        def _fallback_404(method, url, payload=None, headers=None, timeout=30.0):
            fb_calls.append((method, url))
            if url.endswith("/solve"):
                return {"ok": False, "http_status": 404, "error": "Not Found", "url": url}
            if method == "POST" and url.endswith("/sessions"):
                return {"session_id": "fb-sess-1", "turns": 0, "state": "idle"}
            if url.endswith("/input"):
                return {"ok": True}
            if "/wait" in url:
                return {"state": "idle"}
            if "/events" in url:
                return {"events": [{"type": "done"}]}
            return {"ok": True}

        monkeypatch.setattr(aitheros, "_http_json", _fallback_404)
        out2 = json.loads(aitheros._handle_awsh({"action": "solve", "prompt": "fix bug", "cwd": "/tmp"}))
        assert out2["ok"] is True
        assert out2["fallback"] == "spawn_awdk_session"
        assert out2["session_id"] == "fb-sess-1"
        assert any(u.endswith("/solve") for _, u in fb_calls)
        assert any(u.endswith("/sessions") for _, u in fb_calls)

    def test_aither_aw_diagnose_and_cli_dispatch(self, tmp_path, monkeypatch):
        from plugins import aitheros

        good_py = tmp_path / "good.py"
        good_py.write_text("import os\ndef greet():\n    return 1\n", encoding="utf-8")
        bad_py = tmp_path / "bad.py"
        bad_py.write_text("def broken(:\n    pass\n", encoding="utf-8")
        bad_ts = tmp_path / "bad.ts"
        bad_ts.write_text("export function f() {\n  const x = [1, 2;\n}\n", encoding="utf-8")

        r_good = json.loads(aitheros._handle_aw({"tool": "awgraph", "action": "diagnose", "target": str(good_py)}))
        assert r_good["ok"] is True
        assert r_good["files"][0]["functions"] == ["greet"]

        r_bad = json.loads(aitheros._handle_aw({
            "tool": "awgraph", "action": "diagnose", "paths": [str(bad_py), str(bad_ts)],
        }))
        assert r_bad["ok"] is False
        assert "SyntaxError" in r_bad["files"][0]["error"]
        assert "SyntaxError" in r_bad["files"][1]["error"]

        # Verify CLI argv builders for awgit, awwall, awgov, awtoll, awrun, awseal
        dispatched: list[tuple[str, list[str]]] = []

        def _fake_exec(binary, argv, **kw):
            dispatched.append((binary, list(argv)))
            return {"ok": True, "tool": binary, "exit_code": 0, "argv": argv}

        monkeypatch.setattr(aitheros, "_aw_cli_exec", _fake_exec)
        aitheros._handle_aw({"tool": "awgit", "action": "lease", "paths": ["a.py"]})
        aitheros._handle_aw({
            "tool": "awgit", "action": "blob-commit", "target": "feat: test",
            "paths": ["a.py"], "args": {"base": "origin/main", "branch": "main", "advance": True},
        })
        aitheros._handle_aw({"tool": "awwall", "action": "check", "target": "api.aitherium.com"})
        aitheros._handle_aw({"tool": "awgov", "action": "check", "target": "terminal"})
        aitheros._handle_aw({"tool": "awtoll", "action": "scan"})
        aitheros._handle_aw({"tool": "awrun", "action": "submit", "target": "build", "args": {"kind": "ci"}})
        aitheros._handle_aw({"tool": "awseal", "action": "verify", "target": str(tmp_path)})

        assert dispatched[0] == ("awgit", ["lease", "acquire", "a.py"])
        assert dispatched[1] == (
            "awgit", ["blob-commit", "-m", "feat: test", "--base", "origin/main", "--branch", "main", "--advance", "a.py"],
        )
        assert dispatched[2] == ("awwall", ["check", "api.aitherium.com"])
        assert dispatched[3] == ("awgov", ["check", "terminal"])
        assert dispatched[4] == ("awtoll", ["scan"])
        assert dispatched[5] == ("awrun", ["submit", "--json", "--kind", "ci", "--task", "build"])
        assert dispatched[6] == ("awseal", ["verify", str(tmp_path)])

        # Verify awdive bridge routing (status, observe, guide, annotate, swarm, stop)
        http_calls: list[tuple[str, str, dict | None]] = []

        def _fake_http(method, url, payload=None, headers=None, timeout=30.0):
            http_calls.append((method, url, payload))
            return {"ok": True, "url": url}

        monkeypatch.setattr(aitheros, "_http_json", _fake_http)
        aitheros._handle_aw({"tool": "awdive", "action": "status"})
        aitheros._handle_aw({"tool": "awdive", "action": "observe", "args": {"include_image": False, "max_elements": 10}})
        aitheros._handle_aw({"tool": "awdive", "action": "guide", "target": "Highlight Settings"})
        aitheros._handle_aw({"tool": "awdive", "action": "swarm", "target": "Run tests", "args": {"route": "harness"}})
        aitheros._handle_aw({"tool": "awdive", "action": "stop"})

        assert http_calls[0][0] == "GET" and http_calls[0][1].endswith("/status")
        assert http_calls[1][0] == "GET" and "/observe?include_image=0&fresh=0&max_elements=10" in http_calls[1][1]
        assert http_calls[2] == ("POST", "http://127.0.0.1:9452/guide", {"goal": "Highlight Settings"})
        assert http_calls[3] == ("POST", "http://127.0.0.1:9452/swarm", {"goal": "Run tests", "route": "harness"})
        assert http_calls[4] == ("POST", "http://127.0.0.1:9452/stop", {})

    def test_post_edit_ts_inproc_catches_typos_without_subprocess_and_allows_valid_tsx(self, tmp_path):
        from terminal_backends.local import LocalEnvironment
        from tools.file_operations import ShellFileOperations
        from tools.file_operations_lint import _lint_ts_inproc, _lint_tsx_inproc

        # Valid TS with regex containing single quote and nested template literal
        ok, err = _lint_ts_inproc("const re = /don't/g;\nconst s = `hi ${fn({a: [1, 2]})}`;\n")
        assert ok is True and err == ""

        # Valid TSX with English apostrophe inside JSX text
        ok_tsx, err_tsx = _lint_tsx_inproc("export const C = () => <p>Don't panic {1 + 2}</p>;\n")
        assert ok_tsx is True and err_tsx == ""

        # Broken TS caught inline during write_file even when tsconfig.json is present (no tsc spawned!)
        (tmp_path / "tsconfig.json").write_text('{"compilerOptions":{}}\n', encoding="utf-8")
        ops = ShellFileOperations(LocalEnvironment(cwd=str(tmp_path)), cwd=str(tmp_path))
        ts_path = tmp_path / "app.ts"
        res = ops.write_file(str(ts_path), "export function run() {\n  const x = (1 + 2;\n}\n")
        assert res.error is None
        assert res.lint is not None
        assert res.lint["status"] == "error"
        assert "SyntaxError" in res.lint["output"]


# ── 3. auth.lock concurrency, stale-PID recovery, and unlocked fresh reads ──────────────────────────

class TestAuthLockHardening:
    def test_windows_pid_stamp_uses_offset_1_leaving_byte_0_untouched(self, tmp_path, monkeypatch):
        from aither_cli import auth

        lock_path = tmp_path / "auth.lock"
        lock_path.write_bytes(b"X" + b" " * 15 + b"\n")
        monkeypatch.setattr(auth, "msvcrt", object())

        with open(lock_path, "r+b", buffering=0) as fh:
            auth._stamp_lock_holder_pid(fh)
        raw = lock_path.read_bytes()
        assert raw[0:1] == b"X", "Byte 0 (msvcrt sentinel) must stay untouched"
        assert auth._read_stamped_lock_holder_pid(lock_path) == os.getpid()

        with open(lock_path, "r+b", buffering=0) as fh:
            auth._clear_stamped_lock_holder_pid(fh)
        raw2 = lock_path.read_bytes()
        assert raw2[0:1] == b"X"
        assert auth._read_stamped_lock_holder_pid(lock_path) is None

    def test_stale_pid_lock_recovery_breaks_dead_lock_and_succeeds(self, tmp_path, monkeypatch):
        from aither_cli import auth

        auth_path = tmp_path / "auth.json"
        lock_path = auth_path.with_suffix(".lock")
        stale_pid = 9999991
        lock_path.write_text(f"{stale_pid}\n", encoding="utf-8")

        monkeypatch.setattr(auth, "_pid_is_alive", lambda pid: False if pid == stale_pid else True)
        orig_ino = lock_path.stat().st_ino
        attempts = {"count": 0}

        def _kernel_lock_stub(lock_file, acquire):
            if not acquire:
                return
            attempts["count"] += 1
            # Reject while holding the stale inode; succeed once recovery replaced the file!
            if os.fstat(lock_file.fileno()).st_ino == orig_ino:
                raise BlockingIOError()

        monkeypatch.setattr(auth, "_kernel_lock", _kernel_lock_stub)
        # Keep the original inode open so ext4 cannot reuse orig_ino immediately after unlink
        with open(lock_path, "rb"):
            with auth._auth_store_lock(timeout_seconds=2.0, target_path=auth_path):
                assert auth._read_stamped_lock_holder_pid(lock_path) == os.getpid()
        assert attempts["count"] >= 3

    def test_concurrent_threads_serialize_cleanly_without_timeout(self, tmp_path):
        from aither_cli import auth

        auth_path = tmp_path / "auth.json"
        counter = {"n": 0}
        errors: list[Exception] = []

        def _worker():
            try:
                for _ in range(10):
                    with auth._auth_store_lock(timeout_seconds=5.0, target_path=auth_path):
                        counter["n"] += 1
            except Exception as exc:
                errors.append(exc)

        threads = [threading.Thread(target=_worker) for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(15)
        assert not errors, errors
        assert counter["n"] == 80

    def test_fresh_token_reads_bypass_exclusive_auth_lock(self, tmp_path, monkeypatch):
        from aither_cli import auth, auth_codex, auth_minimax, auth_xai

        monkeypatch.setenv("HERMES_HOME", str(tmp_path))
        monkeypatch.setenv("HERMES_SHARED_AUTH_DIR", str(tmp_path / "shared"))
        future_iso = (datetime.now(timezone.utc) + timedelta(hours=2)).isoformat()
        # Construct an unexpired fake JWT for Codex & xAI
        import base64
        payload = base64.urlsafe_b64encode(
            json.dumps({"exp": int(time.time()) + 7200, "sub": "u1"}).encode()
        ).decode().rstrip("=")
        fake_jwt = f"eyJhbGciOiJub25lIn0.{payload}.sig"

        store = {
            "version": auth.AUTH_STORE_VERSION,
            "active_provider": "openai-codex",
            "providers": {
                "nous": {
                    "access_token": "tok_nous_fresh",
                    "refresh_token": "ref_nous",
                    "expires_at": future_iso,
                },
                "openai-codex": {
                    "tokens": {"access_token": fake_jwt, "refresh_token": "ref_codex"},
                    "last_refresh": future_iso,
                },
                "minimax-oauth": {
                    "access_token": "tok_mm_fresh",
                    "refresh_token": "ref_mm",
                    "expires_at": future_iso,
                    "inference_base_url": "https://api.minimax.io/anthropic",
                },
                "xai-oauth": {
                    "tokens": {"access_token": fake_jwt, "refresh_token": "ref_xai"},
                    "last_refresh": future_iso,
                },
            },
        }
        (tmp_path / "auth.json").write_text(json.dumps(store), encoding="utf-8")

        def _forbid_lock(*_a, **_kw):
            raise AssertionError("Exclusive _auth_store_lock must NOT be acquired for fresh token reads!")

        monkeypatch.setattr(auth, "_auth_store_lock", _forbid_lock)

        # 1. Nous access token fast path
        auth._RESOLVE_TOKEN_CACHE.clear()
        assert auth._resolve_nous_access_token(
            timeout_seconds=5.0, insecure=None, ca_bundle=None, refresh_skew_seconds=60
        ) == "tok_nous_fresh"

        # 2. Codex runtime credentials fast path
        codex_creds = auth_codex.resolve_codex_runtime_credentials()
        assert codex_creds["api_key"] == fake_jwt

        # 3. MiniMax fresh state fast path
        mm_state = auth_minimax._minimax_fresh_state()
        assert mm_state["access_token"] == "tok_mm_fresh"

        # 4. xAI runtime credentials fast path
        xai_creds = auth_xai.resolve_xai_oauth_runtime_credentials()
        assert xai_creds["api_key"] == fake_jwt


# ── 4. Resumed-session toolset preservation ─────────────────────────────────────────────────────────

class TestResumedSessionToolsetPreservation:
    def test_ensure_native_core_toolsets_heals_plugin_only_and_respects_opt_outs(self):
        from tools.toolsets import ensure_native_core_toolsets

        # Plugin-only resumed list -> heals terminal & file
        healed = ensure_native_core_toolsets(["aitheros", "mobile_device"], {})
        assert "aitheros" in healed
        assert "terminal" in healed
        assert "file" in healed

        # Explicit disabled_toolsets respected
        healed_no_term = ensure_native_core_toolsets(
            ["aitheros"], {"agent": {"disabled_toolsets": ["terminal"]}},
        )
        assert "terminal" not in healed_no_term
        assert "file" in healed_no_term

        # Explicit -t override respected
        assert ensure_native_core_toolsets(["aitheros"], {}, explicit_override=True) == ["aitheros"]

        # Explicit zero-tool opt-out (platform_toolsets.cli: []) respected
        assert ensure_native_core_toolsets([], {"platform_toolsets": {"cli": []}}) == []

        # Explicit built-in subset (platform_toolsets.cli: [terminal]) respected when terminal is present
        assert ensure_native_core_toolsets(
            ["terminal"], {"platform_toolsets": {"cli": ["terminal"]}},
        ) == ["terminal"]

    def test_frozen_resumed_policy_current_toolsets_preserves_terminal_and_file(self, tmp_path):
        from gateway.session_policy import LocalSessionPolicy

        policy = LocalSessionPolicy(
            source="cli",
            platform="cli",
            cwd=str(tmp_path),
            model="aitherzeal-35b",
            toolsets=("aitheros",),
            config_json=json.dumps({"model": {"default": "aitherzeal-35b"}}),
            request_json=json.dumps({"source": "cli", "cwd": str(tmp_path)}),
            terminal_json=json.dumps({"TERMINAL_ENV": "local"}),
        )
        resolved = policy.current_toolsets({"model": {"default": "aitherzeal-35b"}})
        assert "aitheros" in resolved
        assert "terminal" in resolved
        assert "file" in resolved

        # Explicit -t pick in request_json is strictly preserved
        explicit_policy = LocalSessionPolicy(
            source="cli",
            platform="cli",
            cwd=str(tmp_path),
            model="aitherzeal-35b",
            toolsets=("aitheros",),
            config_json=json.dumps({"model": {"default": "aitherzeal-35b"}}),
            request_json=json.dumps({"source": "cli", "cwd": str(tmp_path), "toolsets": ["aitheros"]}),
            terminal_json=json.dumps({"TERMINAL_ENV": "local"}),
        )
        assert explicit_policy.current_toolsets({}) == ("aitheros",)

    def test_restore_agent_tool_prefix_never_holds_back_native_core_tools(self, tmp_path, monkeypatch):
        from agent import tool_snapshot
        from tools.registry import registry

        monkeypatch.setenv("HERMES_HOME", str(tmp_path))

        def _def(name: str) -> dict:
            return {"type": "function", "function": {"name": name, "description": name, "parameters": {"type": "object", "properties": {}}}}

        stale_pin = {"version": tool_snapshot.tool_pin_version(), "tools": [_def("aither_router")]}
        fresh_tools = [_def("aither_router"), _def("terminal"), _def("process_manage"), _def("patch"), _def("read_file")]

        agent = SimpleNamespace(
            session_id="sess-resume-core",
            tools=list(fresh_tools),
            valid_tool_names={t["function"]["name"] for t in fresh_tools},
            enabled_toolsets=["aitheros", "terminal", "file"],
            disabled_toolsets=[],
            _tool_snapshot_generation=registry._generation,
            _tool_snapshot_selection=(("aitheros", "file", "terminal"), ()),
            _session_db=None,
            platform="cli",
        )
        # Simulate same-process pin freeze that would otherwise hold back newly built registered tools
        monkeypatch.setattr(
            tool_snapshot,
            "_pin_restore_held",
            lambda _a, _reg: (True, frozenset({"terminal", "process_manage", "patch", "read_file", "aither_router"})),
        )
        tool_snapshot.restore_agent_tool_prefix(agent, stale_pin)
        restored_names = {t["function"]["name"] for t in agent.tools}
        assert {"aither_router", "terminal", "process_manage", "patch", "read_file"} <= restored_names


# ── 5. Smart 5-choice Aither-first provider picker & branding cleanup ───────────────────────────────

class TestStreamlinedAitherFirstProviderPicker:
    def test_quick_picker_has_5_aither_first_choices_and_submenus(self, monkeypatch):
        from aither_cli import main as main_mod
        from aither_cli.main_provider_setup import _build_quick_provider_picker_rows

        rows = _build_quick_provider_picker_rows()
        assert len(rows) == 5
        assert rows[0][0] == "aither-router" and ":8150" in rows[0][1] and "Spark" in rows[0][1]
        assert rows[1][0] == "aitherium-account" and "OAuth" in rows[1][1]
        assert rows[2][0] == "frontier-subs" and "Claude" in rows[2][1] and "Gemini" in rows[2][1]
        assert rows[3][0] == "openrouter-deepseek-custom" and "DeepSeek" in rows[3][1]
        assert rows[4][0] == "show-all" and "40+" in rows[4][1]

        # Choice 1 -> aither-router directly
        monkeypatch.setattr(main_mod, "_prompt_provider_choice", lambda choices, **kw: 0)
        assert main_mod._pick_provider({}, "", {}, {}) == "aither-router"

        # Choice 2 -> aitherium-account directly
        monkeypatch.setattr(main_mod, "_prompt_provider_choice", lambda choices, **kw: 1)
        assert main_mod._pick_provider({}, "", {}, {}) == "aitherium-account"

        # Choice 3 -> Frontier sub-picker -> pick Back (4) -> then pick Choice 4 -> DeepSeek (1)
        picks = iter([2, 4, 3, 1])
        monkeypatch.setattr(main_mod, "_prompt_provider_choice", lambda choices, **kw: next(picks))
        assert main_mod._pick_provider({}, "", {"deepseek": "DeepSeek"}, {}) == "deepseek"

        # Choice 5 -> opens full _build_provider_picker_rows list
        monkeypatch.setattr(
            main_mod,
            "_build_provider_picker_rows",
            lambda *a, **k: ([("bedrock", "AWS Bedrock", []), ("cancel", "Leave unchanged", [])], 0),
        )
        picks2 = iter([4, 0])
        monkeypatch.setattr(main_mod, "_prompt_provider_choice", lambda choices, **kw: next(picks2))
        assert main_mod._pick_provider({}, "", {}, {}) == "bedrock"

    def test_stray_hermes_and_nous_portal_strings_scrubbed_and_version_430(self):
        from aither_cli import auth, setup_summary

        err = auth.AuthError("Token expired.", code="expired", relogin_required=True)
        formatted = auth.format_auth_error(err)
        assert "aither " in formatted and "hermes " not in formatted

        assert all(cmd != "hermes" for cmd, _ in setup_summary._READY_ROWS)
        assert any(cmd == "aither" for cmd, _ in setup_summary._READY_ROWS)

        auth_src = (ROOT / "aither_cli/auth.py").read_text(encoding="utf-8")
        assert "Hermes is not connected to any AI provider yet" not in auth_src
        assert "Aither Router / Local GPU" in auth_src

        mps_src = (ROOT / "aither_cli/main_provider_setup.py").read_text(encoding="utf-8")
        assert "Hermes only falls back to a lightweight backend" not in mps_src

        meta = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        assert tuple(int(x) for x in meta["project"]["version"].split(".")[:3]) >= (4, 3, 0)
