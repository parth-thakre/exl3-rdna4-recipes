"""Shared stdlib-only helpers for local HTTP, SSE, and subprocess test suites."""

from __future__ import annotations

import contextlib
import http.client
import http.server
import json
import re
import socket
import subprocess
import threading
import time
from typing import Any, Dict, Iterator, List, Mapping, Optional, Sequence, Tuple


def find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def http_req(
    port: int,
    method: str,
    path: str,
    headers: Optional[Mapping[str, str]] = None,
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


def wait_ready(
    port: int,
    path: str = "/health",
    headers: Optional[Mapping[str, str]] = None,
    timeout: float = 6.0,
) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            st, _, _ = http_req(port, "GET", path, headers=headers, timeout=1.0)
            if st == 200:
                return
        except OSError:
            time.sleep(0.05)
    raise RuntimeError(f"Server on 127.0.0.1:{port}{path} did not become ready within {timeout}s")


def parse_sse_data_frames(raw: bytes, errors: str = "strict") -> List[str]:
    text = raw.decode("utf-8", errors=errors)
    out: List[str] = []
    for block in re.split(r"\r?\n\r?\n", text):
        block = block.strip()
        if not block:
            continue
        data_lines = [line[5:].lstrip(" ") for line in block.splitlines() if line.startswith("data:")]
        if data_lines:
            out.append("\n".join(data_lines))
    return out


def stop_proc(proc: subprocess.Popen[Any]) -> None:
    proc.terminate()
    try:
        proc.wait(timeout=3)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()


@contextlib.contextmanager
def running_proc(
    argv: Sequence[str],
    *,
    env: Optional[Mapping[str, str]] = None,
    ready_port: Optional[int] = None,
    ready_path: str = "/health",
    ready_headers: Optional[Mapping[str, str]] = None,
    ready_timeout: float = 6.0,
) -> Iterator[subprocess.Popen[str]]:
    proc = subprocess.Popen(
        list(argv),
        env=dict(env) if env is not None else None,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        if ready_port is not None:
            wait_ready(ready_port, ready_path, headers=ready_headers, timeout=ready_timeout)
        yield proc
    finally:
        stop_proc(proc)


@contextlib.contextmanager
def serve_http(
    handler_cls: type[http.server.BaseHTTPRequestHandler],
    *,
    threaded: bool = False,
) -> Iterator[int]:
    cls = http.server.ThreadingHTTPServer if threaded else http.server.HTTPServer
    srv = cls(("127.0.0.1", 0), handler_cls)
    if threaded:
        srv.daemon_threads = True  # type: ignore[attr-defined]
    threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
    try:
        yield srv.server_address[1]
    finally:
        srv.shutdown()
        srv.server_close()
