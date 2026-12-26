#!/usr/bin/env python3
"""
Local telemetry proxy, RDNA4 GPU collector, and agent-callable CLI for TabbyAPI.

Stdlib-only (Python 3.11+). Zero external dependencies.

Start the proxy/collector (defaults to localhost only):
    python3 serve/tabby_telemetry.py [serve] \\
        [--listen 127.0.0.1:8097] \\
        [--upstream http://127.0.0.1:8096] \\
        [--log-dir ~/.local/state/exl3-rdna4] \\
        [--log-text] \\
        [--gpu-interval 1.0] \\
        [--token SECRET]            (or env EXL3_TELEMETRY_TOKEN) \\
        [--upstream-key KEY] \\
        [--upstream-timeout 300]

Client CLI subcommands (query a running collector, default --url http://127.0.0.1:8097):
    python3 serve/tabby_telemetry.py status --json
    python3 serve/tabby_telemetry.py health --json
    python3 serve/tabby_telemetry.py summary --json [--window 1h] [--run-id X]
    python3 serve/tabby_telemetry.py logs --json [--limit 50] [--run-id X]
    python3 serve/tabby_telemetry.py series --json --window 1h --step 30s
    python3 serve/tabby_telemetry.py probe --json [--kind code|prose|tool]
    python3 serve/tabby_telemetry.py export [--format csv|jsonl] [-o FILE]
    python3 serve/tabby_telemetry.py run -- <command...>

Who can use it:
  - Without a token it only listens on this computer, and /api/* and /metrics only answer to pages from this computer:
    Host and Origin have to be 127.0.0.1 or localhost. Listening on any other address needs --token.

Proxy & Privacy Behaviour:
  - Every path outside /api/* and /metrics is transparently proxied to upstream.
    Upstream /metrics remains reachable at /upstream/metrics.
  - Authorization / X-API-Key / X-Admin-Key headers are forwarded untouched and
    are NEVER logged, stored, or echoed.
  - Optional attribution headers X-Client, X-Run-Id, and X-Tag are captured on
    proxied requests and stripped before forwarding upstream. Agents that cannot
    set custom headers can prefix the base URL with /run/<run_id>/v1/... which
    transparently maps to /v1/... with run_id=<run_id>.
  - Streaming usage injection: for POST /v1/chat/completions and /v1/completions
    with `"stream": true`, if the client left out `stream_options.include_usage`,
    the proxy injects `"stream_options": {"include_usage": true}` so upstream
    emits token counts and timings. An explicit false is kept, and then no token
    counts are logged. The final usage chunk is forwarded unchanged
    (TabbyAPI e0a192d8 keeps `choices: [{"index": 0, "delta": {}, ...}]`, so
    OpenAI-compatible clients tolerate it cleanly).
  - When a client goes away, the connection to TabbyAPI is closed too, so the GPU doesn't
    finish an answer that nobody will read.
  - No prompt or response text is stored unless --log-text is passed (truncated
    to 2,000 characters max).

Storage Layout (default: ~/.local/state/exl3-rdna4):
  - requests.jsonl         One JSON record per completion request (rotates at
                           50 MiB to requests-YYYY-MM-DD.jsonl).
  - gpu-YYYY-MM-DD.jsonl   One GPU + concurrency + KV sample every 5 seconds
                           (in-memory ring keeps 3,600 samples at --gpu-interval).
                           Files older than 14 days are deleted.
                           While a model is loaded it also has TabbyAPI's own
                           counters: generated_tokens, prefilled_tokens, completed.
  - usage-session.json     Active and generating time since the model loaded,
                           saved every 30 seconds.

Request Record Schema (requests.jsonl & GET /api/logs):
  {
    "id": str,                     # unique request id ("req-<12hex>")
    "ts": str,                     # ISO-8601 UTC start timestamp
    "ts_ms": int,                  # epoch milliseconds start timestamp
    "client": str,                 # X-Client or detected from User-Agent:
                                   #   pi|opencode|codex|claude-code|aider|continue|
                                   #   cline|roo|open-webui|openai-python|openai-node|
                                   #   curl|browser|probe|other
    "ua": str,                     # raw User-Agent header
    "run_id": str | null,          # from X-Run-Id header or /run/<id>/ path
    "tag": str | null,             # from X-Tag header
    "path": str,                   # normalized upstream path (/v1/chat/completions, ...)
    "model": str | null,           # model ID from response or request
    "stream": bool,
    "status": int,                 # HTTP status code (502 on upstream unreachable or a read that failed, 499
                                   #   if the client went away before there was an answer)
    "error": str | null,           # error message or "client disconnected"
    "finish_reason": str | null,
    "prompt_tokens": int | null,
    "completion_tokens": int | null,
    "cached_tokens": int | null,
    "total_tokens": int | null,
    "ttft_ms": float | null,       # proxy-measured first content/reasoning/tool delta
    "duration_ms": float,          # total wall-clock duration in ms
    "decode_tps": float | null,    # timings.predicted_per_second / usage / derived
    "prefill_tps": float | null,   # timings.prompt_per_second / usage
    "draft_accepted": int | null,
    "draft_total": int | null,
    "tools": bool,                 # whether request supplied tools
    "tool_calls": int,             # number of tool calls emitted
    "reasoning_effort": str | null,
    "max_tokens": int | null
    # Optional when --log-text is enabled:
    # "prompt": str (<= 2000 chars),
    # "text": str (<= 2000 chars)
  }
"""

from __future__ import annotations

import argparse
import collections
import csv
import datetime as dt
import glob
import hmac
import http.client
import http.server
import io
import ipaddress
import json
import math
import os
import queue
import re
import select
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import uuid
from typing import Any, Deque, Dict, Iterable, List, Optional, Sequence, Tuple


VERSION = "1.0.0"
DEFAULT_LISTEN = "127.0.0.1:8097"
DEFAULT_UPSTREAM = "http://127.0.0.1:8096"
DEFAULT_LOG_DIR = os.path.expanduser("~/.local/state/exl3-rdna4")
DEFAULT_GPU_INTERVAL = 1.0
MAX_REQUEST_RING = 2000
MAX_GPU_RING = 3600
ROTATE_BYTES = 50 * 1024 * 1024  # 50 MiB
GPU_LOG_DAYS = 14  # older gpu-*.jsonl files are deleted
DAY_MS = 86_400_000
MAX_API_BODY = 64 * 1024  # of a request to /api/*; what is proxied to TabbyAPI has no limit here
GPU_DISK_INTERVAL_S = 5.0
KV_POLL_INTERVAL_S = 5.0
KV_ACTIVE_WINDOW_S = 30.0
SSE_PING_INTERVAL_S = 15.0
STATUS_INTERVAL_S = 2.0
STATUS_INTERVAL_WATCHED_S = 1.0
STATUS_AUTH_BACKOFF_S = 30.0
# TabbyAPI answers nothing while it processes a prefill chunk, so a slow /v1/status is a busy server, not a dead one
STATUS_TIMEOUT_S = 10.0
SESSION_SAVE_INTERVAL_S = 30.0
SESSION_RESUME_MAX_AGE_S = 600.0
UPSTREAM_TIMEOUT_S = 300.0
LOG_TEXT_MAX_CHARS = 2000

HOP_BY_HOP_HEADERS = frozenset({
    "connection",
    "keep-alive",
    "proxy-authenticate",
    "proxy-authorization",
    "te",
    "trailers",
    "transfer-encoding",
    "upgrade",
})

ATTRIBUTION_HEADERS = frozenset({
    "x-client",
    "x-run-id",
    "x-tag",
})

COMPLETION_PATHS = frozenset({
    "/v1/chat/completions",
    "/v1/completions",
})

CSV_FIELDS = [
    "id",
    "ts",
    "ts_ms",
    "client",
    "ua",
    "run_id",
    "tag",
    "path",
    "model",
    "stream",
    "status",
    "error",
    "finish_reason",
    "prompt_tokens",
    "completion_tokens",
    "cached_tokens",
    "total_tokens",
    "ttft_ms",
    "duration_ms",
    "decode_tps",
    "prefill_tps",
    "draft_accepted",
    "draft_total",
    "tools",
    "tool_calls",
    "reasoning_effort",
    "max_tokens",
]

SERIES_FIELDS = (
    "gen_tps",
    "prefill_tps",
    "ttft_ms",
    "requests",
    "prompt_tokens",
    "completion_tokens",
    "cached_tokens",
    "concurrency",
    "kv_used",
    "vram_used_mib",
    "busy_pct",
    "temp_junction_c",
    "power_w",
)

RUN_PATH_RE = re.compile(r"^/run/([^/]+)(/.*)$")

CLIENT_UA_RULES: Tuple[Tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(^|[\s/])pi(/|[\s-]|$)", re.I), "pi"),
    (re.compile(r"opencode", re.I), "opencode"),
    (re.compile(r"codex", re.I), "codex"),
    (re.compile(r"claude[-_ ]?code|claude/|anthropic", re.I), "claude-code"),
    (re.compile(r"aider", re.I), "aider"),
    (re.compile(r"continue", re.I), "continue"),
    (re.compile(r"cline", re.I), "cline"),
    (re.compile(r"roo[-_ ]?code|roocode|\broo/", re.I), "roo"),
    (re.compile(r"open[-_ ]?webui", re.I), "open-webui"),
    (re.compile(r"openai[/ -]?python", re.I), "openai-python"),
    (re.compile(r"openai[/ -]?(node|js|ts)", re.I), "openai-node"),
    (re.compile(r"curl/", re.I), "curl"),
    (re.compile(r"mozilla/|chrome/|safari/|firefox/|edg/", re.I), "browser"),
)

PROBE_SPECS: Dict[str, Dict[str, Any]] = {
    "code": {
        "messages": [
            {
                "role": "user",
                "content": (
                    "Write a concise Python function merge_intervals(intervals) that merges "
                    "overlapping [start, end] integer intervals and returns them sorted. "
                    "Output only the function."
                ),
            }
        ],
    },
    "prose": {
        "messages": [
            {
                "role": "user",
                "content": (
                    "Explain in three concise sentences how 4-bit KV cache quantization "
                    "reduces VRAM usage during long-context LLM inference."
                ),
            }
        ],
    },
    "tool": {
        "messages": [
            {
                "role": "user",
                "content": "What is the current weather in San Francisco in celsius? Use the get_weather tool.",
            }
        ],
        "tools": [
            {
                "type": "function",
                "function": {
                    "name": "get_weather",
                    "description": "Get the current weather for a city.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "location": {"type": "string", "description": "City name"},
                            "unit": {"type": "string", "enum": ["celsius", "fahrenheit"]},
                        },
                        "required": ["location"],
                    },
                },
            }
        ],
        "tool_choice": "auto",
    },
}


# ---------------------------------------------------------------------------
# Time, Parsing & Math Helpers
# ---------------------------------------------------------------------------


def _is_error_record(r: Dict[str, Any]) -> bool:
    return (int(r.get("status") or 0) >= 400) or (r.get("error") is not None)


def _add_tps_bucket(
    buckets: Dict[str, Dict[str, Any]],
    key: str,
    is_err: bool,
    pt: int,
    ct: int,
    tt: int,
    dtps: Any,
) -> None:
    b = buckets.setdefault(
        key,
        {
            "requests": 0,
            "errors": 0,
            "prompt_tokens": 0,
            "completion_tokens": 0,
            "total_tokens": 0,
            "_w_num": 0.0,
            "_w_den": 0.0,
        },
    )
    b["requests"] += 1
    if is_err:
        b["errors"] += 1
    b["prompt_tokens"] += pt
    b["completion_tokens"] += ct
    b["total_tokens"] += tt
    if is_numeric(dtps) and float(dtps) > 0:
        w = ct if ct > 0 else 1
        b["_w_num"] += float(dtps) * w
        b["_w_den"] += w


def _finalize_tps_buckets(buckets: Dict[str, Dict[str, Any]]) -> None:
    for b in buckets.values():
        den = b.pop("_w_den")
        num = b.pop("_w_num")
        b["decode_tps_mean"] = round(num / den, 2) if den > 0 else None


def _extract_tps(
    usage: Dict[str, Any],
    timings: Dict[str, Any],
    completion_tokens: Any,
    duration_ms: float,
    ttft_ms: Optional[float],
) -> Tuple[Optional[float], Optional[float]]:
    decode_tps: Optional[float] = None
    if is_numeric(timings.get("predicted_per_second")) and float(timings["predicted_per_second"]) > 0:
        decode_tps = round(float(timings["predicted_per_second"]), 2)
    elif is_numeric(usage.get("completion_tokens_per_sec")) and float(usage["completion_tokens_per_sec"]) > 0:
        decode_tps = round(float(usage["completion_tokens_per_sec"]), 2)
    elif is_numeric(completion_tokens) and int(completion_tokens) > 0:
        decode_ms = duration_ms - (float(ttft_ms) if is_numeric(ttft_ms) else 0.0)
        if decode_ms > 0:
            decode_tps = round(int(completion_tokens) / (decode_ms / 1000.0), 2)

    prefill_tps: Optional[float] = None
    if is_numeric(timings.get("prompt_per_second")) and float(timings["prompt_per_second"]) > 0:
        prefill_tps = round(float(timings["prompt_per_second"]), 2)
    elif is_numeric(usage.get("prompt_tokens_per_sec")) and float(usage["prompt_tokens_per_sec"]) > 0:
        prefill_tps = round(float(usage["prompt_tokens_per_sec"]), 2)

    return decode_tps, prefill_tps


def utc_now_iso(epoch_s: Optional[float] = None) -> str:
    t = time.time() if epoch_s is None else epoch_s
    return dt.datetime.fromtimestamp(t, tz=dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def epoch_ms_to_iso(ms: int) -> str:
    return utc_now_iso(ms / 1000.0)


def parse_timestamp_ms(val: Optional[str]) -> Optional[int]:
    if not val:
        return None
    s = val.strip()
    if not s:
        return None
    try:
        num = float(s)
        # Heuristic: < 1e11 looks like seconds; convert to ms
        if num < 1e11:
            return int(round(num * 1000.0))
        return int(round(num))
    except ValueError:
        pass
    try:
        iso = s[:-1] + "+00:00" if s.endswith("Z") else s
        parsed = dt.datetime.fromisoformat(iso)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=dt.timezone.utc)
        return int(round(parsed.timestamp() * 1000.0))
    except ValueError:
        return None


def parse_duration_ms(spec: Optional[str]) -> Optional[int]:
    if not spec:
        return None
    s = spec.strip().lower()
    if s == "all":
        return None
    m = re.fullmatch(r"(\d+(?:\.\d+)?)\s*(ms|s|m|h|d)", s)
    if not m:
        return None
    amount = float(m.group(1))
    unit = m.group(2)
    mult = {"ms": 1, "s": 1000, "m": 60_000, "h": 3_600_000, "d": 86_400_000}[unit]
    return max(1, int(round(amount * mult)))


def is_numeric(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(float(v))


def round_opt(v: Optional[float], ndigits: int = 2) -> Optional[float]:
    if v is None or not is_numeric(v):
        return None
    return round(float(v), ndigits)


def percentile(values: Sequence[float], pct: float) -> Optional[float]:
    if not values:
        return None
    xs = sorted(float(x) for x in values)
    if len(xs) == 1:
        return xs[0]
    k = (len(xs) - 1) * (pct / 100.0)
    lo = int(math.floor(k))
    hi = int(math.ceil(k))
    if lo == hi:
        return xs[lo]
    return xs[lo] + (xs[hi] - xs[lo]) * (k - lo)


def detect_client(ua: str, x_client: Optional[str] = None) -> str:
    if x_client and x_client.strip():
        return x_client.strip()
    if not ua:
        return "other"
    for pattern, name in CLIENT_UA_RULES:
        if pattern.search(ua):
            return name
    return "other"


def extract_prompt_preview(body: Dict[str, Any]) -> str:
    parts: List[str] = []
    if isinstance(body.get("messages"), list):
        for msg in body["messages"]:
            if not isinstance(msg, dict):
                continue
            role = msg.get("role", "")
            content = msg.get("content")
            if isinstance(content, str):
                parts.append(f"[{role}] {content}")
            elif isinstance(content, list):
                txt = " ".join(
                    str(item.get("text", ""))
                    for item in content
                    if isinstance(item, dict) and item.get("type") == "text"
                )
                parts.append(f"[{role}] {txt}")
    elif "prompt" in body:
        p = body.get("prompt")
        if isinstance(p, list):
            parts.extend(str(x) for x in p)
        elif p is not None:
            parts.append(str(p))
    return "\n".join(parts)[:LOG_TEXT_MAX_CHARS]


def extract_reasoning_effort(body: Dict[str, Any]) -> Optional[str]:
    if isinstance(body.get("reasoning_effort"), str) and body["reasoning_effort"]:
        return body["reasoning_effort"]
    reasoning_obj = body.get("reasoning")
    if isinstance(reasoning_obj, dict) and isinstance(reasoning_obj.get("effort"), str):
        return reasoning_obj["effort"]
    tv = body.get("template_vars") or body.get("chat_template_kwargs")
    if isinstance(tv, dict) and isinstance(tv.get("reasoning_effort"), str):
        return tv["reasoning_effort"]
    return None


def parse_host_port(listen: str) -> Tuple[str, int]:
    if ":" not in listen:
        return listen, 8097
    host, port_s = listen.rsplit(":", 1)
    host = host.strip("[]") or "127.0.0.1"
    return host, int(port_s)


def host_name(netloc: str) -> Optional[str]:
    """The host in "host", "host:port" or "[::1]:port". None if it is anything else."""
    m = re.fullmatch(r"(?:\[([0-9A-Fa-f:.]+)\]|([\w.-]+))(?::\d+)?", netloc.strip(), re.A)
    return (m.group(1) or m.group(2)).lower() if m else None


def is_ip(host: Optional[str]) -> bool:
    try:
        return bool(ipaddress.ip_address(host or ""))
    except ValueError:
        return False


def is_loopback(host: Optional[str]) -> bool:
    return host == "localhost" or (is_ip(host) and ipaddress.ip_address(host or "").is_loopback)


def is_loopback_origin(origin: str) -> bool:
    scheme, _, netloc = origin.partition("://")
    return scheme.lower() in ("http", "https") and is_loopback(host_name(netloc))


def open_private(path: str, flags: int) -> io.TextIOWrapper:
    """Open a file for writing; if that creates it, only this user can read it."""
    return os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | flags, 0o600), "w", encoding="utf-8")


def write_private(path: os.PathLike[str] | str, data: str | bytes, mode: int = 0o600, *, fsync: bool = True) -> None:
    """Replace path atomically; created with mode 0600 (or custom mode) from the first byte."""
    p = os.fspath(path)
    parent = os.path.dirname(p) or "."
    fd, tmp = tempfile.mkstemp(dir=parent, prefix=f".{os.path.basename(p)}.")
    try:
        is_bytes = isinstance(data, bytes)
        with os.fdopen(fd, "wb" if is_bytes else "w", **({} if is_bytes else {"encoding": "utf-8"})) as f:
            f.write(data)
            f.flush()
            if fsync:
                os.fsync(f.fileno())
        if mode != 0o600:
            os.chmod(tmp, mode)
        os.replace(tmp, p)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _close_quiet(conn: Optional[http.client.HTTPConnection]) -> None:
    if conn is not None:
        try:
            conn.close()
        except Exception:
            pass


def make_upstream_connection(
    upstream_parsed: urllib.parse.ParseResult, timeout: float = 30.0
) -> http.client.HTTPConnection:
    host = upstream_parsed.hostname or "127.0.0.1"
    scheme = (upstream_parsed.scheme or "http").lower()
    if scheme == "https":
        port = upstream_parsed.port or 443
        return http.client.HTTPSConnection(host, port, timeout=timeout)
    port = upstream_parsed.port or 80
    return http.client.HTTPConnection(host, port, timeout=timeout)


def set_tcp_nodelay(sock: Optional[socket.socket]) -> None:
    if sock is None:
        return
    try:
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    except OSError:
        pass


# ---------------------------------------------------------------------------
# AMD GPU Sysfs Reader
# ---------------------------------------------------------------------------


def _read_text(path: os.PathLike[str] | str) -> Optional[str]:
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            return f.read().strip()
    except OSError:
        return None


def _read_int(path: str) -> Optional[int]:
    txt = _read_text(path)
    if txt is None:
        return None
    try:
        return int(txt, 0)
    except ValueError:
        return None


def _parse_dpm_clock_mhz(path: str) -> Optional[int]:
    txt = _read_text(path)
    if not txt:
        return None
    for line in txt.splitlines():
        if "*" in line:
            m = re.search(r"(\d+)\s*mhz", line, re.I)
            if m:
                return int(m.group(1))
    return None


# Names for cards whose sysfs has no product_name: (device, revision), then device alone
GPU_NAMES: Dict[Tuple[str, Optional[str]], str] = {
    ("0x7550", "0xc2"): "Radeon RX 9070 GRE",
    ("0x7550", "0xc3"): "Radeon RX 9070",
    ("0x7550", None): "Radeon RX 9070 XT",
}


def gpu_name(device_dir: str) -> str:
    prod = _read_text(os.path.join(device_dir, "product_name"))
    if prod:
        return prod
    dev = (_read_text(os.path.join(device_dir, "device")) or "").lower()
    rev = (_read_text(os.path.join(device_dir, "revision")) or "").lower()
    return GPU_NAMES.get((dev, rev)) or GPU_NAMES.get((dev, None)) or "AMD GPU"


class GpuReader:
    """Discovers and samples the largest-VRAM AMD GPU under /sys/class/drm."""

    def __init__(self, drm_root: Optional[str] = None) -> None:
        self.drm_root = drm_root or os.environ.get("EXL3_DRM_ROOT", "/sys/class/drm")
        self.available = False
        self.reason: Optional[str] = None
        self.card: Optional[str] = None
        self.device_dir: Optional[str] = None
        self.hwmon_dir: Optional[str] = None
        self.name: str = "AMD GPU"
        self.vram_total_mib: Optional[float] = None
        self.temp_map: Dict[str, Tuple[str, Optional[str]]] = {}
        self._discover()

    def _discover(self) -> None:
        if not os.path.isdir(self.drm_root):
            self.available = False
            self.reason = f"DRM sysfs directory not found: {self.drm_root}"
            return

        best_card: Optional[str] = None
        best_dev: Optional[str] = None
        best_vram = -1

        try:
            entries = sorted(os.listdir(self.drm_root))
        except OSError as exc:
            self.available = False
            self.reason = f"Cannot list {self.drm_root}: {exc}"
            return

        for entry in entries:
            if not re.fullmatch(r"card\d+", entry):
                continue
            dev_dir = os.path.join(self.drm_root, entry, "device")
            vendor = _read_text(os.path.join(dev_dir, "vendor"))
            if not vendor or vendor.lower() != "0x1002":
                continue
            vram_bytes = _read_int(os.path.join(dev_dir, "mem_info_vram_total"))
            score = vram_bytes if vram_bytes is not None else 0
            if score > best_vram:
                best_vram = score
                best_card = entry
                best_dev = dev_dir

        if best_card is None or best_dev is None:
            self.available = False
            self.reason = "No AMD GPU (vendor 0x1002) found under /sys/class/drm"
            return

        self.available = True
        self.reason = None
        self.card = best_card
        self.device_dir = best_dev
        self.name = gpu_name(best_dev)
        if best_vram > 0:
            self.vram_total_mib = round(best_vram / (1024.0 * 1024.0), 1)

        # Find hwmon subdirectory and map temp*_label -> (temp*_input, temp*_crit)
        hwmon_parent = os.path.join(best_dev, "hwmon")
        if os.path.isdir(hwmon_parent):
            try:
                hwmons = sorted(
                    d for d in os.listdir(hwmon_parent) if d.startswith("hwmon")
                )
            except OSError:
                hwmons = []
            if hwmons:
                self.hwmon_dir = os.path.join(hwmon_parent, hwmons[0])
                self._map_hwmon_temps()

    def _map_hwmon_temps(self) -> None:
        if not self.hwmon_dir:
            return
        try:
            files = sorted(os.listdir(self.hwmon_dir))
        except OSError:
            return
        for fname in files:
            m = re.fullmatch(r"(temp\d+)_label", fname)
            if not m:
                continue
            prefix = m.group(1)
            label = (_read_text(os.path.join(self.hwmon_dir, fname)) or "").lower()
            inp = os.path.join(self.hwmon_dir, f"{prefix}_input")
            crit = os.path.join(self.hwmon_dir, f"{prefix}_crit")
            if label in ("edge", "junction", "mem"):
                self.temp_map[label] = (inp, crit if os.path.exists(crit) else None)

    def info(self) -> Dict[str, Any]:
        if not self.available:
            return {"available": False, "reason": self.reason or "unavailable"}
        return {
            "available": True,
            "card": self.card,
            "name": self.name,
            "vram_total_mib": self.vram_total_mib,
        }

    def read_crits_c(self) -> Dict[str, Optional[float]]:
        out: Dict[str, Optional[float]] = {
            "temp_edge_crit_c": None,
            "temp_junction_crit_c": None,
            "temp_mem_crit_c": None,
        }
        if not self.available:
            return out
        for label, (_, crit_path) in self.temp_map.items():
            if crit_path:
                raw = _read_int(crit_path)
                if raw is not None:
                    out[f"temp_{label}_crit_c"] = round(raw / 1000.0, 1)
        return out

    def sample(self) -> Optional[Dict[str, Any]]:
        if not self.available or not self.device_dir:
            return None

        now_ms = int(time.time() * 1000)
        vram_used_b = _read_int(os.path.join(self.device_dir, "mem_info_vram_used"))
        vram_total_b = _read_int(os.path.join(self.device_dir, "mem_info_vram_total"))
        vram_used_mib = (
            round(vram_used_b / (1024.0 * 1024.0), 1) if vram_used_b is not None else None
        )
        vram_total_mib = (
            round(vram_total_b / (1024.0 * 1024.0), 1)
            if vram_total_b is not None
            else self.vram_total_mib
        )
        busy_pct = _read_int(os.path.join(self.device_dir, "gpu_busy_percent"))

        temps: Dict[str, Optional[float]] = {
            "temp_edge_c": None,
            "temp_junction_c": None,
            "temp_mem_c": None,
        }
        for label, (inp_path, _) in self.temp_map.items():
            raw = _read_int(inp_path)
            if raw is not None:
                temps[f"temp_{label}_c"] = round(raw / 1000.0, 1)

        power_w: Optional[float] = None
        power_cap_w: Optional[float] = None
        fan_rpm: Optional[int] = None
        if self.hwmon_dir:
            p_raw = _read_int(os.path.join(self.hwmon_dir, "power1_average"))
            if p_raw is None:
                p_raw = _read_int(os.path.join(self.hwmon_dir, "power1_input"))
            if p_raw is not None:
                power_w = round(p_raw / 1_000_000.0, 2)

            cap_raw = _read_int(os.path.join(self.hwmon_dir, "power1_cap"))
            if cap_raw is not None:
                power_cap_w = round(cap_raw / 1_000_000.0, 2)

            fan_rpm = _read_int(os.path.join(self.hwmon_dir, "fan1_input"))

        sclk_mhz = _parse_dpm_clock_mhz(os.path.join(self.device_dir, "pp_dpm_sclk"))
        mclk_mhz = _parse_dpm_clock_mhz(os.path.join(self.device_dir, "pp_dpm_mclk"))

        return {
            "t": now_ms,
            "vram_used_mib": vram_used_mib,
            "vram_total_mib": vram_total_mib,
            "busy_pct": busy_pct,
            "temp_edge_c": temps["temp_edge_c"],
            "temp_junction_c": temps["temp_junction_c"],
            "temp_mem_c": temps["temp_mem_c"],
            "power_w": power_w,
            "power_cap_w": power_cap_w,
            "fan_rpm": fan_rpm,
            "sclk_mhz": sclk_mhz,
            "mclk_mhz": mclk_mhz,
        }


# ---------------------------------------------------------------------------
# Usage Tracker (TabbyAPI /v1/status counters, live speed & active time)
# ---------------------------------------------------------------------------


COUNTERS = ("generated_tokens", "prefilled_tokens", "completed")
Counters = Tuple[int, int, int]


def read_counters(obj: Any) -> Optional[Counters]:
    vals = [obj.get(k) for k in COUNTERS] if isinstance(obj, dict) else []
    if len(vals) != len(COUNTERS) or not all(is_numeric(v) for v in vals):
        return None
    return (int(vals[0]), int(vals[1]), int(vals[2]))


def counter_increase(prev: Counters, cur: Counters) -> Tuple[Counters, bool]:
    """Increase between two readings, and whether the server restarted (its counters went back)."""
    if any(c < p for p, c in zip(prev, cur)):
        return cur, True
    return (cur[0] - prev[0], cur[1] - prev[1], cur[2] - prev[2]), False


def radiance_status(model: str, metrics: str) -> Dict[str, Any]:
    """Map the single resident model's Radiance 2.13 Prometheus series to the collector's status fields."""
    values: Dict[str, float] = {}
    for line in metrics.splitlines():
        if not line.startswith(("radiance:", "vllm:")):
            continue
        name, _, rest = line.partition("{")
        labels, _, sample = rest.partition("} ")
        if f'model_name="{model}"' not in labels:
            continue
        try:
            value = float(sample)
        except ValueError:
            continue
        if math.isfinite(value):
            # request_success_total is split by finish reason.
            values[name] = values.get(name, 0) + value
    out: Dict[str, Any] = {"model": model, "backend": "radiance", "jobs": []}
    for field, name in zip(COUNTERS, ("radiance:decode_tokens_total", "radiance:prefill_tokens_total", "vllm:request_success_total")):
        if name in values:
            out[field] = int(values[name])
    # The rate is already aggregate. Count individual requests without multiplying it.
    rate = values.get("radiance:decode_tokens_per_second", 0)
    for i in range(min(1024, int(values.get("vllm:num_requests_running", 0)))):
        out["jobs"].append({"stage": "generating" if rate else "prefill",
                            "tokens_per_second": rate if rate and i == 0 else None})
    for _ in range(min(1024, int(values.get("vllm:num_requests_waiting", 0)))):
        out["jobs"].append({"stage": "queued"})
    capacity = values.get("radiance:kv_cache_max_tokens")
    if capacity and "vllm:kv_cache_usage_perc" in values:
        out["cache"] = {"max_tokens": int(capacity), "used_tokens": round(capacity * values["vllm:kv_cache_usage_perc"]),
                        "hit_rate": values.get("vllm:gpu_prefix_cache_hit_rate")}
    return out


class UsageTracker:
    """
    Turns polls of TabbyAPI's /v1/status into live speed, tokens over the last hour, and the share of time a model was
    active. The counters include cancelled requests and direct traffic to TabbyAPI, which the proxy log misses.
    """

    WINDOW_MS = 3_600_000

    def __init__(self, session_file: Optional[str] = None) -> None:
        self.session_file = session_file
        self.lock = threading.Lock()
        self.ready = False
        self.model: Optional[str] = None
        self.jobs: List[Dict[str, Any]] = []
        self.counters: Optional[Counters] = None
        self.last_tps: Optional[float] = None
        self.session: Optional[Dict[str, Any]] = None
        self._events: Deque[Tuple[int, Counters]] = collections.deque()
        self._last_mono: Optional[float] = None
        self._last_save_mono: Optional[float] = None
        self._seen_down = False
        self._saved = self._load_session()

    # ---- Persistence ----

    def _load_session(self) -> Optional[Dict[str, Any]]:
        if not self.session_file:
            return None
        try:
            with open(self.session_file, "r", encoding="utf-8") as f:
                obj = json.load(f)
        except (OSError, ValueError):
            return None
        numeric = ("since_ms", "saved_ms", "observed_s", "active_s", "generating_s")
        if not isinstance(obj, dict) or not all(is_numeric(obj.get(k)) for k in numeric):
            return None
        return obj

    def _save_locked(self, now_ms: int) -> None:
        if self.session is None:
            return
        self.session["saved_ms"] = now_ms
        self.session["counters"] = list(self.counters) if self.counters else None
        self._saved = dict(self.session)
        if not self.session_file:
            return
        try:
            write_private(self.session_file, json.dumps(self._saved), fsync=False)
        except OSError:
            pass

    def save(self, now_ms: Optional[int] = None) -> None:
        with self.lock:
            self._save_locked(int(time.time() * 1000) if now_ms is None else now_ms)

    def seed(self, samples: Iterable[Dict[str, Any]], now_ms: int) -> None:
        """Rebuild the last hour from counters saved in gpu-*.jsonl."""
        with self.lock:
            for s in samples:
                cur = read_counters(s)
                t = s.get("t")
                if cur is None or not is_numeric(t) or t < now_ms - self.WINDOW_MS or t > now_ms:
                    continue
                if self.counters is not None:
                    self._add_locked(int(t), counter_increase(self.counters, cur)[0])
                self.counters = cur

    # ---- Polling ----

    def _add_locked(self, t_ms: int, inc: Counters) -> None:
        if any(inc):
            self._events.append((t_ms, inc))
        while self._events and self._events[0][0] < t_ms - self.WINDOW_MS:
            self._events.popleft()

    def starts_session(self, status: Dict[str, Any]) -> bool:
        """Whether observing this status would start a session: a model was just loaded, or the server restarted."""
        with self.lock:
            model = status.get("model")
            cur = read_counters(status)
            restarted = bool(self.counters and cur and counter_increase(self.counters, cur)[1])
            return bool(model) and (not self.ready or model != self.model or restarted)

    def _begin_session_locked(
        self, model: str, cur: Optional[Counters], now_ms: int, hint: Optional[Tuple[str, Optional[int]]]
    ) -> None:
        """hint: a key that identifies this run of the server, and when it started."""
        # Before any other session, the server may have been running since before this process started
        first = self.session is None and not self._seen_down
        self._save_locked(now_ms)
        key = hint[0] if hint else f"model:{model}"
        saved = self._saved
        resume = saved is not None and saved.get("key") == key and saved.get("model") == model
        if resume and not hint:
            # Without a container ID, only a recent save whose counters haven't gone back is surely the same run
            old = saved.get("counters")
            resume = bool(
                first
                and now_ms - saved["saved_ms"] <= SESSION_RESUME_MAX_AGE_S * 1000
                and cur and isinstance(old, list) and len(old) == len(cur)
                and all(c >= o for c, o in zip(cur, old))
            )
        if resume:
            self.session = dict(saved)
            return
        since = hint[1] if hint and hint[1] and first else now_ms
        self.session = {
            "key": key, "model": model, "since_ms": min(since, now_ms),
            "observed_s": 0.0, "active_s": 0.0, "generating_s": 0.0,
        }
        self.last_tps = None

    def _end_locked(self, now_ms: int) -> None:
        if self.session is not None:
            self._save_locked(now_ms)
        self.ready = False
        self.model = None
        self.jobs = []
        self.session = None
        self._seen_down = True

    def observe(
        self,
        kind: str,
        status: Optional[Dict[str, Any]],
        now_mono: float,
        now_ms: int,
        interval: float,
        in_flight: int = 0,
        session_hint: Optional[Tuple[str, Optional[int]]] = None,
    ) -> None:
        """kind: ok (status is the reply), busy (it timed out) or down."""
        with self.lock:
            elapsed = now_mono - self._last_mono if self._last_mono is not None else 0.0
            self._last_mono = now_mono
            # A longer gap means the machine slept or this process was stopped: don't count it
            dt_s = min(max(0.0, elapsed), 3.0 * interval)

            if kind == "ok" and status is not None:
                model = status.get("model")
                cur = read_counters(status)
                restarted = False
                if cur is not None:
                    if self.counters is not None:
                        inc, restarted = counter_increase(self.counters, cur)
                        self._add_locked(now_ms, inc)
                    self.counters = cur
                if not model:
                    self._end_locked(now_ms)
                    return
                jobs = status.get("jobs")
                self.jobs = [j for j in jobs if isinstance(j, dict)] if isinstance(jobs, list) else []
                if not self.ready or model != self.model or restarted:
                    self.ready = True
                    self.model = str(model)
                    self._begin_session_locked(self.model, cur, now_ms, session_hint)
                    dt_s = 0.0
            elif kind == "busy":
                if not self.ready:
                    return
            else:
                self._end_locked(now_ms)
                return

            now_tps = self._now_tps_locked()
            if now_tps is not None:
                self.last_tps = now_tps
            if self.session is not None:
                self.session["observed_s"] += dt_s
                if self.jobs or in_flight > 0:
                    self.session["active_s"] += dt_s
                if any(j.get("stage") == "generating" for j in self.jobs):
                    self.session["generating_s"] += dt_s
            if self._last_save_mono is None or now_mono - self._last_save_mono >= SESSION_SAVE_INTERVAL_S:
                self._last_save_mono = now_mono
                self._save_locked(now_ms)

    # ---- Reading ----

    def _now_tps_locked(self) -> Optional[float]:
        rates = [float(j["tokens_per_second"]) for j in self.jobs if is_numeric(j.get("tokens_per_second"))]
        return round(sum(rates), 1) if rates else None

    def sample_fields(self) -> Dict[str, int]:
        with self.lock:
            return dict(zip(COUNTERS, self.counters)) if self.ready and self.counters else {}

    def snapshot(self, now_ms: Optional[int] = None, buckets: int = 12) -> Dict[str, Any]:
        now = int(time.time() * 1000) if now_ms is None else now_ms
        with self.lock:
            start = now - self.WINDOW_MS
            width = self.WINDOW_MS / buckets
            bars = [0] * buckets
            gen = read = reqs = 0
            for t, (g, p, c) in self._events:
                if t <= start or t > now:
                    continue
                gen += g
                read += p
                reqs += c
                bars[min(buckets - 1, int((t - start) / width))] += g + p
            prefill = [j for j in self.jobs if j.get("stage") == "prefill" and is_numeric(j.get("prompt_tokens"))]
            prompt = sum(j["prompt_tokens"] for j in prefill)
            done = sum(j.get("prefill_tokens") or 0 for j in prefill)
            s = self.session
            observed = s["observed_s"] if s else 0.0
            on_s = max(0.0, (now - s["since_ms"]) / 1000.0) if s else None

            def share(part: float, whole: float) -> Optional[float]:
                return round(min(100.0, 100.0 * part / whole), 1) if whole > 0 else None

            return {
                "ready": self.ready,
                "model": self.model,
                "stages": [str(j.get("stage")) for j in self.jobs],
                "now_tps": self._now_tps_locked(),
                "last_tps": self.last_tps,
                "jobs": len(self.jobs),
                "prefill_pct": share(done, prompt),
                "hour": {"tokens": gen + read, "generated": gen, "read": read, "requests": reqs, "buckets": bars},
                "on_s": int(on_s) if on_s is not None else None,
                "since_ms": s["since_ms"] if s else None,
                "active_pct": share(s["active_s"], observed) if s else None,
                "generating_pct": share(s["generating_s"], observed) if s else None,
                "observed_pct": share(observed, on_s) if on_s else (100.0 if s else None),
            }


# ---------------------------------------------------------------------------
# Collector State, Storage, SSE Hub & Metrics Engine
# ---------------------------------------------------------------------------


class TelemetryState:
    def __init__(
        self,
        listen: str,
        upstream: str,
        log_dir: str,
        log_text: bool = False,
        gpu_interval: float = DEFAULT_GPU_INTERVAL,
        token: Optional[str] = None,
        upstream_key: Optional[str] = None,
        drm_root: Optional[str] = None,
        upstream_timeout: float = UPSTREAM_TIMEOUT_S,
    ) -> None:
        self.listen = listen
        self.upstream_timeout = max(0.1, float(upstream_timeout))
        self.upstream = upstream.rstrip("/")
        self.upstream_parsed = urllib.parse.urlparse(self.upstream)
        self.log_dir = os.path.expanduser(log_dir)
        os.makedirs(self.log_dir, mode=0o700, exist_ok=True)
        if os.path.realpath(self.log_dir) == os.path.realpath(DEFAULT_LOG_DIR):
            os.chmod(self.log_dir, 0o700)  # not a folder of the user's that was there before; its log files are 0600 anyway
        self.log_file = os.path.join(self.log_dir, "requests.jsonl")
        self.log_text = bool(log_text)
        self.gpu_interval = max(0.05, float(gpu_interval))
        self.token = token if token else None
        self.upstream_key = upstream_key or os.environ.get("TABBY_API_KEY") or None

        self.started_epoch_s = time.time()
        self.started_ms = int(self.started_epoch_s * 1000)
        self.started_at = utc_now_iso(self.started_epoch_s)
        self.started_mono = time.monotonic()

        self.lock = threading.Lock()
        self.file_lock = threading.Lock()
        self.req_ring: Deque[Dict[str, Any]] = collections.deque(maxlen=MAX_REQUEST_RING)
        self.gpu_ring: Deque[Dict[str, Any]] = collections.deque(maxlen=MAX_GPU_RING)
        self._open_requests: set[str] = set()
        self.last_kv: Optional[Dict[str, Any]] = None
        self.last_kv_mono = 0.0
        self.radiance = False
        self.last_series_mono = 0.0

        self.sub_lock = threading.Lock()
        self.subscribers: List[queue.Queue[Tuple[str, Any]]] = []

        self.gpu_reader = GpuReader(drm_root=drm_root)
        self.stop_event = threading.Event()
        self._sampler_thread: Optional[threading.Thread] = None
        self._status_thread: Optional[threading.Thread] = None
        self._poll_lock = threading.Lock()

        self.usage = UsageTracker(os.path.join(self.log_dir, "usage-session.json"))
        for path in (*self._list_log_files("requests*.jsonl"), *self._list_log_files("gpu-*.jsonl")):
            try:
                os.chmod(path, 0o600)  # made by an earlier version
            except OSError:
                pass
        recent = self._gpu_log_files(self.started_ms - UsageTracker.WINDOW_MS, self.started_ms)
        self.usage.seed(self._read_jsonl_files(recent), self.started_ms)

        # Pre-seed initial GPU sample synchronously so /api/status & /api/health have data immediately
        self._sample_once(write_disk=False, broadcast=False)

    def start(self) -> None:
        with self.file_lock:
            self._prune_gpu_logs(self.started_ms)
        self._sampler_thread = threading.Thread(
            target=self._sampler_loop, name="gpu-sampler", daemon=True
        )
        self._sampler_thread.start()
        self._status_thread = threading.Thread(target=self._status_loop, name="status-poller", daemon=True)
        self._status_thread.start()

    def stop(self) -> None:
        self.stop_event.set()
        for thread in (self._sampler_thread, self._status_thread):
            if thread is not None:
                thread.join(timeout=2.0)
        self.usage.save()

    @property
    def in_flight(self) -> int:
        with self.lock:
            return len(self._open_requests)

    # ---- SSE pub/sub ----

    def subscribe(self) -> queue.Queue[Tuple[str, Any]]:
        q: queue.Queue[Tuple[str, Any]] = queue.Queue(maxsize=256)
        with self.sub_lock:
            self.subscribers.append(q)
        return q

    def unsubscribe(self, q: queue.Queue[Tuple[str, Any]]) -> None:
        with self.sub_lock:
            try:
                self.subscribers.remove(q)
            except ValueError:
                pass

    def has_subscribers(self) -> bool:
        with self.sub_lock:
            return len(self.subscribers) > 0

    def broadcast(self, event_name: str, payload: Any) -> None:
        with self.sub_lock:
            subs = list(self.subscribers)
        for q in subs:
            try:
                q.put_nowait((event_name, payload))
            except queue.Full:
                try:
                    q.get_nowait()
                    q.put_nowait((event_name, payload))
                except (queue.Empty, queue.Full):  # other threads read and write it too
                    pass

    # ---- Request lifecycle ----

    def begin_request(
        self,
        req_id: str,
        ts: str,
        client: str,
        model: Optional[str],
        run_id: Optional[str],
        tag: Optional[str],
    ) -> None:
        with self.lock:
            self._open_requests.add(req_id)
        self.broadcast(
            "request_start",
            {
                "id": req_id,
                "ts": ts,
                "client": client,
                "model": model,
                "run_id": run_id,
                "tag": tag,
            },
        )

    def finish_request(self, record: Dict[str, Any]) -> None:
        with self.lock:
            self._open_requests.discard(record["id"])
            self.req_ring.append(record)
        self._append_request_jsonl(record)
        self.broadcast("request", record)

    def is_open(self, req_id: str) -> bool:
        with self.lock:
            return req_id in self._open_requests

    def _append_request_jsonl(self, record: Dict[str, Any]) -> None:
        line = json.dumps(record, ensure_ascii=False) + "\n"
        with self.file_lock:
            try:
                if os.path.exists(self.log_file) and os.path.getsize(self.log_file) >= ROTATE_BYTES:
                    day = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d")
                    rotated = os.path.join(self.log_dir, f"requests-{day}.jsonl")
                    if os.path.exists(rotated):
                        stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d-%H%M%S")
                        rotated = os.path.join(self.log_dir, f"requests-{stamp}.jsonl")
                    os.replace(self.log_file, rotated)
                with open_private(self.log_file, os.O_APPEND) as f:
                    f.write(line)
            except OSError:
                pass

    def _append_gpu_jsonl(self, sample: Dict[str, Any]) -> None:
        day = dt.datetime.fromtimestamp(sample["t"] / 1000.0, tz=dt.timezone.utc).strftime("%Y-%m-%d")
        path = os.path.join(self.log_dir, f"gpu-{day}.jsonl")
        line = json.dumps(sample, ensure_ascii=False) + "\n"
        with self.file_lock:
            if not os.path.exists(path):  # the first sample of a new day
                self._prune_gpu_logs(sample["t"])
            try:
                with open_private(path, os.O_APPEND) as f:
                    f.write(line)
            except OSError:
                pass

    def _prune_gpu_logs(self, now_ms: float) -> None:
        """Delete GPU samples from more than GPU_LOG_DAYS days ago. Request logs are kept. Call it with file_lock held."""
        today = dt.datetime.fromtimestamp(now_ms / 1000.0, tz=dt.timezone.utc).date()
        for path in self._list_log_files("gpu-*.jsonl"):
            try:
                day = dt.datetime.strptime(os.path.basename(path), "gpu-%Y-%m-%d.jsonl").date()
                if (today - day).days > GPU_LOG_DAYS:
                    os.remove(path)
            except (ValueError, OSError):  # not one of ours, or already gone
                continue

    # ---- Upstream helper (health / KV polling) ----

    def fetch_upstream_json(
        self,
        path: str,
        auth_headers: Optional[Dict[str, str]] = None,
        timeout: float = 3.0,
    ) -> Tuple[Optional[int], Optional[Any], Optional[str], float]:
        t0 = time.monotonic()
        conn: Optional[http.client.HTTPConnection] = None
        try:
            conn = make_upstream_connection(self.upstream_parsed, timeout=timeout)
            hdrs: Dict[str, str] = {"Accept": "text/plain" if path == "/metrics" else "application/json"}
            if auth_headers:
                for k, v in auth_headers.items():
                    hdrs[k] = v
            elif self.upstream_key:
                hdrs["Authorization"] = f"Bearer {self.upstream_key}"
            conn.request("GET", path, headers=hdrs)
            resp = conn.getresponse()
            raw = resp.read()
            latency_ms = round((time.monotonic() - t0) * 1000.0, 2)
            try:
                data = raw.decode("utf-8") if path == "/metrics" else json.loads(raw) if raw else None
            except Exception:
                data = None
            return resp.status, data, None, latency_ms
        except Exception as exc:
            latency_ms = round((time.monotonic() - t0) * 1000.0, 2)
            return None, None, str(exc), latency_ms
        finally:
            _close_quiet(conn)

    def fetch_model(self, auth_headers=None, timeout=3.0):
        """Keep TabbyAPI's card shape for probes and the companion. Ignore aliases and unloaded models."""
        if not self.radiance:
            result = self.fetch_upstream_json("/v1/model", auth_headers, timeout)
            if result[0] != 404:
                return result
        code, data, err, ms = self.fetch_upstream_json("/v1/models", auth_headers, timeout)
        if code != 200 or not isinstance(data, dict):
            return code, None, err, ms
        cards = [c for c in data.get("data") or [] if isinstance(c, dict) and c.get("owned_by") == "radiance"]
        if self.radiance and not cards:
            # A CLI switch can precede the next status poll.
            self.radiance = False
            return self.fetch_upstream_json("/v1/model", auth_headers, timeout)
        for card in cards:
            if card.get("state") == "resident" and not card.get("parent") and card.get("id"):
                caps = card.get("capabilities") or {}
                params = {"max_seq_len": card.get("max_model_len"), "use_vision": caps.get("image")}
                edited = f"{card['id']}:edited"
                variant = any(c.get("parent") == card["id"] and c.get("id") == edited for c in cards)
                return code, {**card, "backend": "radiance", "parameters": params,
                              "edited_model": edited if variant else None}, err, ms
        return 503, None, "no resident model", ms

    def fetch_status(self, auth_headers=None, timeout=3.0):
        """Discover on the first missing Tabby route. Recheck after a restart or switch."""
        if not self.radiance:
            result = self.fetch_upstream_json("/v1/status", auth_headers, timeout)
            if result[0] != 404:
                return result
        code, health, err, ms = self.fetch_upstream_json("/health", auth_headers, timeout)
        states = health.get("models") if isinstance(health, dict) else None
        if not isinstance(states, dict):
            self.radiance = False
            if code == 200:
                return self.fetch_upstream_json("/v1/status", auth_headers, timeout)
            return code, None, err, ms
        self.radiance = True
        resident = [name for name, state in states.items() if state == "resident"]
        if code != 200 or len(resident) != 1:
            return code, None, err, ms
        code, metrics, err, ms = self.fetch_upstream_json("/metrics", auth_headers, timeout)
        if code != 200 or not isinstance(metrics, str):
            return code, None, err, ms
        return code, radiance_status(resident[0], metrics), None, ms

    def _record_kv(self, data: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        cache = data.get("cache") if isinstance(data, dict) else None
        if not isinstance(cache, dict):
            return None
        kv = {
            "used": cache.get("used_tokens"),
            "max": cache.get("max_tokens"),
            "cached": cache.get("cached_tokens"),
            "hit_rate": cache.get("hit_rate"),
        }
        with self.lock:
            self.last_kv = kv
            self.last_kv_mono = time.monotonic()
        return kv

    def poll_kv_status(self, auth_headers: Optional[Dict[str, str]] = None) -> Optional[Dict[str, Any]]:
        status, data, err, _ = self.fetch_status(auth_headers=auth_headers, timeout=2.0)
        if err or status != 200:
            return None
        return self._record_kv(data)

    def session_hint(self) -> Optional[Tuple[str, Optional[int]]]:
        """A key for this run of the server and its start (epoch ms), if known. The Companion uses its container."""
        return None

    def poll_status_once(self, interval: float = STATUS_INTERVAL_S) -> str:
        """Poll /v1/status into the usage tracker. Returns ok, busy, down or auth."""
        # One at a time: a reply that arrives out of order would look like a restarted server
        with self._poll_lock:
            return self._poll_status(interval)

    def _poll_status(self, interval: float) -> str:
        code, data, err, _ = self.fetch_status(timeout=STATUS_TIMEOUT_S)
        status = data if code == 200 and isinstance(data, dict) else None
        kind = "ok" if status is not None else "busy" if err and "timed out" in err else "down"
        hint = self.session_hint() if status is not None and self.usage.starts_session(status) else None
        self.usage.observe(
            kind, status, time.monotonic(), int(time.time() * 1000), interval, self.in_flight, hint
        )
        self._record_kv(status)
        return "auth" if code in (401, 403) else kind

    def _status_loop(self) -> None:
        while not self.stop_event.is_set():
            interval = STATUS_INTERVAL_WATCHED_S if self.has_subscribers() else STATUS_INTERVAL_S
            kind = "down"
            try:
                kind = self.poll_status_once(interval)
            except Exception:
                # Never crash the background poller thread
                pass
            self.stop_event.wait(STATUS_AUTH_BACKOFF_S if kind == "auth" else interval)

    def _sample_once(self, write_disk: bool = False, broadcast: bool = True) -> None:
        raw_gpu = self.gpu_reader.sample()
        now_ms = int(time.time() * 1000)
        now_mono = time.monotonic()

        # Refresh KV occupancy every ~5s when any client is watching /api/stream or /api/metrics/series
        kv_active = self.has_subscribers() or (now_mono - self.last_series_mono) <= KV_ACTIVE_WINDOW_S
        if kv_active and (now_mono - self.last_kv_mono) >= KV_POLL_INTERVAL_S:
            kv = self.poll_kv_status()
            if kv is None:
                with self.lock:
                    self.last_kv = None
                    self.last_kv_mono = now_mono

        conc = self.in_flight
        with self.lock:
            kv_used = self.last_kv.get("used") if isinstance(self.last_kv, dict) else None

        if raw_gpu is not None:
            sample = dict(raw_gpu)
            sample["concurrency"] = conc
            sample["kv_used"] = kv_used
        else:
            sample = {
                "t": now_ms,
                "vram_used_mib": None,
                "vram_total_mib": None,
                "busy_pct": None,
                "temp_edge_c": None,
                "temp_junction_c": None,
                "temp_mem_c": None,
                "power_w": None,
                "power_cap_w": None,
                "fan_rpm": None,
                "sclk_mhz": None,
                "mclk_mhz": None,
                "concurrency": conc,
                "kv_used": kv_used,
            }

        sample.update(self.usage.sample_fields())
        with self.lock:
            self.gpu_ring.append(sample)
        if write_disk:
            self._append_gpu_jsonl(sample)
        if broadcast:
            self.broadcast("gpu", sample)

    def _sampler_loop(self) -> None:
        last_disk_mono = time.monotonic()
        while not self.stop_event.wait(self.gpu_interval):
            now_mono = time.monotonic()
            write_disk = (now_mono - last_disk_mono) >= GPU_DISK_INTERVAL_S
            if write_disk:
                last_disk_mono = now_mono
            try:
                self._sample_once(write_disk=write_disk, broadcast=True)
            except Exception:
                # Never crash the background sampler thread
                pass

    # ---- Reading logs (ring + disk) ----

    def _list_log_files(self, pattern: str) -> List[str]:
        return sorted(glob.glob(os.path.join(glob.escape(self.log_dir), pattern)))

    def _gpu_log_files(self, since_ms: float, until_ms: float) -> List[str]:
        """The files with GPU samples from this time. Each holds one UTC day, which is in its name."""
        files = []
        for path in self._list_log_files("gpu-*.jsonl"):
            try:
                day = dt.datetime.strptime(os.path.basename(path), "gpu-%Y-%m-%d.jsonl").replace(tzinfo=dt.timezone.utc)
            except ValueError:
                continue
            first_ms = day.timestamp() * 1000.0
            if first_ms <= until_ms and first_ms + DAY_MS > since_ms:
                files.append(path)
        return files

    def _list_request_log_files(self) -> List[str]:
        files = self._list_log_files("requests-*.jsonl")  # rotated
        if os.path.exists(self.log_file):
            files.append(self.log_file)
        return files

    def _read_jsonl_files(self, paths: Sequence[str]) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        for p in paths:
            with self.file_lock:  # not while parsing: requests and GPU samples wait for it to be logged
                try:
                    with open(p, "rb") as f:
                        raw = f.read()
                except OSError:
                    continue
            for line in raw.split(b"\n"):
                if not line.strip():
                    continue
                try:
                    obj = json.loads(line.decode("utf-8", errors="replace"))
                except ValueError:
                    continue
                if isinstance(obj, dict):
                    out.append(obj)
        return out

    def load_all_requests(self) -> List[Dict[str, Any]]:
        files = self._list_request_log_files()
        if not files:
            with self.lock:
                return list(self.req_ring)
        return self._read_jsonl_files(files)

    def load_requests_since(self, since_ms: Optional[int]) -> List[Dict[str, Any]]:
        with self.lock:
            ring_list = list(self.req_ring)
        # If we have a ring and `since_ms` is inside the ring (and ring isn't full or starts earlier)
        if since_ms is not None and ring_list:
            oldest_ring_ms = ring_list[0].get("ts_ms") or parse_timestamp_ms(ring_list[0].get("ts"))
            if len(ring_list) < MAX_REQUEST_RING and since_ms >= self.started_ms:
                return [r for r in ring_list if (r.get("ts_ms") or 0) >= since_ms]
            if oldest_ring_ms is not None and since_ms >= oldest_ring_ms and len(ring_list) == MAX_REQUEST_RING:
                return [r for r in ring_list if (r.get("ts_ms") or 0) >= since_ms]
        all_recs = self.load_all_requests()
        if since_ms is None:
            return all_recs
        return [
            r
            for r in all_recs
            if (r.get("ts_ms") or parse_timestamp_ms(r.get("ts")) or 0) >= since_ms
        ]

    def load_gpu_samples(self, since_ms: Optional[int], until_ms: Optional[int] = None) -> List[Dict[str, Any]]:
        with self.lock:
            ring = list(self.gpu_ring)

        need_disk = False
        if since_ms is None:
            need_disk = False
        elif not ring:
            need_disk = True
        else:
            oldest_ms = ring[0].get("t", 0)
            if since_ms < oldest_ms:
                need_disk = True

        samples: List[Dict[str, Any]]
        if need_disk:
            # Merge disk samples older than ring[0] with full-resolution ring
            cutoff = ring[0]["t"] if ring else (1 << 62)
            last_ms = cutoff if until_ms is None else min(cutoff, until_ms)
            disk_samples = self._read_jsonl_files(self._gpu_log_files(since_ms or 0, last_ms))
            samples = [s for s in disk_samples if isinstance(s.get("t"), (int, float)) and s["t"] < cutoff]
            samples.extend(ring)
        else:
            samples = ring

        if since_ms is not None:
            samples = [s for s in samples if s.get("t", 0) >= since_ms]
        if until_ms is not None:
            samples = [s for s in samples if s.get("t", 0) <= until_ms]
        return samples

    def filter_requests(
        self,
        records: Iterable[Dict[str, Any]],
        since_ms: Optional[int] = None,
        until_ms: Optional[int] = None,
        model: Optional[str] = None,
        client: Optional[str] = None,
        run_id: Optional[str] = None,
        tag: Optional[str] = None,
        status_filter: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        for r in records:
            ts_ms = r.get("ts_ms")
            if ts_ms is None:
                ts_ms = parse_timestamp_ms(r.get("ts")) or 0
            if since_ms is not None and ts_ms < since_ms:
                continue
            if until_ms is not None and ts_ms > until_ms:
                continue
            if model and r.get("model") != model:
                continue
            if client and r.get("client") != client:
                continue
            if run_id and r.get("run_id") != run_id:
                continue
            if tag and r.get("tag") != tag:
                continue
            if status_filter:
                is_err = _is_error_record(r)
                if status_filter == "ok" and is_err:
                    continue
                if status_filter == "error" and not is_err:
                    continue
            out.append(r)
        return out

    # ---- Summary & Series Computations ----

    def build_summary_block(
        self,
        records: Sequence[Dict[str, Any]],
        gpu_samples: Sequence[Dict[str, Any]],
        from_iso: Optional[str],
        to_iso: str,
        kv_snapshot: Optional[Dict[str, Any]],
    ) -> Dict[str, Any]:
        req_count = len(records)
        err_count = 0
        prompt_total = 0
        comp_total = 0
        cached_total = 0
        tok_total = 0

        gen_tps_vals: List[float] = []
        gen_w_num = 0.0
        gen_w_den = 0.0

        prefill_tps_vals: List[float] = []
        prefill_w_num = 0.0
        prefill_w_den = 0.0

        ttft_vals: List[float] = []
        latest_ttft: Optional[float] = None
        dur_vals: List[float] = []

        by_model: Dict[str, Dict[str, Any]] = {}
        by_client: Dict[str, Dict[str, Any]] = {}
        by_run: Dict[str, Dict[str, Any]] = {}

        for r in records:
            is_err = _is_error_record(r)
            if is_err:
                err_count += 1

            pt = int(r.get("prompt_tokens") or 0)
            ct = int(r.get("completion_tokens") or 0)
            ca = int(r.get("cached_tokens") or 0)
            tt = int(r.get("total_tokens") or (pt + ct))
            prompt_total += pt
            comp_total += ct
            cached_total += ca
            tok_total += tt

            dtps = r.get("decode_tps")
            if is_numeric(dtps) and float(dtps) > 0:
                dtps_f = float(dtps)
                gen_tps_vals.append(dtps_f)
                w = ct if ct > 0 else 1
                gen_w_num += dtps_f * w
                gen_w_den += w

            ptps = r.get("prefill_tps")
            if is_numeric(ptps) and float(ptps) > 0:
                ptps_f = float(ptps)
                prefill_tps_vals.append(ptps_f)
                pw = max(pt - ca, 1) if pt > 0 else 1
                prefill_w_num += ptps_f * pw
                prefill_w_den += pw

            ttft = r.get("ttft_ms")
            if is_numeric(ttft):
                ttft_f = float(ttft)
                ttft_vals.append(ttft_f)
                latest_ttft = ttft_f

            dur = r.get("duration_ms")
            if is_numeric(dur):
                dur_vals.append(float(dur))

            _add_tps_bucket(by_model, r.get("model") or "unknown", is_err, pt, ct, tt, dtps)

            # by_client
            cname = r.get("client") or "other"
            cb = by_client.setdefault(
                cname, {"requests": 0, "errors": 0, "total_tokens": 0}
            )
            cb["requests"] += 1
            if is_err:
                cb["errors"] += 1
            cb["total_tokens"] += tt

            # by_run
            rid = r.get("run_id")
            if rid:
                _add_tps_bucket(by_run, rid, is_err, pt, ct, tt, dtps)

        _finalize_tps_buckets(by_model)
        _finalize_tps_buckets(by_run)

        gen_avg = round(gen_w_num / gen_w_den, 2) if gen_w_den > 0 else None
        gen_peak = round(max(gen_tps_vals), 2) if gen_tps_vals else None
        prefill_avg = round(prefill_w_num / prefill_w_den, 2) if prefill_w_den > 0 else None
        prefill_peak = round(max(prefill_tps_vals), 2) if prefill_tps_vals else None

        ttft_p50 = round_opt(percentile(ttft_vals, 50))
        ttft_p90 = round_opt(percentile(ttft_vals, 90))
        ttft_p95 = round_opt(percentile(ttft_vals, 95))

        # GPU summary over window
        vram_vals = [float(s["vram_used_mib"]) for s in gpu_samples if is_numeric(s.get("vram_used_mib"))]
        busy_vals = [float(s["busy_pct"]) for s in gpu_samples if is_numeric(s.get("busy_pct"))]
        junc_vals = [float(s["temp_junction_c"]) for s in gpu_samples if is_numeric(s.get("temp_junction_c"))]
        pow_vals = [float(s["power_w"]) for s in gpu_samples if is_numeric(s.get("power_w"))]

        gpu_summary = {
            "vram_used_mib": {
                "now": round(vram_vals[-1], 1) if vram_vals else None,
                "peak": round(max(vram_vals), 1) if vram_vals else None,
            },
            "busy_pct": {
                "avg": round(sum(busy_vals) / len(busy_vals), 1) if busy_vals else None,
                "peak": round(max(busy_vals), 1) if busy_vals else None,
            },
            "temp_junction_c": {
                "now": round(junc_vals[-1], 1) if junc_vals else None,
                "peak": round(max(junc_vals), 1) if junc_vals else None,
            },
            "power_w": {
                "avg": round(sum(pow_vals) / len(pow_vals), 2) if pow_vals else None,
                "peak": round(max(pow_vals), 2) if pow_vals else None,
            },
        }

        return {
            "requests": req_count,
            "errors": err_count,
            "prompt_tokens": prompt_total,
            "completion_tokens": comp_total,
            "cached_tokens": cached_total,
            "total_tokens": tok_total,
            "gen_tps": {
                "avg": gen_avg,
                "p50": round_opt(percentile(gen_tps_vals, 50)),
                "p95": round_opt(percentile(gen_tps_vals, 95)),
                "peak": gen_peak,
            },
            "prefill_tps": {
                "avg": prefill_avg,
                "p50": round_opt(percentile(prefill_tps_vals, 50)),
                "p95": round_opt(percentile(prefill_tps_vals, 95)),
                "peak": prefill_peak,
            },
            "ttft_ms": {
                "p50": ttft_p50,
                "p95": ttft_p95,
                "latest": round_opt(latest_ttft),
            },
            "duration_ms": {
                "p50": round_opt(percentile(dur_vals, 50)),
                "p95": round_opt(percentile(dur_vals, 95)),
            },
            # Legacy flat summary aliases kept for dashboard convenience
            "decode_tps_mean": gen_avg,
            "decode_tps_peak": gen_peak,
            "prefill_tps_mean": prefill_avg,
            "ttft_ms_median": ttft_p50,
            "ttft_ms_p90": ttft_p90,
            "latest_ttft_ms": round_opt(latest_ttft),
            "kv": kv_snapshot,
            "gpu": gpu_summary,
            "by_model": by_model,
            "by_client": by_client,
            "by_run": by_run,
            "window": {"from": from_iso, "to": to_iso},
            "since": from_iso,
        }

    def build_series(
        self,
        window_spec: str,
        step_spec: str,
        fields: Sequence[str],
        model: Optional[str] = None,
        client: Optional[str] = None,
        run_id: Optional[str] = None,
        tag: Optional[str] = None,
        status_filter: Optional[str] = None,
    ) -> Dict[str, Any]:
        with self.lock:
            self.last_series_mono = time.monotonic()

        now_ms = int(time.time() * 1000)
        window_ms = parse_duration_ms(window_spec) or 3_600_000
        step_ms = parse_duration_ms(step_spec) or 10_000
        step_ms = max(1000, step_ms)
        # Cap bucket count so pathological requests don't blow memory
        max_buckets = 3600
        if window_ms // step_ms > max_buckets:
            step_ms = max(step_ms, window_ms // max_buckets)

        start_ms = ((now_ms - window_ms) // step_ms) * step_ms
        end_ms = (now_ms // step_ms) * step_ms
        n_buckets = max(1, ((end_ms - start_ms) // step_ms) + 1)
        t_axis = [start_ms + i * step_ms for i in range(n_buckets)]

        valid_fields = [f for f in fields if f in SERIES_FIELDS]
        if not valid_fields:
            valid_fields = list(SERIES_FIELDS)

        recs = self.filter_requests(
            self.load_requests_since(start_ms),
            since_ms=start_ms,
            until_ms=end_ms + step_ms - 1,
            model=model,
            client=client,
            run_id=run_id,
            tag=tag,
            status_filter=status_filter,
        )
        gpu_samples = self.load_gpu_samples(since_ms=start_ms, until_ms=end_ms + step_ms - 1)

        # Accumulators per bucket
        req_counts = [0] * n_buckets
        prompt_sums = [0] * n_buckets
        comp_sums = [0] * n_buckets
        cached_sums = [0] * n_buckets
        gen_num = [0.0] * n_buckets
        gen_den = [0.0] * n_buckets
        pre_num = [0.0] * n_buckets
        pre_den = [0.0] * n_buckets
        ttft_sum = [0.0] * n_buckets
        ttft_cnt = [0] * n_buckets

        def bucket_idx(ts_ms: Any) -> Optional[int]:
            if ts_ms is None:
                return None
            idx = int((ts_ms - start_ms) // step_ms)
            return idx if 0 <= idx < n_buckets else None

        for r in recs:
            idx = bucket_idx(r.get("ts_ms") or parse_timestamp_ms(r.get("ts")))
            if idx is None:
                continue
            req_counts[idx] += 1
            pt = int(r.get("prompt_tokens") or 0)
            ct = int(r.get("completion_tokens") or 0)
            ca = int(r.get("cached_tokens") or 0)
            prompt_sums[idx] += pt
            comp_sums[idx] += ct
            cached_sums[idx] += ca
            dtps = r.get("decode_tps")
            if is_numeric(dtps) and float(dtps) > 0:
                w = ct if ct > 0 else 1
                gen_num[idx] += float(dtps) * w
                gen_den[idx] += w
            ptps = r.get("prefill_tps")
            if is_numeric(ptps) and float(ptps) > 0:
                pw = max(pt - ca, 1) if pt > 0 else 1
                pre_num[idx] += float(ptps) * pw
                pre_den[idx] += pw
            ttft = r.get("ttft_ms")
            if is_numeric(ttft):
                ttft_sum[idx] += float(ttft)
                ttft_cnt[idx] += 1

        tick_field_names = ("concurrency", "kv_used", "vram_used_mib", "busy_pct", "temp_junction_c", "power_w")
        tick_sums: Dict[str, List[float]] = {k: [0.0] * n_buckets for k in tick_field_names}
        tick_cnts: Dict[str, List[int]] = {k: [0] * n_buckets for k in tick_field_names}

        for s in gpu_samples:
            idx = bucket_idx(s.get("t"))
            if idx is None:
                continue
            for k in tick_field_names:
                v = s.get(k)
                if is_numeric(v):
                    tick_sums[k][idx] += float(v)
                    tick_cnts[k][idx] += 1

        result: Dict[str, Any] = {"t": t_axis}
        for f in valid_fields:
            if f == "requests":
                result[f] = req_counts
            elif f == "prompt_tokens":
                result[f] = prompt_sums
            elif f == "completion_tokens":
                result[f] = comp_sums
            elif f == "cached_tokens":
                result[f] = cached_sums
            elif f == "gen_tps":
                result[f] = [
                    round(gen_num[i] / gen_den[i], 2) if gen_den[i] > 0 else None
                    for i in range(n_buckets)
                ]
            elif f == "prefill_tps":
                result[f] = [
                    round(pre_num[i] / pre_den[i], 2) if pre_den[i] > 0 else None
                    for i in range(n_buckets)
                ]
            elif f == "ttft_ms":
                result[f] = [
                    round(ttft_sum[i] / ttft_cnt[i], 2) if ttft_cnt[i] > 0 else None
                    for i in range(n_buckets)
                ]
            elif f in tick_field_names:
                nd = 1 if f in ("vram_used_mib", "busy_pct", "temp_junction_c") else 2
                result[f] = [
                    round(tick_sums[f][i] / tick_cnts[f][i], nd) if tick_cnts[f][i] > 0 else None
                    for i in range(n_buckets)
                ]
        return result

    def build_health(self, auth_headers: Optional[Dict[str, str]] = None) -> Dict[str, Any]:
        warnings: List[str] = []

        # 1. Upstream /health
        h_status, _, h_err, h_lat = self.fetch_upstream_json("/health", auth_headers=None, timeout=3.0)
        reachable = (h_err is None) and (h_status is not None) and (h_status < 500)
        upstream_obj: Dict[str, Any] = {
            "reachable": reachable,
            "latency_ms": h_lat if h_err is None else None,
            "error": h_err if h_err is not None else (f"HTTP {h_status}" if h_status and h_status >= 500 else None),
        }
        if not reachable:
            warnings.append("upstream unreachable")

        # 2. Upstream /v1/model, /v1/model/draft/list, /v1/status
        model_obj: Optional[Dict[str, Any]] = None
        kv_obj: Optional[Dict[str, Any]] = None
        auth_warned = False

        if reachable:
            m_st, m_data, _, _ = self.fetch_model(auth_headers=auth_headers)
            if m_st == 401:
                auth_warned = True
            elif m_st == 503:
                warnings.append("no model loaded")
            elif m_st == 200 and isinstance(m_data, dict):
                params = m_data.get("parameters") if isinstance(m_data.get("parameters"), dict) else {}
                draft_id: Optional[str] = None
                if m_data.get("backend") != "radiance":
                    d_st, d_data, _, _ = self.fetch_upstream_json(
                        "/v1/model/draft/list", auth_headers=auth_headers, timeout=3.0
                    )
                    if d_st == 200 and isinstance(d_data, dict):
                        d_list = d_data.get("data")
                        if isinstance(d_list, list) and len(d_list) == 1 and isinstance(d_list[0], dict):
                            draft_id = d_list[0].get("id")
                model_obj = {
                    "id": m_data.get("id"),
                    "max_seq_len": params.get("max_seq_len") or m_data.get("max_model_len"),
                    "cache_mode": params.get("cache_mode"),
                    "chunk_size": params.get("chunk_size"),
                    "max_batch_size": params.get("max_batch_size"),
                    "draft": draft_id,
                }

            s_st, s_data, _, _ = self.fetch_status(auth_headers=auth_headers, timeout=3.0)
            if s_st == 401:
                auth_warned = True
            elif s_st == 200:
                kv_obj = self._record_kv(s_data)

            if auth_warned:
                warnings.append("upstream auth required")

        # 3. GPU latest sample + headroom
        gpu_obj: Dict[str, Any]
        if not self.gpu_reader.available:
            gpu_obj = self.gpu_reader.info()
        else:
            latest = self.gpu_reader.sample()
            if latest is None:
                with self.lock:
                    latest = dict(self.gpu_ring[-1]) if self.gpu_ring else {}
            crits = self.gpu_reader.read_crits_c()
            vram_used = latest.get("vram_used_mib")
            vram_total = latest.get("vram_total_mib")
            vram_free = (
                round(float(vram_total) - float(vram_used), 1)
                if is_numeric(vram_used) and is_numeric(vram_total)
                else None
            )
            gpu_obj = {
                "available": True,
                "card": self.gpu_reader.card,
                "name": self.gpu_reader.name,
                **latest,
                "vram_free_mib": vram_free,
                **crits,
            }
            for lbl in ("edge", "junction", "mem"):
                cur_t = latest.get(f"temp_{lbl}_c")
                crit_t = crits.get(f"temp_{lbl}_crit_c")
                margin = (
                    round(float(crit_t) - float(cur_t), 1)
                    if is_numeric(cur_t) and is_numeric(crit_t)
                    else None
                )
                gpu_obj[f"temp_{lbl}_margin_c"] = margin
                if margin is not None and margin <= 10.0:
                    warnings.append(f"{lbl} temp within 10 °C of crit")

            if vram_free is not None and vram_free < 512.0:
                warnings.append("VRAM free < 512 MiB")

        return {
            "ok": reachable,
            "upstream": upstream_obj,
            "model": model_obj,
            "kv": kv_obj,
            "gpu": gpu_obj,
            "warnings": warnings,
        }

    def render_prometheus_metrics(self) -> str:
        lines: List[str] = []
        recs = self.load_all_requests()

        # Request counters by (model, client, status)
        lines.append("# HELP exl3_requests_total Total proxied completion requests.")
        lines.append("# TYPE exl3_requests_total counter")
        counts: Dict[Tuple[str, str, str], int] = {}
        tok_prompt = 0
        tok_comp = 0
        tok_cached = 0
        gen_vals: List[float] = []
        gen_w_num = 0.0
        gen_w_den = 0.0
        ttft_vals: List[float] = []

        for r in recs:
            is_err = _is_error_record(r)
            st_lbl = "error" if is_err else "ok"
            key = (str(r.get("model") or "unknown"), str(r.get("client") or "other"), st_lbl)
            counts[key] = counts.get(key, 0) + 1
            pt = int(r.get("prompt_tokens") or 0)
            ct = int(r.get("completion_tokens") or 0)
            ca = int(r.get("cached_tokens") or 0)
            tok_prompt += pt
            tok_comp += ct
            tok_cached += ca
            dtps = r.get("decode_tps")
            if is_numeric(dtps) and float(dtps) > 0:
                gen_vals.append(float(dtps))
                w = ct if ct > 0 else 1
                gen_w_num += float(dtps) * w
                gen_w_den += w
            ttft = r.get("ttft_ms")
            if is_numeric(ttft):
                ttft_vals.append(float(ttft))

        def esc(v: str) -> str:
            return v.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")

        for (m, c, st), cnt in sorted(counts.items()):
            lines.append(
                f'exl3_requests_total{{model="{esc(m)}",client="{esc(c)}",status="{st}"}} {cnt}'
            )

        lines.append("# HELP exl3_tokens_total Total tokens processed by kind.")
        lines.append("# TYPE exl3_tokens_total counter")
        lines.append(f'exl3_tokens_total{{kind="prompt"}} {tok_prompt}')
        lines.append(f'exl3_tokens_total{{kind="completion"}} {tok_comp}')
        lines.append(f'exl3_tokens_total{{kind="cached"}} {tok_cached}')

        lines.append("# HELP exl3_gen_tps Generation throughput in tokens per second.")
        lines.append("# TYPE exl3_gen_tps gauge")
        if gen_w_den > 0:
            lines.append(f'exl3_gen_tps{{stat="avg"}} {gen_w_num / gen_w_den:.4f}')
        if gen_vals:
            lines.append(f'exl3_gen_tps{{stat="p50"}} {percentile(gen_vals, 50):.4f}')
            lines.append(f'exl3_gen_tps{{stat="p95"}} {percentile(gen_vals, 95):.4f}')
            lines.append(f'exl3_gen_tps{{stat="peak"}} {max(gen_vals):.4f}')

        lines.append("# HELP exl3_ttft_ms Time to first token in milliseconds.")
        lines.append("# TYPE exl3_ttft_ms summary")
        if ttft_vals:
            lines.append(f'exl3_ttft_ms{{quantile="0.5"}} {percentile(ttft_vals, 50):.4f}')
            lines.append(f'exl3_ttft_ms{{quantile="0.95"}} {percentile(ttft_vals, 95):.4f}')
        lines.append(f"exl3_ttft_ms_sum {sum(ttft_vals):.4f}")
        lines.append(f"exl3_ttft_ms_count {len(ttft_vals)}")

        conc = self.in_flight
        with self.lock:
            latest_gpu = dict(self.gpu_ring[-1]) if self.gpu_ring else None
            kv = dict(self.last_kv) if isinstance(self.last_kv, dict) else None

        lines.append("# HELP exl3_concurrency Current in-flight completion requests.")
        lines.append("# TYPE exl3_concurrency gauge")
        lines.append(f"exl3_concurrency {conc}")

        if kv is not None:
            if is_numeric(kv.get("used")):
                lines.append("# HELP exl3_kv_used_tokens Current KV cache used tokens.")
                lines.append("# TYPE exl3_kv_used_tokens gauge")
                lines.append(f"exl3_kv_used_tokens {kv['used']}")
            if is_numeric(kv.get("max")):
                lines.append("# HELP exl3_kv_max_tokens Maximum KV cache tokens.")
                lines.append("# TYPE exl3_kv_max_tokens gauge")
                lines.append(f"exl3_kv_max_tokens {kv['max']}")
            if is_numeric(kv.get("hit_rate")):
                lines.append("# HELP exl3_kv_hit_rate KV cache prefix hit rate.")
                lines.append("# TYPE exl3_kv_hit_rate gauge")
                lines.append(f"exl3_kv_hit_rate {kv['hit_rate']}")

        if latest_gpu:
            gpu_metrics = (
                ("vram_used_mib", "exl3_gpu_vram_used_mib", "GPU VRAM used in MiB."),
                ("vram_total_mib", "exl3_gpu_vram_total_mib", "GPU VRAM total in MiB."),
                ("busy_pct", "exl3_gpu_busy_percent", "GPU utilization percentage."),
                ("temp_edge_c", "exl3_gpu_temp_edge_celsius", "GPU edge temperature in Celsius."),
                ("temp_junction_c", "exl3_gpu_temp_junction_celsius", "GPU junction temperature in Celsius."),
                ("temp_mem_c", "exl3_gpu_temp_mem_celsius", "GPU memory temperature in Celsius."),
                ("power_w", "exl3_gpu_power_watts", "GPU power draw in Watts."),
                ("power_cap_w", "exl3_gpu_power_cap_watts", "GPU power cap in Watts."),
                ("fan_rpm", "exl3_gpu_fan_rpm", "GPU fan speed in RPM."),
                ("sclk_mhz", "exl3_gpu_sclk_mhz", "GPU shader clock in MHz."),
                ("mclk_mhz", "exl3_gpu_mclk_mhz", "GPU memory clock in MHz."),
            )
            for key, metric, help_txt in gpu_metrics:
                val = latest_gpu.get(key)
                if is_numeric(val):
                    lines.append(f"# HELP {metric} {help_txt}")
                    lines.append(f"# TYPE {metric} gauge")
                    lines.append(f"{metric} {val}")

        return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# SSE Completion Telemetry Accumulator
# ---------------------------------------------------------------------------


class StreamTelemetryParser:
    """Incrementally parses OpenAI/TabbyAPI SSE chunks without delaying forwarding."""

    def __init__(self, t_start: float, capture_text: bool = False) -> None:
        self.t_start = t_start
        self.capture_text = capture_text
        self._buf = bytearray()
        self.ttft_ms: Optional[float] = None
        self.model: Optional[str] = None
        self.finish_reason: Optional[str] = None
        self.usage: Optional[Dict[str, Any]] = None
        self.timings: Optional[Dict[str, Any]] = None
        self.stream_error: Optional[str] = None
        self.done = False  # [DONE] came, so the client has everything and may hang up
        self.tool_call_indices: set[int] = set()
        self.tool_calls_assembled: Dict[int, Dict[str, Any]] = {}
        self.text_parts: List[str] = []
        self.text_len = 0

    def feed(self, chunk: bytes, now_mono: float) -> None:
        if not chunk:
            return
        self._buf.extend(chunk)
        # Split complete SSE events separated by \r\n\r\n or \n\n
        while True:
            idx_crlf = self._buf.find(b"\r\n\r\n")
            idx_lf = self._buf.find(b"\n\n")
            if idx_crlf == -1 and idx_lf == -1:
                break
            if idx_crlf != -1 and (idx_lf == -1 or idx_crlf < idx_lf):
                raw_block = bytes(self._buf[:idx_crlf])
                del self._buf[: idx_crlf + 4]
            else:
                raw_block = bytes(self._buf[:idx_lf])
                del self._buf[: idx_lf + 2]
            self._process_block(raw_block, now_mono)

    def flush(self, now_mono: float) -> None:
        if self._buf:
            self._process_block(bytes(self._buf), now_mono)
            self._buf.clear()

    def _process_block(self, raw_block: bytes, now_mono: float) -> None:
        try:
            text = raw_block.decode("utf-8", errors="replace")
        except Exception:
            return
        data_lines: List[str] = []
        for line in text.splitlines():
            if not line or line.startswith(":"):
                continue
            if line.startswith("data:"):
                data_lines.append(line[5:].lstrip(" "))
        if not data_lines:
            return
        payload_str = "\n".join(data_lines).strip()
        if payload_str == "[DONE]":
            self.done = True
            return
        if not payload_str:
            return
        try:
            obj = json.loads(payload_str)
        except json.JSONDecodeError:
            return
        if not isinstance(obj, dict):
            return

        if isinstance(obj.get("error"), dict):
            self.stream_error = str(obj["error"].get("message") or obj["error"])
            return
        if isinstance(obj.get("error"), str):
            self.stream_error = obj["error"]
            return

        if isinstance(obj.get("model"), str) and obj["model"]:
            self.model = obj["model"]
        if isinstance(obj.get("usage"), dict):
            self.usage = obj["usage"]
        if isinstance(obj.get("timings"), dict):
            self.timings = obj["timings"]

        choices = obj.get("choices")
        if isinstance(choices, list) and choices:
            ch = choices[0]
            if isinstance(ch, dict):
                fr = ch.get("finish_reason")
                if isinstance(fr, str) and fr:
                    self.finish_reason = fr
                delta = ch.get("delta")
                if isinstance(delta, dict):
                    has_content = isinstance(delta.get("content"), str) and len(delta["content"]) > 0
                    has_reason = (
                        isinstance(delta.get("reasoning_content"), str)
                        and len(delta["reasoning_content"]) > 0
                    )
                    tcs = delta.get("tool_calls")
                    has_tc = isinstance(tcs, list) and len(tcs) > 0
                    if self.ttft_ms is None and (has_content or has_reason or has_tc):
                        self.ttft_ms = round((now_mono - self.t_start) * 1000.0, 2)
                    if has_content and self.capture_text and self.text_len < LOG_TEXT_MAX_CHARS:
                        piece = delta["content"]
                        self.text_parts.append(piece)
                        self.text_len += len(piece)
                    if has_tc:
                        for tc in tcs:
                            if not isinstance(tc, dict):
                                continue
                            tc_idx = int(tc.get("index", 0))
                            self.tool_call_indices.add(tc_idx)
                            slot = self.tool_calls_assembled.setdefault(
                                tc_idx, {"name": None, "arguments": []}
                            )
                            fn = tc.get("function")
                            if isinstance(fn, dict):
                                if fn.get("name"):
                                    slot["name"] = fn["name"]
                                if isinstance(fn.get("arguments"), str):
                                    slot["arguments"].append(fn["arguments"])
                elif isinstance(ch.get("text"), str) and len(ch["text"]) > 0:
                    if self.ttft_ms is None:
                        self.ttft_ms = round((now_mono - self.t_start) * 1000.0, 2)
                    if self.capture_text and self.text_len < LOG_TEXT_MAX_CHARS:
                        self.text_parts.append(ch["text"])
                        self.text_len += len(ch["text"])


def build_completion_record(
    *,
    req_id: str,
    ts: str,
    ts_ms: int,
    client: str,
    ua: str,
    run_id: Optional[str],
    tag: Optional[str],
    path: str,
    req_body: Dict[str, Any],
    stream: bool,
    status: int,
    duration_ms: float,
    error: Optional[str] = None,
    resp_model: Optional[str] = None,
    finish_reason: Optional[str] = None,
    usage: Optional[Dict[str, Any]] = None,
    timings: Optional[Dict[str, Any]] = None,
    ttft_ms: Optional[float] = None,
    tool_calls_count: int = 0,
    log_text: bool = False,
    resp_text: Optional[str] = None,
) -> Dict[str, Any]:
    usage = usage if isinstance(usage, dict) else {}
    timings = timings if isinstance(timings, dict) else {}

    prompt_tokens = usage.get("prompt_tokens")
    completion_tokens = usage.get("completion_tokens")
    total_tokens = usage.get("total_tokens")
    if total_tokens is None and is_numeric(prompt_tokens) and is_numeric(completion_tokens):
        total_tokens = int(prompt_tokens) + int(completion_tokens)

    cached_tokens: Optional[int] = None
    ptd = usage.get("prompt_tokens_details")
    if isinstance(ptd, dict) and is_numeric(ptd.get("cached_tokens")):
        cached_tokens = int(ptd["cached_tokens"])
    elif is_numeric(timings.get("cache_n")):
        cached_tokens = int(timings["cache_n"])

    # Draft accepted / total
    draft_accepted: Optional[int] = None
    draft_total: Optional[int] = None
    if is_numeric(timings.get("draft_n_accepted")) or is_numeric(timings.get("draft_n")):
        draft_accepted = int(timings["draft_n_accepted"]) if is_numeric(timings.get("draft_n_accepted")) else None
        draft_total = int(timings["draft_n"]) if is_numeric(timings.get("draft_n")) else None
    else:
        ctd = usage.get("completion_tokens_details")
        if isinstance(ctd, dict):
            acc = ctd.get("accepted_prediction_tokens")
            rej = ctd.get("rejected_prediction_tokens")
            if is_numeric(acc) and is_numeric(rej):
                draft_accepted = int(acc)
                draft_total = int(acc) + int(rej)

    # Non-streaming TTFT fallback
    if ttft_ms is None and not stream and status < 400 and error is None:
        if is_numeric(timings.get("prompt_ms")):
            ttft_ms = round(float(timings["prompt_ms"]), 2)
        elif is_numeric(usage.get("prompt_time")):
            ttft_ms = round(float(usage["prompt_time"]) * 1000.0, 2)
        else:
            ttft_ms = round(duration_ms, 2)

    decode_tps, prefill_tps = _extract_tps(usage, timings, completion_tokens, duration_ms, ttft_ms)

    max_toks = req_body.get("max_tokens")
    if max_toks is None:
        max_toks = req_body.get("max_completion_tokens")

    rec: Dict[str, Any] = {
        "id": req_id,
        "ts": ts,
        "ts_ms": ts_ms,
        "client": client,
        "ua": ua,
        "run_id": run_id,
        "tag": tag,
        "path": path,
        "model": resp_model or req_body.get("model"),
        "stream": bool(stream),
        "status": int(status),
        "error": error,
        "finish_reason": finish_reason,
        "prompt_tokens": int(prompt_tokens) if is_numeric(prompt_tokens) else None,
        "completion_tokens": int(completion_tokens) if is_numeric(completion_tokens) else None,
        "cached_tokens": cached_tokens,
        "total_tokens": int(total_tokens) if is_numeric(total_tokens) else None,
        "ttft_ms": round(float(ttft_ms), 2) if is_numeric(ttft_ms) else None,
        "duration_ms": round(float(duration_ms), 2),
        "decode_tps": decode_tps,
        "prefill_tps": prefill_tps,
        "draft_accepted": draft_accepted,
        "draft_total": draft_total,
        "tools": bool(isinstance(req_body.get("tools"), list) and len(req_body["tools"]) > 0),
        "tool_calls": int(tool_calls_count),
        "reasoning_effort": extract_reasoning_effort(req_body),
        "max_tokens": int(max_toks) if is_numeric(max_toks) else None,
    }
    if log_text:
        rec["prompt"] = extract_prompt_preview(req_body)
        rec["text"] = (resp_text or "")[:LOG_TEXT_MAX_CHARS]
    return rec


# ---------------------------------------------------------------------------
# HTTP Request Handler (Telemetry API + Transparent Reverse Proxy)
# ---------------------------------------------------------------------------


class BadRequestBody(Exception):
    """The request's body can't be read, so neither can anything after it on this connection."""

    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.status = status


class HangupWatch:
    """
    While a request waits for TabbyAPI: if the client goes away, close the connection to TabbyAPI, so that it stops
    working on it. Without this, a client's hangup only shows once there is something to send to it.
    """

    def __init__(self, client: socket.socket, upstream: socket.socket) -> None:
        self.gone = False
        self._upstream = upstream
        self._stopped, self._stop = os.pipe()
        self._poll = select.poll()
        self._poll.register(client, getattr(select, "POLLRDHUP", 0))  # POLLHUP and POLLERR are always reported
        self._poll.register(self._stopped, select.POLLIN)
        self._thread = threading.Thread(target=self._wait, name="hangup-watch", daemon=True)
        self._thread.start()

    def _wait(self) -> None:
        if any(fd == self._stopped for fd, _ in self._poll.poll()):
            return
        self.gone = True
        try:
            self._upstream.shutdown(socket.SHUT_RDWR)  # ends a read that another thread is waiting in
        except OSError:
            pass

    def stop(self) -> None:
        """Before the client's socket is closed: its number could be another connection's by then."""
        os.close(self._stop)
        self._thread.join()
        os.close(self._stopped)


class TelemetryProxyHandler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    state: TelemetryState
    _watch: Optional[HangupWatch] = None

    def setup(self) -> None:
        super().setup()
        set_tcp_nodelay(self.connection)

    def log_message(self, format: str, *args: Any) -> None:
        # Never log noisy lines or accidentally expose headers/tokens
        return

    # ---- Response Helpers ----

    def _add_api_cors(self, preflight: bool = False) -> None:
        if self.state.token:
            self.send_header("Access-Control-Allow-Origin", "*")  # nothing is readable without the token
        else:
            self.send_header("Vary", "Origin")
            origin = self.headers.get("Origin") or ""
            if not is_loopback_origin(origin):
                return
            self.send_header("Access-Control-Allow-Origin", origin)
        if preflight:
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            req_h = self.headers.get("Access-Control-Request-Headers")
            self.send_header(
                "Access-Control-Allow-Headers",
                req_h
                or "Authorization, Content-Type, X-API-Key, X-Admin-Key, X-Telemetry-Token, X-Client, X-Run-Id, X-Tag",
            )
            self.send_header("Access-Control-Max-Age", "600")

    def _send_payload(
        self,
        status: int,
        content_type: str,
        body: bytes,
        extra_headers: Optional[Dict[str, str]] = None,
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self._add_api_cors()
        if extra_headers:
            for k, v in extra_headers.items():
                self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _send_json(self, status: int, payload: Any, extra_headers: Optional[Dict[str, str]] = None) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self._send_payload(status, "application/json; charset=utf-8", body, extra_headers)

    def _send_text(
        self,
        status: int,
        text: str,
        content_type: str = "text/plain; charset=utf-8",
        extra_headers: Optional[Dict[str, str]] = None,
    ) -> None:
        self._send_payload(status, content_type, text.encode("utf-8"), extra_headers)

    def _check_telemetry_token(self, query: Dict[str, List[str]]) -> bool:
        expected = self.state.token
        if not expected:
            return True
        tok = self.headers.get("X-Telemetry-Token")
        if not tok:
            vals = query.get("token")
            if vals:
                tok = vals[0]
        if tok and hmac.compare_digest(tok.encode("utf-8", "replace"), expected.encode("utf-8", "replace")):
            return True
        self._send_json(401, {"error": {"message": "Unauthorized: invalid or missing telemetry token"}})
        return False

    def _refuse_request(self, status: int, message: str, extra_headers: Optional[Dict[str, str]] = None) -> None:
        self.close_connection = True  # the body may be unread, and mustn't be taken for the next request
        self._send_json(status, {"error": {"message": message}}, {"Connection": "close", **(extra_headers or {})})

    def _read_request_body(self, limit: Optional[int] = None) -> bytes:
        """Raises BadRequestBody if it isn't valid HTTP, ends early, or is longer than limit."""
        too_large = BadRequestBody(f"The request body is larger than {limit} bytes", 413)
        te = (self.headers.get("Transfer-Encoding") or "").lower()
        if "chunked" in te:
            chunks: List[bytes] = []
            total = 0
            while True:
                line = self.rfile.readline(4096)
                if not line:
                    raise BadRequestBody("The chunked request body ended early")
                size_str = line.split(b";", 1)[0].strip()
                if not size_str:
                    continue
                try:
                    # int() alone would also take "-1", "+1", "0x1" and "1_0"
                    size = int(size_str, 16) if re.fullmatch(rb"[0-9A-Fa-f]{1,8}", size_str) else -1
                except ValueError:
                    size = -1
                if size < 0:
                    raise BadRequestBody("Invalid chunk size in the request body")
                total += size
                if limit is not None and total > limit:
                    raise too_large
                if size == 0:
                    # Consume trailing headers + CRLF
                    while True:
                        trailer = self.rfile.readline()
                        if not trailer or trailer in (b"\r\n", b"\n"):
                            break
                    break
                chunks.append(self.rfile.read(size))
                if len(chunks[-1]) < size:
                    raise BadRequestBody("The chunked request body ended early")
                self.rfile.readline(4096)  # trailing CRLF
            return b"".join(chunks)
        length_hdr = (self.headers.get("Content-Length") or "").strip()
        if not length_hdr:
            return b""
        if not re.fullmatch(r"[0-9]{1,12}", length_hdr):
            raise BadRequestBody("Invalid Content-Length")
        length = int(length_hdr)
        if limit is not None and length > limit:
            raise too_large
        body = self.rfile.read(length) if length > 0 else b""
        if len(body) < length:
            raise BadRequestBody("The request body ended early")
        return body

    def _extract_caller_upstream_auth(self) -> Optional[Dict[str, str]]:
        hdrs: Dict[str, str] = {}
        auth = self.headers.get("Authorization")
        xkey = self.headers.get("X-API-Key")
        if auth:
            hdrs["Authorization"] = auth
        if xkey:
            hdrs["X-API-Key"] = xkey
        return hdrs or None

    # ---- HTTP Method Dispatch ----

    def handle_local(self, method: str, path: str, query: Dict[str, List[str]]) -> bool:
        """
        Called first for every request. Returns True once a response has been sent. This one keeps websites away from a
        collector without a token; the Companion replaces it with checks of its own.
        """
        if self.state.token:
            return False
        hosts = self.headers.get_all("Host") or []
        host = host_name(hosts[0]) if len(hosts) == 1 else None
        if path.startswith("/api/") or path == "/metrics":
            origins = self.headers.get_all("Origin") or []
            allowed = is_loopback(host) and all(is_loopback_origin(o) for o in origins)
        else:
            # Whether a website may use TabbyAPI is up to TabbyAPI's own CORS settings. A name that someone pointed at
            # this computer (DNS rebinding) would get around them.
            allowed = is_loopback(host) or is_ip(host)
        if not allowed:
            self._refuse_request(403, "Only pages from this computer can use this. Start the collector with --token to allow others.")
        return not allowed

    def _handled_locally(self) -> bool:
        parsed = urllib.parse.urlsplit(self.path)
        query = urllib.parse.parse_qs(parsed.query, keep_blank_values=False)
        return self.handle_local(self.command, parsed.path, query)

    def do_OPTIONS(self) -> None:
        if self._handled_locally():
            return
        parsed = urllib.parse.urlsplit(self.path)
        if parsed.path.startswith("/api/") or parsed.path == "/metrics":
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", "2")
            self._add_api_cors(preflight=True)
            self.end_headers()
            self.wfile.write(b"OK")
            return
        self._proxy_request()

    def do_GET(self) -> None:
        self._dispatch()

    def do_POST(self) -> None:
        self._dispatch()

    def do_PUT(self) -> None:
        if self._handled_locally():
            return
        path = urllib.parse.urlsplit(self.path).path
        if path.startswith("/api/") or path == "/metrics":
            self._refuse_request(405, f"{self.command} isn't supported here", {"Allow": "GET, HEAD, POST, OPTIONS"})
            return
        self._proxy_request()

    do_PATCH = do_PUT
    do_DELETE = do_PUT

    def do_HEAD(self) -> None:
        self._dispatch()

    def _dispatch(self) -> None:
        if self._handled_locally():
            return
        parsed = urllib.parse.urlsplit(self.path)
        path = parsed.path
        if path.startswith("/api/") or path == "/metrics":
            query = urllib.parse.parse_qs(parsed.query, keep_blank_values=False)
            if not self._check_telemetry_token(query):
                return
            self._handle_telemetry_api(path, query)
            return
        self._proxy_request()

    # ---- Local Telemetry / Agent API ----

    def status_payload(self) -> Dict[str, Any]:
        return {
            "version": VERSION,
            "upstream": self.state.upstream,
            "listen": self.state.listen,
            "started_at": self.state.started_at,
            "uptime_s": round(time.monotonic() - self.state.started_mono, 2),
            "log_file": self.state.log_file,
            "gpu_log_dir": self.state.log_dir,
            "log_text": self.state.log_text,
            "gpu": self.state.gpu_reader.info(),
        }

    def _handle_telemetry_api(self, path: str, query: Dict[str, List[str]]) -> None:
        def q1(name: str, default: Optional[str] = None) -> Optional[str]:
            vals = query.get(name)
            return vals[0] if vals else default

        if path == "/api/status" and self.command in ("GET", "HEAD"):
            self._send_json(200, self.status_payload())
            return

        if path == "/api/health" and self.command in ("GET", "HEAD"):
            auth = self._extract_caller_upstream_auth()
            health = self.state.build_health(auth_headers=auth)
            self._send_json(200, health)
            return

        if path == "/api/gpu" and self.command in ("GET", "HEAD"):
            since_ms = parse_timestamp_ms(q1("since"))
            samples = self.state.load_gpu_samples(since_ms=since_ms)
            self._send_json(200, {"samples": samples})
            return

        if path == "/api/metrics/summary" and self.command in ("GET", "HEAD"):
            window_spec = q1("window")
            filters = {
                "model": q1("model"),
                "client": q1("client"),
                "run_id": q1("run_id"),
                "tag": q1("tag"),
                "status_filter": q1("status"),
            }
            now_ms = int(time.time() * 1000)
            now_iso = epoch_ms_to_iso(now_ms)
            auth = self._extract_caller_upstream_auth()
            kv = self.state.poll_kv_status(auth_headers=auth)
            if kv is None:
                with self.state.lock:
                    kv = self.state.last_kv

            if window_spec:
                win_ms = parse_duration_ms(window_spec)
                if win_ms is not None:
                    since_ms = now_ms - win_ms
                    from_iso = epoch_ms_to_iso(since_ms)
                    recs = self.state.filter_requests(
                        self.state.load_requests_since(since_ms),
                        since_ms=since_ms,
                        until_ms=now_ms,
                        **filters,
                    )
                    gpus = self.state.load_gpu_samples(since_ms=since_ms, until_ms=now_ms)
                else:
                    recs = self.state.filter_requests(self.state.load_all_requests(), **filters)
                    gpus = self.state.load_gpu_samples(since_ms=0, until_ms=now_ms)
                    from_iso = recs[0]["ts"] if recs else self.state.started_at
                summary = self.state.build_summary_block(recs, gpus, from_iso, now_iso, kv)
                self._send_json(200, summary)
                return

            # No window -> session + all_time
            all_recs = self.state.filter_requests(self.state.load_all_requests(), **filters)
            session_recs = [
                r
                for r in all_recs
                if (r.get("ts_ms") or parse_timestamp_ms(r.get("ts")) or 0) >= self.state.started_ms
            ]
            session_gpus = self.state.load_gpu_samples(since_ms=self.state.started_ms, until_ms=now_ms)
            all_gpus = self.state.load_gpu_samples(since_ms=0, until_ms=now_ms)
            all_from = all_recs[0]["ts"] if all_recs else self.state.started_at
            self._send_json(
                200,
                {
                    "session": self.state.build_summary_block(
                        session_recs, session_gpus, self.state.started_at, now_iso, kv
                    ),
                    "all_time": self.state.build_summary_block(
                        all_recs, all_gpus, all_from, now_iso, kv
                    ),
                },
            )
            return

        if path == "/api/metrics/series" and self.command in ("GET", "HEAD"):
            window_spec = q1("window", "1h") or "1h"
            step_spec = q1("step", "10s") or "10s"
            fields_raw = q1("fields")
            fields = [f.strip() for f in fields_raw.split(",") if f.strip()] if fields_raw else list(SERIES_FIELDS)
            series = self.state.build_series(
                window_spec=window_spec,
                step_spec=step_spec,
                fields=fields,
                model=q1("model"),
                client=q1("client"),
                run_id=q1("run_id"),
                tag=q1("tag"),
                status_filter=q1("status"),
            )
            self._send_json(200, series)
            return

        if path == "/api/logs" and self.command in ("GET", "HEAD"):
            try:
                limit = max(1, min(10000, int(q1("limit", "200") or "200")))
            except ValueError:
                limit = 200
            since_ms = parse_timestamp_ms(q1("since"))
            until_ms = parse_timestamp_ms(q1("until"))
            recs = self.state.filter_requests(
                self.state.load_requests_since(since_ms),
                since_ms=since_ms,
                until_ms=until_ms,
                model=q1("model"),
                client=q1("client"),
                run_id=q1("run_id"),
                tag=q1("tag"),
                status_filter=q1("status"),
            )
            recs.reverse()  # newest first
            recs = recs[:limit]
            fmt = (q1("format", "json") or "json").lower()
            if fmt == "jsonl":
                body = "\n".join(json.dumps(r, ensure_ascii=False) for r in recs)
                if body:
                    body += "\n"
                self._send_text(200, body, content_type="application/x-ndjson; charset=utf-8")
            else:
                self._send_json(200, {"requests": recs})
            return

        if path == "/api/stream" and self.command == "GET":
            self._handle_sse_stream()
            return

        if path == "/api/export.jsonl" and self.command in ("GET", "HEAD"):
            recs = self.state.load_all_requests()
            body = "\n".join(json.dumps(r, ensure_ascii=False) for r in recs)
            if body:
                body += "\n"
            self._send_text(
                200,
                body,
                content_type="application/x-ndjson; charset=utf-8",
                extra_headers={"Content-Disposition": 'attachment; filename="exl3-requests.jsonl"'},
            )
            return

        if path == "/api/export.csv" and self.command in ("GET", "HEAD"):
            recs = self.state.load_all_requests()
            buf = io.StringIO()
            writer = csv.DictWriter(buf, fieldnames=CSV_FIELDS, extrasaction="ignore")
            writer.writeheader()
            for r in recs:
                writer.writerow(r)
            self._send_text(
                200,
                buf.getvalue(),
                content_type="text/csv; charset=utf-8",
                extra_headers={"Content-Disposition": 'attachment; filename="exl3-requests.csv"'},
            )
            return

        if path == "/api/probe" and self.command == "POST":
            self._handle_probe()
            return

        if path == "/metrics" and self.command in ("GET", "HEAD"):
            prom = self.state.render_prometheus_metrics()
            self._send_text(200, prom, content_type="text/plain; version=0.0.4; charset=utf-8")
            return

        self._send_json(404, {"error": {"message": f"Not found: {path}"}})

    def initial_stream_events(self) -> List[Tuple[str, Any]]:
        """Sent as soon as a client connects, so dashboards and agents render immediately."""
        with self.state.lock:
            return [("gpu", dict(self.state.gpu_ring[-1]))] if self.state.gpu_ring else []

    def _handle_sse_stream(self) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self._add_api_cors()
        self.end_headers()
        self.close_connection = True

        q = self.state.subscribe()
        try:
            for ev_name, payload in self.initial_stream_events():
                frame = f"event: {ev_name}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n".encode("utf-8")
                self.wfile.write(frame)
                self.wfile.flush()

            while not self.state.stop_event.is_set():
                try:
                    ev_name, payload = q.get(timeout=SSE_PING_INTERVAL_S)
                    frame = f"event: {ev_name}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n".encode("utf-8")
                    self.wfile.write(frame)
                    self.wfile.flush()
                except queue.Empty:
                    ping = f": ping - {utc_now_iso()}\n\n".encode("utf-8")
                    self.wfile.write(ping)
                    self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            self.state.unsubscribe(q)

    def _handle_probe(self) -> None:
        try:
            raw = self._read_request_body(MAX_API_BODY)
        except BadRequestBody as exc:
            self._refuse_request(exc.status, str(exc))
            return
        try:
            body = json.loads(raw.decode("utf-8")) if raw else {}
        except Exception as exc:
            self._send_json(400, {"ok": False, "error": f"Invalid JSON: {exc}"})
            return
        if not isinstance(body, dict):
            self._send_json(400, {"ok": False, "error": "Body must be a JSON object"})
            return

        kind = str(body.get("kind") or "code").lower()
        if kind not in PROBE_SPECS:
            self._send_json(400, {"ok": False, "error": f"Unknown probe kind '{kind}'; expected code|prose|tool"})
            return

        max_tokens = body.get("max_tokens", 256)
        if not isinstance(max_tokens, int) or max_tokens <= 0:
            max_tokens = 256
        model_name = body.get("model")
        run_id = body.get("run_id")

        auth_hdrs = self._extract_caller_upstream_auth()
        if not auth_hdrs and self.state.upstream_key:
            auth_hdrs = {"Authorization": f"Bearer {self.state.upstream_key}"}

        if not model_name:
            m_st, m_data, _, _ = self.state.fetch_model(auth_headers=auth_hdrs)
            if m_st == 200 and isinstance(m_data, dict) and m_data.get("id"):
                model_name = m_data["id"]
            else:
                model_name = "default"

        probe_req: Dict[str, Any] = {
            "model": model_name,
            "max_tokens": max_tokens,
            "temperature": 0.0,
            "stream": True,
            "stream_options": {"include_usage": True},
            **PROBE_SPECS[kind],
        }

        # Snapshot GPU baseline before probe
        t_probe_start_ms = int(time.time() * 1000)
        pre_gpu = self.state.gpu_reader.sample()

        # Route through ourselves so the request is logged identically with client="probe"
        srv_host, srv_port = self.server.server_address[:2]
        connect_host = "127.0.0.1" if srv_host in ("0.0.0.0", "", "::") else srv_host

        t0 = time.monotonic()
        parser = StreamTelemetryParser(t0, capture_text=False)
        status_code = 0
        probe_error: Optional[str] = None
        conn: Optional[http.client.HTTPConnection] = None

        try:
            conn = http.client.HTTPConnection(connect_host, srv_port, timeout=120.0)
            req_headers: Dict[str, str] = {
                "Content-Type": "application/json",
                "User-Agent": f"exl3-probe/{VERSION}",
                "X-Client": "probe",
                "X-Tag": f"probe:{kind}",
            }
            if run_id:
                req_headers["X-Run-Id"] = str(run_id)
            if auth_hdrs:
                req_headers.update(auth_hdrs)
            conn.request("POST", "/v1/chat/completions", body=json.dumps(probe_req).encode("utf-8"), headers=req_headers)
            resp = conn.getresponse()
            status_code = resp.status
            ctype = (resp.getheader("Content-Type") or "").lower()
            if status_code != 200:
                err_raw = resp.read().decode("utf-8", errors="replace")
                try:
                    err_obj = json.loads(err_raw)
                    probe_error = (
                        err_obj.get("detail")
                        or (err_obj.get("error") or {}).get("message")
                        or err_raw[:300]
                    )
                except Exception:
                    probe_error = f"HTTP {status_code}: {err_raw[:300]}"
            elif "text/event-stream" in ctype:
                while True:
                    chunk = resp.read1(4096)
                    if not chunk:
                        break
                    parser.feed(chunk, time.monotonic())
                parser.flush(time.monotonic())
                if parser.stream_error:
                    probe_error = parser.stream_error
            else:
                raw_resp = resp.read()
                try:
                    obj = json.loads(raw_resp.decode("utf-8"))
                    parser.model = obj.get("model")
                    parser.usage = obj.get("usage")
                    parser.timings = obj.get("timings")
                    ch = (obj.get("choices") or [{}])[0]
                    parser.finish_reason = ch.get("finish_reason")
                    msg = ch.get("message") or {}
                    for i, tc in enumerate(msg.get("tool_calls") or []):
                        fn = tc.get("function") or {}
                        parser.tool_calls_assembled[i] = {
                            "name": fn.get("name"),
                            "arguments": [fn.get("arguments") or ""],
                        }
                except Exception as exc:
                    probe_error = f"Invalid upstream JSON: {exc}"
        except Exception as exc:
            probe_error = str(exc)
        finally:
            _close_quiet(conn)

        dur_ms = (time.monotonic() - t0) * 1000.0
        post_gpu = self.state.gpu_reader.sample()

        # Peak VRAM & temp observed during probe
        during_samples = self.state.load_gpu_samples(since_ms=t_probe_start_ms)
        if pre_gpu:
            during_samples.insert(0, pre_gpu)
        if post_gpu:
            during_samples.append(post_gpu)
        vram_vals = [float(s["vram_used_mib"]) for s in during_samples if is_numeric(s.get("vram_used_mib"))]
        temp_vals = [
            float(s["temp_junction_c"]) if is_numeric(s.get("temp_junction_c")) else float(s["temp_edge_c"])
            for s in during_samples
            if is_numeric(s.get("temp_junction_c")) or is_numeric(s.get("temp_edge_c"))
        ]
        vram_gib = round(max(vram_vals) / 1024.0, 3) if vram_vals else None
        peak_temp_c = round(max(temp_vals), 1) if temp_vals else None

        usage = parser.usage if isinstance(parser.usage, dict) else {}
        timings = parser.timings if isinstance(parser.timings, dict) else {}
        prompt_tokens = usage.get("prompt_tokens")
        completion_tokens = usage.get("completion_tokens")

        gen_tps, prompt_tps = _extract_tps(usage, timings, completion_tokens, dur_ms, parser.ttft_ms)

        tool_call_ok: Optional[bool] = None
        if kind == "tool":
            tool_call_ok = False
            for slot in parser.tool_calls_assembled.values():
                args_str = "".join(slot.get("arguments") or [])
                if slot.get("name"):
                    try:
                        parsed_args = json.loads(args_str) if args_str else {}
                        if isinstance(parsed_args, dict):
                            tool_call_ok = True
                            break
                    except json.JSONDecodeError:
                        pass

        ok = (status_code == 200) and (probe_error is None) and (kind != "tool" or bool(tool_call_ok))
        result = {
            "ok": ok,
            "kind": kind,
            "model": parser.model or model_name,
            "ttft_ms": parser.ttft_ms,
            "prompt_tps": prompt_tps,
            "gen_tps": gen_tps,
            "prompt_tokens": int(prompt_tokens) if is_numeric(prompt_tokens) else None,
            "completion_tokens": int(completion_tokens) if is_numeric(completion_tokens) else None,
            "vram_gib": vram_gib,
            "peak_temp_c": peak_temp_c,
            "finish_reason": parser.finish_reason,
            "tool_call_ok": tool_call_ok,
            "error": probe_error,
        }
        self._send_json(200, result)

    # ---- Transparent Reverse Proxy ----

    def _proxy_request(self) -> None:
        self._open_record: Optional[Dict[str, Any]] = None
        self._watch = None
        try:
            self._forward_request()
        except BadRequestBody as exc:
            self._refuse_request(exc.status, str(exc))
        finally:
            if self._watch is not None:
                self._watch.stop()
            # Whatever went wrong, a request that ended must not stay in flight
            rec = self._open_record
            if rec is not None and self.state.is_open(rec["req_id"]):
                self._record_bad_gateway("proxy error")

    def _client_gone(self) -> bool:
        return self._watch is not None and self._watch.gone

    def _record_bad_gateway(self, err_msg: str, status: int = 502) -> None:
        rec = self._open_record
        if rec is None:
            return
        t_start = rec.pop("t_start")
        self._open_record = None
        self.state.finish_request(
            build_completion_record(
                **rec,
                status=status,
                duration_ms=(time.monotonic() - t_start) * 1000.0,
                error=err_msg,
                log_text=self.state.log_text,
            )
        )

    def _fail_upstream(self, err_msg: str) -> None:
        """There is no answer from TabbyAPI. Tell the client, unless its hangup is the reason."""
        if self._client_gone():
            self._record_bad_gateway("client disconnected", status=499)
            self.close_connection = True
            return
        self._record_bad_gateway(err_msg)
        self._send_json(502, {"error": {"message": err_msg}})

    def _forward_request(self) -> None:
        parsed = urllib.parse.urlsplit(self.path)
        orig_path = parsed.path
        query_str = parsed.query

        # Extract /run/<run_id>/... prefix if present
        path_run_id: Optional[str] = None
        upstream_path = orig_path
        m_run = RUN_PATH_RE.match(orig_path)
        if m_run:
            path_run_id = urllib.parse.unquote(m_run.group(1))
            upstream_path = m_run.group(2)
        elif orig_path == "/upstream/metrics":
            upstream_path = "/metrics"

        upstream_target = f"{upstream_path}?{query_str}" if query_str else upstream_path

        # Attribution headers (captured then stripped before forwarding)
        hdr_client = self.headers.get("X-Client")
        hdr_run_id = self.headers.get("X-Run-Id")
        hdr_tag = self.headers.get("X-Tag")
        ua = self.headers.get("User-Agent", "")
        client = detect_client(ua, hdr_client)
        run_id = (hdr_run_id.strip() if hdr_run_id and hdr_run_id.strip() else None) or path_run_id
        tag = hdr_tag.strip() if hdr_tag and hdr_tag.strip() else None

        body_bytes = self._read_request_body()

        is_completion = (self.command == "POST") and (upstream_path in COMPLETION_PATHS)
        req_json: Dict[str, Any] = {}
        is_stream_req = False
        if is_completion and body_bytes:
            try:
                parsed_body = json.loads(body_bytes.decode("utf-8"))
                if isinstance(parsed_body, dict):
                    req_json = parsed_body
                    is_stream_req = bool(req_json.get("stream", False))
                    # Inject stream_options.include_usage=True when streaming, but only if the client left it out
                    if is_stream_req:
                        so = req_json.get("stream_options")
                        if so is None or (isinstance(so, dict) and "include_usage" not in so):
                            new_body = {**req_json, "stream_options": {**(so or {}), "include_usage": True}}
                            body_bytes = json.dumps(new_body, ensure_ascii=False).encode("utf-8")
            except Exception:
                req_json = {}

        # Build upstream headers: strip hop-by-hop + attribution headers, preserve auth headers untouched
        conn_tokens = {
            tok.strip().lower()
            for tok in (self.headers.get("Connection") or "").split(",")
            if tok.strip()
        }
        strip_set = HOP_BY_HOP_HEADERS | ATTRIBUTION_HEADERS | conn_tokens | {"host", "content-length"}
        fwd_headers: Dict[str, str] = {}
        for k, v in self.headers.items():
            kl = k.lower()
            if kl in strip_set:
                continue
            fwd_headers[k] = v
        netloc = self.state.upstream_parsed.netloc or "127.0.0.1:8096"
        fwd_headers["Host"] = netloc
        if body_bytes or self.command in ("POST", "PUT", "PATCH"):
            fwd_headers["Content-Length"] = str(len(body_bytes))

        t_start = time.monotonic()
        start_epoch_s = time.time()
        ts_iso = utc_now_iso(start_epoch_s)
        ts_ms = int(start_epoch_s * 1000)
        req_id = f"req-{uuid.uuid4().hex[:12]}"

        if is_completion:
            self._open_record = {
                "req_id": req_id,
                "ts": ts_iso,
                "ts_ms": ts_ms,
                "client": client,
                "ua": ua,
                "run_id": run_id,
                "tag": tag,
                "path": upstream_path,
                "req_body": req_json,
                "stream": is_stream_req,
                "t_start": t_start,
            }
            self.state.begin_request(req_id, ts_iso, client, req_json.get("model"), run_id, tag)

        conn: Optional[http.client.HTTPConnection] = None
        try:
            conn = make_upstream_connection(self.state.upstream_parsed, timeout=self.state.upstream_timeout)
            conn.connect()
            set_tcp_nodelay(conn.sock)
            self._watch = HangupWatch(self.connection, conn.sock)
            conn.request(self.command, upstream_target, body=body_bytes if body_bytes else None, headers=fwd_headers)
            resp = conn.getresponse()
        except Exception as exc:
            _close_quiet(conn)
            self._fail_upstream(f"upstream unreachable: {exc}")
            return

        # Determine response hop-by-hop headers to drop
        resp_conn_tokens = {
            tok.strip().lower()
            for tok in (resp.getheader("Connection") or "").split(",")
            if tok.strip()
        }
        resp_strip = HOP_BY_HOP_HEADERS | resp_conn_tokens | {"content-length"}
        resp_headers = [(k, v) for k, v in resp.getheaders() if k.lower() not in resp_strip]
        # Identify the collector, so a browser can tell it from bare TabbyAPI without probing a missing route.
        resp_headers.append(("X-EXL3-Collector", VERSION))
        if not any(k.lower() == "access-control-expose-headers" for k, _ in resp_headers):
            resp_headers.append(("Access-Control-Expose-Headers", "X-EXL3-Collector"))
        ctype = (resp.getheader("Content-Type") or "").lower()
        is_sse = "text/event-stream" in ctype

        if is_sse:
            self._stream_upstream_sse(
                conn=conn,
                resp=resp,
                resp_headers=resp_headers,
                is_completion=is_completion,
                req_id=req_id,
                ts_iso=ts_iso,
                ts_ms=ts_ms,
                t_start=t_start,
                client=client,
                ua=ua,
                run_id=run_id,
                tag=tag,
                upstream_path=upstream_path,
                req_json=req_json,
            )
            return

        # Non-streaming response
        read_error: Optional[str] = None
        try:
            resp_body = resp.read()
        except Exception as exc:
            read_error = f"upstream read failed: {exc}"
        finally:
            _close_quiet(conn)
        if read_error is not None or self._client_gone():  # without a Content-Length, a cut-off body looks complete
            self._fail_upstream(read_error or "")
            return

        dur_ms = (time.monotonic() - t_start) * 1000.0

        # Send response to client first
        client_disconnected = False
        try:
            self.send_response(resp.status, resp.reason)
            for k, v in resp_headers:
                self.send_header(k, v)
            self.send_header("Content-Length", str(len(resp_body)))
            self.end_headers()
            if self.command != "HEAD" and resp_body:
                self.wfile.write(resp_body)
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            client_disconnected = True

        if is_completion:
            self._record_non_stream_completion(
                req_id=req_id,
                ts_iso=ts_iso,
                ts_ms=ts_ms,
                client=client,
                ua=ua,
                run_id=run_id,
                tag=tag,
                upstream_path=upstream_path,
                req_json=req_json,
                is_stream_req=is_stream_req,
                status=resp.status,
                dur_ms=dur_ms,
                resp_body=resp_body,
                client_disconnected=client_disconnected,
            )

    def _stream_upstream_sse(
        self,
        *,
        conn: http.client.HTTPConnection,
        resp: http.client.HTTPResponse,
        resp_headers: List[Tuple[str, str]],
        is_completion: bool,
        req_id: str,
        ts_iso: str,
        ts_ms: int,
        t_start: float,
        client: str,
        ua: str,
        run_id: Optional[str],
        tag: Optional[str],
        upstream_path: str,
        req_json: Dict[str, Any],
    ) -> None:
        parser = StreamTelemetryParser(t_start, capture_text=self.state.log_text) if is_completion else None
        disconnected = False
        stream_exc: Optional[str] = None

        try:
            self.send_response(resp.status, resp.reason)
            for k, v in resp_headers:
                self.send_header(k, v)
            self.send_header("Connection", "close")
            self.end_headers()
            self.close_connection = True

            while True:
                chunk = resp.read1(4096)
                if not chunk:
                    break
                # Forward and flush IMMEDIATELY before parsing telemetry
                try:
                    self.wfile.write(chunk)
                    self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError, OSError):
                    disconnected = True
                    break
                if parser is not None:
                    parser.feed(chunk, time.monotonic())
            # A client may hang up as soon as it has [DONE]
            disconnected = disconnected or (self._client_gone() and not (parser and parser.done))
        except (BrokenPipeError, ConnectionResetError):
            disconnected = True
        except Exception as exc:
            disconnected = self._client_gone()
            stream_exc = str(exc)
        finally:
            _close_quiet(conn)

        if is_completion and parser is not None:
            now_mono = time.monotonic()
            parser.flush(now_mono)
            dur_ms = (now_mono - t_start) * 1000.0
            err: Optional[str] = None
            # Some clients (Hermes) hang up at the last chunk, before [DONE]: they have their answer
            if disconnected and not parser.finish_reason:
                err = "client disconnected"
            elif parser.stream_error:
                err = parser.stream_error
            elif stream_exc:
                err = stream_exc
            elif resp.status >= 400:
                err = f"HTTP {resp.status}"

            rec = build_completion_record(
                req_id=req_id,
                ts=ts_iso,
                ts_ms=ts_ms,
                client=client,
                ua=ua,
                run_id=run_id,
                tag=tag,
                path=upstream_path,
                req_body=req_json,
                stream=True,
                status=resp.status,
                duration_ms=dur_ms,
                error=err,
                resp_model=parser.model,
                finish_reason=parser.finish_reason,
                usage=parser.usage,
                timings=parser.timings,
                ttft_ms=parser.ttft_ms,
                tool_calls_count=len(parser.tool_call_indices),
                log_text=self.state.log_text,
                resp_text="".join(parser.text_parts) if self.state.log_text else None,
            )
            self.state.finish_request(rec)

    def _record_non_stream_completion(
        self,
        *,
        req_id: str,
        ts_iso: str,
        ts_ms: int,
        client: str,
        ua: str,
        run_id: Optional[str],
        tag: Optional[str],
        upstream_path: str,
        req_json: Dict[str, Any],
        is_stream_req: bool,
        status: int,
        dur_ms: float,
        resp_body: bytes,
        client_disconnected: bool,
    ) -> None:
        resp_model: Optional[str] = None
        finish_reason: Optional[str] = None
        usage: Optional[Dict[str, Any]] = None
        timings: Optional[Dict[str, Any]] = None
        tool_calls_count = 0
        resp_text: Optional[str] = None
        err: Optional[str] = "client disconnected" if client_disconnected else None

        parsed: Optional[Dict[str, Any]] = None
        try:
            obj = json.loads(resp_body.decode("utf-8"))
            if isinstance(obj, dict):
                parsed = obj
        except Exception:
            parsed = None

        if status >= 400:
            if parsed:
                if isinstance(parsed.get("detail"), str):
                    err = parsed["detail"]
                elif isinstance(parsed.get("error"), dict):
                    err = str(parsed["error"].get("message") or parsed["error"])
                elif isinstance(parsed.get("error"), str):
                    err = parsed["error"]
            if not err:
                err = resp_body.decode("utf-8", errors="replace")[:300] or f"HTTP {status}"
        elif parsed:
            resp_model = parsed.get("model")
            usage = parsed.get("usage")
            timings = parsed.get("timings")
            choices = parsed.get("choices")
            if isinstance(choices, list) and choices and isinstance(choices[0], dict):
                ch = choices[0]
                finish_reason = ch.get("finish_reason")
                msg = ch.get("message")
                if isinstance(msg, dict):
                    tcs = msg.get("tool_calls")
                    if isinstance(tcs, list):
                        tool_calls_count = len(tcs)
                    if self.state.log_text and isinstance(msg.get("content"), str):
                        resp_text = msg["content"]
                elif self.state.log_text and isinstance(ch.get("text"), str):
                    resp_text = ch["text"]

        rec = build_completion_record(
            req_id=req_id,
            ts=ts_iso,
            ts_ms=ts_ms,
            client=client,
            ua=ua,
            run_id=run_id,
            tag=tag,
            path=upstream_path,
            req_body=req_json,
            stream=is_stream_req,
            status=status,
            duration_ms=dur_ms,
            error=err,
            resp_model=resp_model,
            finish_reason=finish_reason,
            usage=usage,
            timings=timings,
            tool_calls_count=tool_calls_count,
            log_text=self.state.log_text,
            resp_text=resp_text,
        )
        self.state.finish_request(rec)


class ThreadingTelemetryServer(http.server.ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def make_server(
    state: TelemetryState, handler: type[TelemetryProxyHandler] = TelemetryProxyHandler
) -> ThreadingTelemetryServer:
    host, port = parse_host_port(state.listen)
    handler_cls = type("BoundTelemetryProxyHandler", (handler,), {"state": state})
    return ThreadingTelemetryServer((host, port), handler_cls)


# ---------------------------------------------------------------------------
# Client CLI Helpers (status, health, summary, logs, series, probe, export, run)
# ---------------------------------------------------------------------------


def _collector_request(
    base_url: str,
    method: str,
    path: str,
    token: Optional[str] = None,
    api_key: Optional[str] = None,
    body: Optional[Dict[str, Any]] = None,
    timeout: float = 120.0,
) -> Tuple[int, bytes, str]:
    parsed = urllib.parse.urlparse(base_url.rstrip("/"))
    conn = make_upstream_connection(parsed, timeout=timeout)
    headers: Dict[str, str] = {"Accept": "*/*"}
    if token:
        headers["X-Telemetry-Token"] = token
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    payload: Optional[bytes] = None
    if body is not None:
        payload = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
        headers["Content-Length"] = str(len(payload))
    try:
        conn.request(method, path, body=payload, headers=headers)
        resp = conn.getresponse()
        raw = resp.read()
        ctype = resp.getheader("Content-Type") or ""
        return resp.status, raw, ctype
    finally:
        _close_quiet(conn)


def _cli_query_json(
    args: argparse.Namespace,
    method: str,
    path: str,
    body: Optional[Dict[str, Any]] = None,
) -> int:
    token = getattr(args, "token", None) or os.environ.get("EXL3_TELEMETRY_TOKEN")
    api_key = getattr(args, "api_key", None) or os.environ.get("TABBY_API_KEY")
    try:
        status, raw, _ = _collector_request(
            args.url, method, path, token=token, api_key=api_key, body=body
        )
    except Exception as exc:
        err_obj = {"ok": False, "error": f"collector unreachable: {exc}"}
        print(json.dumps(err_obj), file=sys.stderr)
        return 1

    try:
        data = json.loads(raw.decode("utf-8"))
    except Exception:
        text = raw.decode("utf-8", errors="replace")
        if status >= 400:
            print(text, file=sys.stderr)
            return 1
        print(text)
        return 0

    print(json.dumps(data, indent=2, ensure_ascii=False))
    if status >= 400:
        return 1
    if isinstance(data, dict) and data.get("ok") is False:
        return 1
    return 0


def _cli_export(args: argparse.Namespace) -> int:
    token = getattr(args, "token", None) or os.environ.get("EXL3_TELEMETRY_TOKEN")
    fmt = args.format.lower()
    path = "/api/export.csv" if fmt == "csv" else "/api/export.jsonl"
    try:
        status, raw, _ = _collector_request(args.url, "GET", path, token=token)
    except Exception as exc:
        print(json.dumps({"ok": False, "error": f"collector unreachable: {exc}"}), file=sys.stderr)
        return 1
    if status >= 400:
        print(raw.decode("utf-8", errors="replace"), file=sys.stderr)
        return 1
    if args.output:
        with open(args.output, "wb") as f:
            f.write(raw)
    else:
        sys.stdout.buffer.write(raw)
        sys.stdout.buffer.flush()
    return 0


def _cli_run(args: argparse.Namespace) -> int:
    cmd = list(args.command)
    if cmd and cmd[0] == "--":
        cmd = cmd[1:]
    if not cmd:
        print(json.dumps({"ok": False, "error": "No command provided after --"}), file=sys.stderr)
        return 2

    run_id = args.run_id or f"run-{dt.datetime.now(dt.timezone.utc).strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}"
    base_url = args.url.rstrip("/")
    run_base = f"{base_url}/run/{urllib.parse.quote(run_id, safe='')}/v1"

    env = os.environ.copy()
    env["OPENAI_BASE_URL"] = run_base
    env["OPENAI_API_BASE"] = run_base
    env["EXL3_RUN_ID"] = run_id

    # Route child stdout to stderr so `tabby_telemetry.py run -- ...` prints pure JSON on stdout
    proc = subprocess.run(cmd, env=env, stdout=sys.stderr, stderr=sys.stderr)

    token = getattr(args, "token", None) or os.environ.get("EXL3_TELEMETRY_TOKEN")
    api_key = getattr(args, "api_key", None) or os.environ.get("TABBY_API_KEY")
    qs = urllib.parse.urlencode({"window": "all", "run_id": run_id})
    try:
        status, raw, _ = _collector_request(
            base_url, "GET", f"/api/metrics/summary?{qs}", token=token, api_key=api_key
        )
    except Exception as exc:
        print(
            json.dumps({"ok": False, "run_id": run_id, "command_exit_code": proc.returncode, "error": f"collector unreachable: {exc}"}),
            file=sys.stderr,
        )
        return 1

    try:
        summary = json.loads(raw.decode("utf-8"))
    except Exception as exc:
        print(json.dumps({"ok": False, "run_id": run_id, "error": f"invalid summary JSON: {exc}"}), file=sys.stderr)
        return 1

    if isinstance(summary, dict):
        summary["run_id"] = run_id
        summary["command_exit_code"] = proc.returncode
        summary["ok"] = (status < 400) and (proc.returncode == 0)

    print(json.dumps(summary, indent=2, ensure_ascii=False))
    if status >= 400:
        return 1
    return proc.returncode


# ---------------------------------------------------------------------------
# Argument Parsing & Main Entrypoint
# ---------------------------------------------------------------------------


SUBCOMMANDS = frozenset({"serve", "status", "health", "summary", "logs", "series", "probe", "export", "run"})


def _add_serve_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--listen", default=DEFAULT_LISTEN, help=f"Bind host:port (default: {DEFAULT_LISTEN})")
    p.add_argument("--upstream", default=DEFAULT_UPSTREAM, help=f"Upstream TabbyAPI URL (default: {DEFAULT_UPSTREAM})")
    p.add_argument("--log-dir", default=DEFAULT_LOG_DIR, help=f"Log directory (default: {DEFAULT_LOG_DIR})")
    p.add_argument("--log-text", action="store_true", help="Log truncated prompt/response text (<=2000 chars)")
    p.add_argument("--gpu-interval", type=float, default=DEFAULT_GPU_INTERVAL, help="GPU sample interval in seconds (default: 1.0)")
    p.add_argument("--token", default=None, help="Token required on /api/* and /metrics (?token= or X-Telemetry-Token; or env EXL3_TELEMETRY_TOKEN). Needed to listen on other addresses than 127.0.0.1")
    p.add_argument("--upstream-key", default=None, help="Optional upstream TabbyAPI API key (or env TABBY_API_KEY)")
    p.add_argument(
        "--upstream-timeout",
        type=float,
        default=UPSTREAM_TIMEOUT_S,
        help=f"Seconds without data from TabbyAPI before a request fails (default: {UPSTREAM_TIMEOUT_S:.0f})",
    )


def _add_client_common_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--url", default=f"http://{DEFAULT_LISTEN}", help=f"Collector URL (default: http://{DEFAULT_LISTEN})")
    p.add_argument("--token", default=None, help="Telemetry token (or env EXL3_TELEMETRY_TOKEN)")
    p.add_argument("--api-key", default=None, help="Upstream TabbyAPI API key (or env TABBY_API_KEY)")
    p.add_argument("--json", action="store_true", dest="as_json", help="Print JSON output (default)")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="tabby_telemetry.py",
        description="Local telemetry proxy, AMD RDNA4 GPU collector, and agent CLI for TabbyAPI.",
    )
    sub = parser.add_subparsers(dest="subcommand")

    p_serve = sub.add_parser("serve", help="Run the telemetry proxy and collector server (default)")
    _add_serve_args(p_serve)

    p_status = sub.add_parser("status", help="Query GET /api/status")
    _add_client_common_args(p_status)

    p_health = sub.add_parser("health", help="Query GET /api/health")
    _add_client_common_args(p_health)

    p_summary = sub.add_parser("summary", help="Query GET /api/metrics/summary")
    _add_client_common_args(p_summary)
    p_summary.add_argument("--window", default=None, help="Time window (e.g. 15m, 1h, 24h, all)")
    p_summary.add_argument("--run-id", default=None, help="Filter by run_id")
    p_summary.add_argument("--client", default=None, help="Filter by client")
    p_summary.add_argument("--model", default=None, help="Filter by model")
    p_summary.add_argument("--tag", default=None, help="Filter by tag")

    p_logs = sub.add_parser("logs", help="Query GET /api/logs")
    _add_client_common_args(p_logs)
    p_logs.add_argument("--limit", type=int, default=200, help="Max records to return")
    p_logs.add_argument("--since", default=None, help="Start timestamp (ISO or epoch ms)")
    p_logs.add_argument("--until", default=None, help="End timestamp (ISO or epoch ms)")
    p_logs.add_argument("--run-id", default=None, help="Filter by run_id")
    p_logs.add_argument("--client", default=None, help="Filter by client")
    p_logs.add_argument("--model", default=None, help="Filter by model")
    p_logs.add_argument("--tag", default=None, help="Filter by tag")
    p_logs.add_argument("--status", choices=["ok", "error"], default=None, help="Filter by status")

    p_series = sub.add_parser("series", help="Query GET /api/metrics/series")
    _add_client_common_args(p_series)
    p_series.add_argument("--window", default="1h", help="Window duration (default: 1h)")
    p_series.add_argument("--step", default="10s", help="Bucket step (default: 10s)")
    p_series.add_argument("--fields", default=None, help="Comma-separated field names")
    p_series.add_argument("--run-id", default=None, help="Filter by run_id")
    p_series.add_argument("--client", default=None, help="Filter by client")
    p_series.add_argument("--model", default=None, help="Filter by model")

    p_probe = sub.add_parser("probe", help="Trigger POST /api/probe")
    _add_client_common_args(p_probe)
    p_probe.add_argument("--kind", choices=["code", "prose", "tool"], default="code", help="Probe kind")
    p_probe.add_argument("--max-tokens", type=int, default=256, help="Max output tokens")
    p_probe.add_argument("--model", default=None, help="Model ID override")
    p_probe.add_argument("--run-id", default=None, help="Optional run_id attribution")

    p_export = sub.add_parser("export", help="Download full request log (csv or jsonl)")
    p_export.add_argument("--url", default=f"http://{DEFAULT_LISTEN}", help=f"Collector URL (default: http://{DEFAULT_LISTEN})")
    p_export.add_argument("--token", default=None, help="Telemetry token (or env EXL3_TELEMETRY_TOKEN)")
    p_export.add_argument("--format", choices=["csv", "jsonl"], default="jsonl", help="Export format")
    p_export.add_argument("-o", "--output", default=None, help="Write to file instead of stdout")

    p_run = sub.add_parser("run", help="Run a command with OPENAI_BASE_URL routed through /run/<id>/v1 and print summary")
    p_run.add_argument("--url", default=f"http://{DEFAULT_LISTEN}", help=f"Collector URL (default: http://{DEFAULT_LISTEN})")
    p_run.add_argument("--token", default=None, help="Telemetry token (or env EXL3_TELEMETRY_TOKEN)")
    p_run.add_argument("--api-key", default=None, help="Upstream TabbyAPI API key (or env TABBY_API_KEY)")
    p_run.add_argument("--run-id", default=None, help="Custom run ID (auto-generated if omitted)")
    p_run.add_argument("command", nargs=argparse.REMAINDER, help="Command to run (preceded by --)")

    return parser


def run_server(args: argparse.Namespace) -> int:
    token = args.token or os.environ.get("EXL3_TELEMETRY_TOKEN")
    if not token and not is_loopback(parse_host_port(args.listen)[0]):
        print(
            f"tabby_telemetry.py: --listen {args.listen} lets other computers in, so it needs --token (or EXL3_TELEMETRY_TOKEN)",
            file=sys.stderr,
        )
        return 2
    state = TelemetryState(
        listen=args.listen,
        upstream=args.upstream,
        log_dir=args.log_dir,
        log_text=args.log_text,
        gpu_interval=args.gpu_interval,
        token=token,
        upstream_key=args.upstream_key,
        upstream_timeout=args.upstream_timeout,
    )
    srv = make_server(state)
    actual_host, actual_port = srv.server_address[:2]
    state.listen = f"{actual_host}:{actual_port}"
    state.start()
    gpu_info = state.gpu_reader.info()
    gpu_desc = (
        f"{gpu_info['card']} ({gpu_info['vram_total_mib']} MiB)"
        if gpu_info.get("available")
        else f"unavailable ({gpu_info.get('reason')})"
    )
    print(
        f"[tabby_telemetry] listening on http://{actual_host}:{actual_port} -> {state.upstream} "
        f"(log_dir={state.log_dir}, log_text={'on' if state.log_text else 'off'}, "
        f"token={'on' if state.token else 'off'}, gpu={gpu_desc})",
        flush=True,
    )
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        state.stop()
        srv.server_close()
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    # Default to `serve` when no subcommand is provided (e.g. `--listen ...` or no args)
    if not raw_argv or (raw_argv[0] not in SUBCOMMANDS and raw_argv[0] not in ("-h", "--help")):
        raw_argv = ["serve"] + raw_argv

    # For `run ... -- <cmd...>`, split on the first `--` before argparse so wrapped
    # command flags (like `-h` or `--url`) are never intercepted by our parser.
    run_cmd_override: Optional[List[str]] = None
    if raw_argv and raw_argv[0] == "run" and "--" in raw_argv:
        sep = raw_argv.index("--")
        run_cmd_override = raw_argv[sep + 1 :]
        raw_argv = raw_argv[:sep]

    parser = build_parser()
    args = parser.parse_args(raw_argv)
    if run_cmd_override is not None:
        args.command = run_cmd_override

    if args.subcommand == "serve":
        return run_server(args)
    if args.subcommand == "status":
        return _cli_query_json(args, "GET", "/api/status")
    if args.subcommand == "health":
        return _cli_query_json(args, "GET", "/api/health")
    if args.subcommand == "summary":
        params = {
            k: v
            for k, v in (
                ("window", args.window),
                ("run_id", args.run_id),
                ("client", args.client),
                ("model", args.model),
                ("tag", args.tag),
            )
            if v is not None
        }
        qs = f"?{urllib.parse.urlencode(params)}" if params else ""
        return _cli_query_json(args, "GET", f"/api/metrics/summary{qs}")
    if args.subcommand == "logs":
        params = {
            k: v
            for k, v in (
                ("limit", str(args.limit)),
                ("since", args.since),
                ("until", args.until),
                ("run_id", args.run_id),
                ("client", args.client),
                ("model", args.model),
                ("tag", args.tag),
                ("status", args.status),
            )
            if v is not None
        }
        qs = f"?{urllib.parse.urlencode(params)}" if params else ""
        return _cli_query_json(args, "GET", f"/api/logs{qs}")
    if args.subcommand == "series":
        params = {
            k: v
            for k, v in (
                ("window", args.window),
                ("step", args.step),
                ("fields", args.fields),
                ("run_id", args.run_id),
                ("client", args.client),
                ("model", args.model),
            )
            if v is not None
        }
        qs = f"?{urllib.parse.urlencode(params)}" if params else ""
        return _cli_query_json(args, "GET", f"/api/metrics/series{qs}")
    if args.subcommand == "probe":
        body: Dict[str, Any] = {"kind": args.kind, "max_tokens": args.max_tokens}
        if args.model:
            body["model"] = args.model
        if args.run_id:
            body["run_id"] = args.run_id
        return _cli_query_json(args, "POST", "/api/probe", body=body)
    if args.subcommand == "export":
        return _cli_export(args)
    if args.subcommand == "run":
        return _cli_run(args)

    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
