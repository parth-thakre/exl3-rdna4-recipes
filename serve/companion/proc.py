"""Running commands: a clean environment, timeouts, and output with secrets removed."""

from __future__ import annotations

import os
import re
import select
import signal
import subprocess
import time
from typing import Callable, Iterable, Mapping, Sequence

KEEP_ENV = (
    "HOME", "PATH", "USER", "DBUS_SESSION_BUS_ADDRESS",
    "DOCKER_HOST", "DOCKER_CONTEXT", "DOCKER_CONFIG", "CONTAINER_HOST",  # which Docker or Podman to use
)
PROXY_ENV = ("HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY")  # in either case; programs differ in which they read
THIS_COMPUTER = ("127.0.0.1", "localhost", "::1")


def clean_env(extra: Mapping[str, str] | None = None) -> dict[str, str]:
    """
    Only what containers need. container/run.sh passes every EXL3_* variable into the model's container, and an
    AppImage's LD_LIBRARY_PATH or PYTHONHOME breaks Podman.
    """
    env = {k: v for k, v in os.environ.items() if k in KEEP_ENV or k.upper() in PROXY_ENV or k.startswith("XDG_")}
    env.setdefault("PATH", "/usr/local/bin:/usr/bin:/bin")
    if any(k.upper() in PROXY_ENV for k in env):
        # The model and the apps are on this computer, where a proxy can't reach them
        direct = [h.strip() for h in (env.get("no_proxy") or env.get("NO_PROXY") or "").split(",") if h.strip()]
        env["no_proxy"] = env["NO_PROXY"] = ",".join([*direct, *(h for h in THIS_COMPUTER if h not in direct)])
    env.update(extra or {})
    return env


def run(argv: Sequence[str], timeout: float = 10.0, env: Mapping[str, str] | None = None) -> tuple[int, str, str]:
    """Exit code, stdout and stderr. 127 if the command is missing, 124 if it timed out."""
    try:
        p = subprocess.run(
            list(argv), env=clean_env(env), stdin=subprocess.DEVNULL, capture_output=True, text=True,
            errors="replace", timeout=timeout, start_new_session=True,
        )
        return p.returncode, p.stdout, p.stderr
    except subprocess.TimeoutExpired:
        return 124, "", f"timed out after {timeout:.0f} s"
    except OSError as exc:
        return 127, "", str(exc)


def stream(
    argv: Sequence[str], timeout: float, on_line: Callable[[str], None] = lambda line: None,
    check: Callable[[], None] = lambda: None, env: Mapping[str, str] | None = None,
) -> tuple[int, str]:
    """
    For commands that take a while: each line goes to on_line as it comes, and check() may raise to stop the command.
    Returns the exit code (as run() does) and the end of the output, which is kept after a timeout too.
    """
    try:
        proc = subprocess.Popen(
            list(argv), env=clean_env(env), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            start_new_session=True,
        )
    except OSError as exc:
        return 127, str(exc)
    assert proc.stdout is not None
    fd = proc.stdout.fileno()
    lines: list[str] = []
    pending = b""

    def handle(raw: bytes) -> None:
        line = raw.decode("utf-8", "replace").rstrip()
        if line:
            lines.append(line)
            del lines[:-200]
            on_line(line)

    deadline = time.monotonic() + timeout
    code: int | None = None
    try:
        while True:
            check()
            exited = proc.poll() is not None
            if select.select([fd], [], [], 0.2)[0]:
                chunk = os.read(fd, 65536)
                if not chunk:
                    break
                *whole, pending = re.split(rb"[\r\n]+", pending + chunk)
                pending = pending[-8192:]
                for raw in whole:
                    handle(raw)
            elif exited:
                break  # a daemon it started may hold the pipe open for good
            if time.monotonic() > deadline:
                code = 124
                break
        handle(pending)
        if code is None:
            code = proc.wait(timeout=max(1.0, deadline - time.monotonic()))
    except subprocess.TimeoutExpired:
        code = 124
    finally:
        if proc.poll() is None:
            _kill_group(proc)
        proc.stdout.close()
    return code, "\n".join(lines)


def _kill_group(proc: subprocess.Popen[bytes]) -> None:
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(proc.pid, sig)
            proc.wait(timeout=5)
            return
        except ProcessLookupError:
            return
        except subprocess.TimeoutExpired:
            continue


# The same rules as redact() in triage.sh
_RULES: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"sha256:([0-9a-fA-F]{12})[0-9a-fA-F]{52}"), r"sha256:\1"),
    (re.compile(r"[0-9a-fA-F]{32,}"), "<redacted>"),
    (re.compile(r"(hf_|sk-|sk_|ghp_|gho_|ghs_|github_pat_|xox[abp]-|glpat-|AKIA)[A-Za-z0-9_-]{8,}"), "<redacted>"),
    (re.compile(r"(Bearer)\s+[^\s\"]+", re.I), r"\1 <redacted>"),
    (
        re.compile(
            r"(\"?[A-Za-z_]*(?:api[_-]?key|token|secret|password|passwd)[A-Za-z_]*\"?\s*[:=]\s*)(\"[^\"]*\"|[^\s,}]+)", re.I
        ),
        r"\1<redacted>",
    ),
)
_ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07]*\x07")


def redact(text: str, secrets: Iterable[str] = ()) -> str:
    text = _ANSI.sub("", text)
    for value in secrets:
        if len(value) >= 8:
            text = text.replace(value, "<redacted>")
    for pattern, replacement in _RULES:
        text = pattern.sub(replacement, text)
    return text
