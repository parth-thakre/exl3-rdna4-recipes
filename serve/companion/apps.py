"""
The apps that can use the model. For now this only reports what is on the machine; installing and wiring them comes in
the next pull request, so no app offers an action yet.
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

from . import ApiError
from .proc import run

if TYPE_CHECKING:
    from .models import Models
    from .state import Store

TTL_S = 10.0
ACTIONS = ("install", "start", "stop", "configure", "undo", "acknowledge")
# id, name, description, our container, what the image of the user's own copy is called
CONTAINER_APPS = (
    ("open-webui", "Chat", "Open WebUI: chat with your model in the browser", "exl3-open-webui", "open-webui"),
    ("searxng", "Private search", "SearXNG: web search that runs on this computer", "exl3-searxng", "searxng"),
)
CLI_APPS = (
    ("executor", "Executor", "Connects tools and accounts to your apps", "executor", ".executor"),
    ("hermes", "Hermes", "A personal agent that can use your local model", "hermes", ".hermes"),
    ("openclaw", "OpenClaw", "An agent you can reach from messaging apps", "openclaw", ".openclaw"),
)
ORDER = ("open-webui", "executor", "searxng", "hermes", "openclaw")
EXECUTOR_PORT = 4312


def listening(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.3):
            return True
    except OSError:
        return False


class Apps:
    def __init__(self, store: Store, models: Models, home: Path | None = None) -> None:
        self.store, self.models = store, models
        self.executor = type("_Ex", (), {"secrets": staticmethod(lambda: ())})()
        self.home = home or Path.home()
        self._lock = threading.Lock()
        self._cache: tuple[float, list[dict[str, Any]]] | None = None

    def _containers(self) -> list[dict[str, Any]]:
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
            ours = labels.get("io.exl3.companion") == "1" if isinstance(labels, dict) else "io.exl3.companion=1" in labels.split(",")
            found.append({
                "name": names[0] if names else "", "image": str(row.get("Image", "")),
                "running": str(row.get("State", "")).lower() == "running", "ours": ours,
            })
        return found

    def _entry(self, app_id: str, name: str, description: str, state: str, **values: Any) -> dict[str, Any]:
        return {
            "id": app_id, "name": name, "description": description, "state": state, "owned": False, "url": None,
            "wired": {"model": False, "executor": False, "search": self.store.get("web_search") or "off"},
            "share": "off", "actions": [], "notice": None, **values,
        }

    def _container_app(self, spec: tuple[str, ...], containers: list[dict[str, Any]]) -> dict[str, Any]:
        app_id, name, description, our_name, image = spec
        mine = next((c for c in containers if c["name"] == our_name and c["ours"]), None)
        if mine:
            return self._entry(app_id, name, description, "running" if mine["running"] else "stopped", owned=True)
        others = [c for c in containers if image in c["image"].lower() and not c["ours"]]
        up = next((c for c in others if c["running"]), None)
        if up:
            notice = f"You already run your own copy ({up['name']}). It won't be changed."
            return self._entry(app_id, name, description, "external", notice=notice)
        notice = f"Your stopped container {others[0]['name']} won't be changed." if others else None
        return self._entry(app_id, name, description, "not_installed", notice=notice)

    def _cli_app(self, spec: tuple[str, ...]) -> dict[str, Any]:
        app_id, name, description, command, folder = spec
        local = self.home / ".local/bin" / command
        path = shutil.which(command) or (str(local) if os.access(local, os.X_OK) else None)
        if path is None:
            notice = f"Settings from an earlier install are in ~/{folder}. They won't be changed." if (self.home / folder).is_dir() else None
            return self._entry(app_id, name, description, "not_installed", notice=notice)
        # Nothing here was installed by Companion yet, so any copy is the user's own
        return self._entry(app_id, name, description, "external", notice=f"You already have {name}. It won't be changed.")

    def resume(self) -> None:
        return None

    def sync_model(self) -> None:
        return None

    def list(self, trusted: bool = False) -> dict[str, Any]:
        with self._lock:
            if self._cache is None or time.monotonic() - self._cache[0] > TTL_S:
                containers = self._containers()
                found = {spec[0]: self._container_app(spec, containers) for spec in CONTAINER_APPS}
                found |= {spec[0]: self._cli_app(spec) for spec in CLI_APPS}
                if found["executor"]["state"] == "external" and listening(EXECUTOR_PORT):
                    found["executor"]["url"] = f"http://127.0.0.1:{EXECUTOR_PORT}"
                self._cache = (time.monotonic(), [found[app_id] for app_id in ORDER])
            return {"apps": self._cache[1], "web_search": self.store.get("web_search") or "off"}

    def act(self, app_id: str, action: str, body: dict[str, Any] | None = None, dry_run: bool = False) -> dict[str, Any]:
        if app_id not in ORDER or action not in ACTIONS:
            raise ApiError("not_found", "No such app or action")
        raise ApiError("unavailable", "Installing and connecting apps isn't available in this version yet.")
