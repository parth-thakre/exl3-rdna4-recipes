#!/usr/bin/env python3
"""
Stdlib-only contract test suite for mock_tabby.py against TabbyAPI e0a192d8 shapes.

Starts dashboard/scripts/mock_tabby.py on an ephemeral free port with --api-key set
and verifies routes, auth, CORS preflight (localhost + Origin: null + HTTPS),
non-streaming chat, SSE streaming framing, reasoning_content separation,
usage + timings fields, and incremental tool_calls streaming.
"""

from __future__ import annotations

import http.client
import json
import re
import os
import socket
import subprocess
import sys
import time
from typing import Any, Dict, List, Optional, Tuple


MOCK_SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "mock_tabby.py")
TEST_API_KEY = "test-tabby-key-contract-1234"
TEST_ADMIN_KEY = "test-tabby-admin-contract-9999"
TEST_MODEL = "Qwen4-35B-A3B-EXL3-3.65bpw"
TEST_ALT_MODEL = "Inkling-2-Mini-EXL3-3.6bpw"
TEST_DRAFT = "Qwen4-35B-A3B-DFlash2-bf16"
TEST_ALT_DRAFT = "Inkling-2-Mini-DFlash2-EXL3-8.0bpw"
TEST_MAX_SEQ = 261888


def find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def wait_for_health(port: int, timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=1.0)
            conn.request("GET", "/health")
            resp = conn.getresponse()
            resp.read()
            conn.close()
            if resp.status == 200:
                return
        except OSError:
            time.sleep(0.05)
    raise RuntimeError(f"mock_tabby.py did not become healthy on port {port} within {timeout}s")


def request_raw(
    port: int,
    method: str,
    path: str,
    headers: Optional[Dict[str, str]] = None,
    body: Optional[Dict[str, Any]] = None,
) -> Tuple[int, Dict[str, str], bytes]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=15.0)
    hdrs = dict(headers or {})
    payload = None
    if body is not None:
        payload = json.dumps(body).encode("utf-8")
        hdrs.setdefault("Content-Type", "application/json")
    conn.request(method, path, body=payload, headers=hdrs)
    resp = conn.getresponse()
    raw = resp.read()
    resp_headers = {k.lower(): v for k, v in resp.getheaders()}
    status = resp.status
    conn.close()
    return status, resp_headers, raw


def parse_sse_frames(raw: bytes) -> List[str]:
    text = raw.decode("utf-8")
    events: List[str] = []
    for block in re.split(r"\r?\n\r?\n", text):
        block = block.strip()
        if not block:
            continue
        data_lines = []
        for line in block.splitlines():
            if line.startswith("data:"):
                data_lines.append(line[5:].lstrip(" "))
        if data_lines:
            events.append("\n".join(data_lines))
    return events


def run_tests(port: int) -> None:
    passed: List[str] = []

    def check(name: str, fn) -> None:
        fn()
        passed.append(name)
        print(f"PASS  {name}")

    auth_bearer = {"Authorization": f"Bearer {TEST_API_KEY}"}
    auth_xkey = {"X-API-Key": TEST_API_KEY}

    # 1. /health requires NO auth even when --api-key is set
    def test_health() -> None:
        st, hdrs, raw = request_raw(port, "GET", "/health", headers={"Origin": "http://127.0.0.1:8080"})
        assert st == 200, f"expected 200, got {st}"
        data = json.loads(raw)
        assert data == {"status": "healthy", "issues": []}, f"unexpected health: {data}"
        assert hdrs.get("access-control-allow-origin") == "*", f"missing ACAO: {hdrs}"

    check("GET /health (no auth, CORS header)", test_health)

    # 2. Auth enforcement (401 shapes match common/auth.py:236-259)
    def test_auth_401() -> None:
        st, hdrs, raw = request_raw(port, "GET", "/v1/model", headers={"Origin": "http://127.0.0.1:8080"})
        assert st == 401, f"expected 401 without key, got {st}"
        assert json.loads(raw) == {"detail": "Please provide an API key"}, f"bad 401 body: {raw}"
        assert hdrs.get("access-control-allow-origin") == "*", "401 must still include CORS header"

        st2, _, raw2 = request_raw(port, "GET", "/v1/model", headers={"Authorization": "Bearer wrong"})
        assert st2 == 401, f"expected 401 with bad bearer, got {st2}"
        assert json.loads(raw2) == {"detail": "Invalid API key"}, f"bad invalid-key body: {raw2}"

        st3, _, _ = request_raw(port, "GET", "/v1/model", headers=auth_xkey)
        assert st3 == 200, f"expected 200 with X-API-Key, got {st3}"

        st4, _, _ = request_raw(port, "GET", "/v1/model", headers=auth_bearer)
        assert st4 == 200, f"expected 200 with Bearer token, got {st4}"

    check("Auth 401 shapes + Bearer & X-API-Key acceptance", test_auth_401)

    # 3. CORS preflight from localhost, file:// (Origin: null), and HTTPS GitHub Pages
    def test_cors_preflight() -> None:
        for origin in ("http://127.0.0.1:8080", "null", "https://example.github.io"):
            st, hdrs, raw = request_raw(
                port,
                "OPTIONS",
                "/v1/chat/completions",
                headers={
                    "Origin": origin,
                    "Access-Control-Request-Method": "POST",
                    "Access-Control-Request-Headers": "authorization, content-type",
                },
            )
            assert st == 200, f"preflight failed for {origin}: {st}"
            assert raw == b"OK", f"unexpected preflight body: {raw}"
            assert hdrs.get("access-control-allow-origin") == "*", f"bad ACAO for {origin}: {hdrs}"
            assert "POST" in hdrs.get("access-control-allow-methods", ""), f"missing POST in ACAM: {hdrs}"
            assert "authorization" in hdrs.get("access-control-allow-headers", "").lower(), f"missing auth in ACAH: {hdrs}"
            assert "access-control-allow-credentials" not in hdrs, "TabbyAPI sets allow_credentials=False"
            assert "access-control-allow-private-network" not in hdrs, "TabbyAPI does not set ACAPN"

    check("CORS OPTIONS preflight (localhost, Origin: null, GitHub Pages)", test_cors_preflight)

    # 4. /v1/model, /v1/models, /props, /v1/token/encode
    def test_metadata_routes() -> None:
        st, _, raw = request_raw(port, "GET", "/v1/model", headers=auth_bearer)
        assert st == 200
        m = json.loads(raw)
        assert m["id"] == TEST_MODEL
        assert m["object"] == "model"
        assert m["owned_by"] == "tabbyAPI"
        assert m["max_model_len"] == TEST_MAX_SEQ
        params = m["parameters"]
        assert params["max_seq_len"] == TEST_MAX_SEQ
        assert params["cache_mode"] == "Q4"
        assert params["chunk_size"] == 2048
        assert params["max_batch_size"] == 4
        assert params["use_vision"] is True
        # ExLlamaV3 model_info() leaves parameters.draft null; the drafter is listed on /v1/model/draft/list
        assert params["draft"] is None
        assert m["meta"]["n_ctx"] == TEST_MAX_SEQ
        st, _, raw = request_raw(port, "GET", "/v1/model/draft/list", headers=auth_bearer)
        assert st == 200
        dl = json.loads(raw)
        assert dl["object"] == "list" and dl["data"][0]["id"] == TEST_DRAFT

        st, _, raw = request_raw(port, "GET", "/v1/models", headers=auth_bearer)
        assert st == 200
        ml = json.loads(raw)
        assert ml["object"] == "list"
        assert len(ml["data"]) == 1
        assert ml["data"][0]["id"] == TEST_MODEL
        assert ml["data"][0]["max_model_len"] == TEST_MAX_SEQ

        st, _, raw = request_raw(port, "GET", "/props", headers=auth_bearer)
        assert st == 200
        props = json.loads(raw)
        assert props["default_generation_settings"]["n_ctx"] == TEST_MAX_SEQ
        assert props["modalities"]["vision"] is True
        assert props["total_slots"] == 4

        st, _, raw = request_raw(
            port,
            "POST",
            "/v1/token/encode",
            headers=auth_bearer,
            body={"text": "Hello from EXL3 dashboard"},
        )
        assert st == 200
        enc = json.loads(raw)
        assert isinstance(enc["tokens"], list) and enc["length"] == len(enc["tokens"]) and enc["length"] > 0

    check("Metadata routes (/v1/model, /v1/models, /props, /v1/token/encode)", test_metadata_routes)

    # 5. Non-streaming chat completion
    def test_non_streaming_chat() -> None:
        st, _, raw = request_raw(
            port,
            "POST",
            "/v1/chat/completions",
            headers=auth_bearer,
            body={
                "model": TEST_MODEL,
                "messages": [{"role": "user", "content": "Say hello briefly."}],
                "stream": False,
                "max_tokens": 16,
            },
        )
        assert st == 200, f"expected 200, got {st}: {raw}"
        res = json.loads(raw)
        assert res["object"] == "chat.completion"
        assert res["id"].startswith("cmpl-")
        assert res["model"] == TEST_MODEL
        ch = res["choices"][0]
        assert ch["finish_reason"] == "stop"
        assert ch["message"]["role"] == "assistant"
        assert isinstance(ch["message"]["content"], str) and len(ch["message"]["content"]) > 0
        assert isinstance(ch["message"]["reasoning_content"], str)
        usage = res["usage"]
        for k in (
            "prompt_tokens",
            "prompt_tokens_details",
            "prompt_time",
            "prompt_tokens_per_sec",
            "completion_tokens",
            "completion_tokens_details",
            "completion_time",
            "completion_tokens_per_sec",
            "total_tokens",
            "total_time",
        ):
            assert k in usage, f"missing usage key {k}"
        assert usage["total_tokens"] == usage["prompt_tokens"] + usage["completion_tokens"]
        assert "cached_tokens" in usage["prompt_tokens_details"]
        assert usage["completion_tokens_details"]["accepted_prediction_tokens"] > 0
        timings = res["timings"]
        for k in (
            "cache_n",
            "prompt_n",
            "prompt_ms",
            "prompt_per_second",
            "predicted_n",
            "predicted_ms",
            "predicted_per_second",
            "draft_n",
            "draft_n_accepted",
        ):
            assert k in timings, f"missing timings key {k}"

    check("POST /v1/chat/completions (non-streaming + usage + timings)", test_non_streaming_chat)

    # 6. Streaming chat completion with include_usage=True
    def test_streaming_chat() -> None:
        st, hdrs, raw = request_raw(
            port,
            "POST",
            "/v1/chat/completions",
            headers={**auth_bearer, "Origin": "http://127.0.0.1:8080"},
            body={
                "model": TEST_MODEL,
                "messages": [{"role": "user", "content": "Stream a short test."}],
                "stream": True,
                "stream_options": {"include_usage": True},
                "max_tokens": 12,
            },
        )
        assert st == 200
        assert hdrs.get("content-type", "").startswith("text/event-stream")
        assert hdrs.get("access-control-allow-origin") == "*"

        frames = parse_sse_frames(raw)
        assert len(frames) >= 5, f"expected >=5 SSE frames, got {len(frames)}"
        assert frames[-1] == "[DONE]", f"last SSE frame must be [DONE], got {frames[-1]}"

        chunks = [json.loads(f) for f in frames[:-1]]
        assert all(c["object"] == "chat.completion.chunk" for c in chunks)
        assert all(c["id"].startswith("chatcmpl-") for c in chunks)

        # First delta includes role: assistant
        assert chunks[0]["choices"][0]["delta"].get("role") == "assistant"

        reasoning_parts = []
        content_parts = []
        seen_content = False
        for c in chunks[:-1]:
            d = c["choices"][0]["delta"]
            assert not ("reasoning_content" in d and "content" in d), (
                "TabbyAPI never emits reasoning_content and content in the same SSE frame"
            )
            if "reasoning_content" in d:
                assert not seen_content, "reasoning_content must precede content"
                reasoning_parts.append(d["reasoning_content"])
            if "content" in d:
                seen_content = True
                content_parts.append(d["content"])
            assert c["choices"][0]["finish_reason"] is None, (
                "finish_reason must be suppressed until usage chunk when include_usage=True"
            )

        assert "".join(reasoning_parts)
        assert "".join(content_parts)

        final_chunk = chunks[-1]
        assert final_chunk["choices"][0]["finish_reason"] == "stop"
        assert final_chunk["choices"][0]["delta"] == {}
        assert "usage" in final_chunk and "timings" in final_chunk
        u = final_chunk["usage"]
        assert u["prompt_tokens"] > 0 and u["completion_tokens"] > 0
        assert u["total_tokens"] == u["prompt_tokens"] + u["completion_tokens"]
        assert isinstance(u["completion_tokens_per_sec"], (int, float))
        assert final_chunk["timings"]["predicted_n"] == u["completion_tokens"]

    check("POST /v1/chat/completions (SSE stream + reasoning + usage + timings + [DONE])", test_streaming_chat)

    # 7. Streaming with enable_thinking=False suppresses reasoning_content
    def test_streaming_no_thinking() -> None:
        st, _, raw = request_raw(
            port,
            "POST",
            "/v1/chat/completions",
            headers=auth_bearer,
            body={
                "model": TEST_MODEL,
                "messages": [{"role": "user", "content": "No thinking test"}],
                "stream": True,
                "enable_thinking": False,
                "max_tokens": 8,
            },
        )
        assert st == 200
        frames = parse_sse_frames(raw)
        assert frames[-1] == "[DONE]"
        chunks = [json.loads(f) for f in frames[:-1]]
        assert not any("reasoning_content" in c["choices"][0]["delta"] for c in chunks)
        # Without include_usage, usage is absent and timings is on the finish chunk
        assert "usage" not in chunks[-1]
        assert chunks[-1]["choices"][0]["finish_reason"] == "stop"
        assert "timings" in chunks[-1]

    check("POST /v1/chat/completions (enable_thinking=False, include_usage=False)", test_streaming_no_thinking)

    # 8. Streaming tool_calls deltas
    def test_streaming_tool_calls() -> None:
        st, _, raw = request_raw(
            port,
            "POST",
            "/v1/chat/completions",
            headers=auth_bearer,
            body={
                "model": TEST_MODEL,
                "messages": [{"role": "user", "content": "What is the weather in San Francisco?"}],
                "stream": True,
                "stream_options": {"include_usage": True},
                "tools": [
                    {
                        "type": "function",
                        "function": {
                            "name": "get_weather",
                            "description": "Get weather for a location",
                            "parameters": {
                                "type": "object",
                                "properties": {
                                    "location": {"type": "string"},
                                    "unit": {"type": "string", "enum": ["celsius", "fahrenheit"]},
                                },
                                "required": ["location"],
                            },
                        },
                    }
                ],
            },
        )
        assert st == 200
        frames = parse_sse_frames(raw)
        assert frames[-1] == "[DONE]"
        chunks = [json.loads(f) for f in frames[:-1]]

        tc_deltas = [
            c["choices"][0]["delta"]["tool_calls"][0]
            for c in chunks
            if "tool_calls" in c["choices"][0]["delta"]
        ]
        assert len(tc_deltas) >= 3, f"expected streamed tool_call pieces, got {len(tc_deltas)}"
        first = tc_deltas[0]
        assert first["index"] == 0
        assert first["id"].startswith("call_")
        assert first["type"] == "function"
        assert first["function"]["name"] == "get_weather"
        assert first["function"]["arguments"] == "{"
        assert tc_deltas[-1]["function"]["arguments"] == "}"

        assembled_args = "".join(d["function"]["arguments"] for d in tc_deltas)
        parsed = json.loads(assembled_args)
        assert "location" in parsed and "unit" in parsed, f"unexpected tool args: {parsed}"
        assert chunks[-1]["choices"][0]["finish_reason"] == "tool_calls"

    check("POST /v1/chat/completions (incremental tool_calls delta streaming)", test_streaming_tool_calls)

    # 9. /v1/status reflects completed requests
    def test_status() -> None:
        st, _, raw = request_raw(port, "GET", "/v1/status", headers=auth_bearer)
        assert st == 200
        s = json.loads(raw)
        assert s["completed"] >= 4, f"expected >=4 completed jobs, got {s['completed']}"
        assert s["generated_tokens"] > 0
        assert isinstance(s["recent"], list) and len(s["recent"]) >= 4
        assert "cache" in s and s["cache"]["max_tokens"] > 0

    check("GET /v1/status (live counters & recent jobs)", test_status)

    admin_hdr = {"X-Admin-Key": TEST_ADMIN_KEY}
    admin_bearer = {"Authorization": f"Bearer {TEST_ADMIN_KEY}"}

    # 10. GET /v1/model/list with admin key vs normal API key
    def test_admin_model_list() -> None:
        st, _, raw = request_raw(port, "GET", "/v1/model/list", headers=auth_bearer)
        assert st == 200
        api_list = json.loads(raw)
        assert len(api_list["data"]) == 1
        assert api_list["data"][0]["id"] == TEST_MODEL

        # Admin key via Bearer (remember check_api_key inspects X-API-Key/Authorization, not X-Admin-Key alone)
        st, _, raw = request_raw(port, "GET", "/v1/model/list", headers=admin_bearer)
        assert st == 200
        admin_list = json.loads(raw)
        ids = [m["id"] for m in admin_list["data"]]
        assert TEST_MODEL in ids and TEST_ALT_MODEL in ids, f"expected full model list, got {ids}"
        by_id = {m["id"]: m for m in admin_list["data"]}
        assert by_id[TEST_MODEL]["max_model_len"] == TEST_MAX_SEQ
        assert by_id[TEST_MODEL]["meta"]["n_ctx"] == TEST_MAX_SEQ
        assert by_id[TEST_MODEL]["meta"]["size"] > 0
        assert by_id[TEST_ALT_MODEL]["max_model_len"] is None
        assert by_id[TEST_ALT_MODEL]["meta"]["n_ctx"] is None
        assert by_id[TEST_ALT_MODEL]["meta"]["size"] == 0

        # Draft list with admin key returns all draft models on disk
        st, _, raw = request_raw(port, "GET", "/v1/model/draft/list", headers=admin_bearer)
        assert st == 200
        dids = [m["id"] for m in json.loads(raw)["data"]]
        assert TEST_DRAFT in dids and TEST_ALT_DRAFT in dids, f"expected full draft list, got {dids}"

    check("GET /v1/model/list (admin key lists all models; only loaded has n_ctx)", test_admin_model_list)

    # 11. Admin auth enforcement on /v1/model/load and /v1/model/unload
    def test_admin_auth_enforcement() -> None:
        st, _, raw = request_raw(port, "POST", "/v1/model/unload")
        assert st == 401 and json.loads(raw) == {"detail": "Please provide an admin key"}

        # Regular api_key must be rejected on admin routes
        st, _, raw = request_raw(port, "POST", "/v1/model/unload", headers=auth_bearer)
        assert st == 401 and json.loads(raw) == {"detail": "Invalid admin key"}

        st, _, raw = request_raw(
            port,
            "POST",
            "/v1/model/load",
            headers={"X-Admin-Key": "wrong-admin"},
            body={"model_name": TEST_ALT_MODEL},
        )
        assert st == 401 and json.loads(raw) == {"detail": "Invalid admin key"}

        # Bad model name -> 400
        st, _, raw = request_raw(
            port,
            "POST",
            "/v1/model/load",
            headers=admin_hdr,
            body={"model_name": "does-not-exist"},
        )
        assert st == 400 and "Could not find the model path" in json.loads(raw)["detail"]

    check("Admin auth 401 & 400 validation on /v1/model/load and /unload", test_admin_auth_enforcement)

    # 12. POST /v1/model/unload + 503 when unloaded + POST /v1/model/load SSE progress
    def test_unload_and_load_sse() -> None:
        st, _, raw = request_raw(port, "POST", "/v1/model/unload", headers=admin_hdr)
        assert st == 200 and json.loads(raw) is None, f"expected 200 null, got {st} {raw}"

        # Unloaded state -> 503 on /v1/model and /v1/model/unload, empty list on normal /v1/model/list
        st, _, raw = request_raw(port, "GET", "/v1/model", headers=auth_bearer)
        assert st == 503 and json.loads(raw) == {"detail": "No models are currently loaded."}

        st, _, raw = request_raw(port, "POST", "/v1/model/unload", headers=admin_bearer)
        assert st == 503 and json.loads(raw) == {"detail": "No models are currently loaded."}

        st, _, raw = request_raw(port, "GET", "/v1/model/list", headers=auth_bearer)
        assert st == 200 and json.loads(raw)["data"] == []

        # Load alternate model with recipe-specific settings and verify SSE progress stream
        st, hdrs, raw = request_raw(
            port,
            "POST",
            "/v1/model/load",
            headers=admin_hdr,
            body={
                "model_name": TEST_ALT_MODEL,
                "max_seq_len": 130816,
                "cache_size": 131072,
                "cache_mode": "Q4",
                "chunk_size": 2048,
                "max_batch_size": 3,
                "cpu_moe_split_experts": 0,
                "vision": True,
                "reasoning": True,
                "tool_format": "inkling",
                "draft_model": {
                    "draft_mode": "model",
                    "draft_model_name": TEST_ALT_DRAFT,
                    "draft_num_tokens": 7,
                    "draft_max_rows": 16,
                },
            },
        )
        assert st == 200, f"load failed: {st} {raw}"
        assert hdrs.get("content-type", "").startswith("text/event-stream")
        frames = parse_sse_frames(raw)
        assert len(frames) >= 4, f"expected >=4 SSE load events, got {len(frames)}"
        assert "[DONE]" not in frames, "TabbyAPI /v1/model/load SSE stream does not emit [DONE]"
        events = [json.loads(f) for f in frames]
        model_types_seen = [e["model_type"] for e in events]
        assert "vision" in model_types_seen and "draft" in model_types_seen and "model" in model_types_seen
        assert events[-1]["model_type"] == "model" and events[-1]["status"] == "finished"
        assert events[-1]["module"] == events[-1]["modules"]

        # Verify /v1/model and /v1/model/draft/list reflect the newly loaded model
        st, _, raw = request_raw(port, "GET", "/v1/model", headers=auth_bearer)
        assert st == 200
        m = json.loads(raw)
        assert m["id"] == TEST_ALT_MODEL
        assert m["max_model_len"] == 130816
        assert m["parameters"]["max_batch_size"] == 3

        st, _, raw = request_raw(port, "GET", "/v1/model/draft/list", headers=auth_bearer)
        assert st == 200
        assert json.loads(raw)["data"][0]["id"] == TEST_ALT_DRAFT

    check("POST /v1/model/unload & /v1/model/load (SSE progress + state update)", test_unload_and_load_sse)

    print(f"\nALL {len(passed)} CONTRACT CHECKS PASSED.")


def main() -> int:
    port = find_free_port()
    cmd = [
        sys.executable,
        MOCK_SCRIPT,
        "--port",
        str(port),
        "--api-key",
        TEST_API_KEY,
        "--admin-key",
        TEST_ADMIN_KEY,
        "--tps",
        "400",
        "--ttft-ms",
        "20",
        "--model-name",
        TEST_MODEL,
        "--max-seq-len",
        str(TEST_MAX_SEQ),
        "--draft-model",
        TEST_DRAFT,
    ]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        wait_for_health(port)
        run_tests(port)
        return 0
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()


if __name__ == "__main__":
    raise SystemExit(main())
