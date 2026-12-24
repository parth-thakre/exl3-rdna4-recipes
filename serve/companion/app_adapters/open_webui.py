"""
Open WebUI: chat in the browser, in a container on the host's network so it can reach us on 127.0.0.1.

Its environment only seeds a new volume. After the first start its database holds the settings, so changes go through its
admin API, one entry at a time, next to whatever the user has set up there.
"""

from __future__ import annotations

import getpass
import json
import re
import secrets
import socket
from typing import Any

from .. import MODEL_ALIAS, ApiError
from ..jobs import Job, JobFailed
from ..proc import run
from ..state import write_private
from .base import API_KEY, LABEL, MASK, Change, ContainerApp, change, http_json

EMAIL = "admin@localhost"
PASSWORD, SECRET_KEY = "open_webui_password", "open_webui_secret_key"  # names in secrets.json
EXTERNAL_TOKEN = "open_webui_external_token"  # another: for the user's own Open WebUI, if they connected one
VOLUME = "exl3-open-webui-data"
SEARCH = ("off", "duckduckgo", "searxng")
OTHER_SEARCH = "other"  # one that the user set up in Open WebUI
SHARE = ("off", "tailscale", "lan")
FIRST_START_S = 300.0  # it creates its database and loads its embedding model
LOGIN_FAILED = (
    "Open WebUI didn't accept the sign-in that EXL3 Companion set up, so its settings can't be changed from here. If you "
    "changed the password, use Admin Settings in Open WebUI instead."
)
SIGNED_OUT = "Your Open WebUI no longer accepts the saved sign-in. Disconnect it, then connect it again."
UNREACHABLE = (
    "Your Open WebUI is connected, but it can't reach the model at {}. That address only works on this computer, so if "
    "Open WebUI runs in a container, the container needs host networking."
)


class OpenWebUI(ContainerApp):
    id = "open-webui"
    name = "Chat"
    product = "Open WebUI"
    connect_fields = ("url", "api_key", "email", "password")
    description = "Open WebUI: chat with your model in the browser"
    container = "exl3-open-webui"
    # v0.14.3 (2026-12-18). The admin API calls below were checked against this version's source.
    image = "ghcr.io/open-webui/open-webui@sha256:49abb55aed2a250949a39c37078a997b8ab3df6a4dee1affc3e52f706349d076"
    image_name = "open-webui"
    first_port = 3080

    # ---- What it shows ----

    def entry(self) -> dict[str, Any]:
        rec = self.rec
        wired = {"model": bool(rec.get("model")), "executor": bool(rec.get("executor")), "search": rec.get("search", "off")}
        if self.external_url:
            notice = rec.get("issue") or (UNREACHABLE.format(self.apps.base_url) if rec.get("unreachable") else None)
            return self.row(
                "needs_action" if rec.get("issue") else "running", connected=True, url=self.url,
                actions=["open", "configure", "disconnect"], notice=notice, wired=wired,
            )
        state, can_install, notice = self.container_state()
        if state not in ("running", "stopped"):
            return self.row(state, actions=["install", "connect"] if can_install else ["connect"], notice=notice)
        actions = ["open", "stop", "configure"] if state == "running" else ["start"]
        if rec.get("issue") and state == "running":
            state, notice = "needs_action", rec["issue"]
        return self.row(
            state, owned=True, url=self.url, actions=actions, notice=notice, wired=wired,
            share=rec.get("share", "off"), share_url=rec.get("share_url"),
        )

    @property
    def url(self) -> str:
        return self.external_url or f"http://127.0.0.1:{self.rec.get('port', self.first_port)}"

    def credentials(self) -> dict[str, str] | None:
        """The generated sign-in, until the user says they saved it."""
        password = self.store.secret(PASSWORD)
        return {"email": EMAIL, "password": password} if password and self.rec.get("show_credentials") else None

    # ---- Container ----

    def _environment(self, port: int, share: str, origins: list[str]) -> str:
        local = [f"http://127.0.0.1:{port}", f"http://localhost:{port}"]
        account = {}
        if not self.rec.get("seeded"):  # it creates the account on the first start and never looks at these again
            password = self.store.secret(PASSWORD, lambda: secrets.token_urlsafe(18))
            account = {"WEBUI_ADMIN_EMAIL": EMAIL, "WEBUI_ADMIN_PASSWORD": password}
        return "\n".join(f"{k}={v}" for k, v in {
            "HOST": "0.0.0.0" if share == "lan" else "127.0.0.1",
            "PORT": port,
            "WEBUI_SECRET_KEY": self.store.secret(SECRET_KEY, lambda: secrets.token_urlsafe(32)),
            "CORS_ALLOW_ORIGIN": ";".join([*local, *origins]),
            "OPENAI_API_BASE_URL": self.apps.base_url,
            "OPENAI_API_KEY": API_KEY,
            "ENABLE_OLLAMA_API": "false",
            "DEFAULT_MODELS": MODEL_ALIAS,
            "ENABLE_WEB_SEARCH": "false",  # nothing leaves this computer until the user picks a search engine
            "ENABLE_VERSION_UPDATE_CHECK": "false",  # nor does this
            **account,
        }.items()) + "\n"

    def _volume(self) -> bool:
        """Whether the volume is new, so the next start is a first start."""
        engine = self.engine
        code, out, _ = run([engine, "volume", "inspect", VOLUME])
        if code:
            code, _, err = run([engine, "volume", "create", "--label", f"{LABEL}=1", VOLUME])
            if code:
                raise JobFailed(f"Couldn't create the volume for chats: {self.reason(err)}", "container_failed")
            self.save(seeded=None)
            return True
        try:
            ours = (json.loads(out)[0].get("Labels") or {}).get(LABEL) == "1"
        except (ValueError, KeyError, IndexError, TypeError, AttributeError):
            ours = False
        if not ours:
            raise JobFailed(f"A volume named {VOLUME} exists that EXL3 Companion didn't create. It won't be changed.", "conflict")
        return False

    def _serve(self, job: Job, port: int, share: str, origins: list[str]) -> None:
        """Replace the container; chats and settings are in the volume."""
        env_file = self.store.root / "open-webui.env"
        try:
            write_private(env_file, self._environment(port, share, origins))
            self.launch(job, ["--network", "host", "-v", f"{VOLUME}:/app/backend/data", "--env-file", str(env_file)])
        finally:
            env_file.unlink(missing_ok=True)  # it has secrets, and the engine has read it
        self.save(port=port)
        self.wait_until(job, lambda: http_json("GET", f"{self.url}/health", timeout=3.0)[0] == 200, FIRST_START_S)

    def install(self, job: Job) -> None:
        self.pull(job)
        self._volume()
        self._unshare(job)
        self.save(executor=None, share="off", share_url=None, issue=None)
        self._serve(job, self.pick_port(), "off", [])
        job.update(phase="configuring", message="Connecting your model")
        token = self._sign_in()
        self.save(show_credentials=True, seeded=True)
        self._connect_model(token)
        self._set_search(token, "off")  # a volume from an earlier install may have it on
        self._read_executor(token)

    def start(self, job: Job) -> None:
        self.pull(job)
        if self._volume() or not self.rec.get("seeded"):  # or the first start failed before there was an account
            return self.install(job)
        self._unshare(job)  # its port may change
        try:
            self._bring_up(job, self.rec.get("share", "off"))
        except JobFailed as exc:
            if exc.error["code"] != "unavailable":
                raise
            job.log(f"{exc}. Starting without sharing.")  # settings can only be changed while it runs
            self._bring_up(job, "off")
        self._check_search()

    def _bring_up(self, job: Job, share: str) -> None:
        port = self.rec["port"] if self.is_running() else self.pick_port()  # its own port only looks taken
        if share == "tailscale":
            host, https_port = self._tailscale_address(port)
            url = f"https://{host}:{https_port}"
            # Its websocket only takes the origins listed here, so the address must be known before it starts
            self._serve(job, port, share, [url])
            self.save(share="off", share_url=None)  # until that worked
            self._tailscale_on(job, port, https_port)
            self.save(share=share, share_url=url)
        elif share == "lan":
            address = lan_address()
            urls = [f"http://{address}:{port}", f"http://{socket.gethostname().split('.')[0].lower()}.local:{port}"]
            self.save(share=share, share_url=urls[0])  # first: from here on it may be reachable, even if the rest fails
            self._serve(job, port, share, urls)
        else:
            self._serve(job, port, share, [])
            if self.rec.get("tailscale_port") is None:  # else it may still be shared
                self.save(share="off", share_url=None)

    def stop(self, job: Job) -> None:
        self._unshare(job)  # otherwise whatever used the port next would be shared instead
        super().stop(job)

    # ---- The user's own ----

    def plan_connect(self, body: dict[str, Any]) -> dict[str, str]:
        want = super().plan_connect(body)
        if not want["api_key"] and not (want["email"].strip() and want["password"]):
            raise ApiError("bad_request", "Enter an API key, or the email and password of an administrator")
        return want

    def connect(self, job: Job, want: dict[str, str]) -> None:
        url = want["url"]
        job.update(phase="verifying", message="Checking your Open WebUI")
        code = http_json("GET", f"{url}/health")[0]
        if code != 200:
            raise self.no_answer(url, code)
        token = want["api_key"] or self._token(url, want["email"].strip(), want["password"])
        code = http_json("GET", f"{url}/openai/config", token=token)[0]
        if code in (401, 403):
            raise JobFailed(
                "Open WebUI didn't accept this sign-in for its settings. It must be an administrator's, and API keys must "
                "be turned on there to use one.", "app_refused",
            )
        if code != 200:
            raise self.no_answer(url, code)
        job.check_cancelled()
        job.update(phase="configuring", message="Connecting your model")
        self.keep_secret(EXTERNAL_TOKEN, token)
        self._forget_wiring(external_url=url, connected=True)
        try:
            self._connect_model(token)
            self._read_settings(token)
        except BaseException:
            self.disconnect(job)
            raise

    def disconnect(self, job: Job) -> None:
        self.keep_secret(EXTERNAL_TOKEN, None)
        self._forget_wiring(external_url=None, connected=None)
        self.store.set(web_search="off")

    def _forget_wiring(self, **values: Any) -> None:
        """What we know about one Open WebUI says nothing about another."""
        self.save(**dict.fromkeys(("model", "executor", "executor_url", "search", "share", "share_url", "unreachable", "issue")), **values)

    def _token(self, url: str, email: str, password: str) -> str:
        code, data = http_json("POST", f"{url}/api/v1/auths/signin", {"email": email, "password": password})
        if code == 200 and isinstance(data, dict) and isinstance(data.get("token"), str):
            return data["token"]
        if code in (400, 401, 403):
            raise JobFailed("Open WebUI didn't accept this email and password", "app_refused")
        if code == 429:
            raise JobFailed("Open WebUI saw too many sign-ins. Wait a few minutes, then try again.", "app_refused")
        raise self.no_answer(url, code)

    def _read_settings(self, token: str) -> None:
        """Bring our record up to date with the user's own Open WebUI. Changes nothing there."""
        try:
            self._read_search(token)
        except JobFailed:  # another version, perhaps; the model works without it
            self.save(search="unknown")
            self.store.set(web_search="unknown")
        try:
            self._read_executor(token)
        except JobFailed:
            self.save(executor=None, executor_url=None)
        # It asks for the model's name from where it runs, as it will for each chat. We answer even if no model is loaded.
        code = http_json("POST", f"{self.url}/openai/verify", {"url": self.apps.base_url, "key": API_KEY}, token)[0]
        self.save(unreachable=None if code == 200 else True)

    # ---- Settings ----

    def plan(self, body: dict[str, Any]) -> tuple[dict[str, Any], list[Change]]:
        if self.external_url:
            if body.get("share", "off") != "off":
                raise ApiError("conflict", "Manage sharing on your own Open WebUI setup")
            self._read_settings(self._sign_in())
            running, search = True, self.rec.get("search", "off")
        else:
            running = self.is_running()
            search = self._check_search() if running else self.rec.get("search", "off")
        rec = self.rec
        now = {"search": search, "executor": bool(rec.get("executor")), "share": rec.get("share", "off")}
        want = {k: body.get(k, now[k]) for k in now}
        want["model"] = body.get("model", True)
        if want["search"] not in (*SEARCH, search) or want["share"] not in SHARE or not all(isinstance(want[k], bool) for k in ("executor", "model")):
            raise ApiError("bad_request", "search must be off, duckduckgo or searxng; share off, tailscale or lan; executor and model true or false")
        if not running:
            raise ApiError("conflict", "Start Chat first")
        changes = []
        if want["search"] != now["search"]:
            if want["search"] == "searxng":
                changes += self.apps.searxng.plan_running()
            changes.append(change("Open WebUI", "search", now["search"], want["search"]))
        if want["executor"] != now["executor"]:
            if want["executor"]:
                self.apps.executor.endpoint()  # refuses now if it can't work
            changes.append(change("Open WebUI", "executor", now["executor"], want["executor"]))
            key = (None, MASK) if want["executor"] else (MASK, None)
            changes.append(change("Open WebUI", "executor key", *key))
        elif want["executor"] and self._executor_moved():
            changes.append(change("Open WebUI", "executor", rec.get("executor_url"), self.apps.executor.endpoint()[0]))
            changes.append(change("Open WebUI", "executor key", MASK, MASK))
        if want["model"] and not rec.get("model"):
            changes.append(change("Open WebUI", "model", None, f"{MODEL_ALIAS} at {self.apps.base_url}"))
        if want["share"] != now["share"]:
            changes.append(change("Open WebUI", "share", now["share"], want["share"]))
        if rec.get("issue") and not changes:
            changes.append(change("Open WebUI", "connection", "Needs attention", "Check again"))
        want["changes"] = {c["key"] for c in changes}
        # Asked for explicitly, so do it even if our record says it's connected
        want["rewire"] = body.get("model") is True or bool(want["changes"] & {"model", "connection"})
        return want, changes

    def questions(self, want: dict[str, Any]) -> list[tuple[str, str, str]]:
        if want["share"] != "lan" or "share" not in want["changes"]:
            return []
        return [(
            "lan_http_warning",
            "Everyone on your local network will be able to reach the sign-in page. The connection isn't encrypted, so others "
            f"on the network could read passwords and chats. You may also need to open port {self.rec.get('port')} in your firewall. "
            "Tailscale is safer.", "Share anyway",
        )]

    def configure(self, job: Job, want: dict[str, Any]) -> None:
        job.update(phase="configuring", message="Changing Open WebUI's settings")
        if want["rewire"] or want["changes"] & {"search", "executor"}:
            token = self._sign_in()
            if want["rewire"]:
                self._connect_model(token)
            if "search" in want["changes"]:
                if want["search"] == "searxng":
                    self.apps.searxng.ensure_running(job)
                self._set_search(token, want["search"])
            if "executor" in want["changes"]:
                self._set_executor(token, want["executor"])
        if "share" in want["changes"]:
            self._tailscale_off(job)
            self._bring_up(job, want["share"])

    # ---- Admin API ----

    def _call(self, token: str, method: str, path: str, body: Any = None) -> Any:
        code, data = http_json(method, self.url + path, body, token)
        if code != 200 or not isinstance(data, dict):
            raise JobFailed(f"Open WebUI refused a settings change ({method} {path}: {code or 'no answer'})", "app_refused")
        return data

    def _sign_in(self) -> str:
        if self.external_url:
            token = self.store.secret(EXTERNAL_TOKEN)
            code = http_json("GET", f"{self.url}/openai/config", token=token)[0] if token else 401
            if token and code == 200:
                return token
            if code in (401, 403):
                raise JobFailed(SIGNED_OUT, "needs_action")
            raise self.no_answer(self.url, code)
        code, data = http_json(
            "POST", f"{self.url}/api/v1/auths/signin", {"email": EMAIL, "password": self.store.secret(PASSWORD) or ""}
        )
        if code == 200 and isinstance(data, dict) and data.get("token"):
            return data["token"]
        if code is None or code >= 500 or code == 429:
            raise JobFailed("Open WebUI isn't answering. Try again in a moment.", "not_answering")
        raise JobFailed(LOGIN_FAILED, "needs_action")

    def _connect_model(self, token: str) -> None:
        now = self._call(token, "GET", "/openai/config")
        urls, keys = list(now.get("OPENAI_API_BASE_URLS") or []), list(now.get("OPENAI_API_KEYS") or [])
        configs = dict(now.get("OPENAI_API_CONFIGS") or {})
        keys += [""] * (len(urls) - len(keys))
        ours = next((i for i, url in enumerate(urls) if url.rstrip("/") == self.apps.base_url), None)
        if ours is None:
            ours = len(urls)
            urls.append(self.apps.base_url)
            keys = [*keys[:ours], API_KEY]
        keys[ours] = keys[ours] or API_KEY
        if self.external_url and now.get("ENABLE_OPENAI_API") is False:
            # The user turned all of these off with one switch. It must be on for ours, so theirs are turned off one by one.
            for i in range(len(urls)):
                configs[str(i)] = {**(configs.get(str(i)) or configs.get(urls[i]) or {}), "enable": i == ours}
        config = configs.get(str(ours)) or {}
        if config.get("enable") is False:
            configs[str(ours)] = {**config, "enable": True}
        new = {**now, "ENABLE_OPENAI_API": True, "OPENAI_API_BASE_URLS": urls, "OPENAI_API_KEYS": keys, "OPENAI_API_CONFIGS": configs}
        if new != now:
            self._call(token, "POST", "/openai/config/update", new)
        self.save(model=True)

    def _set_search(self, token: str, engine: str) -> None:
        web: dict[str, Any] = {"ENABLE_WEB_SEARCH": engine != "off"}
        if engine != "off":
            web["WEB_SEARCH_ENGINE"] = engine
        if engine == "searxng":
            web["SEARXNG_QUERY_URL"] = f"{self.apps.searxng.url}/search?q=<query>"
        # It only changes the settings that are sent
        self._call(token, "POST", "/api/v1/retrieval/config/update", {"web": web})
        now = self._call(token, "GET", "/api/v1/retrieval/config").get("web") or {}
        if any(now.get(k) != v for k, v in web.items()):
            raise JobFailed("Open WebUI didn't keep the web search setting", "app_refused")
        self.save(search=engine)
        self.store.set(web_search=engine)

    def _check_search(self) -> str:
        """
        What search is set to in Open WebUI itself, where the user may have changed it, and our record brought up to date
        with that. If it can't be asked, as after a changed password, what our record says.
        """
        try:
            return self._read_search(self._sign_in())
        except JobFailed:
            return self.rec.get("search", "off")

    def _read_search(self, token: str) -> str:
        web = self._call(token, "GET", "/api/v1/retrieval/config").get("web") or {}
        engine = web.get("WEB_SEARCH_ENGINE") if web.get("ENABLE_WEB_SEARCH") else "off"
        ours = engine != "searxng" or str(web.get("SEARXNG_QUERY_URL")).startswith(self.apps.searxng.url + "/")
        found = engine if engine in SEARCH and ours else OTHER_SEARCH
        self.save(search=found)
        self.store.set(web_search=found)
        return found

    @property
    def _connectors_path(self) -> str:
        """The user's own may be older, where it has the second name. Newer versions still answer to that."""
        return "/api/v1/configs/" + ("tool_servers" if self.external_url else "connectors")

    def _connectors(self, token: str) -> list[dict[str, Any]]:
        return list(self._call(token, "GET", self._connectors_path).get("TOOL_SERVER_CONNECTIONS") or [])

    def _read_executor(self, token: str) -> None:
        listed = {c.get("url") for c in self._connectors(token)}
        found = next((u for u in (self.apps.executor.url + "/mcp", self.rec.get("executor_url")) if u and u in listed), None)
        self.save(executor=True if found else None, executor_url=found)

    def _executor_moved(self) -> bool:
        """Whether Open WebUI still has an earlier Executor, and the user has connected their own since."""
        external = self.apps.executor.external_url
        return bool(external) and self.rec.get("executor_url") != f"{external}/mcp"

    def _set_executor(self, token: str, on: bool) -> None:
        url, key = self.apps.executor.endpoint() if on else (None, None)
        others = [c for c in self._connectors(token) if c.get("url") not in {url, self.rec.get("executor_url")} - {None}]
        if on:
            taken = {(c.get("info") or {}).get("id") for c in others}
            ours = {
                "type": "mcp", "url": url, "path": "", "auth_type": "bearer" if key else "none", "key": key, "config": {"enable": True},
                "info": {"id": "exl3-executor" if "executor" in taken else "executor", "name": "Executor"},
            }
            others.append(ours)
        self._call(token, "POST", self._connectors_path, {"TOOL_SERVER_CONNECTIONS": others})
        self.save(executor=on or None, executor_url=url)

    # ---- Tailscale ----

    @staticmethod
    def _tailscale(*args: str) -> dict[str, Any]:
        code, out, err = run(["tailscale", *args, "--json"])
        if code == 127:
            raise JobFailed("Tailscale isn't installed on this computer", "unavailable")
        try:
            data = json.loads(out or "{}") if code == 0 else None
        except ValueError:
            data = None
        if not isinstance(data, dict):
            raise JobFailed(f"Tailscale isn't ready: {err.strip()[:200] or 'it gave no status'}", "unavailable")
        return data

    def _shared(self, host: str) -> tuple[set[int], dict[int, str]]:
        """Ports `tailscale serve` uses for anything, and what the plain proxies among them point to."""
        config = self._tailscale("serve", "status")

        def port_of(name: str) -> int | None:
            number = name.rpartition(":")[2]
            return int(number) if re.fullmatch(r"[0-9]{1,5}", number) else None

        used: set[int | None] = set()
        proxies: dict[int, str] = {}
        for part in (config, *(config.get("Foreground") or {}).values()):
            used |= {port_of(name) for key in ("TCP", "Web", "AllowFunnel") for name in part.get(key) or {}}
        public = {name for name, on in (config.get("AllowFunnel") or {}).items() if on}
        for name, site in (config.get("Web") or {}).items():
            handlers, port = site.get("Handlers") or {}, port_of(name)
            if port is None or name.rpartition(":")[0] != host or name in public or list(handlers) != ["/"]:
                continue
            if (handlers["/"] or {}).get("Proxy"):
                proxies[port] = handlers["/"]["Proxy"]
        return used - {None}, proxies

    def _tailscale_host(self) -> str:
        status = self._tailscale("status")
        host = ((status.get("Self") or {}).get("DNSName") or "").rstrip(".")
        if status.get("BackendState") != "Running" or not host:
            raise JobFailed("Tailscale isn't connected. Sign in to it first.", "unavailable")
        return host

    def _tailscale_address(self, port: int) -> tuple[str, int]:
        host = self._tailscale_host()
        used, proxies = self._shared(host)
        same = next((p for p, target in proxies.items() if target == f"http://127.0.0.1:{port}"), None)
        https_port = same or next((p for p in range(port, 65536) if p not in used), None)
        if https_port is None:
            raise JobFailed(f"All Tailscale ports from {port} up are in use", "unavailable")
        return host, https_port

    def _tailscale_on(self, job: Job, port: int, https_port: int) -> None:
        target = f"http://127.0.0.1:{port}"
        host = self._tailscale_host()
        used, proxies = self._shared(host)  # again: the container took a while to start
        if proxies.get(https_port) == target:
            self.save(tailscale_port=https_port)  # shared already: ours to turn off too, or Off wouldn't be off
            return
        if https_port in used:
            raise JobFailed(f"Something else is now shared on Tailscale port {https_port}. Try again.", "conflict")
        code, out = self.execute(job, ["tailscale", "serve", "--bg", f"--https={https_port}", target], timeout=20)
        if code == 0 and self._shared(host)[1].get(https_port) == target:
            self.save(tailscale_port=https_port)
            return
        visit = re.search(r"https://login\.tailscale\.com/\S+", out)
        if visit:
            raise JobFailed("Tailscale Serve is off for your tailnet. Turn it on, then share again.", "needs_action", "Open this link", visit.group(0))
        if re.search(r"access denied|operator|permission", out, re.I):
            raise JobFailed(
                "Tailscale only lets an administrator share from this computer. Allow your account, then share again.",
                "needs_action", "Run this in a terminal", f"sudo tailscale set --operator={getpass.getuser()}",
            )
        raise JobFailed(f"Tailscale couldn't share Chat: {self.reason(out) or 'no reason given'}", "share_failed")

    def _unshare(self, job: Job) -> None:
        try:
            self._tailscale_off(job)
        except JobFailed as exc:
            job.log(f"Chat is still listed in Tailscale: {exc}")  # tried again at the next start, stop or change

    def _tailscale_off(self, job: Job) -> None:
        """Remove the entry we made, if it still points to us."""
        rec = self.rec
        https_port = rec.get("tailscale_port")
        if https_port is None:
            return
        if self._shared(self._tailscale_host())[1].get(https_port) == f"http://127.0.0.1:{rec.get('port')}":
            self.must(job, ["tailscale", "serve", f"--https={https_port}", "off"], "Couldn't stop sharing on Tailscale", timeout=20)
        self.save(tailscale_port=None)


def lan_address() -> str:
    """This computer's address on the network it reaches others through. Connecting a UDP socket sends nothing."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect(("192.0.2.1", 9))
            address = s.getsockname()[0]
        except OSError:
            address = "127.0.0.1"
    if address.startswith("127."):
        raise JobFailed("This computer isn't connected to a network", "unavailable")
    return address
