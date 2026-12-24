"""What the app adapters share: commands in a job, installers, containers, ports, and backups of the user's settings."""

from __future__ import annotations

import hashlib
import http.client
import json
import os
import re
import shlex
import shutil
import socket
import tempfile
import time
import urllib.request
from pathlib import Path
from typing import TYPE_CHECKING, Any, Iterator, Mapping, Sequence
from urllib.parse import urlsplit

import tabby_telemetry

from .. import LABEL, ApiError
from ..jobs import Job, JobFailed
from ..models import PROGRESS_BAR
from ..proc import redact, run, stream
from ..state import write_private

if TYPE_CHECKING:
    from ..apps import Apps

API_KEY = "exl3-local"  # TabbyAPI in the container has no key; clients just refuse an empty one
MASK = "••••••••"
INSTALL_TIMEOUT_S = 3600.0
QUIET_S = 180.0
MAX_INSTALLER = 5_000_000
PORT_TRIES = 20
POLL_S = 1.0
KEEP_BACKUPS = 5
# First on an installer's PATH. sudo without a password would change the system without anyone having been asked.
NO_ADMIN = """\
#!/bin/sh
echo "${0##*/}: a password is required (EXL3 Companion doesn't give installers administrator rights)" >&2
exit 1
"""

Change = dict[str, Any]


def change(target: str, key: str, before: Any, after: Any) -> Change:
    return {"target": target, "key": key, "from": before, "to": after}


# ---- Network ----


def port_free(port: int) -> bool:
    """Whether nothing listens on this port, on any address."""
    with socket.socket() as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind(("0.0.0.0", port))
            return True
        except OSError:
            return False


def next_port(first: int, taken: Sequence[int] = ()) -> int:
    for port in range(first, first + PORT_TRIES):
        if port not in taken and port_free(port):
            return port
    raise JobFailed(f"Ports {first} to {first + PORT_TRIES - 1} are all in use", "port_in_use")


def app_url(value: Any) -> str:
    """The address of an app of the user's own, checked, and without a slash at the end. Errors never repeat it."""
    bad = ApiError("bad_request", "Enter the app's address, such as http://127.0.0.1:3000")
    try:
        parts = urlsplit(value.strip())
        parts.port  # raises if it isn't a number up to 65535
    except (AttributeError, ValueError):
        raise bad from None
    if "@" in parts.netloc:
        raise ApiError("bad_request", "Leave the user name and password out of the address")
    if parts.scheme not in ("http", "https"):
        raise ApiError("bad_request", "The address must start with http:// or https://")
    if not re.fullmatch(r"([a-z0-9._-]+|\[[0-9a-f:.]+\])(:[0-9]*)?", parts.netloc.lower()):
        raise bad
    if parts.query or parts.fragment or not re.fullmatch(r"[A-Za-z0-9._~%/-]*", parts.path):
        raise ApiError("bad_request", "Use the address without anything after ? or #")
    return f"{parts.scheme}://{parts.netloc.lower().rstrip(':')}{parts.path.rstrip('/')}"


def http_json(
    method: str, url: str, body: Any = None, token: str | None = None, timeout: float = 15.0,
    accept: str = "application/json", read: bool = True,
) -> tuple[int | None, Any]:
    """
    A request to an app, never through a proxy, and never redirected: that could send the token elsewhere. The status is
    None if nothing answered. read=False: only the status, for an answer that may be a stream.
    """
    parts = urlsplit(url)
    headers = {"Accept": accept}
    if body is not None:
        headers["Content-Type"] = "application/json"
    if token:
        headers["Authorization"] = f"Bearer {token}"
    kind = http.client.HTTPSConnection if parts.scheme == "https" else http.client.HTTPConnection
    conn = kind(parts.hostname or "", parts.port, timeout=timeout)
    try:
        path = parts.path + (f"?{parts.query}" if parts.query else "")
        conn.request(method, path, None if body is None else json.dumps(body), headers)
        r = conn.getresponse()
        if not read:
            return r.status, None
        raw = r.read()
        try:
            return r.status, json.loads(raw)
        except ValueError:
            return r.status, None
    except (OSError, http.client.HTTPException, UnicodeError):  # the last for a host name that can't be one
        return None, None
    finally:
        conn.close()


class HttpsRedirects(urllib.request.HTTPRedirectHandler):
    """Refuses an insecure redirect before anything is sent there."""

    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> Any:
        if urlsplit(newurl).scheme != "https":
            raise OSError("the download was redirected to an insecure address")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def download(url: str) -> bytes:
    if urlsplit(url).scheme != "https":
        raise OSError("the address isn't secure")
    opener = urllib.request.build_opener(HttpsRedirects)
    with opener.open(urllib.request.Request(url, headers={"User-Agent": "EXL3-Companion"}), timeout=60) as r:
        return r.read(MAX_INSTALLER + 1)


# ---- Files ----


def file_hash(path: Path) -> str | None:
    """None if there is no such file."""
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except FileNotFoundError:
        return None


class Adapter:
    id: str
    name: str
    description: str
    product: str  # what the user's own copy is called
    connect_fields: tuple[str, ...] = ()  # what connect takes

    def __init__(self, apps: Apps) -> None:
        self.apps, self.store, self.models, self.home = apps, apps.store, apps.models, apps.home

    # ---- Our record in companion.json ----

    @property
    def rec(self) -> dict[str, Any]:
        return self.store.app(self.id)

    def save(self, **values: Any) -> None:
        self.store.update_app(self.id, **values)

    @property
    def external_url(self) -> str | None:
        """Where the user's own copy is, if they connected it. We use it, and never start, stop or replace it."""
        return self.rec.get("external_url")

    def keep_secret(self, name: str, value: str | None) -> None:
        """Store a secret that the user gave us, or with None forget it."""
        with self.store._lock:
            data = self.store._read_json("secrets.json")
            new = {k: v for k, v in {**data, name: value}.items() if v is not None}
            if new != data:
                write_private(self.store.root / "secrets.json", json.dumps(new, indent=2) + "\n")

    # ---- What GET /api/apps shows ----

    def entry(self) -> dict[str, Any]:
        raise NotImplementedError

    def row(self, state: str, **values: Any) -> dict[str, Any]:
        return {
            "id": self.id, "name": self.name, "description": self.description, "state": state, "owned": False,
            "connected": False, "url": None,  # connected: the user's own copy, by its address
            "wired": {"model": False, "executor": False, "search": "off"},
            "share": "off", "share_url": None, "actions": [], "notice": None, **values,
        }

    # ---- Actions. check_* runs in the request and may refuse; the rest runs in a job ----

    def check(self, action: str) -> None:
        if action not in self.entry()["actions"]:
            raise ApiError("conflict", f"{self.name} can't do that right now")

    def install(self, job: Job) -> dict[str, Any] | None:
        raise NotImplementedError

    def start(self, job: Job) -> dict[str, Any] | None:
        raise NotImplementedError

    def stop(self, job: Job) -> None:
        raise NotImplementedError

    def plan_connect(self, body: dict[str, Any]) -> dict[str, str]:
        """What connect needs from the body, checked. Errors never repeat it: it may hold a password."""
        unknown = sorted(set(body) - {"confirm", *self.connect_fields})
        if unknown:
            raise ApiError("bad_request", f"To connect, {self.product} takes only {', '.join(self.connect_fields)}")
        want = {k: body.get(k) or "" for k in self.connect_fields if k != "url"}
        if not all(isinstance(v, str) for v in want.values()):
            raise ApiError("bad_request", "The sign-in must be text")
        key = want["api_key"] = want.get("api_key", "").strip()
        if not re.fullmatch(r"[\x21-\x7e]*", key):  # it goes in a header
            raise ApiError("bad_request", "The API key has a space or another character that can't be part of one")
        return {**want, "url": app_url(body.get("url"))}

    def connect(self, job: Job, want: dict[str, str]) -> None:
        """Use the user's own copy at want["url"], once it is known to work."""
        raise NotImplementedError

    def disconnect(self, job: Job) -> None:
        """Forget the user's own copy. Changes nothing in it."""
        raise NotImplementedError

    def no_answer(self, url: str, code: int | None) -> JobFailed:
        """For an address that doesn't answer as the app would."""
        if code is None:
            return JobFailed(f"Nothing answered at {url}. Check the address, and that {self.product} is running.", "not_answering")
        if 300 <= code < 400:
            return JobFailed(f"{url} redirects to another address. Connect to that one instead.", "not_answering")
        return JobFailed(f"{url} didn't answer as {self.product} does (HTTP {code}). Check the address.", "not_answering")

    def plan(self, body: dict[str, Any]) -> tuple[dict[str, Any], list[Change]]:
        """The settings the body asks for, and what would change. Writes nothing."""
        raise ApiError("bad_request", f"{self.name} has no settings to change here")

    def configure(self, job: Job, want: dict[str, Any]) -> dict[str, Any] | None:
        raise NotImplementedError

    def questions(self, want: dict[str, Any]) -> list[tuple[str, str, str]]:
        return []

    def install_questions(self) -> list[tuple[str, str, str]]:
        return []

    @staticmethod
    def ask_installer(url: str, changes: str) -> list[tuple[str, str, str]]:
        return [(
            "remote_installer",
            f"This downloads {url} and runs it as you. {changes} If it needs administrator rights, it stops and you get the "
            "command to run yourself.", "Download and run",
        )]

    backs_up = False

    # ---- Commands ----

    @property
    def tool_env(self) -> dict[str, str]:
        """Installers put commands in these folders, which may be missing from a desktop session's PATH."""
        folders = [str(self.home / d) for d in (".local/bin", ".npm-global/bin", ".openclaw/bin")]
        return {"HOME": str(self.home), "PATH": os.pathsep.join([*folders, os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin")])}

    def find(self, command: str) -> str | None:
        return shutil.which(command, path=self.tool_env["PATH"])

    def ask(self, argv: Sequence[str], timeout: float = 30.0) -> tuple[int, str, str]:
        return run(argv, timeout, self.tool_env)

    def execute(self, job: Job, argv: Sequence[str], timeout: float = 120.0, env: Mapping[str, str] = {}) -> tuple[int, str]:
        """Run a command, with its output in the job's log."""

        def log(line: str) -> None:
            if not PROGRESS_BAR.search(line):
                job.log(line)

        return stream(argv, timeout, log, job.check_cancelled, {**self.tool_env, **env})

    def must(self, job: Job, argv: Sequence[str], failure: str, timeout: float = 120.0, env: Mapping[str, str] = {}) -> str:
        code, out = self.execute(job, argv, timeout, env)
        if code:
            raise JobFailed(f"{failure}: {self.reason(out) or f'exit code {code}'}", "command_failed")
        return out

    def reason(self, output: str) -> str:
        """The line of a command's output most likely to say what went wrong."""
        lines = [line.strip() for line in output.splitlines() if line.strip()]
        lines = [line for line in lines if not re.search(r"\bretrying\b", line, re.I)] or lines  # it did go on after that
        best = [line for line in lines if re.search(r"error|fail|denied|invalid|not |✗", line, re.I)]
        return redact((best or lines or [""])[-1], [*self.store.secret_values(), *self.apps.executor.secrets()])[:300]

    def run_installer(self, job: Job, url: str, shell: str, args: Sequence[str]) -> None:
        """
        Download the whole script, check it, and only then run it. It can't ask questions, or for a password, and what it
        looks up as sudo always refuses.
        """
        job.update(phase="downloading", message=f"Downloading the {self.name} installer")
        by_hand = f"curl -fsSL {shlex.quote(url)} | {shlex.join([shell, '-s', '--', *args])}"
        try:
            data = download(url)
        except (OSError, ValueError, http.client.HTTPException) as exc:
            raise JobFailed(f"Couldn't download the {self.name} installer: {exc}", "download_failed") from None
        if not data.startswith(b"#!") or len(data) > MAX_INSTALLER:
            raise JobFailed(f"{url} didn't return an install script", "download_failed")
        job.check_cancelled()
        with tempfile.TemporaryDirectory(dir=self.store.root, prefix=".installer-") as folder:
            script = Path(folder) / "install.sh"
            script.write_bytes(data)
            shims = Path(folder) / "bin"
            shims.mkdir()
            for name in ("sudo", "doas", "pkexec"):
                (shims / name).write_text(NO_ADMIN)
                (shims / name).chmod(0o755)
            job.update(phase="installing", message=f"Installing {self.name}. This can take a few minutes.")
            path = os.pathsep.join([str(shims), self.tool_env["PATH"]])
            code, out = self._watched(job, [shell, str(script), *args], {"PATH": path})
        if code == 0:
            return
        if re.search(r"\bsudo\b|administrator privileges|password is required", out, re.I):
            raise JobFailed(
                f"{self.name}'s installer needs your password. Run it in a terminal, then come back.",
                "needs_action", "Run this in a terminal", by_hand,
            )
        raise JobFailed(f"{self.name} couldn't be installed: {self.reason(out) or f'exit code {code}'}", "install_failed")

    def _watched(self, job: Job, argv: Sequence[str], env: Mapping[str, str]) -> tuple[int, str]:
        """Run an installer, showing what it is doing, and say so if it has gone quiet: most of it is downloads."""
        last, said = time.monotonic(), False

        def log(line: str) -> None:
            nonlocal last, said
            last, said = time.monotonic(), False
            if not PROGRESS_BAR.search(line):
                job.log(line)
            text = re.sub(r"^[\W_]+", "", job.clean(line)).strip()
            if text:
                job.update(message=f"Installing {self.name}: {text[:90]}")

        def check() -> None:
            nonlocal said
            job.check_cancelled()
            if not said and time.monotonic() - last > QUIET_S:
                said = True
                job.update(message=f"Installing {self.name}. Nothing new for {QUIET_S / 60:.0f} minutes: the download may be slow or stuck. "
                                   "You can wait, or cancel and try again.")

        return stream(argv, INSTALL_TIMEOUT_S, log, check, {**self.tool_env, **env})


class ContainerApp(Adapter):
    """An app in a container of ours. The label is what proves it's ours; the user's own are never touched."""

    container: str
    image: str
    image_name: str  # as in the image of the user's own copy
    first_port: int

    @property
    def engine(self) -> str:
        found = self.models.engine()
        if not found["selected"]:
            raise JobFailed(found["issue"] or "Podman or Docker isn't available", "unavailable", "Fix it, then try again", found["fix"])
        return found["selected"]

    def inspect(self) -> dict[str, Any] | None:
        """{"ours", "running"} of the container with our name, if there is one."""
        code, out, _ = run([self.engine, "inspect", "--type", "container", self.container])
        try:
            info = json.loads(out)[0] if code == 0 else None
            if not info:
                return None
            labels = (info.get("Config") or {}).get("Labels") or {}
            return {"ours": labels.get(LABEL) == "1", "running": bool((info.get("State") or {}).get("Running"))}
        except (ValueError, KeyError, IndexError, TypeError, AttributeError):
            return {"ours": False, "running": False}  # something is there, and it can't be shown to be ours

    def is_running(self) -> bool:
        found = self.inspect()
        return bool(found and found["ours"] and found["running"])

    def remove(self) -> None:
        """Remove our container; its volume stays."""
        found = self.inspect()
        if found is None:
            return
        if not found["ours"]:
            raise JobFailed(f"A container named {self.container} exists that EXL3 Companion didn't create. It won't be changed.", "conflict")
        if found["running"]:
            run([self.engine, "stop", "-t", "20", self.container], timeout=60)
        run([self.engine, "rm", "-f", self.container], timeout=60)
        if self.inspect() is not None:
            raise JobFailed(f"Couldn't replace the {self.container} container", "container_failed")

    def pull(self, job: Job) -> None:
        if run([self.engine, "image", "inspect", self.image], timeout=30)[0] == 0:
            return
        job.update(phase="pulling_image", message=f"Downloading {self.name}")
        self.must(job, [self.engine, "pull", self.image], f"Couldn't download {self.name}", INSTALL_TIMEOUT_S)

    def launch(self, job: Job, args: Sequence[str]) -> None:
        self.remove()
        job.update(phase="starting", message=f"Starting {self.name}")
        self.must(job, [
            self.engine, "run", "-d", "--name", self.container, "--label", f"{LABEL}=1", "--restart", "unless-stopped", *args, self.image,
        ], f"Couldn't start {self.name}", timeout=300)

    def pick_port(self) -> int:
        """The port it had before, so links keep working, or the next free one."""
        port = self.rec.get("port")
        return port if port and port_free(port) else next_port(self.first_port)

    def wait_until(self, job: Job, ready: Any, timeout: float) -> None:
        job.update(phase="verifying", message=f"Waiting for {self.name} to answer")
        deadline = time.monotonic() + timeout
        while not ready():
            job.check_cancelled()
            if not self.is_running() or time.monotonic() > deadline:
                for line in "\n".join(run([self.engine, "logs", "--tail", "30", self.container])[1:]).splitlines():
                    job.log(line)
                raise JobFailed(f"{self.name} started but isn't answering. Its last messages are in the log.", "not_answering")
            time.sleep(POLL_S)

    def stop(self, job: Job) -> None:
        job.update(message=f"Stopping {self.name}")
        found = self.inspect()
        if found is None or not found["ours"]:
            raise JobFailed(f"EXL3 Companion has no {self.name} container to stop", "conflict")
        self.must(job, [self.engine, "stop", "-t", "20", self.container], f"Couldn't stop {self.name}")

    def container_state(self) -> tuple[str, bool, str | None]:
        """State, whether ours can be installed, and a notice, from what the engine lists."""
        containers = self.apps.containers()
        named = next((c for c in containers if c["name"] == self.container), None)
        if named and named["ours"]:
            return ("running" if named["running"] else "stopped"), False, None
        if named:
            return "external", False, (
                f"A container named {self.container} exists that EXL3 Companion didn't create. It won't be changed; Connect can "
                "use it as it is."
            )
        others = [c for c in containers if self.image_name in c["image"].lower() and not c["ours"]]
        up = next((c for c in others if c["running"]), None)
        if up:
            return "external", True, (
                f"You already run your own copy ({up['name']}). It won't be changed: Connect uses it as it is, and Install adds "
                "a separate one."
            )
        return "not_installed", True, f"Your stopped container {others[0]['name']} won't be changed." if others else None


class ConfigFiles:
    """
    Backups of the settings files an agent keeps. What was there is copied before we change anything, and the hash of
    what we left behind is recorded: undo is only exact while nobody else has changed the file since.
    """

    WIRING = ("mode", "executor", "search", "context", "vision")

    def __init__(self, adapter: Adapter, paths: Sequence[Path]) -> None:
        self.adapter, self.paths = adapter, paths

    def _real(self) -> Iterator[Path]:
        for path in self.paths:
            yield path.resolve()  # restore what a dotfiles symlink points to, not the link

    def begin(self, prune: bool = True) -> dict[str, Any]:
        """
        Copy the files. Returns the undo record, which finish() completes and saves. prune=False: for a copy that is
        deleted again right away, which mustn't push out one that undo needs.
        """
        root = self.adapter.store.root / "backups"
        stamp = time.strftime("%Y%m%d-%H%M%S")
        folder = Path(tempfile.mkdtemp(dir=root, prefix=f"{self.adapter.id}-{stamp}-"))
        files = []
        for n, path in enumerate(self._real()):
            kept = None
            if path.exists():
                kept = f"{n}-{path.name}"
                shutil.copy2(path, folder / kept)
                (folder / kept).chmod(0o600)
            files.append({"path": str(path), "copy": kept, "mode": path.stat().st_mode & 0o777 if kept else None, "hash": None})
        old = sorted(p for p in root.glob(f"{self.adapter.id}-*") if p.is_dir())[:-KEEP_BACKUPS]
        for stale in old if prune else ():
            shutil.rmtree(stale, ignore_errors=True)
        rec = self.adapter.rec
        return {
            "folder": str(folder), "files": files, "at": tabby_telemetry.utc_now_iso(),
            "before": {k: rec.get(k) for k in self.WIRING},
        }

    def finish(self, undo: dict[str, Any], **wiring: Any) -> None:
        files = [{**f, "hash": file_hash(Path(f["path"])), "written": True} for f in undo["files"]]
        self.adapter.save(undo={**undo, "files": files}, **wiring)

    def unchanged(self) -> bool:
        """Whether the files are still exactly as we left them."""
        undo = self.adapter.rec.get("undo")
        return bool(undo) and all(f.get("written") and file_hash(Path(f["path"])) == f["hash"] for f in undo["files"])

    def require_unchanged(self) -> None:
        undo = self.adapter.rec.get("undo")
        if not undo:
            raise ApiError("conflict", f"There is nothing to undo for {self.adapter.name}")
        if not self.unchanged():
            raise ApiError(
                "conflict",
                f"{self.adapter.name}'s settings have changed since, so restoring them would lose those changes. "
                f"Your earlier settings are in {undo['folder']}",
            )

    @staticmethod
    def restore(undo: dict[str, Any]) -> None:
        for f in undo["files"]:
            path = Path(f["path"])
            if f["copy"] is None:
                path.unlink(missing_ok=True)
                continue
            data = (Path(undo["folder"]) / f["copy"]).read_bytes()
            if path.is_file() and path.read_bytes() == data and path.stat().st_mode & 0o777 == f["mode"]:
                continue
            fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
            try:
                with os.fdopen(fd, "wb") as out:
                    out.write(data)
                    out.flush()
                    os.fsync(out.fileno())
                os.chmod(tmp, f["mode"])
                os.replace(tmp, path)
            except BaseException:
                Path(tmp).unlink(missing_ok=True)
                raise
