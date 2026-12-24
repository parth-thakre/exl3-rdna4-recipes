"""SearXNG: a search page and API on this computer, which asks the public search engines."""

from __future__ import annotations

import json
import os
import secrets
from typing import Any

from ..jobs import Job, JobFailed
from ..state import write_private
from .base import Change, ContainerApp, change, http_json, port_free

SECRET_KEY = "searxng_secret_key"


class SearXNG(ContainerApp):
    id = "searxng"
    name = "Private search"
    product = "SearXNG"
    connect_fields = ("url",)
    description = "SearXNG: web search that runs on this computer"
    container = "exl3-searxng"
    # 2026.12.23-83df62b08
    image = "docker.io/searxng/searxng@sha256:12a3ae4fb007c08a874606c05d9ba6d1a54e071c7dd1774c7929b3a4e53c8464"
    image_name = "searxng"
    first_port = 8888

    @property
    def url(self) -> str:
        return self.external_url or f"http://127.0.0.1:{self.rec.get('port', self.first_port)}"

    def entry(self) -> dict[str, Any]:
        if self.external_url:
            return self.row("running", connected=True, url=self.url, actions=["open", "disconnect"])
        state, can_install, notice = self.container_state()
        if state not in ("running", "stopped"):
            return self.row(state, actions=["install", "connect"] if can_install else ["connect"], notice=notice)
        actions = ["open", "stop"] if state == "running" else ["start"]
        return self.row(state, owned=True, url=self.url, actions=actions, notice=notice)

    def _settings(self) -> str:
        """Without json in formats its API answers 403. JSON strings are YAML strings."""
        key = json.dumps(self.store.secret(SECRET_KEY, lambda: secrets.token_urlsafe(32)))
        return (
            "use_default_settings: true\n"
            f"server:\n  secret_key: {key}\n  limiter: false\n"
            "search:\n  formats:\n    - html\n    - json\n"
        )

    def _users(self) -> list[str]:
        """Apps set up to search at the current address."""
        return [name for app_id, name in (("open-webui", "Chat"), ("hermes", "Hermes"), ("openclaw", "OpenClaw"))
                if self.store.app(app_id).get("search") == "searxng"]

    def install(self, job: Job) -> None:
        self.start(job)

    def start(self, job: Job) -> None:
        self.pull(job)
        folder = self.store.root / "searxng"
        folder.mkdir(mode=0o700, exist_ok=True)
        settings = folder / "settings.yml"
        write_private(settings, self._settings())
        # SearXNG drops to its own user in the container, so others must be able to read the file. The state directory
        # around it is still closed to other users of this computer.
        os.chmod(settings, 0o644)
        old, users = self.rec.get("port"), self._users()
        if old and users and not port_free(old):
            who = " and ".join(users)
            raise JobFailed(f"Another program is using port {old}, where {who} looks for search. Close it, then try again.", "port_in_use")
        port = self.pick_port()
        self.launch(job, ["-p", f"127.0.0.1:{port}:8080", "-v", f"{settings}:/etc/searxng/settings.yml:ro,Z"])
        self.save(port=port)
        self.wait_until(job, self.answers, 90.0)

    def answers(self) -> bool:
        """
        Whether it is up and its JSON API is on. A real search would go out to the search engines, so this asks without a
        query: it says 400 for that, or 403 if json isn't one of its formats. (Its /config doesn't list them.)
        """
        if http_json("GET", f"{self.url}/healthz", timeout=5.0)[0] != 200:
            return False
        return self._api_status(self.url) == 400

    @staticmethod
    def _api_status(url: str) -> int | None:
        return http_json("GET", f"{url}/search?format=json", timeout=20.0)[0]

    # ---- The user's own ----

    def _require_api(self, url: str) -> None:
        code = self._api_status(url)
        if code == 403:
            raise JobFailed("JSON output is disabled on this SearXNG instance — add 'json' to search.formats in settings.yml", "app_refused")
        if code == 429:
            raise JobFailed("This SearXNG instance limits requests from apps. Turn off its limiter, or allow this computer.", "app_refused")
        if code != 400:
            raise self.no_answer(url, code)

    def connect(self, job: Job, want: dict[str, str]) -> None:
        job.update(phase="verifying", message="Checking your SearXNG")
        self._require_api(want["url"])
        job.check_cancelled()
        self.save(external_url=want["url"], connected=True)

    def disconnect(self, job: Job) -> None:
        self.save(external_url=None, connected=None)

    # ---- For the apps that search with it ----

    def is_running(self) -> bool:
        return self._api_status(self.external_url) == 400 if self.external_url else super().is_running()

    def plan_running(self) -> list[Change]:
        if self.external_url:
            return []
        found = self.inspect()
        if found and found["ours"] and found["running"]:
            return []
        return [change("SearXNG", "container", "stopped" if found else "not installed", "running")]

    def ensure_running(self, job: Job) -> None:
        if self.external_url:
            return self._require_api(self.external_url)  # theirs to start, and never a reason to install ours
        if not self.is_running():
            self.start(job)
            job.update(phase="configuring", message="Connecting private search")
