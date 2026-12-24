"""
Executor: one MCP server that connects tools and accounts to the other apps. It runs from the user's own ~/.executor, so
an installation that EXL3 Companion didn't make is only read.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import stat
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from .. import ApiError
from ..jobs import Job, JobFailed
from ..proc import THIS_COMPUTER
from .base import INSTALL_TIMEOUT_S, POLL_S, Adapter, http_json

VERSION = "2.0.0-beta.104"
INSTALLER = "https://executor.sh/docs/install.sh"
DEFAULT_URL = "http://127.0.0.1:4312"
APPROVALS = "With the local key, tool approvals go to the model; use read-only or scoped accounts for sensitive services."
START_S = 15.0
ADDRESS = re.compile(r"http://127\.0\.0\.1:\d{1,5}")
EXTERNAL_KEY = "executor_external_key"  # in secrets.json
INITIALIZE = {  # how every MCP client starts
    "jsonrpc": "2.0", "id": 1, "method": "initialize",
    "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "exl3-companion", "version": "1"}},
}


class Executor(Adapter):
    id = "executor"
    name = product = "Executor"
    connect_fields = ("url", "api_key")
    description = "Connects tools and accounts to your apps"

    @property
    def binary(self) -> Path:
        return self.home / ".local/bin/executor"

    @property
    def owned(self) -> bool:
        return not self.external_url and bool(self.rec.get("owned")) and os.access(self.binary, os.X_OK)

    @property
    def url(self) -> str:
        return self.external_url or self.rec.get("url") or DEFAULT_URL

    def _unfinished(self) -> bool:
        """Whether an install of ours was cut off, so that what is there is only its leftovers."""
        began = self.rec.get("installing")
        if not began:
            return False
        try:
            return os.lstat(self.binary).st_ctime <= began + INSTALL_TIMEOUT_S  # else the user installed it later
        except OSError:
            return True

    def _foreign(self) -> str | None:
        """What shows that the user has an Executor of their own."""
        if self.owned:
            return None
        unfinished = self._unfinished()
        found = self.find("executor")
        if (found and Path(found) != self.binary) or (os.path.lexists(self.binary) and not unfinished):
            return "You already have Executor"
        folder = self.home / ".executor"
        if unfinished:
            return None
        if (folder / "v2/cli").exists() or (folder.is_dir() and any(p.name != "v2" for p in folder.iterdir())):
            return "Settings from an earlier Executor are in ~/.executor"
        return None

    def _address(self) -> str | None:
        """Where it runs, if it does. This doesn't start it."""
        command = str(self.binary) if self.owned else self.find("executor")
        if command is None or not (self.home / ".executor").is_dir():  # another program may have the same name
            return None
        code, out, _ = self.ask([command, "service", "status"])
        found = ADDRESS.search(out)
        return found.group(0) if code == 0 and found else None

    def entry(self) -> dict[str, Any]:
        rec = self.rec
        if self.external_url:
            return self.row("running", connected=True, url=self.url, actions=["open", "disconnect"])
        foreign = self._foreign()
        if not self.owned and not foreign:
            if rec.get("issue"):
                return self.row("needs_action", actions=["install", "connect"], notice=rec["issue"])
            return self.row("not_installed", actions=["install", "connect"])
        url = self._address()
        command = str(self.binary) if self.owned else self.find("executor")
        # Not changed from here: ~/.claude.json is the user's, and this is one command
        commands = [{
            "label": "Connect Claude Code", "command": f"claude mcp add --scope user executor -- {shlex.quote(command)} mcp",
        }] if command else []
        if foreign:
            return self.row("external", url=url, actions=["open", "connect"] if url else ["connect"], commands=commands,
                            notice=f"{foreign}. It won't be changed. {APPROVALS}")
        return self.row("running" if url else "stopped", owned=True, url=url, actions=["open", "stop"] if url else ["start"],
                        commands=commands, notice=APPROVALS)

    # ---- Actions ----

    def install_questions(self) -> list[tuple[str, str, str]]:
        return self.ask_installer(INSTALLER, f"It installs Executor {VERSION} in ~/.executor, with a link to it in ~/.local/bin.")

    def install(self, job: Job) -> None:
        foreign = self._foreign()
        if foreign:
            raise JobFailed(f"{foreign}. It won't be changed.", "conflict")
        self.save(installing=time.time())  # until it is done, so that what an interrupted one leaves isn't taken for the user's
        try:
            self.run_installer(job, INSTALLER, "sh", [VERSION])
        except JobFailed as exc:
            if exc.error["code"] == "needs_action":
                self.save(installing=None)  # the user is asked to run it, and then it is theirs
            raise
        code, out, _ = self.ask([str(self.binary), "--version"])
        if code or VERSION not in out:
            raise JobFailed("Executor was installed but doesn't start", "install_failed")
        self.save(owned=True, version=VERSION, installing=None)
        self.start(job)

    def start(self, job: Job) -> None:
        if not self.owned:
            raise JobFailed("EXL3 Companion didn't install this Executor, so it won't start it", "conflict")
        job.update(phase="starting", message="Starting Executor")
        # file: a desktop keyring may be locked, or missing, when we start it after a reboot. It only applies to a new
        # data folder; an existing one keeps what it has.
        out = self.must(job, [str(self.binary), "service", "start"], "Couldn't start Executor", env={"EXECUTOR_KEY_STORAGE": "file"})
        found = ADDRESS.search(out)
        deadline = time.monotonic() + START_S
        while (address := self._address()) is None and time.monotonic() < deadline:
            job.check_cancelled()
            time.sleep(POLL_S)
        self.save(url=address or (found.group(0) if found else DEFAULT_URL))
        self.endpoint()  # refuses if it doesn't run after all
        self.save(enabled=True)

    def stop(self, job: Job) -> None:
        if not self.owned:
            raise JobFailed("EXL3 Companion didn't install this Executor, so it won't stop it", "conflict")
        self.save(enabled=None)
        self.must(job, [str(self.binary), "service", "stop"], "Couldn't stop Executor")

    def resume(self) -> bool:
        """Executor doesn't start with the computer. Whether to start it now, because the user left it on."""
        return self.owned and bool(self.rec.get("enabled")) and self._address() is None

    # ---- The user's own, by its address ----

    def plan_connect(self, body: dict[str, Any]) -> dict[str, str]:
        want = super().plan_connect(body)
        return {**want, "url": want["url"].removesuffix("/mcp").rstrip("/")}

    def connect(self, job: Job, want: dict[str, str]) -> None:
        url, key = want["url"], want["api_key"] or self._local_key(want["url"])
        job.update(phase="verifying", message="Checking your Executor")
        code = http_json(
            "POST", f"{url}/mcp", INITIALIZE, key, accept="application/json, text/event-stream", read=False
        )[0]
        if code in (401, 403):
            raise JobFailed("Executor didn't accept this API key" if want["api_key"] else "This Executor needs an API key", "app_refused")
        if code is None or not 200 <= code < 300:
            raise self.no_answer(f"{url}/mcp", code)
        job.check_cancelled()
        self.keep_secret(EXTERNAL_KEY, want["api_key"] or None)
        self.save(external_url=url, connected=True)

    def disconnect(self, job: Job) -> None:
        self.keep_secret(EXTERNAL_KEY, None)
        self.save(external_url=None, connected=None)

    def _local_key(self, url: str) -> str | None:
        """The key in ~/.executor, which is only for an Executor on this computer and mustn't be sent to another."""
        return self._key() if urlsplit(url).hostname in THIS_COMPUTER else None

    # ---- For the apps that use it ----

    def _key(self) -> str | None:
        path = self.home / ".executor/v2/cli/keys.json"
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
            with os.fdopen(fd, encoding="utf-8") as f:
                ok = stat.S_ISREG(os.fstat(f.fileno()).st_mode)
                key = json.load(f).get("apiKey") if ok else None
        except (OSError, ValueError, AttributeError):
            key = None
        return key if isinstance(key, str) and key else None

    def endpoint(self) -> tuple[str, str]:
        """The MCP address and the key, which is empty if the user's own needs none. Never log what this returns."""
        if self.external_url:
            return f"{self.external_url}/mcp", self.store.secret(EXTERNAL_KEY) or self._local_key(self.external_url) or ""
        if not self.owned and self._foreign() is None:
            raise ApiError("conflict", "Install Executor first")
        key = self._key()
        if key is None:
            raise ApiError("conflict", "Executor's local key isn't in a file EXL3 Companion can read. Connect it from Executor's dashboard instead.")
        address = self._address()  # and not the one we saved: it may have stopped since
        if address is None:
            raise ApiError("conflict", "Start Executor first")
        return address + "/mcp", key

    def command(self) -> str:
        """For apps that run `executor mcp` themselves, which needs no key."""
        path = str(self.binary) if self.owned else self.find("executor")
        if path is None:
            raise ApiError("conflict", "Install Executor first")
        if not self.owned and not re.search(r"\bv?2\.", self.ask([path, "--version"])[1]):
            raise ApiError("conflict", "Your Executor is version 1. Upgrade it to version 2 to connect it here.")
        return path

    def secrets(self) -> list[str]:
        """To keep out of job logs."""
        return [key for key in (self._key(), self.store.secret(EXTERNAL_KEY)) if key]
