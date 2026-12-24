"""
The apps that can use the model: what is on the machine, and installing, starting, connecting and restoring them.

The user's own copies are found and left alone, or connected by their address: then we use them, but never start, stop or
replace them. Nothing of theirs changes until they have seen what would (?dry_run=1)
and sent it back with confirm: ["apply_changes"].
"""

from __future__ import annotations

import json
import socket
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable

import tabby_telemetry

from . import LABEL, ApiError
from .app_adapters.agents import Agent, Hermes, OpenClaw
from .app_adapters.base import Adapter
from .app_adapters.executor import Executor
from .app_adapters.open_webui import OpenWebUI
from .app_adapters.searxng import SearXNG
from .jobs import Job, JobFailed
from .models import confirm_list, require_confirmed
from .proc import run

if TYPE_CHECKING:
    from .models import Models
    from .state import Store

TTL_S = 10.0
ACTIONS = ("install", "start", "stop", "configure", "undo", "acknowledge", "connect", "disconnect")
APP_JOBS = ("install_app", "start_app", "stop_app", "configure_app", "undo_app", "connect_app", "disconnect_app")
DONE = {
    "install": "{} is installed", "start": "{} is running", "stop": "{} is stopped",
    "disconnect": "{} is disconnected. Nothing in it was changed.",
}


def listening(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.3):
            return True
    except OSError:
        return False


class Apps:
    def __init__(self, store: Store, models: Models, home: Path | None = None) -> None:
        self.store, self.models = store, models
        self.home = home or Path.home()
        self.chat, self.executor, self.searxng = OpenWebUI(self), Executor(self), SearXNG(self)
        self.hermes, self.openclaw = Hermes(self), OpenClaw(self)
        self.adapters: dict[str, Adapter] = {
            a.id: a for a in (self.chat, self.executor, self.searxng, self.hermes, self.openclaw)
        }
        self._lock = threading.Lock()
        self._cache: tuple[float, list[dict[str, Any]]] | None = None
        self._generation = 0
        self.changing = threading.RLock()  # held while an agent's settings change, by a job here or a model start
        models.on_ready = self.sync_model

    @property
    def base_url(self) -> str:
        """Where apps reach the model: this controller, on the port it really listens on."""
        return f"http://127.0.0.1:{tabby_telemetry.parse_host_port(self.models.state.listen)[1]}/v1"

    # ---- What is there ----

    def containers(self) -> list[dict[str, Any]]:
        engine = self.models.engine()["selected"]
        if not engine:
            return []
        code, out, _ = run([engine, "ps", "-a", "--format", "json"])
        if code:
            return []
        try:
            rows = json.loads(out or "[]")  # Podman: one list
        except ValueError:
            try:
                rows = [json.loads(line) for line in out.splitlines() if line.strip()]  # Docker: one object a line
            except ValueError:
                return []
        found = []
        for row in rows if isinstance(rows, list) else [rows]:
            names = row.get("Names") or []
            names = names if isinstance(names, list) else names.split(",")
            labels = row.get("Labels") or {}
            ours = labels.get(LABEL) == "1" if isinstance(labels, dict) else f"{LABEL}=1" in labels.split(",")
            found.append({
                "name": names[0] if names else "", "image": str(row.get("Image", "")),
                "running": str(row.get("State", "")).lower() == "running", "ours": ours,
            })
        return found

    def _entries(self) -> list[dict[str, Any]]:
        with self._lock:
            if self._cache and time.monotonic() - self._cache[0] <= TTL_S:
                return self._cache[1]
            generation = self._generation
        found = [self._entry(adapter) for adapter in self.adapters.values()]
        with self._lock:
            if generation == self._generation:  # else something changed while we looked
                self._cache = (time.monotonic(), found)
        return found

    @staticmethod
    def _entry(adapter: Adapter) -> dict[str, Any]:
        try:
            return adapter.entry()
        except Exception as exc:  # one broken app mustn't hide the others
            return adapter.row("error", notice=f"Couldn't check {adapter.name}: {type(exc).__name__}")

    def _forget(self) -> None:
        with self._lock:
            self._cache = None
            self._generation += 1

    def list(self, trusted: bool = False) -> dict[str, Any]:
        """trusted: the request had the token, so it may see the generated sign-in."""
        job = self.models.jobs.active(APP_JOBS)
        rows = []
        for found in self._entries():
            row = dict(found)
            if job and job.target == row["id"] and job.kind == "install_app":
                row.update(state="installing", actions=[])
            if trusted and row["id"] == self.chat.id and row["owned"]:
                credentials = self.chat.credentials()
                if credentials:
                    row["credentials_once"] = credentials
            rows.append(row)
        return {"apps": rows, "web_search": self.store.get("web_search") or "off"}

    # ---- Actions ----

    def act(self, app_id: str, action: str, body: dict[str, Any], dry_run: bool = False) -> tuple[int, dict[str, Any]]:
        adapter = self.adapters.get(app_id)
        if adapter is None or action not in ACTIONS:
            raise ApiError("not_found", "No such app or action")
        if dry_run and action != "configure":
            raise ApiError("bad_request", "Only configure has a dry run")
        if action == "acknowledge":
            if adapter is not self.chat:
                raise ApiError("bad_request", f"{adapter.name} has no sign-in to save")
            self.chat.save(show_credentials=None)
            return 200, {}
        if not dry_run:
            other = self.models.jobs.active(APP_JOBS)
            if other:
                raise ApiError("busy", "Another app is still being changed. Wait for it or cancel it first.", job_id=other.id)
        if action == "configure":
            return self._configure(adapter, body, dry_run)
        if action == "undo":
            if not isinstance(adapter, Agent):
                raise ApiError("conflict", f"There is nothing to undo for {adapter.name}")
            adapter.files.require_unchanged()
            return self._start("undo", adapter, adapter.undo, f"{adapter.name}'s earlier settings are back")
        self._forget()
        adapter.check(action)
        if action == "connect":
            want = adapter.plan_connect(body)
            return self._start(action, adapter, lambda job: adapter.connect(job, want), f"{adapter.product} is connected")
        if action == "install":
            require_confirmed(adapter.install_questions(), confirm_list(body))
        work = {
            "install": adapter.install, "start": adapter.start, "stop": adapter.stop, "disconnect": adapter.disconnect,
        }[action]
        name = adapter.product if action == "disconnect" else adapter.name
        return self._start(action, adapter, work, DONE[action].format(name))

    def _configure(self, adapter: Adapter, body: dict[str, Any], dry_run: bool) -> tuple[int, dict[str, Any]]:
        known = {"confirm", "mode", "executor", "search", "share", "model"}
        if set(body) - known:
            raise ApiError("bad_request", f"{adapter.name} has no setting {sorted(set(body) - known)[0][:40]!r}")
        confirmed = confirm_list(body)
        try:
            want, changes = adapter.plan(body)
        except JobFailed as exc:  # from helpers that jobs use too
            raise ApiError("conflict", str(exc)) from None
        if dry_run:
            return 200, {"changes": changes, "backup": adapter.backs_up}
        questions = adapter.questions(want)
        if changes:
            n = len(changes)
            what = f"This changes {n} setting{'' if n == 1 else 's'} of {adapter.name}."
            questions.insert(0, ("apply_changes", what, "Apply changes"))
        require_confirmed(questions, confirmed)
        return self._start("configure", adapter, lambda job: adapter.configure(job, want), f"{adapter.name}'s settings are saved")

    def _start(
        self, action: str, adapter: Adapter, work: Callable[[Job], dict[str, Any] | None], done: str
    ) -> tuple[int, dict[str, Any]]:
        def main(job: Job) -> dict[str, Any] | None:
            try:
                try:
                    result = work(job)
                except ApiError as exc:  # from checks that requests use too
                    raise JobFailed(str(exc), exc.code) from None
                adapter.save(issue=None)
                return result
            except JobFailed as exc:
                if exc.error["code"] == "needs_action":
                    adapter.save(issue={"message": str(exc), "action": exc.error["action"]})
                raise
            finally:
                self._forget()

        return 202, {"job_id": self.models.jobs.start(f"{action}_app", adapter.id, main, APP_JOBS, done).id}

    # ---- What happens by itself ----

    def sync_model(self, job: Job) -> None:
        """A model just became ready: give the connected agents its context size and vision."""
        context, vision = self.models.limits()
        if context is None:
            return
        with self.changing:
            for agent in (self.hermes, self.openclaw):
                agent.sync(job, context, bool(vision))
        self._forget()

    def resume(self) -> None:
        """When the controller starts."""
        try:
            if self.executor.resume():
                self.act(self.executor.id, "start", {})
        except (ApiError, OSError):
            pass  # it shows as stopped, with a Start button
