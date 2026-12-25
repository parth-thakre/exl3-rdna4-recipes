#!/usr/bin/env python3
"""
Stdlib-only end-to-end test suite for serve/tabby_telemetry.py against mock_tabby.py.

Starts dashboard/scripts/mock_tabby.py (with an API key) and serve/tabby_telemetry.py
on ephemeral free ports and verifies:
  - Streaming passthrough fidelity & incremental (unbuffered) chunk arrival
  - Non-streaming passthrough
  - Auth error passthrough & zero API key leakage into logs
  - Automatic stream_options.include_usage injection
  - JSONL record schema, TTFT, tokens, client detection (pi/1.10, opencode/2.6)
  - Attribution via X-Client / X-Run-Id / X-Tag headers (stripped upstream) & /run/<id>/ path
  - Summary math accuracy & window filtering (15m vs all)
  - Time-series bucket alignment (/api/metrics/series)
  - Live SSE stream (/api/stream) delivering gpu & request events
  - Well-formed /api/export.csv and /api/export.jsonl
  - POST /api/probe (code & tool)
  - GET /api/health (healthy, dead upstream warning, low-VRAM & hot-temp warnings)
  - Prometheus /metrics line format validation
  - 502 on dead upstream & client disconnect mid-stream logging
  - An upstream that stalls mid-body (502, and the request doesn't stay in flight)
  - Usage counters polled from /v1/status and saved in gpu-*.jsonl
  - GPU name from the PCI ID when sysfs has no product_name
  - gpu-*.jsonl files older than 14 days deleted, and nothing else
  - Only the gpu-*.jsonl files of the days that were asked for are read, and the lock isn't held while parsing them
  - Log files that only their owner can read
  - --token enforcement, its environment variable, and refusing to listen on other addresses without one
  - Without a token: only Host and Origin of this computer, and CORS headers only for those
  - Malformed chunked bodies (400), oversized /api/* bodies (413) and unsupported methods on /api/* (405)
  - A client that hangs up before there is an answer: TabbyAPI's connection closes and the request is no longer in flight
  - Real AMD GPU sampler on this machine (or clean available:false)
  - CLI `summary --json`, `run -- curl ...`, and unreachable non-zero exit
"""

from __future__ import annotations

import contextlib
import csv
import datetime as dt
import http.client
import http.server
import io
import json
import os
import queue
import re
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any, Dict, Iterator, List, Optional, Tuple
from unittest import mock


SERVE_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(SERVE_DIR)
sys.path.insert(0, SERVE_DIR)
import tabby_telemetry as tt  # noqa: E402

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


def find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def http_req(
    port: int,
    method: str,
    path: str,
    headers: Optional[Dict[str, str]] = None,
    body: Optional[Dict[str, Any]] = None,
    timeout: float = 15.0,
) -> Tuple[int, Dict[str, str], bytes]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    hdrs = dict(headers or {})
    payload = None
    if body is not None:
        payload = json.dumps(body).encode("utf-8")
        hdrs.setdefault("Content-Type", "application/json")
    try:
        conn.request(method, path, body=payload, headers=hdrs)
        resp = conn.getresponse()
        raw = resp.read()
        resp_hdrs = {k.lower(): v for k, v in resp.getheaders()}
        return resp.status, resp_hdrs, raw
    finally:
        conn.close()


def wait_ready(port: int, path: str = "/health", headers: Optional[Dict[str, str]] = None, timeout: float = 6.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            st, _, _ = http_req(port, "GET", path, headers=headers, timeout=1.0)
            if st == 200:
                return
        except OSError:
            time.sleep(0.05)
    raise RuntimeError(f"Server on 127.0.0.1:{port}{path} did not become ready within {timeout}s")


def parse_sse_data_frames(raw: bytes) -> List[str]:
    text = raw.decode("utf-8", errors="replace")
    out: List[str] = []
    for block in re.split(r"\r?\n\r?\n", text):
        block = block.strip()
        if not block:
            continue
        data_lines = [line[5:].lstrip(" ") for line in block.splitlines() if line.startswith("data:")]
        if data_lines:
            out.append("\n".join(data_lines))
    return out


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
        ch = (obj.get("choices") or [{}])[0]
        delta = ch.get("delta") or {}
        if delta.get("reasoning_content"):
            reasoning.append(delta["reasoning_content"])
        if delta.get("content"):
            content.append(delta["content"])
    return "".join(reasoning), "".join(content), usage


def stop_proc(proc: subprocess.Popen[str]) -> None:
    proc.terminate()
    try:
        proc.wait(timeout=3)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()


def make_synthetic_drm_root(base_dir: str, vram_used_mib: int, vram_total_mib: int, junc_c: int, junc_crit_c: int) -> str:
    drm = os.path.join(base_dir, "drm")
    dev = os.path.join(drm, "card0", "device")
    hwmon = os.path.join(dev, "hwmon", "hwmon0")
    os.makedirs(hwmon, exist_ok=True)
    with open(os.path.join(dev, "vendor"), "w") as f:
        f.write("0x1002\n")
    with open(os.path.join(dev, "product_name"), "w") as f:
        f.write("Synthetic RX 9070 XT\n")
    with open(os.path.join(dev, "mem_info_vram_total"), "w") as f:
        f.write(f"{vram_total_mib * 1024 * 1024}\n")
    with open(os.path.join(dev, "mem_info_vram_used"), "w") as f:
        f.write(f"{vram_used_mib * 1024 * 1024}\n")
    with open(os.path.join(dev, "gpu_busy_percent"), "w") as f:
        f.write("92\n")
    with open(os.path.join(dev, "pp_dpm_sclk"), "w") as f:
        f.write("0: 500Mhz\n1: 2400Mhz *\n")
    with open(os.path.join(dev, "pp_dpm_mclk"), "w") as f:
        f.write("0: 1258Mhz *\n")
    with open(os.path.join(hwmon, "temp1_label"), "w") as f:
        f.write("edge\n")
    with open(os.path.join(hwmon, "temp1_input"), "w") as f:
        f.write("72000\n")
    with open(os.path.join(hwmon, "temp1_crit"), "w") as f:
        f.write("110000\n")
    with open(os.path.join(hwmon, "temp2_label"), "w") as f:
        f.write("junction\n")
    with open(os.path.join(hwmon, "temp2_input"), "w") as f:
        f.write(f"{junc_c * 1000}\n")
    with open(os.path.join(hwmon, "temp2_crit"), "w") as f:
        f.write(f"{junc_crit_c * 1000}\n")
    with open(os.path.join(hwmon, "power1_average"), "w") as f:
        f.write("295000000\n")
    with open(os.path.join(hwmon, "power1_cap"), "w") as f:
        f.write("304000000\n")
    with open(os.path.join(hwmon, "fan1_input"), "w") as f:
        f.write("1850\n")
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

        mock_proc = subprocess.Popen(
            [
                sys.executable,
                MOCK_SCRIPT,
                "--port",
                str(mock_port),
                "--api-key",
                TEST_API_KEY,
                "--admin-key",
                TEST_ADMIN_KEY,
                "--tps",
                "120",
                "--ttft-ms",
                "30",
                "--model-name",
                TEST_MODEL,
                "--draft-model",
                TEST_DRAFT,
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        proxy_proc = subprocess.Popen(
            [
                sys.executable,
                TELEMETRY_SCRIPT,
                "--listen",
                f"127.0.0.1:{proxy_port}",
                "--upstream",
                f"http://127.0.0.1:{mock_port}",
                "--log-dir",
                log_dir,
                "--gpu-interval",
                "0.2",
                "--upstream-key",
                TEST_API_KEY,
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )

        auth = {"Authorization": f"Bearer {TEST_API_KEY}"}

        try:
            wait_ready(mock_port, "/health")
            wait_ready(proxy_port, "/api/status")

            # 1. Streaming passthrough fidelity & incremental arrival (not buffered)
            def test_streaming_fidelity_and_incremental() -> None:
                req_body = {
                    "model": TEST_MODEL,
                    "messages": [{"role": "user", "content": "Stream fidelity check"}],
                    "stream": True,
                    "stream_options": {"include_usage": True},
                    "max_tokens": 18,
                }
                st_d, _, raw_d = http_req(mock_port, "POST", "/v1/chat/completions", headers=auth, body=req_body)
                assert st_d == 200
                r_direct, c_direct, _ = extract_stream_text(parse_sse_data_frames(raw_d))

                # Stream through proxy and record chunk arrival timestamps
                conn = http.client.HTTPConnection("127.0.0.1", proxy_port, timeout=15.0)
                conn.request(
                    "POST",
                    "/v1/chat/completions",
                    body=json.dumps(req_body).encode("utf-8"),
                    headers={**auth, "Content-Type": "application/json", "User-Agent": "pi/1.10"},
                )
                resp = conn.getresponse()
                assert resp.status == 200
                assert "text/event-stream" in (resp.getheader("Content-Type") or "")
                chunks: List[bytes] = []
                times: List[float] = []
                while True:
                    ch = resp.read1(4096)
                    if not ch:
                        break
                    chunks.append(ch)
                    times.append(time.monotonic())
                conn.close()

                raw_p = b"".join(chunks)
                r_proxy, c_proxy, u_proxy = extract_stream_text(parse_sse_data_frames(raw_p))
                assert r_proxy == r_direct and c_proxy == c_direct, "Streamed text mismatch vs direct"
                assert u_proxy is not None and u_proxy["completion_tokens"] > 0
                assert len(chunks) >= 5, f"expected incremental chunks, got {len(chunks)}"
                spread_ms = (times[-1] - times[0]) * 1000.0
                assert spread_ms >= 50.0, f"chunks appeared buffered (spread={spread_ms:.1f}ms)"

            check("Streaming passthrough fidelity & incremental chunk delivery", test_streaming_fidelity_and_incremental)

            # 2. Non-streaming passthrough
            def test_non_streaming() -> None:
                req_body = {
                    "model": TEST_MODEL,
                    "messages": [{"role": "user", "content": "Non-streaming check"}],
                    "stream": False,
                    "max_tokens": 12,
                }
                st, hdrs, raw = http_req(
                    proxy_port,
                    "POST",
                    "/v1/chat/completions",
                    headers={**auth, "User-Agent": "opencode/2.6"},
                    body=req_body,
                )
                assert st == 200
                data = json.loads(raw)
                assert data["object"] == "chat.completion"
                assert data["choices"][0]["message"]["content"]
                assert data["usage"]["total_tokens"] > 0

            check("Non-streaming passthrough", test_non_streaming)

            # 3. Auth errors pass through untouched
            def test_auth_error_passthrough() -> None:
                st, _, raw = http_req(
                    proxy_port,
                    "POST",
                    "/v1/chat/completions",
                    headers={"Authorization": "Bearer wrong-key-xyz"},
                    body={"model": TEST_MODEL, "messages": [{"role": "user", "content": "hi"}]},
                )
                assert st == 401
                assert json.loads(raw) == {"detail": "Invalid API key"}

                st2, _, raw2 = http_req(proxy_port, "GET", "/v1/model")
                assert st2 == 401
                assert json.loads(raw2) == {"detail": "Please provide an API key"}

            check("Auth errors (401) pass through untouched", test_auth_error_passthrough)

            # 4. Usage injection when client omits stream_options.include_usage
            def test_usage_injection() -> None:
                req_body = {
                    "model": TEST_MODEL,
                    "messages": [{"role": "user", "content": "Usage injection test"}],
                    "stream": True,
                    "enable_thinking": False,
                    "max_tokens": 8,
                }
                st, _, raw = http_req(
                    proxy_port,
                    "POST",
                    "/v1/chat/completions",
                    headers={**auth, "User-Agent": "curl/8.7.1"},
                    body=req_body,
                )
                assert st == 200
                frames = parse_sse_data_frames(raw)
                assert frames[-1] == "[DONE]"
                _, content, usage = extract_stream_text(frames)
                assert content
                assert usage is not None and usage["prompt_tokens"] > 0 and usage["completion_tokens"] > 0

            check("Automatic stream_options.include_usage injection", test_usage_injection)

            # 5. JSONL record fields, client detection (pi/1.10, opencode/2.6), privacy (no API keys / no text)
            def test_jsonl_records_and_privacy() -> None:
                log_file = os.path.join(log_dir, "requests.jsonl")
                assert os.path.isfile(log_file), "requests.jsonl not created"
                raw_text = open(log_file, "r", encoding="utf-8").read()
                assert TEST_API_KEY not in raw_text, "API key leaked into requests.jsonl!"
                assert "wrong-key-xyz" not in raw_text, "Bad API key leaked into requests.jsonl!"
                assert "Stream fidelity check" not in raw_text, "Prompt text logged without --log-text!"

                recs = [json.loads(line) for line in raw_text.splitlines() if line.strip()]
                assert len(recs) >= 4
                by_ua = {r["ua"]: r for r in recs}
                pi_rec = by_ua["pi/1.10"]
                oc_rec = by_ua["opencode/2.6"]
                assert pi_rec["client"] == "pi"
                assert pi_rec["ttft_ms"] is not None and pi_rec["ttft_ms"] > 0
                assert pi_rec["prompt_tokens"] > 0 and pi_rec["completion_tokens"] > 0
                assert pi_rec["decode_tps"] is not None and pi_rec["decode_tps"] > 0
                assert pi_rec["prefill_tps"] is not None and pi_rec["prefill_tps"] > 0
                assert pi_rec["draft_accepted"] > 0 and pi_rec["draft_total"] >= pi_rec["draft_accepted"]
                assert "prompt" not in pi_rec and "text" not in pi_rec

                assert oc_rec["client"] == "opencode"
                assert oc_rec["stream"] is False
                assert oc_rec["completion_tokens"] > 0

            check("JSONL record schema, TTFT/tokens, pi/1.10 & opencode/2.6 client detection, privacy", test_jsonl_records_and_privacy)

            # 6. Attribution via X-Client / X-Run-Id / X-Tag (stripped upstream) & /run/<id>/v1/... path
            def test_attribution_headers_and_run_path() -> None:
                # 6a. Verify headers are stripped before reaching upstream using a tiny header-capture server
                seen_headers: Dict[str, str] = {}

                class CaptureHandler(http.server.BaseHTTPRequestHandler):
                    def log_message(self, *a):
                        return

                    def do_GET(self):
                        if self.path == "/v1/status":  # the collector's own polling
                            self.send_error(404)
                            return
                        seen_headers.clear()
                        for k, v in self.headers.items():
                            seen_headers[k.lower()] = v
                        body = json.dumps({"path": self.path}).encode("utf-8")
                        self.send_response(200)
                        self.send_header("Content-Type", "application/json")
                        self.send_header("Content-Length", str(len(body)))
                        self.end_headers()
                        self.wfile.write(body)

                cap_port = find_free_port()
                cap_srv = http.server.HTTPServer(("127.0.0.1", cap_port), CaptureHandler)
                cap_t = threading.Thread(target=cap_srv.serve_forever, daemon=True)
                cap_t.start()

                cap_proxy_port = find_free_port()
                cap_proxy = subprocess.Popen(
                    [
                        sys.executable,
                        TELEMETRY_SCRIPT,
                        "--listen",
                        f"127.0.0.1:{cap_proxy_port}",
                        "--upstream",
                        f"http://127.0.0.1:{cap_port}",
                        "--log-dir",
                        os.path.join(tmpdir, "cap-state"),
                    ],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                )
                try:
                    wait_ready(cap_proxy_port, "/api/status")
                    st, _, raw = http_req(
                        cap_proxy_port,
                        "GET",
                        "/run/my-run-42/v1/models",
                        headers={"X-Client": "bench-bot", "X-Run-Id": "hdr-run", "X-Tag": "sweep-a", "X-API-Key": "keep-me"},
                    )
                    assert st == 200
                    assert json.loads(raw)["path"] == "/v1/models"
                    assert "x-client" not in seen_headers, f"X-Client leaked upstream: {seen_headers}"
                    assert "x-run-id" not in seen_headers, f"X-Run-Id leaked upstream: {seen_headers}"
                    assert "x-tag" not in seen_headers, f"X-Tag leaked upstream: {seen_headers}"
                    assert seen_headers.get("x-api-key") == "keep-me"
                finally:
                    stop_proc(cap_proxy)
                    cap_srv.shutdown()
                    cap_srv.server_close()

                # 6b. Attribution on completion requests against mock_tabby
                body = {
                    "model": TEST_MODEL,
                    "messages": [{"role": "user", "content": "Header attribution"}],
                    "stream": False,
                    "max_tokens": 6,
                }
                st1, _, _ = http_req(
                    proxy_port,
                    "POST",
                    "/v1/chat/completions",
                    headers={
                        **auth,
                        "User-Agent": "curl/8.7.1",
                        "X-Client": "custom-agent",
                        "X-Run-Id": "run-hdr-1",
                        "X-Tag": "exp-v1",
                    },
                    body=body,
                )
                assert st1 == 200

                st2, _, _ = http_req(
                    proxy_port,
                    "POST",
                    "/run/run-path-2/v1/chat/completions",
                    headers={**auth, "User-Agent": "pi/1.10"},
                    body=body,
                )
                assert st2 == 200

                st_l1, _, raw_l1 = http_req(proxy_port, "GET", "/api/logs?run_id=run-hdr-1&tag=exp-v1&client=custom-agent")
                assert st_l1 == 200
                l1 = json.loads(raw_l1)["requests"]
                assert len(l1) == 1 and l1[0]["client"] == "custom-agent" and l1[0]["tag"] == "exp-v1"

                st_l2, _, raw_l2 = http_req(proxy_port, "GET", "/api/logs?run_id=run-path-2")
                assert st_l2 == 200
                l2 = json.loads(raw_l2)["requests"]
                assert len(l2) == 1 and l2[0]["run_id"] == "run-path-2" and l2[0]["path"] == "/v1/chat/completions"

            check("Attribution via X-Client/X-Run-Id/X-Tag (stripped upstream) & /run/<id>/ path", test_attribution_headers_and_run_path)

            # 7. Summary math & window filters (including backdated record in requests.jsonl)
            def test_summary_math_and_windows() -> None:
                # Inject one historical record from 3 hours ago into requests.jsonl to verify window filtering
                old_ms = int((time.time() - 3 * 3600) * 1000)
                old_rec = {
                    "id": "req-old-hist",
                    "ts": time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(old_ms / 1000.0)),
                    "ts_ms": old_ms,
                    "client": "aider",
                    "ua": "aider/0.80",
                    "run_id": "old-run",
                    "tag": "historic",
                    "path": "/v1/chat/completions",
                    "model": TEST_MODEL,
                    "stream": False,
                    "status": 200,
                    "error": None,
                    "finish_reason": "stop",
                    "prompt_tokens": 100,
                    "completion_tokens": 50,
                    "cached_tokens": 0,
                    "total_tokens": 150,
                    "ttft_ms": 50.0,
                    "duration_ms": 550.0,
                    "decode_tps": 100.0,
                    "prefill_tps": 2000.0,
                    "draft_accepted": 0,
                    "draft_total": 0,
                    "tools": False,
                    "tool_calls": 0,
                    "reasoning_effort": None,
                    "max_tokens": 64,
                }
                log_file = os.path.join(log_dir, "requests.jsonl")
                with open(log_file, "a", encoding="utf-8") as f:
                    f.write(json.dumps(old_rec) + "\n")

                st, _, raw = http_req(proxy_port, "GET", "/api/metrics/summary")
                assert st == 200
                summary = json.loads(raw)
                assert "session" in summary and "all_time" in summary
                assert summary["all_time"]["requests"] == summary["session"]["requests"] + 1

                # Verify exact token-weighted decode_tps math on all_time
                all_recs = [json.loads(line) for line in open(log_file, encoding="utf-8") if line.strip()]
                expected_pt = sum(int(r.get("prompt_tokens") or 0) for r in all_recs)
                expected_ct = sum(int(r.get("completion_tokens") or 0) for r in all_recs)
                w_num = sum(
                    float(r["decode_tps"]) * (int(r["completion_tokens"]) or 1)
                    for r in all_recs
                    if isinstance(r.get("decode_tps"), (int, float)) and r["decode_tps"] > 0
                )
                w_den = sum(
                    (int(r["completion_tokens"]) or 1)
                    for r in all_recs
                    if isinstance(r.get("decode_tps"), (int, float)) and r["decode_tps"] > 0
                )
                expected_avg = round(w_num / w_den, 2)
                assert summary["all_time"]["prompt_tokens"] == expected_pt
                assert summary["all_time"]["completion_tokens"] == expected_ct
                assert abs(summary["all_time"]["gen_tps"]["avg"] - expected_avg) <= 0.02
                assert summary["all_time"]["decode_tps_mean"] == summary["all_time"]["gen_tps"]["avg"]
                assert "old-run" in summary["all_time"]["by_run"]

                # Window filter: 15m excludes the 3h-old record; all includes it
                st_15m, _, raw_15m = http_req(proxy_port, "GET", "/api/metrics/summary?window=15m")
                st_all, _, raw_all = http_req(proxy_port, "GET", "/api/metrics/summary?window=all")
                assert st_15m == 200 and st_all == 200
                s15 = json.loads(raw_15m)
                sall = json.loads(raw_all)
                assert s15["requests"] == summary["session"]["requests"]
                assert sall["requests"] == summary["all_time"]["requests"]
                assert "old-run" not in s15["by_run"] and "old-run" in sall["by_run"]

            check("Summary math (token-weighted gen_tps) & window filters (15m vs all)", test_summary_math_and_windows)

            # 6b. An explicit false stays false. Its record has no token counts, which the checks below have to cope with
            def test_usage_opt_out() -> None:
                for options, want in (({"include_usage": False}, False), ({}, True), (None, True)):
                    st, _, raw = http_req(
                        proxy_port, "POST", "/v1/chat/completions", headers={**auth, "X-Run-Id": "opt-out"},
                        body={
                            "model": TEST_MODEL, "messages": [{"role": "user", "content": "No usage please"}],
                            "stream": True, "stream_options": options, "enable_thinking": False, "max_tokens": 4,
                        },
                    )
                    assert st == 200
                    _, content, usage = extract_stream_text(parse_sse_data_frames(raw))
                    assert content and (usage is not None) == want, (options, usage)

            check("An explicit include_usage: false is left alone", test_usage_opt_out)

            # 8. Series alignment (/api/metrics/series)
            def test_series_alignment() -> None:
                fields = (
                    "gen_tps,prefill_tps,ttft_ms,requests,prompt_tokens,completion_tokens,"
                    "cached_tokens,concurrency,kv_used,vram_used_mib,busy_pct,temp_junction_c,power_w"
                )
                st, _, raw = http_req(
                    proxy_port, "GET", f"/api/metrics/series?window=5m&step=10s&fields={fields}"
                )
                assert st == 200
                data = json.loads(raw)
                t = data["t"]
                assert isinstance(t, list) and len(t) >= 20
                assert all(t[i] < t[i + 1] for i in range(len(t) - 1)), "t axis not strictly increasing"
                for f in fields.split(","):
                    assert f in data, f"missing series field {f}"
                    assert len(data[f]) == len(t), f"misaligned length for {f}: {len(data[f])} != {len(t)}"
                assert sum(data["requests"]) >= 5, f"expected >=5 bucketed requests, got {sum(data['requests'])}"

            check("GET /api/metrics/series aligned arrays & request bucketing", test_series_alignment)

            # 9. /api/stream delivers gpu, request_start, and request SSE events
            def test_sse_stream_events() -> None:
                events: List[Tuple[str, Dict[str, Any]]] = []
                stop_reader = threading.Event()

                def reader() -> None:
                    conn = http.client.HTTPConnection("127.0.0.1", proxy_port, timeout=5.0)
                    try:
                        conn.request("GET", "/api/stream")
                        resp = conn.getresponse()
                        buf = bytearray()
                        while not stop_reader.is_set():
                            ch = resp.read1(4096)
                            if not ch:
                                break
                            buf.extend(ch)
                            while b"\n\n" in buf:
                                idx = buf.find(b"\n\n")
                                block = bytes(buf[:idx]).decode("utf-8", errors="replace")
                                del buf[: idx + 2]
                                ev_type = ""
                                data_str = ""
                                for line in block.splitlines():
                                    if line.startswith("event:"):
                                        ev_type = line[6:].strip()
                                    elif line.startswith("data:"):
                                        data_str = line[5:].strip()
                                if ev_type and data_str:
                                    events.append((ev_type, json.loads(data_str)))
                                    seen_types = {e[0] for e in events}
                                    if {"gpu", "request_start", "request"} <= seen_types:
                                        stop_reader.set()
                                        break
                    except OSError:
                        pass
                    finally:
                        conn.close()

                t = threading.Thread(target=reader, daemon=True)
                t.start()
                time.sleep(0.25)
                st, _, _ = http_req(
                    proxy_port,
                    "POST",
                    "/v1/chat/completions",
                    headers=auth,
                    body={"model": TEST_MODEL, "messages": [{"role": "user", "content": "SSE stream test"}], "stream": False, "max_tokens": 5},
                )
                assert st == 200
                t.join(timeout=4.0)
                stop_reader.set()
                ev_types = {e[0] for e in events}
                assert "gpu" in ev_types, f"missing gpu event: {ev_types}"
                assert "request_start" in ev_types, f"missing request_start event: {ev_types}"
                assert "request" in ev_types, f"missing request event: {ev_types}"

            check("GET /api/stream delivers gpu, request_start & request events", test_sse_stream_events)

            # 10. POST /api/probe (code & tool)
            def test_probe() -> None:
                st1, _, raw1 = http_req(
                    proxy_port, "POST", "/api/probe", headers=auth, body={"kind": "code", "max_tokens": 12, "run_id": "probe-run-1"}
                )
                assert st1 == 200
                p1 = json.loads(raw1)
                for k in (
                    "ok", "kind", "model", "ttft_ms", "prompt_tps", "gen_tps",
                    "prompt_tokens", "completion_tokens", "vram_gib", "peak_temp_c",
                    "finish_reason", "tool_call_ok", "error",
                ):
                    assert k in p1, f"missing probe key {k}"
                assert p1["ok"] is True and p1["kind"] == "code" and p1["error"] is None
                assert p1["completion_tokens"] > 0 and p1["gen_tps"] > 0

                st2, _, raw2 = http_req(
                    proxy_port, "POST", "/api/probe", headers=auth, body={"kind": "tool", "max_tokens": 24}
                )
                assert st2 == 200
                p2 = json.loads(raw2)
                assert p2["ok"] is True and p2["kind"] == "tool" and p2["tool_call_ok"] is True

                # Verify logged with client == "probe"
                st_l, _, raw_l = http_req(proxy_port, "GET", "/api/logs?client=probe&run_id=probe-run-1")
                assert st_l == 200
                recs = json.loads(raw_l)["requests"]
                assert len(recs) == 1 and recs[0]["client"] == "probe"

            check("POST /api/probe (code & tool) deterministic JSON & probe attribution", test_probe)

            # 11. Export CSV & JSONL
            def test_exports() -> None:
                st_c, hdrs_c, raw_c = http_req(proxy_port, "GET", "/api/export.csv")
                assert st_c == 200
                assert "attachment" in hdrs_c.get("content-disposition", "")
                rows = list(csv.DictReader(io.StringIO(raw_c.decode("utf-8"))))
                assert len(rows) >= 6
                for col in ("id", "ts", "client", "model", "status", "prompt_tokens", "completion_tokens", "decode_tps"):
                    assert col in rows[0], f"missing CSV column {col}"

                st_j, hdrs_j, raw_j = http_req(proxy_port, "GET", "/api/export.jsonl")
                assert st_j == 200
                assert "attachment" in hdrs_j.get("content-disposition", "")
                jlines = [json.loads(ln) for ln in raw_j.decode("utf-8").splitlines() if ln.strip()]
                assert len(jlines) == len(rows)

            check("GET /api/export.csv & /api/export.jsonl well-formed with Content-Disposition", test_exports)

            # 12. Prometheus /metrics parses cleanly
            def test_prometheus_metrics() -> None:
                st, hdrs, raw = http_req(proxy_port, "GET", "/metrics")
                assert st == 200
                assert "text/plain" in hdrs.get("content-type", "")
                text = raw.decode("utf-8")
                metric_lines = []
                for line in text.splitlines():
                    if not line or line.startswith("# HELP ") or line.startswith("# TYPE "):
                        continue
                    assert PROM_METRIC_LINE_RE.match(line), f"invalid Prometheus line: {line!r}"
                    metric_lines.append(line)
                assert any(ln.startswith("exl3_requests_total{") for ln in metric_lines)
                assert any(ln.startswith('exl3_tokens_total{kind="completion"}') for ln in metric_lines)
                assert any(ln.startswith("exl3_gen_tps{") for ln in metric_lines)
                assert any(ln.startswith("exl3_ttft_ms") for ln in metric_lines)

            check("GET /metrics valid Prometheus exposition format", test_prometheus_metrics)

            # 13. Client disconnect mid-stream is logged
            def test_client_disconnect() -> None:
                s = socket.create_connection(("127.0.0.1", proxy_port), timeout=5.0)
                body = json.dumps(
                    {
                        "model": TEST_MODEL,
                        "messages": [{"role": "user", "content": "Disconnect mid-stream"}],
                        "stream": True,
                        "max_tokens": 35,
                    }
                ).encode("utf-8")
                req = (
                    f"POST /v1/chat/completions HTTP/1.1\r\n"
                    f"Host: 127.0.0.1:{proxy_port}\r\n"
                    f"Authorization: Bearer {TEST_API_KEY}\r\n"
                    f"X-Run-Id: disc-run\r\n"
                    f"Content-Type: application/json\r\n"
                    f"Content-Length: {len(body)}\r\n\r\n"
                ).encode("utf-8") + body
                s.sendall(req)
                first = s.recv(1024)
                assert b"200" in first
                s.close()

                # Wait briefly for proxy thread to detect BrokenPipe and flush record
                deadline = time.monotonic() + 3.0
                found = False
                while time.monotonic() < deadline:
                    st, _, raw = http_req(proxy_port, "GET", "/api/logs?run_id=disc-run&status=error")
                    if st == 200:
                        recs = json.loads(raw)["requests"]
                        if recs and recs[0].get("error") == "client disconnected":
                            found = True
                            break
                    time.sleep(0.05)
                assert found, "client disconnect was not logged with error='client disconnected'"

            check("Client disconnect mid-stream logged as 'client disconnected'", test_client_disconnect)

            # 13b. Hermes hangs up at the last chunk, without waiting for [DONE]. It has its answer, so that's no error.
            def test_client_leaves_with_its_answer() -> None:
                body = json.dumps({
                    "model": TEST_MODEL, "messages": [{"role": "user", "content": "Leave at the end"}], "stream": True, "max_tokens": 5,
                }).encode("utf-8")
                s = socket.create_connection(("127.0.0.1", proxy_port), timeout=5.0)
                s.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))  # close at once
                s.sendall((
                    f"POST /v1/chat/completions HTTP/1.1\r\nHost: 127.0.0.1:{proxy_port}\r\n"
                    f"Authorization: Bearer {TEST_API_KEY}\r\nX-Run-Id: left-run\r\n"
                    f"Content-Type: application/json\r\nContent-Length: {len(body)}\r\n\r\n"
                ).encode("utf-8") + body)
                got = b""
                while not re.search(rb'"finish_reason": ?"', got):
                    part = s.recv(4096)
                    assert part, "the stream ended without a finish_reason"
                    got += part
                s.close()
                deadline = time.monotonic() + 3.0
                recs: List[Dict[str, Any]] = []
                while not recs and time.monotonic() < deadline:
                    time.sleep(0.05)
                    st, _, raw = http_req(proxy_port, "GET", "/api/logs?run_id=left-run")
                    recs = json.loads(raw)["requests"] if st == 200 else []
                assert recs and recs[0]["error"] is None and recs[0]["finish_reason"], recs

            check("Client that leaves with its whole answer isn't an error", test_client_leaves_with_its_answer)

            # 14. GPU sampler on this machine + /api/health healthy state
            def test_gpu_and_health_live() -> None:
                st, _, raw = http_req(proxy_port, "GET", "/api/health", headers=auth)
                assert st == 200
                h = json.loads(raw)
                assert h["ok"] is True
                assert h["upstream"]["reachable"] is True
                assert h["model"]["id"] == TEST_MODEL
                assert h["model"]["draft"] == TEST_DRAFT
                assert h["kv"]["max"] > 0
                gpu = h["gpu"]
                if gpu.get("available"):
                    assert gpu["vram_total_mib"] > 0
                    assert gpu["vram_used_mib"] is not None
                    assert gpu["vram_free_mib"] is not None
                else:
                    assert isinstance(gpu.get("reason"), str) and gpu["reason"]

            check("GPU sampler (real hardware or clean available:false) & healthy /api/health", test_gpu_and_health_live)

            # 15. CLI `summary --json` and `run -- curl ...` end-to-end
            def test_cli_summary_and_run() -> None:
                # 15a. summary --json
                res = subprocess.run(
                    [sys.executable, TELEMETRY_SCRIPT, "summary", "--url", f"http://127.0.0.1:{proxy_port}", "--json"],
                    capture_output=True,
                    text=True,
                    timeout=10,
                )
                assert res.returncode == 0, f"summary CLI failed: {res.stderr}"
                sdata = json.loads(res.stdout)
                assert "session" in sdata and "all_time" in sdata

                # 15b. run -- curl ...
                curl_cmd = (
                    f'curl -sS -f "$OPENAI_BASE_URL/chat/completions" '
                    f'-H "Authorization: Bearer {TEST_API_KEY}" '
                    f'-H "Content-Type: application/json" '
                    f'-d \'{{"model":"{TEST_MODEL}","messages":[{{"role":"user","content":"CLI run check"}}],"stream":false,"max_tokens":6}}\''
                )
                res_run = subprocess.run(
                    [
                        sys.executable,
                        TELEMETRY_SCRIPT,
                        "run",
                        "--url",
                        f"http://127.0.0.1:{proxy_port}",
                        "--",
                        "sh",
                        "-c",
                        curl_cmd,
                    ],
                    capture_output=True,
                    text=True,
                    timeout=15,
                )
                assert res_run.returncode == 0, f"CLI run failed (rc={res_run.returncode}): {res_run.stderr}"
                rdata = json.loads(res_run.stdout)
                assert rdata["ok"] is True
                assert rdata["requests"] == 1
                assert rdata["completion_tokens"] > 0
                assert rdata["run_id"] in rdata["by_run"]

                # 15c. Unreachable collector exits non-zero
                dead_port = find_free_port()
                res_dead = subprocess.run(
                    [sys.executable, TELEMETRY_SCRIPT, "status", "--url", f"http://127.0.0.1:{dead_port}", "--json"],
                    capture_output=True,
                    text=True,
                    timeout=5,
                )
                assert res_dead.returncode != 0, "expected non-zero exit when collector is unreachable"

            check("CLI `summary --json`, `run -- curl ...`, and unreachable exit code", test_cli_summary_and_run)

            # 15d. TabbyAPI's own counters, polled from /v1/status, reach the saved GPU samples (one every 5 s)
            def test_counters_on_disk() -> None:
                deadline = time.monotonic() + 12.0
                rows: List[Dict[str, Any]] = []
                while time.monotonic() < deadline:
                    rows = []
                    for name in sorted(os.listdir(log_dir)):
                        if name.startswith("gpu-"):
                            with open(os.path.join(log_dir, name), encoding="utf-8") as f:
                                rows += [json.loads(line) for line in f if line.endswith("\n")]
                    if any(r.get("generated_tokens", 0) > 0 and "prefilled_tokens" in r and "completed" in r for r in rows):
                        return
                    time.sleep(0.2)
                raise AssertionError(f"no counters in {len(rows)} saved samples")

            check("Usage counters from /v1/status saved in gpu-*.jsonl", test_counters_on_disk)

        finally:
            stop_proc(proxy_proc)
            stop_proc(mock_proc)

        # 16. Dead upstream (502) + /api/health warnings (dead upstream + synthetic low VRAM & hot junction) + --token
        def test_dead_upstream_health_warnings_and_token() -> None:
            dead_upstream_port = find_free_port()
            warn_proxy_port = find_free_port()
            syn_drm = make_synthetic_drm_root(tmpdir, vram_used_mib=16000, vram_total_mib=16304, junc_c=105, junc_crit_c=110)

            env = os.environ.copy()
            env["EXL3_DRM_ROOT"] = syn_drm
            p = subprocess.Popen(
                [
                    sys.executable,
                    TELEMETRY_SCRIPT,
                    "--listen",
                    f"127.0.0.1:{warn_proxy_port}",
                    "--upstream",
                    f"http://127.0.0.1:{dead_upstream_port}",
                    "--log-dir",
                    os.path.join(tmpdir, "warn-state"),
                    "--gpu-interval",
                    "0.2",
                    "--token",
                    TEST_TOKEN,
                ],
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            try:
                wait_ready(warn_proxy_port, "/api/status", headers={"X-Telemetry-Token": TEST_TOKEN})

                # Token enforcement
                st_no, _, _ = http_req(warn_proxy_port, "GET", "/api/status")
                assert st_no == 401
                st_bad, _, _ = http_req(warn_proxy_port, "GET", "/api/status?token=wrong")
                assert st_bad == 401
                st_q, _, _ = http_req(warn_proxy_port, "GET", f"/api/status?token={TEST_TOKEN}")
                assert st_q == 200
                st_h, _, _ = http_req(warn_proxy_port, "GET", "/api/status", headers={"X-Telemetry-Token": TEST_TOKEN})
                assert st_h == 200
                # OPTIONS preflight works without token
                st_opt, hdrs_opt, _ = http_req(
                    warn_proxy_port,
                    "OPTIONS",
                    "/api/status",
                    headers={"Origin": "http://127.0.0.1:8080", "Access-Control-Request-Method": "GET"},
                )
                assert st_opt == 200 and hdrs_opt.get("access-control-allow-origin") == "*"

                # 502 on dead upstream
                st_502, _, raw_502 = http_req(
                    warn_proxy_port,
                    "POST",
                    "/v1/chat/completions",
                    body={"model": TEST_MODEL, "messages": [{"role": "user", "content": "dead"}]},
                )
                assert st_502 == 502
                err_obj = json.loads(raw_502)
                assert "upstream unreachable:" in err_obj["error"]["message"]

                # /api/health warnings: upstream unreachable, VRAM free < 512 MiB, junction temp within 10 °C of crit
                st_hlth, _, raw_hlth = http_req(
                    warn_proxy_port, "GET", "/api/health", headers={"X-Telemetry-Token": TEST_TOKEN}
                )
                assert st_hlth == 200
                hlth = json.loads(raw_hlth)
                assert hlth["ok"] is False
                assert hlth["upstream"]["reachable"] is False
                warns = hlth["warnings"]
                assert any("upstream unreachable" in w for w in warns), f"missing upstream warning: {warns}"
                assert any("VRAM free < 512 MiB" in w for w in warns), f"missing VRAM warning: {warns}"
                assert any("junction temp within 10" in w for w in warns), f"missing temp warning: {warns}"
            finally:
                stop_proc(p)

        check("Dead upstream (502), --token enforcement, & /api/health warnings (VRAM + temp + upstream)", test_dead_upstream_health_warnings_and_token)

        # 17. Non-streaming upstream that sends headers, then stalls: 502, logged, and no longer in flight
        def test_stalled_upstream_releases_in_flight() -> None:
            class StallHandler(http.server.BaseHTTPRequestHandler):
                def log_message(self, *a):
                    return

                def do_GET(self):
                    self.send_error(404)

                def do_POST(self):
                    self.rfile.read(int(self.headers["Content-Length"]))
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", "1000")
                    self.end_headers()
                    self.wfile.write(b'{"partial":')
                    self.wfile.flush()
                    release.wait(10)

            release = threading.Event()
            stall_port, stall_proxy_port = find_free_port(), find_free_port()
            srv = http.server.ThreadingHTTPServer(("127.0.0.1", stall_port), StallHandler)
            srv.daemon_threads = True
            threading.Thread(target=srv.serve_forever, daemon=True).start()
            p = subprocess.Popen(
                [
                    sys.executable, TELEMETRY_SCRIPT,
                    "--listen", f"127.0.0.1:{stall_proxy_port}",
                    "--upstream", f"http://127.0.0.1:{stall_port}",
                    "--log-dir", os.path.join(tmpdir, "stall-state"),
                    "--upstream-timeout", "0.5",
                ],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            try:
                wait_ready(stall_proxy_port, "/api/status")
                st, _, raw = http_req(
                    stall_proxy_port, "POST", "/v1/chat/completions",
                    body={"model": TEST_MODEL, "messages": [{"role": "user", "content": "stall"}]},
                )
                assert st == 502, st
                assert "upstream read failed" in json.loads(raw)["error"]["message"]
                _, _, raw = http_req(stall_proxy_port, "GET", "/metrics")
                assert "exl3_concurrency 0\n" in raw.decode(), "request stayed in flight after the read failed"
                _, _, raw = http_req(stall_proxy_port, "GET", "/api/logs?status=error")
                recs = json.loads(raw)["requests"]
                assert len(recs) == 1 and recs[0]["status"] == 502, recs
            finally:
                release.set()
                stop_proc(p)
                srv.shutdown()
                srv.server_close()

        check("Upstream stalling mid-body returns 502 & releases the in-flight request", test_stalled_upstream_releases_in_flight)

        # 18. The PCI ID names a card without product_name
        def test_gpu_name_from_pci_id() -> None:
            drm = make_synthetic_drm_root(os.path.join(tmpdir, "noname"), 100, 16304, 40, 110)
            dev = os.path.join(drm, "card0", "device")
            os.remove(os.path.join(dev, "product_name"))
            for revision, name in ((None, "Radeon RX 9070 XT"), ("0xc0", "Radeon RX 9070 XT"), ("0xc3", "Radeon RX 9070")):
                for fname, value in (("device", "0x7550"), ("revision", revision)):
                    if value:
                        with open(os.path.join(dev, fname), "w") as f:
                            f.write(value + "\n")
                assert tt.GpuReader(drm_root=drm).name == name

        check("GPU name from the PCI ID when sysfs has no product_name", test_gpu_name_from_pci_id)

        # 19. Old GPU samples are deleted at the start and when a new day begins
        def test_gpu_log_retention() -> None:
            folder = os.path.join(tmpdir, "retention")
            os.makedirs(folder)
            now = dt.datetime.now(dt.timezone.utc)

            def day(ago: int) -> str:
                return (now - dt.timedelta(days=ago)).strftime("gpu-%Y-%m-%d.jsonl")

            keep = {day(0), day(1), day(14), "gpu-notes.jsonl", "requests-2020-01-01.jsonl", "requests.jsonl"}
            for fname in keep | {day(15), day(400)}:
                with open(os.path.join(folder, fname), "w") as f:
                    f.write("{}\n")
            drm = make_synthetic_drm_root(os.path.join(tmpdir, "retention-drm"), 100, 16304, 40, 110)
            state = tt.TelemetryState("127.0.0.1:0", "http://127.0.0.1:9", folder, drm_root=drm)
            state.start()
            state.stop()
            assert keep <= set(os.listdir(folder)), os.listdir(folder)
            assert not {day(15), day(400)} & set(os.listdir(folder)), os.listdir(folder)

            state._append_gpu_jsonl({"t": (now + dt.timedelta(days=1)).timestamp() * 1000})
            left = set(os.listdir(folder))
            assert day(-1) in left and day(14) not in left and keep - {day(14)} <= left, left

        check("GPU samples older than 14 days are deleted", test_gpu_log_retention)

        no_gpu = os.path.join(tmpdir, "no-drm")
        os.makedirs(no_gpu)

        @contextlib.contextmanager
        def collector(name: str, upstream_port: int = 9, token: Optional[str] = None) -> Iterator[Tuple[Any, int]]:
            """The collector in this process, without its background threads."""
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

        # 20. A query opens only the files of the days it is about
        def test_gpu_query_by_date() -> None:
            now = dt.datetime.now(dt.timezone.utc)
            noon = now.replace(hour=12, minute=0, second=0, microsecond=0)
            ms = {ago: int((noon - dt.timedelta(days=ago)).timestamp() * 1000) for ago in range(1, 9)}
            with collector("odd [name]*") as (state, _):  # its name has glob characters
                for ago, t in ms.items():
                    path = os.path.join(state.log_dir, (noon - dt.timedelta(days=ago)).strftime("gpu-%Y-%m-%d.jsonl"))
                    with open(path, "w") as f:
                        f.write(json.dumps({"t": t}) + "\n{broken\n")
                opened: List[str] = []
                real_open, real_loads = open, json.loads

                def spy_open(path: Any, *args: Any, **kw: Any) -> Any:
                    opened.append(os.path.basename(str(path)))
                    return real_open(path, *args, **kw)

                def spy_loads(*args: Any, **kw: Any) -> Any:
                    assert not state.file_lock.locked(), "requests can't be logged while this parses"
                    return real_loads(*args, **kw)

                hour = 3_600_000
                with mock.patch.object(tt, "open", spy_open, create=True), mock.patch.object(tt.json, "loads", spy_loads):
                    got = state.load_gpu_samples(since_ms=ms[3] - hour, until_ms=ms[2] + hour)
                assert [s["t"] for s in got] == [ms[3], ms[2]], got
                assert opened == [(noon - dt.timedelta(days=d)).strftime("gpu-%Y-%m-%d.jsonl") for d in (3, 2)], opened
                assert len([s for s in state.load_gpu_samples(since_ms=0) if s["t"] in ms.values()]) == len(ms)
                state.load_gpu_samples(since_ms=1 << 80)  # far beyond what a date can be

        check("GPU history opens only the days asked for, and parses without the lock", test_gpu_query_by_date)

        # 21. Logs say what someone worked on, and when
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
                os.chmod(os.path.join(folder, "requests.jsonl"), 0o644)  # from an earlier version
                with collector("private"):
                    assert os.stat(os.path.join(folder, "requests.jsonl")).st_mode & 0o777 == 0o600
            finally:
                os.umask(old_umask)

        check("Log files are private (0600 in a 0700 folder)", test_private_files)

        # 22. The server takes its token from the environment too, and needs one to be reachable from elsewhere
        def test_token_from_environment() -> None:
            port = find_free_port()
            env = {**os.environ, "EXL3_TELEMETRY_TOKEN": TEST_TOKEN, "EXL3_DRM_ROOT": no_gpu}
            argv = [sys.executable, TELEMETRY_SCRIPT, "--log-dir", os.path.join(tmpdir, "env-token"), "--listen"]
            p = subprocess.Popen([*argv, f"127.0.0.1:{port}"], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, text=True)
            try:
                wait_ready(port, "/api/status", headers={"X-Telemetry-Token": TEST_TOKEN})
                for headers in ({}, {"X-Telemetry-Token": "wrong"}, {"X-Telemetry-Token": "\xe9"}):
                    assert http_req(port, "GET", "/api/status", headers=headers)[0] == 401, headers
            finally:
                stop_proc(p)
            del env["EXL3_TELEMETRY_TOKEN"]
            for listen in ("0.0.0.0:0", "[::]:0", "192.168.1.5:0"):
                res = subprocess.run([*argv, listen], env=env, capture_output=True, text=True, timeout=10)
                assert res.returncode == 2 and "--token" in res.stderr, (listen, res)

        check("EXL3_TELEMETRY_TOKEN on the server, and no open port without a token", test_token_from_environment)

        # 23. Without a token, only pages from this computer
        def test_loopback_only() -> None:
            with collector("loopback") as (_, port):
                for origin in ("http://127.0.0.1:8080", "http://localhost:3000", "https://localhost", "http://[::1]:8080"):
                    for method in ("GET", "OPTIONS"):
                        st, hdrs, _ = http_req(port, method, "/api/status", headers={"Origin": origin})
                        assert st == 200 and hdrs.get("access-control-allow-origin") == origin, (origin, st, hdrs)
                        assert "origin" in hdrs["vary"].lower()
                assert "access-control-allow-origin" not in http_req(port, "GET", "/api/status")[1]
                for origin in ("https://evil.example", "null", "http://localhost.evil.example", "http://127.0.0.1.evil.example", "file://", "http://192.168.1.5"):
                    for method, path in (("GET", "/api/logs"), ("POST", "/api/probe"), ("OPTIONS", "/api/probe"), ("GET", "/metrics")):
                        st, hdrs, _ = http_req(port, method, path, headers={"Origin": origin})
                        assert st == 403 and "access-control-allow-origin" not in hdrs, (origin, method, path, st, hdrs)
                for host in ("evil.example", f"evil.example:{port}", "localhost.evil.example", "", "a@127.0.0.1"):  # DNS rebinding
                    for path in ("/api/logs", "/metrics", "/v1/model", "/health"):
                        assert http_req(port, "GET", path, headers={"Host": host})[0] == 403, (host, path)
                for host in ("localhost", f"localhost:{port}", "[::1]:1", "127.0.0.1:1"):  # another port: an SSH tunnel
                    assert http_req(port, "GET", "/api/status", headers={"Host": host})[0] == 200, host
                # What is proxied is up to TabbyAPI, and a container may know this computer by another address
                assert http_req(port, "GET", "/health", headers={"Host": "10.0.2.2:8097"})[0] == 502
                assert http_req(port, "GET", "/api/status", headers={"Host": "10.0.2.2:8097"})[0] == 403
            with collector("with-token", token=TEST_TOKEN) as (_, port):
                headers = {"Origin": "https://my.example", "Host": "my.example", "X-Telemetry-Token": TEST_TOKEN}
                st, hdrs, _ = http_req(port, "GET", "/api/status", headers=headers)
                assert (st, hdrs.get("access-control-allow-origin")) == (200, "*")

        check("Without a token: loopback Host, Origin and CORS only", test_loopback_only)

        # 24. Bodies that can't be read
        def test_bad_bodies() -> None:
            with collector("bodies") as (state, port):
                head = f"POST %s HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nContent-Type: application/json\r\n"
                smuggled = f"GET /api/status HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n\r\n"
                for path in ("/v1/chat/completions", "/api/probe"):
                    for size in ("zz", "-5", "0x5", "+5", "1_0", "fffffffff"):
                        out = raw_req(port, f"{head % path}Transfer-Encoding: chunked\r\n\r\n{size}\r\nhello\r\n0\r\n\r\n{smuggled}".encode())
                        assert out.startswith(b"HTTP/1.1 400 ") and out.count(b"HTTP/1.1") == 1, (path, size, out)
                    for length in ("abc", "-1"):
                        out = raw_req(port, f"{head % path}Content-Length: {length}\r\n\r\n{smuggled}".encode())
                        assert out.startswith(b"HTTP/1.1 400 ") and out.count(b"HTTP/1.1") == 1, (path, length, out)
                big = tt.MAX_API_BODY + 1
                for framing in (f"Content-Length: {big}\r\n\r\n", f"Transfer-Encoding: chunked\r\n\r\n{big:x}\r\n"):
                    assert raw_req(port, (head % "/api/probe" + framing).encode()).startswith(b"HTTP/1.1 413 "), framing
                for method in ("PUT", "PATCH", "DELETE"):
                    for path in ("/api/probe", "/api/logs", "/metrics"):
                        st, hdrs, raw = http_req(port, method, path)
                        assert st == 405 and "POST" in hdrs["allow"], (method, path, st)
                assert state.in_flight == 0
                good = raw_req(port, f"{head % '/api/probe'}Connection: close\r\nTransfer-Encoding: chunked\r\n\r\n8;x=1\r\n{{\"kind\"\r\n6\r\n:\"no\"}}\r\n0\r\n\r\n".encode())
                assert b"Unknown probe kind 'no'" in good, good

        check("Malformed (400), oversized (413) and unsupported (405) requests", test_bad_bodies)

        # 25. Nobody waits for the answer any more: the GPU shouldn't either
        def test_hangup_before_the_answer() -> None:
            class SlowHandler(http.server.BaseHTTPRequestHandler):
                def log_message(self, *a):
                    return

                def do_POST(self):
                    body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                    if body.get("headers_first"):
                        self.send_response(200)
                        self.send_header("Content-Type", body["headers_first"])
                        self.end_headers()
                        self.wfile.flush()
                    waiting.set()
                    self.connection.settimeout(8.0)
                    try:
                        closed.append(self.connection.recv(1) == b"")  # what TabbyAPI notices, and then stops generating
                    except OSError as exc:
                        closed.append(isinstance(exc, ConnectionError))
                    self.close_connection = True

            srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), SlowHandler)
            srv.daemon_threads = True
            threading.Thread(target=srv.serve_forever, daemon=True).start()
            try:
                with collector("hangup", srv.server_address[1]) as (state, port):
                    for headers_first in (None, "application/json", "text/event-stream"):
                        waiting, closed = threading.Event(), []
                        body = json.dumps({"stream": headers_first == "text/event-stream", "headers_first": headers_first}).encode()
                        s = socket.create_connection(("127.0.0.1", port), timeout=5.0)
                        s.sendall(f"POST /v1/chat/completions HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: {len(body)}\r\n\r\n".encode() + body)
                        assert waiting.wait(5.0)
                        assert state.in_flight == 1
                        s.close()
                        deadline = time.monotonic() + 5.0
                        while (state.in_flight or not closed) and time.monotonic() < deadline:
                            time.sleep(0.01)
                        assert closed == [True] and state.in_flight == 0, (headers_first, closed, state.in_flight)
                        rec = state.req_ring[-1]
                        want = 200 if headers_first == "text/event-stream" else 499
                        assert (rec["error"], rec["status"]) == ("client disconnected", want), rec
                    deadline = time.monotonic() + 5.0
                    while any(t.name == "hangup-watch" for t in threading.enumerate()) and time.monotonic() < deadline:
                        time.sleep(0.01)
                    assert not any(t.name == "hangup-watch" for t in threading.enumerate())
            finally:
                srv.shutdown()
                srv.server_close()

        check("A client that hangs up early stops the upstream request too", test_hangup_before_the_answer)

        # 26. A page that doesn't keep up, while other threads fill its queue
        def test_full_queue() -> None:
            with collector("queue") as (state, _):
                q = state.subscribe()
                with mock.patch.object(q, "put_nowait", side_effect=queue.Full):
                    state.broadcast("gpu", {})
                for n in range(300):
                    state.broadcast("gpu", n)
                assert q.qsize() == 256 and list(q.queue)[-1] == ("gpu", 299)

        check("A full event queue never raises", test_full_queue)

        # 27. TPS extraction precedence & 4xx error classification without an explicit error string
        def test_tps_precedence_and_4xx_error_classification() -> None:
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
            assert (r_timings["decode_tps"], r_timings["prefill_tps"]) == (123.45, 2345.67), r_timings
            r_usage = tt.build_completion_record(
                **base_kw,
                usage={"completion_tokens": 50, "completion_tokens_per_sec": 80.0, "prompt_tokens_per_sec": 1000.0},
                timings={},
            )
            assert (r_usage["decode_tps"], r_usage["prefill_tps"]) == (80.0, 1000.0), r_usage
            r_fallback = tt.build_completion_record(**base_kw, usage={"completion_tokens": 50}, timings={})
            assert (r_fallback["decode_tps"], r_fallback["prefill_tps"]) == (50.0, None), r_fallback

            with collector("err-class") as (state, _):
                recs = [
                    {"ts_ms": 1000, "status": 200, "error": None, "model": "m", "client": "c"},
                    {"ts_ms": 1001, "status": 400, "error": None, "model": "m", "client": "c"},
                    {"ts_ms": 1002, "status": 200, "error": "client disconnected", "model": "m", "client": "c"},
                ]
                assert len(state.filter_requests(recs, status_filter="error")) == 2
                assert len(state.filter_requests(recs, status_filter="ok")) == 1
                summary = state.build_summary_block(recs, [], None, "2026-01-01T00:00:00.000Z", None)
                assert summary["errors"] == 2 and summary["by_model"]["m"]["errors"] == 2

        check("TPS precedence (timings > usage > fallback) & 4xx error classification", test_tps_precedence_and_4xx_error_classification)

    print(f"\nALL {len(passed)} TELEMETRY TESTS PASSED.", flush=True)


if __name__ == "__main__":
    run_all_tests()
