#!/usr/bin/env python3
"""
TEST DOUBLE — Mock TabbyAPI Server (stdlib-only, zero dependencies).

THIS IS A TEST DOUBLE FOR FRONTEND DEVELOPMENT AND CONTRACT TESTING.
It does NOT run ExLlamaV3, does NOT touch any GPU, and returns deterministic
synthetic responses that mirror TabbyAPI commit e0a192d8 (pinned in
setup/versions.sh).

Mirrored routes & behaviours (verified against TabbyAPI e0a192d8):
  - GET  /health                  (no auth; returns {"status": "healthy", "issues": []})
  - GET  /v1/model                (auth if --api-key; ModelCard with parameters/meta/max_model_len)
  - GET  /v1/models               (auth if --api-key/--admin-key; ModelList, full list for admin key)
  - GET  /v1/model/list           (auth if --api-key/--admin-key; alias of /v1/models)
  - GET  /v1/model/draft/list     (auth if --api-key/--admin-key; active drafter, or all for admin key)
  - POST /v1/model/load           (admin auth; SSE ModelLoadResponse progress stream, no [DONE])
  - POST /v1/model/unload         (admin auth; 200 null, or 503 if no model loaded)
  - GET  /props                   (auth if --api-key; llama.cpp-compatible ModelPropsResponse)
  - GET  /v1/status               (auth if --api-key; StatusResponse with live counters)
  - POST /v1/token/encode         (auth if --api-key; TokenEncodeResponse)
  - POST /v1/chat/completions     (auth if --api-key; non-stream & SSE streaming,
                                   stream_options.include_usage, timings, reasoning_content,
                                   incremental tool_calls delta streaming, data: [DONE])
  - POST /v1/completions          (auth if --api-key; non-stream & SSE text completion)

CORS mirrors Starlette CORSMiddleware in endpoints/server.py:49-55 with TabbyAPI's
default network.allowed_origins=["*"] (allow_credentials=False, allow_methods=["*"],
allow_headers=["*"], no Access-Control-Allow-Private-Network header).

Note on parameters.draft in /v1/model:
  In real TabbyAPI e0a192d8, ModelCardParameters defines `draft: Optional[ModelCard] = None`
  (endpoints/core/types/model.py:30), but ExLlamaV3's model_info() (backends/exllamav3/model.py:1199)
  does not populate `parameters.draft` (it stays null). When --draft-model is passed to this
  test double, draft stats ARE reported in `usage.completion_tokens_details` and `timings`,
  and `parameters.draft` is populated with a draft ModelCard so UI layouts can test both
  absent and present draft metadata. Pass --draft-model "" to mirror ExLlamaV3's null draft.
"""

from __future__ import annotations

import argparse
import http.server
import json
import re
import socketserver
import threading
import time
import uuid
from typing import Any, Dict, List, Optional, Tuple


DEFAULT_RESPONSE_TOKENS = [
    "Here", " is", " a", " concise", " verification", " response", " from", " the",
    " mock", " TabbyAPI", " server.", "\n\n",
    "It", " streams", " OpenAI", "-compatible", " SSE", " chunks", " with",
    " realistic", " per", "-token", " pacing,", " separate", " `reasoning_content`",
    " and", " `content`", " deltas,", " plus", " TabbyAPI's", " extended",
    " `usage`", " and", " `timings`", " payload", " on", " completion.",
]

DEFAULT_REASONING_TOKENS = [
    "Let's", " check", " the", " user's", " request", " and", " answer",
    " concisely", " while", " exercising", " streaming", " telemetry.",
]


class MockState:
    def __init__(
        self,
        model_name: str,
        max_seq_len: int,
        api_key: Optional[str],
        tps: float,
        ttft_ms: float,
        draft_model: Optional[str],
        admin_key: Optional[str] = None,
        available_models: Optional[List[str]] = None,
        available_draft_models: Optional[List[str]] = None,
        load_steps: int = 4,
    ) -> None:
        self.loaded = True
        self.model_name = model_name
        self.max_seq_len = max_seq_len
        self.cache_size = ((max_seq_len // 256) + 1) * 256
        self.cache_mode = "Q4"
        self.chunk_size = 2048
        self.max_batch_size = 4
        self.use_vision = True
        self.prompt_template: Optional[str] = "qwen4-effort-aliases"
        self.api_key = api_key if api_key else None
        self.admin_key = admin_key if admin_key else None
        self.tps = max(1.0, float(tps))
        self.ttft_ms = max(0.0, float(ttft_ms))
        self.draft_model = draft_model if draft_model else None
        self.created = int(time.time())
        self.load_steps = max(1, int(load_steps))

        default_models = [
            model_name,
            "Inkling-2-Mini-EXL3-3.6bpw",
            "Qwen3.8-27B-EXL3-SC3.0bpw-H4",
        ]
        if available_models is not None:
            models_list = [m for m in available_models if m]
        else:
            models_list = default_models
        if model_name and model_name not in models_list:
            models_list.insert(0, model_name)
        # Preserve order while deduplicating
        self.available_models: List[str] = list(dict.fromkeys(models_list))

        default_drafts = [
            "Qwen4-35B-A3B-DFlash2-bf16",
            "Inkling-2-Mini-DFlash2-EXL3-8.0bpw",
            "Qwen3.8-27B-DFlash2-EXL3-3.0bpw",
        ]
        if available_draft_models is not None:
            drafts_list = [d for d in available_draft_models if d]
        else:
            drafts_list = ([self.draft_model] if self.draft_model else []) + default_drafts
        self.available_draft_models: List[str] = list(dict.fromkeys(drafts_list))

        self.lock = threading.Lock()
        self.completed = 0
        self.generated_tokens = 0
        self.generated_seconds = 0.0
        self.prefilled_tokens = 0
        self.active_jobs: Dict[str, Dict[str, Any]] = {}
        self.recent_jobs: List[Dict[str, Any]] = []

    def model_meta(self, is_loaded: bool = True) -> Dict[str, Any]:
        return {
            "n_ctx_train": self.cache_size,
            "n_ctx": self.max_seq_len if is_loaded else None,
            "n_vocab": 248320,
            "n_embd": 2048,
            "size": 19_500_000_000 if is_loaded else 0,
        }

    def model_card(
        self,
        include_parameters: bool = True,
        model_id: Optional[str] = None,
        is_loaded: bool = True,
    ) -> Dict[str, Any]:
        mid = model_id if model_id is not None else self.model_name
        params = None
        if include_parameters:
            params = {
                "max_seq_len": self.max_seq_len,
                "cache_size": self.cache_size,
                "cache_mode": self.cache_mode,
                "rope_scale": 1.0,
                "rope_alpha": 1.0,
                "max_batch_size": self.max_batch_size,
                "chunk_size": self.chunk_size,
                "prompt_template": self.prompt_template,
                "prompt_template_content": None,
                "use_vision": self.use_vision,
                # ExLlamaV3 model_info() never fills this in e0a192d8; the drafter is on /v1/model/draft/list
                "draft": None,
            }
        return {
            "id": mid,
            "object": "model",
            "created": self.created,
            "owned_by": "tabbyAPI",
            "logging": None,
            "parameters": params,
            "meta": self.model_meta(is_loaded=is_loaded),
            "max_model_len": self.max_seq_len if is_loaded else None,
        }

    def props_payload(self) -> Dict[str, Any]:
        return {
            "total_slots": self.max_batch_size,
            "model_path": f"../models/{self.model_name}",
            "chat_template": "",
            "default_generation_settings": {
                "n_ctx": self.max_seq_len,
            },
            "modalities": {
                "vision": self.use_vision,
            },
        }

    def status_payload(self) -> Dict[str, Any]:
        with self.lock:
            return {
                "jobs": list(self.active_jobs.values()),
                "recent": list(self.recent_jobs[:10]),
                "completed": self.completed,
                "generated_tokens": self.generated_tokens,
                "generated_seconds": round(self.generated_seconds, 3),
                "prefilled_tokens": self.prefilled_tokens,
                "job_text": False,
                "model": f"../models/{self.model_name}" if self.loaded else None,
                "cache": {
                    "max_tokens": self.cache_size if self.loaded else 0,
                    "used_tokens": sum(
                        j.get("prompt_tokens", 0) + j.get("gen_tokens", 0)
                        for j in self.active_jobs.values()
                    ),
                    "cached_tokens": min(2048, self.prefilled_tokens) if self.loaded else 0,
                    "hit_rate": 0.5 if (self.loaded and self.completed > 0) else None,
                },
                "backend": {
                    "name": "exllamav3",
                    "version": "1.7.4-mock",
                    "commit": "mock-e0a192d8",
                },
            }

    def record_completion(
        self,
        request_id: str,
        prompt_tokens: int,
        cached_tokens: int,
        gen_tokens: int,
        gen_time: float,
        duration: float,
        text_length: int,
        finish_reason: str,
        already_counted: int = 0,
    ) -> None:
        with self.lock:
            self.active_jobs.pop(request_id, None)
            self.completed += 1
            # Streamed jobs counted their tokens while running; add only the remainder, in the same lock
            self.generated_tokens += gen_tokens - already_counted
            self.generated_seconds += gen_time
            self.prefilled_tokens += max(prompt_tokens - cached_tokens, 0)
            self.recent_jobs.insert(
                0,
                {
                    "request_id": request_id,
                    "label": f"chat/completions ({request_id[:8]})",
                    "stage": "finished",
                    "prompt_tokens": prompt_tokens,
                    "cached_tokens": cached_tokens,
                    "prefill_tokens": prompt_tokens,
                    "gen_tokens": gen_tokens,
                    "resume_tokens": 0,
                    "resume_total": 0,
                    # status_display reports no rate for finished jobs
                    "tokens_per_second": None,
                    "duration": round(duration, 3),
                    "waiting_for": None,
                    "text_length": text_length,
                    "finish_reason": finish_reason,
                    "can_cancel": False,
                },
            )
            del self.recent_jobs[20:]


def estimate_tokens(text: str) -> List[int]:
    if not text:
        return []
    pieces = re.findall(r"\S+\s*", text)
    return [1000 + (abs(hash(p)) % 50000) for p in pieces]


def extract_prompt_text(messages: List[Dict[str, Any]]) -> str:
    parts: List[str] = []
    for msg in messages:
        content = msg.get("content")
        if isinstance(content, str):
            parts.append(content)
        elif isinstance(content, list):
            for item in content:
                if isinstance(item, dict) and item.get("type") == "text":
                    parts.append(str(item.get("text") or ""))
    return "\n".join(parts)


def should_emit_reasoning(body: Dict[str, Any]) -> bool:
    tv = body.get("template_vars") or body.get("chat_template_kwargs") or {}
    if isinstance(tv, dict):
        if tv.get("enable_thinking") is False:
            return False
        if str(tv.get("reasoning_effort", "")).lower() in ("off", "none", "no_think"):
            return False
    if body.get("enable_thinking") is False:
        return False
    if str(body.get("reasoning_effort", "")).lower() in ("off", "none", "no_think"):
        return False
    reasoning_obj = body.get("reasoning")
    if isinstance(reasoning_obj, dict):
        if reasoning_obj.get("enabled") is False:
            return False
        if str(reasoning_obj.get("effort", "")).lower() in ("off", "none", "no_think"):
            return False
    return True


def build_mock_tool_call(tools: List[Dict[str, Any]]) -> Tuple[str, str, Dict[str, Any]]:
    call_id = f"call_{uuid.uuid4().hex[:24]}"
    fn_name = "get_weather"
    args: Dict[str, Any] = {"location": "San Francisco, CA", "unit": "celsius"}

    if tools and isinstance(tools[0], dict):
        fn = tools[0].get("function") or {}
        if isinstance(fn, dict) and fn.get("name"):
            fn_name = str(fn["name"])
            props = (fn.get("parameters") or {}).get("properties") or {}
            if isinstance(props, dict) and props:
                built: Dict[str, Any] = {}
                for k, schema in props.items():
                    if not isinstance(schema, dict):
                        built[k] = "sample"
                        continue
                    enum = schema.get("enum")
                    t = schema.get("type")
                    if isinstance(enum, list) and enum:
                        built[k] = enum[0]
                    elif t == "integer":
                        built[k] = 42
                    elif t == "number":
                        built[k] = 3.14
                    elif t == "boolean":
                        built[k] = True
                    elif t == "array":
                        built[k] = ["item1"]
                    elif t == "object":
                        built[k] = {}
                    else:
                        if "loc" in k.lower() or "city" in k.lower():
                            built[k] = "San Francisco, CA"
                        elif "unit" in k.lower():
                            built[k] = "celsius"
                        else:
                            built[k] = f"mock_{k}"
                args = built

    return call_id, fn_name, args


def compute_usage_and_timings(
    state: MockState,
    prompt_tokens: int,
    cached_tokens: int,
    gen_tokens: int,
    prompt_time: float,
    gen_time: float,
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    prompt_time_r = round(max(prompt_time, 0.001), 2)
    gen_time_r = round(max(gen_time, 0.001), 2)
    total_time_r = round(prompt_time_r + gen_time_r, 2)

    uncached_prompt = max(prompt_tokens - cached_tokens, 0)
    prompt_tps = (
        "Indeterminate"
        if prompt_time_r == 0
        else round(uncached_prompt / prompt_time_r, 2)
    )
    gen_tps = (
        "Indeterminate"
        if gen_time_r == 0
        else round(gen_tokens / gen_time_r, 2)
    )

    if state.draft_model:
        accepted = int(round(gen_tokens * 0.72))
        rejected = max(1, int(round(gen_tokens * 0.14)))
    else:
        accepted = 0
        rejected = 0

    usage: Dict[str, Any] = {
        "prompt_tokens": prompt_tokens,
        "prompt_tokens_details": {"cached_tokens": cached_tokens},
        "prompt_time": prompt_time_r,
        "prompt_tokens_per_sec": prompt_tps,
        "completion_tokens": gen_tokens,
        "completion_tokens_details": {
            "accepted_prediction_tokens": accepted,
            "rejected_prediction_tokens": rejected,
        },
        "completion_time": gen_time_r,
        "completion_tokens_per_sec": gen_tps,
        "total_tokens": prompt_tokens + gen_tokens,
        "total_time": total_time_r,
    }

    prompt_ms = prompt_time_r * 1000.0
    predicted_ms = gen_time_r * 1000.0
    timings: Dict[str, Any] = {
        "cache_n": cached_tokens,
        "prompt_n": uncached_prompt,
        "prompt_ms": prompt_ms,
        "prompt_per_token_ms": (prompt_ms / uncached_prompt) if uncached_prompt > 0 else 0.0,
        "prompt_per_second": (1000.0 / prompt_ms * uncached_prompt) if prompt_ms > 0 else 0.0,
        "predicted_n": gen_tokens,
        "predicted_ms": predicted_ms,
        "predicted_per_token_ms": (predicted_ms / gen_tokens) if gen_tokens > 0 else 0.0,
        "predicted_per_second": (1000.0 / predicted_ms * gen_tokens) if predicted_ms > 0 else 0.0,
    }
    if accepted + rejected > 0:
        timings["draft_n"] = accepted + rejected
        timings["draft_n_accepted"] = accepted

    return usage, timings


class MockTabbyHandler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    state: MockState  # attached on server subclass

    def log_message(self, format: str, *args: Any) -> None:
        # Suppress noisy default stderr logging unless desired
        return

    def _cors_headers(self, preflight: bool = False) -> List[Tuple[str, str]]:
        origin = self.headers.get("Origin")
        if not origin:
            return []
        headers: List[Tuple[str, str]] = [
            ("Access-Control-Allow-Origin", "*"),
        ]
        if preflight:
            headers.append(
                ("Access-Control-Allow-Methods", "DELETE, GET, HEAD, OPTIONS, PATCH, POST, PUT")
            )
            headers.append(("Access-Control-Max-Age", "600"))
            req_headers = self.headers.get("Access-Control-Request-Headers")
            if req_headers:
                headers.append(("Access-Control-Allow-Headers", req_headers))
        return headers

    def _send_json(self, status: int, payload: Any) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        for k, v in self._cors_headers(preflight=False):
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _auth_enabled(self) -> bool:
        return bool(self.state.api_key or self.state.admin_key)

    def _verify_key(self, token: str, key_type: str) -> bool:
        # Mirrors common/auth.py:49-56 (admin_key is valid for api_key calls too)
        if key_type == "admin_key":
            return bool(self.state.admin_key and token == self.state.admin_key)
        if key_type == "api_key":
            return bool(
                (self.state.api_key and token == self.state.api_key)
                or (self.state.admin_key and token == self.state.admin_key)
            )
        return False

    def _get_key_permission(self) -> str:
        # Mirrors common/auth.py:209-234
        if not self._auth_enabled():
            return "admin"
        test_key = (
            self.headers.get("X-Admin-Key")
            or self.headers.get("X-API-Key")
            or self.headers.get("Authorization")
        )
        if not test_key:
            return "api"
        if test_key.lower().startswith("bearer "):
            test_key = test_key.split(" ", 1)[1]
        if self._verify_key(test_key, "admin_key"):
            return "admin"
        return "api"

    def _check_auth(self) -> bool:
        if not self._auth_enabled():
            return True

        x_api_key = self.headers.get("X-API-Key")
        authorization = self.headers.get("Authorization")

        # Mirrors common/auth.py:236-259 (check_api_key)
        if x_api_key:
            if not self._verify_key(x_api_key, "api_key"):
                self._send_json(401, {"detail": "Invalid API key"})
                return False
            return True

        if authorization:
            parts = authorization.split(" ")
            if len(parts) < 2 or parts[0].lower() != "bearer" or not self._verify_key(parts[1], "api_key"):
                self._send_json(401, {"detail": "Invalid API key"})
                return False
            return True

        self._send_json(401, {"detail": "Please provide an API key"})
        return False

    def _check_admin_auth(self) -> bool:
        if not self._auth_enabled():
            return True

        x_admin_key = self.headers.get("X-Admin-Key")
        authorization = self.headers.get("Authorization")

        # Mirrors common/auth.py:262-284 (check_admin_key)
        if x_admin_key:
            if not self._verify_key(x_admin_key, "admin_key"):
                self._send_json(401, {"detail": "Invalid admin key"})
                return False
            return True

        if authorization:
            parts = authorization.split(" ")
            if len(parts) < 2 or parts[0].lower() != "bearer" or not self._verify_key(parts[1], "admin_key"):
                self._send_json(401, {"detail": "Invalid admin key"})
                return False
            return True

        self._send_json(401, {"detail": "Please provide an admin key"})
        return False

    def _check_model_loaded(self) -> bool:
        # Mirrors common/model.py:448-457 (check_model_container)
        if not self.state.loaded:
            self._send_json(503, {"detail": "No models are currently loaded."})
            return False
        return True

    def _read_json_body(self) -> Optional[Dict[str, Any]]:
        length = int(self.headers.get("Content-Length", "0") or "0")
        raw = self.rfile.read(length) if length > 0 else b"{}"
        try:
            data = json.loads(raw.decode("utf-8"))
            if not isinstance(data, dict):
                self._send_json(422, {"detail": "Request body must be a JSON object"})
                return None
            return data
        except Exception as exc:
            self._send_json(400, {"detail": f"Invalid JSON: {exc}"})
            return None

    def do_OPTIONS(self) -> None:
        # Mirrors Starlette CORSMiddleware preflight (endpoints/server.py:49-55)
        origin = self.headers.get("Origin")
        req_method = self.headers.get("Access-Control-Request-Method")
        if origin and req_method:
            body = b"OK"
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            for k, v in self._cors_headers(preflight=True):
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)
        else:
            self._send_json(405, {"detail": "Method Not Allowed"})

    def do_GET(self) -> None:
        path = self.path.split("?", 1)[0]

        if path == "/health":
            # Health endpoint does NOT require auth (endpoints/core/router.py:81-89)
            self._send_json(200, {"status": "healthy", "issues": []})
            return

        if path == "/v1/model":
            if not self._check_auth():
                return
            if not self._check_model_loaded():
                return
            self._send_json(200, self.state.model_card(include_parameters=True))
            return

        if path == "/v1/model/draft/list":
            if not self._check_auth():
                return
            perm = self._get_key_permission()
            data = []
            if perm == "admin":
                for d in self.state.available_draft_models:
                    data.append({
                        "id": d,
                        "object": "model",
                        "created": self.state.created,
                        "owned_by": "tabbyAPI",
                        "logging": None,
                        "parameters": None,
                        "meta": None,
                        "max_model_len": None,
                    })
            elif self.state.loaded and self.state.draft_model:
                data.append({
                    "id": self.state.draft_model,
                    "object": "model",
                    "created": self.state.created,
                    "owned_by": "tabbyAPI",
                    "logging": None,
                    "parameters": None,
                    "meta": None,
                    "max_model_len": None,
                })
            self._send_json(200, {"object": "list", "data": data})
            return

        if path in ("/v1/models", "/v1/model/list"):
            if not self._check_auth():
                return
            perm = self._get_key_permission()
            if perm == "admin":
                cards = [
                    self.state.model_card(
                        include_parameters=False,
                        model_id=m,
                        is_loaded=(self.state.loaded and m == self.state.model_name),
                    )
                    for m in self.state.available_models
                ]
            else:
                cards = (
                    [self.state.model_card(include_parameters=False)]
                    if self.state.loaded
                    else []
                )
            self._send_json(200, {"object": "list", "data": cards})
            return

        if path == "/props":
            if not self._check_auth():
                return
            if not self._check_model_loaded():
                return
            self._send_json(200, self.state.props_payload())
            return

        if path == "/v1/status":
            if not self._check_auth():
                return
            self._send_json(200, self.state.status_payload())
            return

        if path == "/v1/auth/permission":
            if not self._check_auth():
                return
            self._send_json(200, {"permission": self._get_key_permission()})
            return

        self._send_json(404, {"detail": "Not Found"})

    def do_POST(self) -> None:
        path = self.path.split("?", 1)[0]

        if path == "/v1/model/load":
            if not self._check_admin_auth():
                return
            body = self._read_json_body()
            if body is None:
                return
            self._handle_model_load(body)
            return

        if path == "/v1/model/unload":
            if not self._check_admin_auth():
                return
            if not self._check_model_loaded():
                return
            with self.state.lock:
                self.state.loaded = False
                self.state.draft_model = None
                self.state.active_jobs.clear()
            self._send_json(200, None)
            return

        if path == "/v1/token/encode":
            if not self._check_auth():
                return
            if not self._check_model_loaded():
                return
            body = self._read_json_body()
            if body is None:
                return
            text_val = body.get("text", "")
            if isinstance(text_val, list):
                text_str = extract_prompt_text(text_val)
            else:
                text_str = str(text_val)
            tokens = estimate_tokens(text_str)
            self._send_json(200, {"tokens": tokens, "length": len(tokens)})
            return

        if path == "/v1/chat/completions":
            if not self._check_auth():
                return
            if not self._check_model_loaded():
                return
            body = self._read_json_body()
            if body is None:
                return
            self._handle_chat_completions(body)
            return

        if path == "/v1/completions":
            if not self._check_auth():
                return
            if not self._check_model_loaded():
                return
            body = self._read_json_body()
            if body is None:
                return
            self._handle_completions(body)
            return

        self._send_json(404, {"detail": "Not Found"})

    def _handle_model_load(self, body: Dict[str, Any]) -> None:
        # Mirrors endpoints/core/router.py:222-246 and endpoints/core/utils/model.py:201-270
        if "model_name" not in body or body["model_name"] is None:
            self._send_json(422, {"detail": "model_name is required"})
            return
        model_name = str(body["model_name"])
        if not model_name:
            self._send_json(400, {"detail": "A model name was not provided for load."})
            return
        if model_name not in self.state.available_models:
            self._send_json(
                400,
                {"detail": "Could not find the model path for load. Check model name or config.yml?"},
            )
            return

        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        for k, v in self._cors_headers(preflight=False):
            self.send_header(k, v)
        self.end_headers()
        self.close_connection = True

        def send_load_event(model_type: str, module: int, modules: int, status: str) -> None:
            payload = {
                "model_type": model_type,
                "module": module,
                "modules": modules,
                "status": status,
            }
            frame = f"data: {json.dumps(payload, ensure_ascii=False)}\r\n\r\n".encode("utf-8")
            self.wfile.write(frame)
            self.wfile.flush()

        # sse_starlette ping comment
        self.wfile.write(f": ping - {time.strftime('%Y-%m-%d %H:%M:%S')}\r\n\r\n".encode("utf-8"))
        self.wfile.flush()

        # Already loaded check (mirrors common/model.py:244-250)
        if self.state.loaded and self.state.model_name == model_name:
            send_load_event("model", 1, 1, "processing")
            send_load_event("model", 1, 1, "finished")
            return

        use_vision = bool(body.get("vision", True))
        draft_cfg = body.get("draft_model") if isinstance(body.get("draft_model"), dict) else {}
        draft_mode = draft_cfg.get("draft_mode", "model")
        draft_name = draft_cfg.get("draft_model_name") if draft_mode == "model" else None
        warmup = bool(body.get("warmup", False))

        # Order matches common/model.py:294-306: vision -> draft -> model -> warmup
        stages: List[str] = []
        if use_vision:
            stages.append("vision")
        if draft_name:
            stages.append("draft")
        stages.append("model")
        if warmup:
            stages.append("warmup")

        steps = self.state.load_steps
        try:
            for stage in stages:
                stage_steps = 2 if stage in ("vision", "draft", "warmup") else steps
                for m in range(1, stage_steps + 1):
                    send_load_event(stage, m, stage_steps, "processing")
                    if m == stage_steps:
                        send_load_event(stage, m, stage_steps, "finished")
                    time.sleep(0.005)
        except (BrokenPipeError, ConnectionResetError):
            pass

        # Apply loaded state (in real TabbyAPI a disconnect still finishes loading)
        with self.state.lock:
            self.state.loaded = True
            self.state.model_name = model_name
            if isinstance(body.get("max_seq_len"), int) and body["max_seq_len"] > 0:
                self.state.max_seq_len = body["max_seq_len"]
            if isinstance(body.get("cache_size"), int) and body["cache_size"] > 0:
                self.state.cache_size = body["cache_size"]
            else:
                self.state.cache_size = ((self.state.max_seq_len // 256) + 1) * 256
            if isinstance(body.get("cache_mode"), str) and body["cache_mode"]:
                self.state.cache_mode = body["cache_mode"]
            if isinstance(body.get("chunk_size"), int) and body["chunk_size"] > 0:
                self.state.chunk_size = body["chunk_size"]
            if isinstance(body.get("max_batch_size"), int) and body["max_batch_size"] > 0:
                self.state.max_batch_size = body["max_batch_size"]
            self.state.use_vision = use_vision
            if "prompt_template" in body:
                self.state.prompt_template = body.get("prompt_template")
            self.state.draft_model = draft_name if draft_name else None
            self.state.created = int(time.time())

    def _handle_completions(self, body: Dict[str, Any]) -> None:
        prompt = body.get("prompt", "")
        if isinstance(prompt, list):
            prompt_text = "\n".join(str(x) for x in prompt)
        else:
            prompt_text = str(prompt)

        request_id = uuid.uuid4().hex
        created = int(time.time())
        stream = bool(body.get("stream", False))
        stream_options = body.get("stream_options") or {}
        include_usage = bool(
            isinstance(stream_options, dict) and stream_options.get("include_usage", False)
        )
        max_tokens = body.get("max_tokens")
        token_cap = max_tokens if isinstance(max_tokens, int) and max_tokens > 0 else 16

        prompt_tokens = max(4, len(estimate_tokens(prompt_text)))
        cached_tokens = 0
        out_tokens = DEFAULT_RESPONSE_TOKENS[: max(1, token_cap)]
        t_start = time.monotonic()
        prefill_s = self.state.ttft_ms / 1000.0
        if prefill_s > 0:
            time.sleep(prefill_s)
        t_after_prefill = time.monotonic()
        prompt_time = t_after_prefill - t_start

        if not stream:
            gen_tokens = len(out_tokens)
            gen_delay = gen_tokens / self.state.tps
            if gen_delay > 0:
                time.sleep(min(gen_delay, 2.0))
            t_end = time.monotonic()
            gen_time = t_end - t_after_prefill
            usage, timings = compute_usage_and_timings(
                self.state, prompt_tokens, cached_tokens, gen_tokens, prompt_time, gen_time
            )
            text = "".join(out_tokens)
            payload = {
                "id": f"cmpl-{request_id}",
                "object": "text_completion",
                "created": created,
                "model": self.state.model_name,
                "choices": [{"index": 0, "text": text, "finish_reason": "stop", "logprobs": None}],
                "usage": usage,
                "timings": timings,
            }
            self.state.record_completion(
                request_id, prompt_tokens, cached_tokens, gen_tokens, gen_time,
                t_end - t_start, len(text), "stop",
            )
            self._send_json(200, payload)
            return

        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        for k, v in self._cors_headers(preflight=False):
            self.send_header(k, v)
        self.end_headers()
        self.close_connection = True
        token_interval = 1.0 / self.state.tps
        gen_tokens = 0
        text_len = 0
        try:
            self.wfile.write(f": ping - {time.strftime('%Y-%m-%d %H:%M:%S')}\r\n\r\n".encode("utf-8"))
            self.wfile.flush()
            for tok in out_tokens:
                chunk = {
                    "id": f"cmpl-{request_id}",
                    "object": "text_completion",
                    "created": int(time.time()),
                    "model": self.state.model_name,
                    "choices": [{"index": 0, "text": tok, "finish_reason": None}],
                }
                self.wfile.write(f"data: {json.dumps(chunk, ensure_ascii=False)}\r\n\r\n".encode("utf-8"))
                self.wfile.flush()
                gen_tokens += 1
                text_len += len(tok)
                time.sleep(token_interval)
            t_end = time.monotonic()
            gen_time = t_end - t_after_prefill
            usage, timings = compute_usage_and_timings(
                self.state, prompt_tokens, cached_tokens, gen_tokens, prompt_time, gen_time
            )
            final_chunk: Dict[str, Any] = {
                "id": f"cmpl-{request_id}",
                "object": "text_completion",
                "created": int(time.time()),
                "model": self.state.model_name,
                "choices": [{"index": 0, "text": "", "finish_reason": "stop"}],
                "timings": timings,
            }
            if include_usage:
                final_chunk["usage"] = usage
            self.wfile.write(f"data: {json.dumps(final_chunk, ensure_ascii=False)}\r\n\r\n".encode("utf-8"))
            self.wfile.write(b"data: [DONE]\r\n\r\n")
            self.wfile.flush()
            self.state.record_completion(
                request_id, prompt_tokens, cached_tokens, gen_tokens, gen_time,
                t_end - t_start, text_len, "stop",
            )
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _handle_chat_completions(self, body: Dict[str, Any]) -> None:
        messages = body.get("messages")
        if not isinstance(messages, list):
            self._send_json(422, {"detail": "messages must be a list"})
            return

        request_id = uuid.uuid4().hex
        created = int(time.time())
        stream = bool(body.get("stream", False))
        stream_options = body.get("stream_options") or {}
        include_usage = bool(
            isinstance(stream_options, dict) and stream_options.get("include_usage", False)
        )
        max_tokens = body.get("max_tokens") or body.get("max_completion_tokens")
        if isinstance(max_tokens, int) and max_tokens > 0:
            token_cap = max_tokens
        else:
            token_cap = 256

        tools = body.get("tools")
        tool_choice = body.get("tool_choice")
        do_tool_call = bool(isinstance(tools, list) and len(tools) > 0 and tool_choice != "none")
        emit_reasoning = should_emit_reasoning(body)

        prompt_text = extract_prompt_text(messages)
        prompt_tokens = max(12, len(estimate_tokens(prompt_text)) + 8)
        cached_tokens = min(prompt_tokens - 4, 8) if self.state.completed > 0 else 0

        t_start = time.monotonic()

        with self.state.lock:
            self.state.active_jobs[request_id] = {
                "request_id": request_id,
                "label": f"chat/completions ({request_id[:8]})",
                "stage": "prefill",
                "prompt_tokens": prompt_tokens,
                "cached_tokens": cached_tokens,
                "prefill_tokens": 0,
                "gen_tokens": 0,
                "resume_tokens": 0,
                "resume_total": 0,
                "tokens_per_second": None,
                "duration": 0.0,
                "waiting_for": None,
                "text_length": 0,
                "finish_reason": None,
                "can_cancel": False,
            }

        # Simulate prefill latency (TTFT)
        prefill_s = self.state.ttft_ms / 1000.0
        if prefill_s > 0:
            time.sleep(prefill_s)
        t_after_prefill = time.monotonic()
        prompt_time = t_after_prefill - t_start

        with self.state.lock:
            if request_id in self.state.active_jobs:
                self.state.active_jobs[request_id]["stage"] = "generating"
                self.state.active_jobs[request_id]["prefill_tokens"] = prompt_tokens

        reasoning_tokens = DEFAULT_REASONING_TOKENS if emit_reasoning else []

        if do_tool_call:
            call_id, fn_name, args_dict = build_mock_tool_call(tools)
            args_json = json.dumps(args_dict, ensure_ascii=False)
            finish_reason = "tool_calls"
        else:
            call_id, fn_name, args_json = "", "", ""
            finish_reason = "stop"

        if not stream:
            if do_tool_call:
                content_str = None
                gen_tokens = len(reasoning_tokens) + max(8, len(args_json) // 4)
            else:
                out_tokens = DEFAULT_RESPONSE_TOKENS[: max(1, token_cap)]
                content_str = "".join(out_tokens)
                gen_tokens = len(reasoning_tokens) + len(out_tokens)

            gen_delay = gen_tokens / self.state.tps
            if gen_delay > 0:
                time.sleep(min(gen_delay, 2.0))
            t_end = time.monotonic()
            gen_time = t_end - t_after_prefill

            usage, timings = compute_usage_and_timings(
                self.state, prompt_tokens, cached_tokens, gen_tokens, prompt_time, gen_time
            )
            reasoning_str = "".join(reasoning_tokens) if reasoning_tokens else None
            message: Dict[str, Any] = {
                "role": "assistant",
                "content": content_str,
                "reasoning_content": reasoning_str,
                "tool_calls": (
                    [
                        {
                            "id": call_id,
                            "function": {"name": fn_name, "arguments": args_json},
                            "type": "function",
                            "index": 0,
                        }
                    ]
                    if do_tool_call
                    else None
                ),
                "tool_call_id": None,
            }
            payload = {
                "id": f"cmpl-{request_id}",
                "choices": [
                    {
                        "index": 0,
                        "finish_reason": finish_reason,
                        "eos_reason": "stop_token",
                        "stop_str": None,
                        "message": message,
                        "logprobs": None,
                    }
                ],
                "created": created,
                "model": self.state.model_name,
                "object": "chat.completion",
                "usage": usage,
                "timings": timings,
            }
            self.state.record_completion(
                request_id,
                prompt_tokens,
                cached_tokens,
                gen_tokens,
                gen_time,
                t_end - t_start,
                len(content_str or "") + len(reasoning_str or ""),
                finish_reason,
            )
            self._send_json(200, payload)
            return

        # Streaming SSE response (mirrors endpoints/OAI/utils/chat_completion.py:1064-1166)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        for k, v in self._cors_headers(preflight=False):
            self.send_header(k, v)
        self.end_headers()

        self.close_connection = True
        token_interval = 1.0 / self.state.tps
        role_sent = False
        gen_tokens = 0
        text_length = 0

        ping_sent = False
        live_counted = 0

        def send_sse(data_str: str) -> None:
            nonlocal ping_sent
            # sse_starlette frames events with CRLF and sends ": ping" comments (15 s by default); one up front
            # exercises clients' comment handling without slowing tests down.
            if not ping_sent:
                self.wfile.write(f": ping - {time.strftime('%Y-%m-%d %H:%M:%S')}\r\n\r\n".encode("utf-8"))
                ping_sent = True
            frame = f"data: {data_str}\r\n\r\n".encode("utf-8")
            self.wfile.write(frame)
            self.wfile.flush()

        def emit_delta(
            delta: Dict[str, Any],
            chunk_finish: Optional[str] = None,
            chunk_timings: Optional[Dict[str, Any]] = None,
        ) -> None:
            nonlocal role_sent, live_counted
            if delta and any(k in delta for k in ("content", "reasoning_content", "tool_calls")):
                # Real TabbyAPI counts tokens of running jobs in /v1/status generated_tokens
                with self.state.lock:
                    self.state.generated_tokens += 1
                    job = self.state.active_jobs.get(request_id)
                    if job is not None:
                        job["gen_tokens"] += 1
                live_counted += 1
            if not role_sent and delta:
                delta = {"role": "assistant", **delta}
                role_sent = True
            choice: Dict[str, Any] = {
                "index": 0,
                "delta": delta,
                "finish_reason": chunk_finish,
            }
            if chunk_finish:
                choice["eos_reason"] = "stop_token"
            chunk: Dict[str, Any] = {
                "id": f"chatcmpl-{request_id}",
                "object": "chat.completion.chunk",
                "created": int(time.time()),
                "choices": [choice],
                "model": self.state.model_name,
            }
            if chunk_timings is not None:
                chunk["timings"] = chunk_timings
            send_sse(json.dumps(chunk, ensure_ascii=False))

        try:
            # 1. Reasoning deltas (never combined with content in the same SSE frame)
            for tok in reasoning_tokens:
                emit_delta({"reasoning_content": tok})
                gen_tokens += 1
                text_length += len(tok)
                time.sleep(token_interval)

            # 2. Tool-call deltas OR content deltas
            if do_tool_call:
                # Open call with "{" matching ToolCallDeltaEmitter.open_call (toolcall_stream.py:162-177)
                inner = args_json[1:-1] if args_json.startswith("{") and args_json.endswith("}") else args_json
                emit_delta(
                    {
                        "tool_calls": [
                            {
                                "index": 0,
                                "id": call_id,
                                "type": "function",
                                "function": {"name": fn_name, "arguments": "{"},
                            }
                        ]
                    }
                )
                gen_tokens += 2
                time.sleep(token_interval)

                # Stream JSON arguments in pieces
                step = 6
                for pos in range(0, len(inner), step):
                    frag = inner[pos : pos + step]
                    emit_delta(
                        {
                            "tool_calls": [
                                {
                                    "index": 0,
                                    "function": {"arguments": frag},
                                }
                            ]
                        }
                    )
                    gen_tokens += 1
                    text_length += len(frag)
                    time.sleep(token_interval)

                # Close call with "}" matching ToolCallDeltaEmitter.close_call (toolcall_stream.py:179-181)
                emit_delta(
                    {
                        "tool_calls": [
                            {
                                "index": 0,
                                "function": {"arguments": "}"},
                            }
                        ]
                    }
                )
                gen_tokens += 1
                time.sleep(token_interval)
            else:
                out_tokens = DEFAULT_RESPONSE_TOKENS[: max(1, token_cap)]
                for tok in out_tokens:
                    emit_delta({"content": tok})
                    gen_tokens += 1
                    text_length += len(tok)
                    time.sleep(token_interval)

            t_end = time.monotonic()
            gen_time = t_end - t_after_prefill
            usage, timings = compute_usage_and_timings(
                self.state, prompt_tokens, cached_tokens, gen_tokens, prompt_time, gen_time
            )

            # 3. Final chunk (mirrors chat_completion.py:1128-1165)
            if include_usage:
                # TabbyAPI suppresses finish_reason on the previous chunk and emits it on the usage chunk
                usage_chunk: Dict[str, Any] = {
                    "id": f"chatcmpl-{request_id}",
                    "object": "chat.completion.chunk",
                    "created": int(time.time()),
                    "choices": [
                        {
                            "index": 0,
                            "delta": {},
                            "finish_reason": finish_reason,
                        }
                    ],
                    "usage": usage,
                    "model": self.state.model_name,
                    "timings": timings,
                }
                send_sse(json.dumps(usage_chunk, ensure_ascii=False))
            else:
                emit_delta({}, chunk_finish=finish_reason, chunk_timings=timings)

            # 4. Terminal [DONE], a moment later: some clients have hung up by then
            time.sleep(0.05)
            send_sse("[DONE]")

            self.state.record_completion(
                request_id,
                prompt_tokens,
                cached_tokens,
                gen_tokens,
                gen_time,
                t_end - t_start,
                text_length,
                finish_reason,
                already_counted=live_counted,
            )
        except (BrokenPipeError, ConnectionResetError):
            with self.state.lock:
                self.state.active_jobs.pop(request_id, None)


class ThreadingMockServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def make_server(
    host: str,
    port: int,
    state: MockState,
) -> ThreadingMockServer:
    handler_cls = type("BoundMockTabbyHandler", (MockTabbyHandler,), {"state": state})
    return ThreadingMockServer((host, port), handler_cls)


def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="Test double mocking TabbyAPI (commit e0a192d8) for dashboard dev & contract tests."
    )
    p.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1)")
    p.add_argument("--port", type=int, default=18096, help="Bind port (default: 18096)")
    p.add_argument("--api-key", default=None, help="Optional API key (enables 401 auth checks)")
    p.add_argument("--admin-key", default=None, help="Optional admin key (for /v1/model/load, /unload, full list)")
    p.add_argument("--tps", type=float, default=90.0, help="Simulated decode tok/s (default: 90)")
    p.add_argument("--ttft-ms", type=float, default=180.0, help="Simulated prefill TTFT in ms (default: 180)")
    p.add_argument(
        "--model-name",
        default="Qwen4-35B-A3B-EXL3-3.65bpw",
        help="Model ID returned by /v1/model and /v1/models",
    )
    p.add_argument("--max-seq-len", type=int, default=261888, help="max_seq_len (default: 261888)")
    p.add_argument(
        "--draft-model",
        default="Qwen4-35B-A3B-DFlash2-bf16",
        help="Draft model name (empty string disables draft stats)",
    )
    p.add_argument(
        "--available-models",
        default=None,
        help="Comma-separated model IDs visible to admin /v1/model/list",
    )
    p.add_argument(
        "--available-draft-models",
        default=None,
        help="Comma-separated draft model IDs visible to admin /v1/model/draft/list",
    )
    p.add_argument("--load-steps", type=int, default=4, help="SSE progress steps for /v1/model/load")
    return p.parse_args(argv)


def main() -> None:
    args = parse_args()
    avail_models = (
        [m.strip() for m in args.available_models.split(",") if m.strip()]
        if args.available_models
        else None
    )
    avail_drafts = (
        [d.strip() for d in args.available_draft_models.split(",") if d.strip()]
        if args.available_draft_models
        else None
    )
    state = MockState(
        model_name=args.model_name,
        max_seq_len=args.max_seq_len,
        api_key=args.api_key,
        admin_key=args.admin_key,
        tps=args.tps,
        ttft_ms=args.ttft_ms,
        draft_model=args.draft_model,
        available_models=avail_models,
        available_draft_models=avail_drafts,
        load_steps=args.load_steps,
    )
    srv = make_server(args.host, args.port, state)
    actual_port = srv.server_address[1]
    print(
        f"[mock_tabby] TEST DOUBLE listening on http://{args.host}:{actual_port} "
        f"(model={state.model_name}, max_seq_len={state.max_seq_len}, "
        f"auth={'on' if (state.api_key or state.admin_key) else 'off'}, tps={state.tps}, ttft_ms={state.ttft_ms})",
        flush=True,
    )
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()


if __name__ == "__main__":
    main()
