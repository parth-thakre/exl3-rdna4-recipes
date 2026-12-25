#!/usr/bin/env python3
"""
Core security, proxy, metrics, and CLI tests for serve/tabby_telemetry.py.
Standard library only; runs against dashboard/scripts/mock_tabby.py on ephemeral ports.

    python3 serve/test_tabby_telemetry.py
"""

from __future__ import annotations

import contextlib
import http.client
import http.server
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any, Dict, Iterator, List, Optional, Tuple

SERVE_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(SERVE_DIR)
sys.path.insert(0, SERVE_DIR)
import tabby_telemetry as tt  # noqa: E402
from test_helpers import (  # noqa: E402
    find_free_port,
    http_req,
    parse_sse_data_frames,
    running_proc,
    serve_http,
)

TELEMETRY_SCRIPT = os.path.join(SERVE_DIR, "tabby_telemetry.py")
MOCK_SCRIPT = os.path.join(REPO_ROOT, "dashboard", "scripts", "mock_tabby.py")

TEST_API_KEY = "sk-test-secret-do-not-log-987654321"
TEST_ADMIN_KEY = "sk-admin-secret-do-not-log-123456789"
TEST_TOKEN = "telemetry-secret-token-xyz"
TEST_MODEL = "Qwen4-35B-A3B-EXL3-3.65bpw"
TEST_DRAFT = "Qwen4-35B-A3B-DFlash2-bf16"

PROM_METRIC_LINE_RE = re.compile(
    r'^[a-zA-Z_:][a-zA-Z0-9_:]*(\{[a-zA-Z_][a-zA-Z0-9_]*="([^"\\]|\\.)*"'
    r'(,[a-zA-Z_][a-zA-Z0-9_]*="([^"\\]|\\.)*")*\})?\s+[-+]?[0-9]+(\.[0-9]+)?([eE][-+]?[0-9]+)?$'
)


def extract_stream_text(frames: List[str]) -> Tuple[str, str, Optional[Dict[str, Any]]]:
    reasoning: List[str] = []
    content: List[str] = []
    usage: Optional[Dict[str, Any]] = None
    for f in frames:
        if f == "[DONE]":
            continue
        obj = json.loads(f)
        if isinstance(obj.get("usage"), dict):
            usage = obj["usage"]
        delta = ((obj.get("choices") or [{}])[0]).get("delta") or {}
        if delta.get("reasoning_content"):
            reasoning.append(delta["reasoning_content"])
        if delta.get("content"):
            content.append(delta["content"])
    return "".join(reasoning), "".join(content), usage


def make_synthetic_drm_root(base_dir: str, vram_used_mib: int, vram_total_mib: int, junc_c: int, junc_crit_c: int) -> str:
    drm = os.path.join(base_dir, "drm")
    dev = os.path.join(drm, "card0", "device")
    hwmon = os.path.join(dev, "hwmon", "hwmon0")
    os.makedirs(hwmon, exist_ok=True)
    for rel, val in (
        ("vendor", "0x1002"), ("product_name", "Synthetic RX 9070 XT"),
        ("mem_info_vram_total", str(vram_total_mib * 1024 * 1024)),
        ("mem_info_vram_used", str(vram_used_mib * 1024 * 1024)),
        ("gpu_busy_percent", "92"),
        ("hwmon/hwmon0/temp2_label", "junction"),
        ("hwmon/hwmon0/temp2_input", str(junc_c * 1000)),
        ("hwmon/hwmon0/temp2_crit", str(junc_crit_c * 1000)),
        ("hwmon/hwmon0/power1_average", "295000000"),
    ):
        with open(os.path.join(dev, rel), "w") as f:
            f.write(val + "\n")
    return drm


def run_all_tests() -> None:
    passed: List[str] = []

    def check(name: str, fn) -> None:
        fn()
        passed.append(name)
        print(f"PASS  {name}", flush=True)

    with tempfile.TemporaryDirectory(prefix="exl3-telemetry-test-") as tmpdir:
        mock_port = find_free_port()
        proxy_port = find_free_port()
        log_dir = os.path.join(tmpdir, "state")
        no_gpu = os.path.join(tmpdir, "no-drm")
        os.makedirs(no_gpu)
        auth = {"Authorization": f"Bearer {TEST_API_KEY}"}

        @contextlib.contextmanager
        def collector(name: str, upstream_port: int = 9, token: Optional[str] = None) -> Iterator[Tuple[Any, int]]:
            state = tt.TelemetryState(
                "127.0.0.1:0", f"http://127.0.0.1:{upstream_port}", os.path.join(tmpdir, name), token=token, drm_root=no_gpu
            )
            server = tt.make_server(state)
            threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
            try:
                yield state, server.server_address[1]
            finally:
                server.shutdown()
                server.server_close()

        def raw_req(port: int, data: bytes) -> bytes:
            with socket.create_connection(("127.0.0.1", port), timeout=5.0) as s:
                s.sendall(data)
                out = b""
                while chunk := s.recv(65536):
                    out += chunk
                return out

        mock_argv = [
            sys.executable, MOCK_SCRIPT, "--port", str(mock_port),
            "--api-key", TEST_API_KEY, "--admin-key", TEST_ADMIN_KEY,
            "--tps", "120", "--ttft-ms", "30",
            "--model-name", TEST_MODEL, "--draft-model", TEST_DRAFT,
        ]
        proxy_argv = [
            sys.executable, TELEMETRY_SCRIPT,
            "--listen", f"127.0.0.1:{proxy_port}",
            "--upstream", f"http://127.0.0.1:{mock_port}",
            "--log-dir", log_dir, "--gpu-interval", "0.2", "--upstream-key", TEST_API_KEY,
        ]

        with running_proc(mock_argv, ready_port=mock_port, ready_path="/health"), running_proc(
            proxy_argv, ready_port=proxy_port, ready_path="/api/status"
        ):
            # 1. Streaming SSE & non-streaming passthrough, usage injection/opt-out, 401 & privacy
            def test_proxy_passthrough_and_privacy() -> None:
                req_body = {
                    "model": TEST_MODEL,
                    "messages": [{"role": "user", "content": "Stream fidelity check"}],
                    "stream": True, "stream_options": {"include_usage": True}, "max_tokens": 14,
                }
                st_d, _, raw_d = http_req(mock_port, "POST", "/v1/chat/completions", headers=auth, body=req_body)
                assert st_d == 200
                r_direct, c_direct, _ = extract_stream_text(parse_sse_data_frames(raw_d))

                conn = http.client.HTTPConnection("127.0.0.1", proxy_port, timeout=15.0)
                conn.request(
                    "POST", "/v1/chat/completions",
                    body=json.dumps(req_body).encode("utf-8"),
                    headers={**auth, "Content-Type": "application/json", "User-Agent": "pi/1.10"},
                )
                resp = conn.getresponse()
                assert resp.status == 200 and "text/event-stream" in (resp.getheader("Content-Type") or "")
                chunks: List[bytes] = []
                while ch := resp.read1(4096):
                    chunks.append(ch)
                conn.close()
                r_proxy, c_proxy, u_proxy = extract_stream_text(parse_sse_data_frames(b"".join(chunks)))
                assert (r_proxy, c_proxy) == (r_direct, c_direct) and len(chunks) >= 5
                assert u_proxy and u_proxy["completion_tokens"] > 0

                # Non-streaming + automatic include_usage injection + explicit include_usage: false respected
                st, _, raw = http_req(
                    proxy_port, "POST", "/v1/chat/completions",
                    headers={**auth, "User-Agent": "opencode/2.6"},
                    body={"model": TEST_MODEL, "messages": [{"role": "user", "content": "Non-stream"}], "stream": False, "max_tokens": 10},
                )
                assert st == 200 and json.loads(raw)["object"] == "chat.completion"

                for opts, want_usage in ((None, True), ({"include_usage": False}, False)):
                    body = {
                        "model": TEST_MODEL, "messages": [{"role": "user", "content": "Usage opt"}],
                        "stream": True, "enable_thinking": False, "max_tokens": 6,
                    }
                    if opts is not None:
                        body["stream_options"] = opts
                    st_u, _, raw_u = http_req(proxy_port, "POST", "/v1/chat/completions", headers=auth, body=body)
                    assert st_u == 200
                    _, text, u = extract_stream_text(parse_sse_data_frames(raw_u))
                    assert text and (u is not None) == want_usage, (opts, u)

                # Auth 401 passthrough untouched
                st_401, _, raw_401 = http_req(
                    proxy_port, "POST", "/v1/chat/completions",
                    headers={"Authorization": "Bearer wrong-key-xyz"},
                    body={"model": TEST_MODEL, "messages": [{"role": "user", "content": "hi"}]},
                )
                assert st_401 == 401 and json.loads(raw_401) == {"detail": "Invalid API key"}

                # Wait for post-response JSONL writes (including the 401 record), then check schema & privacy
                log_file = os.path.join(log_dir, "requests.jsonl")
                raw_text, recs = "", []
                deadline = time.monotonic() + 3.0
                while time.monotonic() < deadline:
                    if os.path.isfile(log_file):
                        raw_text = open(log_file, encoding="utf-8").read()
                        recs = [json.loads(ln) for ln in raw_text.splitlines() if ln.strip()]
                        if any(r.get("status") == 401 for r in recs) and {"pi/1.10", "opencode/2.6"} <= {r.get("ua") for r in recs}:
                            break
                    time.sleep(0.02)
                assert any(r.get("status") == 401 for r in recs), "401 record never landed in requests.jsonl"
                for secret in (TEST_API_KEY, "wrong-key-xyz", "Stream fidelity check"):
                    assert secret not in raw_text, f"leaked {secret!r}"
                by_ua = {r["ua"]: r for r in recs}
                pi_rec, oc_rec = by_ua["pi/1.10"], by_ua["opencode/2.6"]
                assert pi_rec["client"] == "pi" and pi_rec["ttft_ms"] > 0 and pi_rec["decode_tps"] > 0
                assert pi_rec["draft_accepted"] > 0 and "prompt" not in pi_rec
                assert oc_rec["client"] == "opencode" and oc_rec["stream"] is False and oc_rec["completion_tokens"] > 0

            check("Streaming/non-streaming passthrough, usage injection/opt-out, 401 & privacy", test_proxy_passthrough_and_privacy)

            # 2. Attribution headers stripped upstream & /run/<id>/v1/... path
            def test_attribution_headers_and_run_path() -> None:
                seen_headers: Dict[str, str] = {}

                class CaptureHandler(http.server.BaseHTTPRequestHandler):
                    log_message = lambda self, *a: None

                    def do_GET(self):
                        seen_headers.clear()
                        seen_headers.update({k.lower(): v for k, v in self.headers.items()})
                        body = json.dumps({"path": self.path}).encode("utf-8")
                        self.send_response(200)
                        self.send_header("Content-Type", "application/json")
                        self.send_header("Content-Length", str(len(body)))
                        self.end_headers()
                        self.wfile.write(body)

                with serve_http(CaptureHandler) as cap_port, collector("cap-state", cap_port) as (_, cap_proxy_port):
                    st, _, raw = http_req(
                        cap_proxy_port, "GET", "/run/my-run-42/v1/models",
                        headers={"X-Client": "bench-bot", "X-Run-Id": "hdr-run", "X-Tag": "sweep-a", "X-API-Key": "keep-me"},
                    )
                    assert st == 200 and json.loads(raw)["path"] == "/v1/models"
                    for stripped in ("x-client", "x-run-id", "x-tag"):
                        assert stripped not in seen_headers, seen_headers
                    assert seen_headers.get("x-api-key") == "keep-me"

                body = {"model": TEST_MODEL, "messages": [{"role": "user", "content": "Attr"}], "stream": False, "max_tokens": 5}
                assert http_req(
                    proxy_port, "POST", "/v1/chat/completions",
                    headers={**auth, "X-Client": "custom-agent", "X-Run-Id": "run-hdr-1", "X-Tag": "exp-v1"}, body=body
                )[0] == 200
                assert http_req(proxy_port, "POST", "/run/run-path-2/v1/chat/completions", headers=auth, body=body)[0] == 200
                l1, l2 = [], []
                deadline = time.monotonic() + 3.0
                while time.monotonic() < deadline:
                    l1 = json.loads(http_req(proxy_port, "GET", "/api/logs?run_id=run-hdr-1&tag=exp-v1&client=custom-agent")[2])["requests"]
                    l2 = json.loads(http_req(proxy_port, "GET", "/api/logs?run_id=run-path-2")[2])["requests"]
                    if len(l1) == 1 and len(l2) == 1:
                        break
                    time.sleep(0.02)
                assert len(l1) == 1 and l1[0]["client"] == "custom-agent" and l1[0]["tag"] == "exp-v1"
                assert len(l2) == 1 and l2[0]["run_id"] == "run-path-2" and l2[0]["path"] == "/v1/chat/completions"

            check("Attribution headers stripped upstream & /run/<id>/ path filtering", test_attribution_headers_and_run_path)

            # 3. Summary math (token-weighted gen_tps) & window filters (15m vs all)
            def test_summary_math_and_windows() -> None:
                old_ms = int((time.time() - 3 * 3600) * 1000)
                old_rec = {
                    "id": "req-old-hist", "ts": time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(old_ms / 1000.0)),
                    "ts_ms": old_ms, "client": "aider", "ua": "aider/0.80", "run_id": "old-run", "tag": "historic",
                    "path": "/v1/chat/completions", "model": TEST_MODEL, "stream": False, "status": 200, "error": None,
                    "finish_reason": "stop", "prompt_tokens": 100, "completion_tokens": 50, "cached_tokens": 0,
                    "total_tokens": 150, "ttft_ms": 50.0, "duration_ms": 550.0, "decode_tps": 100.0, "prefill_tps": 2000.0,
                    "draft_accepted": 0, "draft_total": 0, "tools": False, "tool_calls": 0, "reasoning_effort": None, "max_tokens": 64,
                }
                log_file = os.path.join(log_dir, "requests.jsonl")
                with open(log_file, "a", encoding="utf-8") as f:
                    f.write(json.dumps(old_rec) + "\n")

                summary = json.loads(http_req(proxy_port, "GET", "/api/metrics/summary")[2])
                assert summary["all_time"]["requests"] == summary["session"]["requests"] + 1
                all_recs = [json.loads(line) for line in open(log_file, encoding="utf-8") if line.strip()]
                w_num = sum(float(r["decode_tps"]) * (int(r.get("completion_tokens") or 0) or 1) for r in all_recs if (r.get("decode_tps") or 0) > 0)
                w_den = sum((int(r.get("completion_tokens") or 0) or 1) for r in all_recs if (r.get("decode_tps") or 0) > 0)
                assert abs(summary["all_time"]["gen_tps"]["avg"] - round(w_num / w_den, 2)) <= 0.02
                assert summary["all_time"]["decode_tps_mean"] == summary["all_time"]["gen_tps"]["avg"]

                s15 = json.loads(http_req(proxy_port, "GET", "/api/metrics/summary?window=15m")[2])
                sall = json.loads(http_req(proxy_port, "GET", "/api/metrics/summary?window=all")[2])
                assert "old-run" not in s15["by_run"] and "old-run" in sall["by_run"]

            check("Summary math (token-weighted gen_tps) & window filters (15m vs all)", test_summary_math_and_windows)

            # 4. /api/metrics/series alignment & Prometheus /metrics format
            def test_series_and_prometheus() -> None:
                fields = "gen_tps,prefill_tps,ttft_ms,requests,prompt_tokens,completion_tokens,concurrency,vram_used_mib"
                data = json.loads(http_req(proxy_port, "GET", f"/api/metrics/series?window=5m&step=10s&fields={fields}")[2])
                t = data["t"]
                assert len(t) >= 20 and all(t[i] < t[i + 1] for i in range(len(t) - 1))
                for f in fields.split(","):
                    assert len(data[f]) == len(t), f
                assert sum(data["requests"]) >= 5

                st, hdrs, raw = http_req(proxy_port, "GET", "/metrics")
                assert st == 200 and "text/plain" in hdrs.get("content-type", "")
                lines = [ln for ln in raw.decode("utf-8").splitlines() if ln and not ln.startswith("# ")]
                for ln in lines:
                    assert PROM_METRIC_LINE_RE.match(ln), f"invalid Prometheus line: {ln!r}"
                for prefix in ("exl3_requests_total{", 'exl3_tokens_total{kind="completion"}', "exl3_gen_tps{", "exl3_ttft_ms"):
                    assert any(ln.startswith(prefix) for ln in lines), prefix

            check("GET /api/metrics/series alignment & GET /metrics Prometheus format", test_series_and_prometheus)

            # 5. POST /api/probe (code & tool) & healthy GET /api/health
            def test_probe_and_health() -> None:
                p1 = json.loads(http_req(proxy_port, "POST", "/api/probe", headers=auth, body={"kind": "code", "max_tokens": 10, "run_id": "probe-1"})[2])
                assert p1["ok"] is True and p1["kind"] == "code" and p1["completion_tokens"] > 0 and p1["gen_tps"] > 0
                p2 = json.loads(http_req(proxy_port, "POST", "/api/probe", headers=auth, body={"kind": "tool", "max_tokens": 24})[2])
                assert p2["ok"] is True and p2["tool_call_ok"] is True
                recs = json.loads(http_req(proxy_port, "GET", "/api/logs?client=probe&run_id=probe-1")[2])["requests"]
                assert len(recs) == 1 and recs[0]["client"] == "probe"

                h = json.loads(http_req(proxy_port, "GET", "/api/health", headers=auth)[2])
                assert h["ok"] is True and h["upstream"]["reachable"] is True
                assert (h["model"]["id"], h["model"]["draft"]) == (TEST_MODEL, TEST_DRAFT) and h["kv"]["max"] > 0

            check("POST /api/probe (code & tool) & healthy /api/health", test_probe_and_health)

            # 6. Client disconnect mid-stream is logged and releases in-flight
            def test_client_disconnect() -> None:
                s = socket.create_connection(("127.0.0.1", proxy_port), timeout=5.0)
                body = json.dumps({"model": TEST_MODEL, "messages": [{"role": "user", "content": "Disconnect"}], "stream": True, "max_tokens": 35}).encode()
                s.sendall((
                    f"POST /v1/chat/completions HTTP/1.1\r\nHost: 127.0.0.1:{proxy_port}\r\n"
                    f"Authorization: Bearer {TEST_API_KEY}\r\nX-Run-Id: disc-run\r\n"
                    f"Content-Type: application/json\r\nContent-Length: {len(body)}\r\n\r\n"
                ).encode() + body)
                assert b"200" in s.recv(1024)
                s.close()
                deadline = time.monotonic() + 3.0
                while time.monotonic() < deadline:
                    recs = json.loads(http_req(proxy_port, "GET", "/api/logs?run_id=disc-run&status=error")[2])["requests"]
                    if recs and recs[0].get("error") == "client disconnected":
                        assert "exl3_concurrency 0\n" in http_req(proxy_port, "GET", "/metrics")[2].decode()
                        return
                    time.sleep(0.05)
                raise AssertionError("client disconnect not logged")

            check("Client disconnect mid-stream logged & releases concurrency", test_client_disconnect)

            # 7. CLI `summary --json`, `run -- curl ...`, and unreachable non-zero exit
            def test_cli_summary_and_run() -> None:
                res = subprocess.run([sys.executable, TELEMETRY_SCRIPT, "summary", "--url", f"http://127.0.0.1:{proxy_port}", "--json"],
                                     capture_output=True, text=True, timeout=10)
                assert res.returncode == 0 and "session" in json.loads(res.stdout), res.stderr

                curl_cmd = (
                    f'curl -sS -f "$OPENAI_BASE_URL/chat/completions" -H "Authorization: Bearer {TEST_API_KEY}" '
                    f'-H "Content-Type: application/json" -d \'{{"model":"{TEST_MODEL}","messages":[{{"role":"user","content":"CLI"}}],"stream":false,"max_tokens":6}}\''
                )
                res_run = subprocess.run(
                    [sys.executable, TELEMETRY_SCRIPT, "run", "--url", f"http://127.0.0.1:{proxy_port}", "--", "sh", "-c", curl_cmd],
                    capture_output=True, text=True, timeout=15,
                )
                assert res_run.returncode == 0, res_run.stderr
                rdata = json.loads(res_run.stdout)
                assert rdata["ok"] is True and rdata["requests"] == 1 and rdata["completion_tokens"] > 0

                res_dead = subprocess.run(
                    [sys.executable, TELEMETRY_SCRIPT, "status", "--url", f"http://127.0.0.1:{find_free_port()}", "--json"],
                    capture_output=True, text=True, timeout=5,
                )
                assert res_dead.returncode != 0

            check("CLI `summary --json`, `run -- curl ...`, and unreachable exit code", test_cli_summary_and_run)

        # 8. Dead upstream (502), --token / env enforcement, non-loopback refusal, & /api/health warnings
        def test_dead_upstream_token_and_health_warnings() -> None:
            warn_port = find_free_port()
            syn_drm = make_synthetic_drm_root(tmpdir, vram_used_mib=16000, vram_total_mib=16304, junc_c=105, junc_crit_c=110)
            env = {**os.environ, "EXL3_DRM_ROOT": syn_drm, "EXL3_TELEMETRY_TOKEN": TEST_TOKEN}
            with running_proc(
                [sys.executable, TELEMETRY_SCRIPT, "--listen", f"127.0.0.1:{warn_port}",
                 "--upstream", f"http://127.0.0.1:{find_free_port()}", "--log-dir", os.path.join(tmpdir, "warn-state"), "--gpu-interval", "0.2"],
                env=env, ready_port=warn_port, ready_path="/api/status", ready_headers={"X-Telemetry-Token": TEST_TOKEN},
            ):
                assert http_req(warn_port, "GET", "/api/status")[0] == 401
                assert http_req(warn_port, "GET", "/api/status?token=wrong")[0] == 401
                assert http_req(warn_port, "GET", f"/api/status?token={TEST_TOKEN}")[0] == 200
                st_opt, hdrs_opt, _ = http_req(warn_port, "OPTIONS", "/api/status", headers={"Origin": "http://127.0.0.1:8080"})
                assert st_opt == 200 and hdrs_opt.get("access-control-allow-origin") == "*"

                st_502, _, raw_502 = http_req(warn_port, "POST", "/v1/chat/completions", body={"model": TEST_MODEL, "messages": [{"role": "user", "content": "dead"}]})
                assert st_502 == 502 and "upstream unreachable:" in json.loads(raw_502)["error"]["message"]

                hlth = json.loads(http_req(warn_port, "GET", "/api/health", headers={"X-Telemetry-Token": TEST_TOKEN})[2])
                assert hlth["ok"] is False and hlth["upstream"]["reachable"] is False
                warns = " | ".join(hlth["warnings"])
                for needle in ("upstream unreachable", "VRAM free < 512 MiB", "junction temp within 10"):
                    assert needle in warns, hlth["warnings"]

            env_no_tok = {k: v for k, v in env.items() if k != "EXL3_TELEMETRY_TOKEN"}
            for listen in ("0.0.0.0:0", "[::]:0"):
                res = subprocess.run([sys.executable, TELEMETRY_SCRIPT, "--log-dir", os.path.join(tmpdir, "no-tok"), "--listen", listen],
                                     env=env_no_tok, capture_output=True, text=True, timeout=10)
                assert res.returncode == 2 and "--token" in res.stderr, (listen, res)

        check("Dead upstream (502), token/non-loopback enforcement & /api/health warnings", test_dead_upstream_token_and_health_warnings)

        # 9. Loopback Host/Origin/CORS isolation & malformed/oversized/unsupported requests
        def test_loopback_security_and_bad_bodies() -> None:
            with collector("loopback") as (state, port):
                st, hdrs, _ = http_req(port, "GET", "/api/status", headers={"Origin": "http://127.0.0.1:8080"})
                assert st == 200 and hdrs.get("access-control-allow-origin") == "http://127.0.0.1:8080" and "origin" in hdrs["vary"].lower()
                assert "access-control-allow-origin" not in http_req(port, "GET", "/api/status")[1]
                for origin in ("https://evil.example", "null", "http://localhost.evil.example"):
                    st, hdrs, _ = http_req(port, "GET", "/api/logs", headers={"Origin": origin})
                    assert st == 403 and "access-control-allow-origin" not in hdrs
                for host in ("evil.example", "localhost.evil.example", "a@127.0.0.1"):
                    assert http_req(port, "GET", "/api/logs", headers={"Host": host})[0] == 403
                assert http_req(port, "GET", "/health", headers={"Host": "10.0.2.2:8097"})[0] == 502
                assert http_req(port, "GET", "/api/status", headers={"Host": "10.0.2.2:8097"})[0] == 403

                head = f"POST /api/probe HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nContent-Type: application/json\r\n"
                assert raw_req(port, f"{head}Transfer-Encoding: chunked\r\n\r\nzz\r\nhello\r\n0\r\n\r\n".encode()).startswith(b"HTTP/1.1 400 ")
                assert raw_req(port, f"{head}Content-Length: -1\r\n\r\n".encode()).startswith(b"HTTP/1.1 400 ")
                assert raw_req(port, f"{head}Content-Length: {tt.MAX_API_BODY + 1}\r\n\r\n".encode()).startswith(b"HTTP/1.1 413 ")
                assert http_req(port, "DELETE", "/api/probe")[0] == 405
                assert state.in_flight == 0

        check("Loopback Host/Origin/CORS isolation & 400/413/405 framing guards", test_loopback_security_and_bad_bodies)

        # 10. Atomic private files (0600 in 0700 folder)
        def test_private_files() -> None:
            old_umask = os.umask(0o022)
            try:
                folder = os.path.join(tmpdir, "private")
                with collector("private") as (state, _):
                    state._append_request_jsonl({"id": "x"})
                    state._append_gpu_jsonl({"t": int(time.time() * 1000)})
                    state.usage.session = {"since_ms": 0}
                    state.usage.save()
                modes = {name: os.stat(os.path.join(folder, name)).st_mode & 0o777 for name in os.listdir(folder)}
                assert len(modes) == 3 and set(modes.values()) == {0o600}, modes
                assert os.stat(folder).st_mode & 0o777 == 0o700
                os.chmod(os.path.join(folder, "requests.jsonl"), 0o644)
                with collector("private"):
                    assert os.stat(os.path.join(folder, "requests.jsonl")).st_mode & 0o777 == 0o600
            finally:
                os.umask(old_umask)

        check("Atomic private state/log files (0600 in 0700 dir)", test_private_files)

        # 11. TPS precedence, weighted by_model/by_run means, 4xx error classification & exact filter slices
        def test_tps_precedence_weighted_means_and_4xx_classification() -> None:
            base_kw = dict(
                req_id="r", ts="2026-01-01T00:00:00.000Z", ts_ms=1000, client="curl", ua="",
                run_id=None, tag=None, path="/v1/chat/completions", req_body={}, stream=True,
                status=200, duration_ms=1100.0, ttft_ms=100.0,
            )
            r_timings = tt.build_completion_record(
                **base_kw,
                usage={"completion_tokens": 50, "completion_tokens_per_sec": 80.0, "prompt_tokens_per_sec": 1000.0},
                timings={"predicted_per_second": 123.45, "prompt_per_second": 2345.67},
            )
            assert (r_timings["decode_tps"], r_timings["prefill_tps"]) == (123.45, 2345.67)
            r_usage = tt.build_completion_record(
                **base_kw,
                usage={"completion_tokens": 50, "completion_tokens_per_sec": 80.0, "prompt_tokens_per_sec": 1000.0},
                timings={},
            )
            assert (r_usage["decode_tps"], r_usage["prefill_tps"]) == (80.0, 1000.0)
            r_fallback = tt.build_completion_record(**base_kw, usage={"completion_tokens": 50}, timings={})
            assert (r_fallback["decode_tps"], r_fallback["prefill_tps"]) == (50.0, None)

            with collector("err-class") as (state, _):
                recs = [
                    {"ts_ms": 1000, "status": 200, "error": None, "model": "m", "client": "c", "run_id": "r1", "completion_tokens": 10, "decode_tps": 100.0},
                    {"ts_ms": 1001, "status": 200, "error": None, "model": "m", "client": "c", "run_id": "r1", "completion_tokens": 30, "decode_tps": 200.0},
                    {"ts_ms": 1002, "status": 400, "error": None, "model": "m", "client": "c"},
                    {"ts_ms": 1003, "status": 200, "error": "client disconnected", "model": "m", "client": "c"},
                ]
                assert state.filter_requests(recs, status_filter="ok") == recs[:2]
                assert state.filter_requests(recs, status_filter="error") == recs[2:]
                summary = state.build_summary_block(recs, [], None, "2026-01-01T00:00:00.000Z", None)
                assert summary["errors"] == 2 and summary["by_model"]["m"]["errors"] == 2
                # Token-weighted mean: (10*100 + 30*200) / 40 = 175.0 (not unweighted 150.0)
                assert summary["by_model"]["m"]["decode_tps_mean"] == 175.0
                assert summary["by_run"]["r1"]["decode_tps_mean"] == 175.0
                for bucket in (summary["by_model"]["m"], summary["by_run"]["r1"]):
                    assert "_w_num" not in bucket and "_w_den" not in bucket

        check("TPS precedence (timings > usage > fallback), weighted means & 4xx classification", test_tps_precedence_weighted_means_and_4xx_classification)

    print(f"\nALL {len(passed)} TELEMETRY TESTS PASSED.", flush=True)


if __name__ == "__main__":
    run_all_tests()
