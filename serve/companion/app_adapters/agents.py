"""Hermes and OpenClaw: agents with settings files of their own, which only their own commands change."""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import tempfile
from pathlib import Path
from typing import Any

from .. import MODEL_ALIAS, ApiError
from ..jobs import Job, JobFailed
from ..state import write_private
from .base import API_KEY, MASK, Adapter, Change, ConfigFiles, change

MODES = ("add", "default")
HERMES_MIN_CONTEXT = 64_000
ENV_KEY = "EXL3_EXECUTOR_KEY"
REDACTED = "__OPENCLAW_REDACTED__"


def dig(data: Any, *path: str) -> Any:
    for part in path:
        data = data.get(part) if isinstance(data, dict) else None
    return data


class Agent(Adapter):
    command: str
    folder: str
    installer: tuple[str, tuple[str, ...]]
    installer_changes: str  # for the user, before it runs
    config_names: tuple[str, ...]
    model_ref = f"exl3/{MODEL_ALIAS}"  # what the agent calls our model once it is added
    backs_up = True

    @property
    def target(self) -> str:
        return f"~/{self.folder}/{self.config_names[0]}"

    @property
    def files(self) -> ConfigFiles:
        return ConfigFiles(self, [self.home / self.folder / name for name in self.config_names])

    @property
    def binary(self) -> str:
        path = self.find(self.command)
        if path is None:
            raise ApiError("conflict", f"Install {self.name} first")
        return path

    def paste(self) -> list[dict[str, str]]:
        """
        One command that adds our model to an agent we don't manage: one we can't find, such as under another user, or one
        its user would rather change themselves. It has to run on this computer, the only one that reaches our address. It
        only adds a model to choose, so their default stays. Empty until a model has run once, because the agent has to
        know how much the model can read.
        """
        if self.rec.get("mode") or self.rec.get("owned"):
            return []
        context, vision = self.models.limits(ask=False)
        if context is None:
            return []
        try:
            self.require_context(context)
        except ApiError:
            return []
        found = self.find(self.command)
        label = "Or paste this in a terminal" if found else f"Already use {self.name} on this computer? Paste this in a terminal"
        tool = shlex.quote(found or self.command)  # one that we found may not be on the user's PATH
        write = self.paste_command(tool, context, bool(vision))
        # Works in bash, zsh and fish. Any provider with this name that isn't exactly ours is left alone; ours is brought up
        # to date. Both agents print an object if there is one, and OpenClaw prints its error as an object too. sed drops
        # what is nested in it, such as models. Both refuse to change a settings file that they can't read.
        section, field = self.paste_check
        ours = shlex.quote(f'"{field}":"{self.apps.base_url}"')
        theirs = (
            f"{tool} config get {section} --json 2>/dev/null | tr -d ' \\n' | grep '^{{' | "
            "sed -E ':a;s/(.)\\{[^{}]*\\}/\\1/;ta' | "
            f"grep -vE '^.(\"ok\":false|\"error\":)' | grep -vF {ours}"
        )
        done = f"Added. Pick {self.model_ref} in {self.name}. After you switch models in EXL3 Companion, paste this again."
        failed = (
            f"Not added, or not completely. Either {self.name} isn't installed here, or it already has a provider named exl3, "
            "which was left alone, or it refused a setting (see above)."
        )
        command = f'test -z "$({theirs})" && {write} && echo {shlex.quote(done)} || echo {shlex.quote(failed)}'
        return [{"label": f"{label}, then pick {self.model_ref}", "command": command}]

    paste_check: tuple[str, str]  # where our provider is, and its field with the address

    def paste_command(self, tool: str, context: int, vision: bool) -> str:
        raise NotImplementedError

    def entry(self) -> dict[str, Any]:
        return {**self._entry(), "commands": self.paste()}

    def _entry(self) -> dict[str, Any]:
        rec = self.rec
        wired = {
            "model": bool(rec.get("mode")), "executor": bool(rec.get("executor")), "search": rec.get("search", "off"),
            "mode": rec.get("mode"),
        }
        undo = ["undo"] if rec.get("undo") else []
        if self.find(self.command) is None:
            if rec.get("issue"):
                return self.row("needs_action", actions=["install"], notice=rec["issue"])
            old = (self.home / self.folder).is_dir()
            notice = f"Settings from an earlier install are in ~/{self.folder}. Installing keeps them." if old else None
            return self.row("not_installed", actions=["install"], notice=notice)
        notice = rec.get("sync_notice")
        if rec.get("owned"):
            return self.row("installed", owned=True, wired=wired, actions=["configure", *undo], notice=notice)
        mine = f"You already have {self.name}. Its settings only change when you review and apply changes here."
        return self.row("external", wired=wired, actions=["configure", *undo], notice=notice or mine)

    def install_questions(self) -> list[tuple[str, str, str]]:
        return self.ask_installer(self.installer[0], self.installer_changes)

    def install(self, job: Job) -> None:
        if self.find(self.command):
            raise JobFailed(f"You already have {self.name}", "conflict")
        existing = [p for p in self.files.paths if p.exists()]
        if existing:  # the installer may update them
            kept = Path(tempfile.mkdtemp(dir=self.store.root / "backups", prefix=f"before-{self.id}-install-"))
            for path in existing:
                shutil.copy2(path, kept / path.name)
            job.log(f"Copied your {self.name} settings to {kept}")
        url, args = self.installer
        self.run_installer(job, url, "bash", args)
        if self.find(self.command) is None:
            raise JobFailed(f"The installer finished, but there is no {self.command} command", "install_failed")
        self.save(owned=True, fresh=not existing or None)

    # ---- Settings ----

    def limits(self) -> tuple[int, bool]:
        context, vision = self.models.limits()
        if context is None:
            raise ApiError("conflict", f"Start a model first, so {self.name} can be told how much it can read")
        self.require_context(context)
        return context, bool(vision)

    def require_context(self, context: int) -> None:
        pass

    def plan(self, body: dict[str, Any]) -> tuple[dict[str, Any], list[Change]]:
        rec = self.rec
        want: dict[str, Any] = {
            "mode": body.get("mode", rec.get("mode") or ("default" if rec.get("fresh") else "add")),
            "executor": body.get("executor", bool(rec.get("executor"))),
            "search": body.get("search", "unchanged"),
        }
        if want["mode"] not in MODES or not isinstance(want["executor"], bool) or want["search"] not in ("unchanged", "searxng"):
            raise ApiError("bad_request", "mode must be add or default, executor true or false, and search unchanged or searxng")
        self.binary  # refuses if it isn't installed
        want["context"], want["vision"] = self.limits()
        changes = self.differences(want)
        want["reviewed"] = {c["key"] for c in changes}
        if want["search"] == "searxng":
            changes = [*self.apps.searxng.plan_running(), *changes]
        return want, changes

    def _executor_shown(self) -> str:
        """What the review says it will use. The user's own Executor is reached over HTTP, one of this computer by command."""
        if self.apps.executor.external_url:
            url, key = self.apps.executor.endpoint()
            return f"{url} (with its API key)" if key else url
        return f"{self.apps.executor.command()} mcp"

    def _executor_moved(self, now: Any) -> bool:
        """Whether the agent still has an earlier Executor from here, and the user has connected their own since."""
        external = self.apps.executor.external_url
        return bool(external and self.rec.get("executor")) and dig(now, "url") != f"{external}/mcp"

    def differences(self, want: dict[str, Any]) -> list[Change]:
        """What its settings file has now, against what we want there."""
        raise NotImplementedError

    def apply(self, job: Job, want: dict[str, Any], keys: set[str]) -> None:
        """Change these keys, which differences() found, and nothing else."""
        raise NotImplementedError

    def configure(self, job: Job, want: dict[str, Any]) -> dict[str, Any]:
        if want["search"] == "searxng":
            self.apps.searxng.ensure_running(job)
        with self.apps.changing:
            return self._configure(job, want)

    def _configure(self, job: Job, want: dict[str, Any]) -> dict[str, Any]:
        job.update(phase="configuring", message=f"Changing {self.name}'s settings")
        want["context"], want["vision"] = self.limits()  # a model may have started since the request
        keys = {c["key"] for c in self.differences(want)}
        unseen = sorted(keys - want["reviewed"])
        if unseen:
            raise JobFailed(f"{self.name}'s settings changed after you reviewed them ({unseen[0]}). Review the changes again.", "conflict")
        undo = self.files.begin()
        try:
            self.apply(job, want, keys)
            job.update(phase="verifying", message=f"Checking {self.name}'s settings")
            left = self.differences(want)
            if left:
                raise JobFailed(f"{self.name} didn't keep {left[0]['key']}", "app_refused")
        except BaseException:
            self.files.restore(undo)  # all or nothing
            shutil.rmtree(undo["folder"], ignore_errors=True)
            job.log(f"{self.name}'s settings were put back as they were")
            raise
        rec = self.rec
        self.files.finish(
            undo, mode=want["mode"], executor=want["executor"] or None, context=want["context"], vision=want["vision"],
            search="searxng" if want["search"] == "searxng" else rec.get("search"), sync_notice=None,
        )
        return {"backup": undo["folder"]}

    def undo(self, job: Job) -> None:
        with self.apps.changing:
            self.files.require_unchanged()  # only now can't a model start change them in between
            undo = self.rec["undo"]
            self.files.restore(undo)
            self.save(undo=None, sync_notice=None, **undo["before"])

    # ---- After a model switch ----

    def sync(self, job: Job, context: int, vision: bool) -> None:
        """The model's name stays the same, so an agent only learns its new size from us."""
        rec = self.rec
        if not rec.get("mode") or self.find(self.command) is None:
            return
        if (rec.get("context"), rec.get("vision")) == (context, vision) and not rec.get("sync_notice"):
            return
        files = self.files
        ours = files.unchanged()
        before = None
        try:
            self.require_context(context)
            before = files.begin(prune=False)
            job.update(message=f"Telling {self.name} about this model")
            self.resize(job, rec, context, vision)
        except BaseException as exc:
            if before:
                files.restore(before)  # all or nothing, and undo still matches what is there
                shutil.rmtree(before["folder"], ignore_errors=True)
            known = isinstance(exc, (ApiError, JobFailed, OSError))
            self.save(sync_notice=f"{self.name} still has the settings of an earlier model: {exc if known else 'the task was stopped'}")
            if not known:
                raise
            job.log(str(exc))
            return
        if ours:
            files.finish(rec["undo"])  # our own change mustn't look like the user's
        shutil.rmtree(before["folder"], ignore_errors=True)
        self.save(context=context, vision=vision, sync_notice=None)

    def resize(self, job: Job, rec: dict[str, Any], context: int, vision: bool) -> None:
        """Change the size it has for our model, and check that it kept it. Leaves an agent alone that uses another now."""
        raise NotImplementedError


class Hermes(Agent):
    id = "hermes"
    name = "Hermes"
    description = "A personal agent that can use your local model"
    command = "hermes"
    folder = ".hermes"
    config_names = ("config.yaml", ".env")
    installer = ("https://hermesagent.com/install.sh", ("--non-interactive", "--no-gateway-service"))
    installer_changes = "It installs Hermes in ~/.hermes and ~/.local/bin, and adds ~/.local/bin to PATH in your shell's startup files."

    def require_context(self, context: int) -> None:
        if context < HERMES_MIN_CONTEXT:
            raise ApiError("conflict", f"Hermes needs a model with at least 64,000 tokens of context. This one has {context:,}.")

    paste_check = ("providers.exl3", "api")

    def paste_command(self, tool: str, context: int, vision: bool) -> str:
        settings = self._model({"mode": "add", "context": context, "vision": vision})
        return " && ".join(
            f"{tool} config set {shlex.join([key, value if isinstance(value, str) else json.dumps(value)])}" for key, value in settings
        )

    def _get(self, key: str) -> Any:
        """None if it isn't set. Hermes masks keys and tokens."""
        code, out, _ = self.ask([self.binary, "config", "get", key, "--json"])
        try:
            return json.loads(out) if code == 0 else None
        except ValueError:
            return None

    def _set(self, job: Job, key: str, value: Any) -> None:
        text = value if isinstance(value, str) else json.dumps(value)
        self.must(job, [self.binary, "config", "set", key, text], f"Hermes refused {key}")

    def _model(self, want: dict[str, Any]) -> list[tuple[str, Any]]:
        """In this order: Hermes drops the context size when the provider, address or model changes."""
        if want["mode"] == "default":
            return [
                ("model.provider", "custom"), ("model.base_url", self.apps.base_url), ("model.api_key", API_KEY),
                ("model.default", MODEL_ALIAS), *self._size("model", want),
            ]
        return [
            ("providers.exl3.api", self.apps.base_url), ("providers.exl3.api_key", API_KEY),
            *self._size(f"providers.exl3.models.{MODEL_ALIAS}", want),
        ]

    @staticmethod
    def _size(prefix: str, want: dict[str, Any]) -> list[tuple[str, Any]]:
        return [(f"{prefix}.supports_vision", want["vision"]), (f"{prefix}.context_length", want["context"])]

    def _executor(self, now: Any, want: dict[str, Any]) -> str | None:
        """How Executor is connected: ours, theirs or not at all."""
        if not now:
            return None
        by_command = dig(now, "args") == ["mcp"] and Path(str(dig(now, "command"))).name == "executor"
        # want has the address if this job connected it over HTTP. Our record only says so once it is known to work.
        url = dig(now, "url")
        return "ours" if by_command or (url and (self.rec.get("executor") or url == want.get("executor_url"))) else "theirs"

    def differences(self, want: dict[str, Any]) -> list[Change]:
        section = "model" if want["mode"] == "default" else "providers.exl3"
        now = self._get(section)
        rows = []
        for key, value in self._model(want):
            before = dig(now, *key.removeprefix(section + ".").split("."))
            if key.endswith(".api_key"):
                if not before or rows:  # it's masked, so it can't be compared; it goes with the address
                    rows.append(change(self.target, key, MASK if before else None, MASK))
            elif before != value:
                rows.append(change(self.target, key, before, value))
        executor = self._get("mcp_servers.executor")
        state = self._executor(executor, want)
        if want["executor"] and (state is None or state == "ours" and self._executor_moved(executor)):
            rows.append(change(self.target, "mcp_servers.executor", "connected" if state else None, self._executor_shown()))
        elif want["executor"] and state == "theirs" or not want["executor"] and state == "theirs" and self.rec.get("executor"):
            raise ApiError("conflict", "Hermes already has an MCP server of yours named executor. It won't be changed.")
        elif not want["executor"] and state == "ours" and self.rec.get("executor"):
            rows.append(change(self.target, "mcp_servers.executor", "connected", None))
        if want["search"] == "searxng":
            for target, key, value in (
                (f"~/{self.folder}/.env", "SEARXNG_URL", self.apps.searxng.url), (self.target, "web.search_backend", "searxng"),
            ):
                before = self._get(key)
                if before != value:
                    rows.append(change(target, key, before or None, value))
        return rows

    def apply(self, job: Job, want: dict[str, Any], keys: set[str]) -> None:
        settings = self._model(want)
        changed = [(key, value) for key, value in settings if key in keys]
        for key, value in changed:
            self._set(job, key, value)
        # The size it had was right, but Hermes may have dropped it because of the changes above
        size = ("supports_vision", "context_length")
        for key, value in settings if changed else ():
            if key not in keys and key.endswith(size) and self._get(key) != value:
                self._set(job, key, value)
        if "mcp_servers.executor" in keys:
            if want["executor"]:
                self._connect_executor(job, want)
            else:
                self.must(job, [self.binary, "config", "unset", "mcp_servers.executor"], "Hermes couldn't disconnect Executor")
        if "SEARXNG_URL" in keys:
            self._set(job, "SEARXNG_URL", self.apps.searxng.url)
        if "web.search_backend" in keys:
            self._set(job, "web.search_backend", "searxng")

    def _connect_executor(self, job: Job, want: dict[str, Any]) -> None:
        name = "mcp_servers.executor"
        if self.apps.executor.external_url:
            self._executor_over_http(job, want, name)
        else:
            self._set(job, f"{name}.command", self.apps.executor.command())
            code, _ = self.execute(job, [self.binary, "config", "set", f"{name}.args", '["mcp"]'])
            if code or dig(self._get(name), "args") != ["mcp"]:
                # An older Hermes that only stores text here
                job.log("This Hermes doesn't take a list of arguments; connecting to Executor over HTTP instead")
                self._executor_over_http(job, want, name)
        self.must(job, [self.binary, "mcp", "test", "executor"], "Hermes couldn't reach Executor")

    def _executor_over_http(self, job: Job, want: dict[str, Any], name: str) -> None:
        """The key goes in .env and not on a command line, where every user of this computer could see it."""
        url, key = self.apps.executor.endpoint()
        if self._get(name):
            self.must(job, [self.binary, "config", "unset", name], "Hermes couldn't change its MCP servers")
        self._set(job, f"{name}.url", url)
        if key:
            self._write_env(ENV_KEY, key)
            self._set(job, f"{name}.headers.Authorization", f"Bearer ${{{ENV_KEY}}}")
        want["executor_url"] = url

    def _write_env(self, key: str, value: str) -> None:
        path = (self.home / self.folder / ".env").resolve()
        lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
        lines = [line for line in lines if not re.match(rf"\s*(export\s+)?{key}\s*=", line)]
        write_private(path, "\n".join([*lines, f"{key}={value}"]) + "\n")

    def resize(self, job: Job, rec: dict[str, Any], context: int, vision: bool) -> None:
        want = {"context": context, "vision": vision}
        if rec["mode"] == "default":
            now = self._get("model")
            route = (dig(now, "provider"), dig(now, "base_url"), dig(now, "default"))
            if route != ("custom", self.apps.base_url, MODEL_ALIAS):
                job.log("Hermes uses another model now, so its settings were left alone")
                return
            settings = self._size("model", want)
        else:
            now = self._get("providers.exl3")
            if dig(now, "api") != self.apps.base_url:
                job.log("Hermes doesn't have the local model any more, so its settings were left alone")
                return
            settings = self._size(f"providers.exl3.models.{MODEL_ALIAS}", want)
        for key, value in settings:
            if self._get(key) != value:
                self._set(job, key, value)
                if self._get(key) != value:
                    raise JobFailed(f"Hermes didn't keep {key}", "app_refused")


class OpenClaw(Agent):
    id = "openclaw"
    name = "OpenClaw"
    description = "An agent you can reach from messaging apps"
    command = "openclaw"
    folder = ".openclaw"
    config_names = ("openclaw.json",)
    # Not install.sh: that one needs administrator rights if Node.js is missing or old, and this only if Git is missing
    installer = ("https://openclaw.ai/install-cli.sh", ("--no-onboard",))
    installer_changes = "It installs OpenClaw, with a Node.js of its own, in ~/.openclaw."

    def plan(self, body: dict[str, Any]) -> tuple[dict[str, Any], list[Change]]:
        if (self.home / self.folder / self.config_names[0]).is_symlink():
            raise ApiError("conflict", f"{self.target} is a symlink, and OpenClaw doesn't change settings through one")
        return super().plan(body)

    paste_check = ("models.providers.exl3", "baseUrl")

    def paste_command(self, tool: str, context: int, vision: bool) -> str:
        provider = {**self._provider(None, context, vision), "apiKey": API_KEY}
        patch = json.dumps({"models": {"providers": {"exl3": provider}}}, separators=(",", ":"))
        return f"printf '%s\\n' {shlex.quote(patch)} | {tool} config patch --stdin"

    def _get(self, path: str) -> Any:
        """None if it isn't set. OpenClaw hides secrets."""
        code, out, _ = self.ask([self.binary, "config", "get", path, "--json"])
        try:
            return json.loads(out) if code == 0 else None
        except ValueError:
            return None

    def _provider(self, now: Any, context: int, vision: bool) -> dict[str, Any]:
        models = [m for m in dig(now, "models") or [] if isinstance(m, dict)]
        mine = next((m for m in models if m.get("id") == MODEL_ALIAS), {})
        model = {
            "name": "EXL3 (local)", "reasoning": True, "cost": {"input": 0, "output": 0, "cacheRead": 0, "cacheWrite": 0},
            "maxTokens": 16384, **mine,
            "id": MODEL_ALIAS, "input": ["text", "image"] if vision else ["text"], "contextWindow": context,
        }
        others = [m for m in models if m is not mine]
        if REDACTED in json.dumps(others) + json.dumps(mine):
            raise ApiError("conflict", "OpenClaw's exl3 provider has models with secrets of their own. It won't be changed.")
        # A patch replaces lists whole, so models the user added here are sent back with ours
        return {
            "baseUrl": self.apps.base_url, "api": "openai-completions", "timeoutSeconds": 600, "models": [model, *others],
        }

    def _patch(self, want: dict[str, Any]) -> tuple[dict[str, Any], list[Change]]:
        """The settings that differ from now, as a patch and for the user to review. Neither has anything the other lacks."""
        rows: list[Change] = []
        patch: dict[str, Any] = {}

        def put(path: str, before: Any, value: Any, shown: Any = None) -> None:
            if before == value:
                return
            rows.append(change(self.target, path, before, shown or value))
            node = patch
            *parents, leaf = path.split(".")
            for part in parents:
                node = node.setdefault(part, {})
            node[leaf] = value

        now = self._get("models.providers.exl3")
        provider = self._provider(now, want["context"], want["vision"])
        put("models.mode", self._get("models.mode"), "merge")
        for key, value in provider.items():
            put(f"models.providers.exl3.{key}", dig(now, key), value)
        if not dig(now, "apiKey"):  # one that is there is hidden, and it may be the user's own
            put("models.providers.exl3.apiKey", None, API_KEY, MASK)
        if want["mode"] == "default":
            model = self._get("agents.defaults.model")
            before = model if isinstance(model, str) else dig(model, "primary")
            put("agents.defaults.model.primary", before, f"exl3/{MODEL_ALIAS}")
        if want["search"] == "searxng":
            put("tools.web.search.provider", self._get("tools.web.search.provider"), "searxng")
            base = "plugins.entries.searxng.config.webSearch.baseUrl"
            put(base, self._get(base), self.apps.searxng.url)
        return patch, rows

    def differences(self, want: dict[str, Any]) -> list[Change]:
        rows = self._patch(want)[1]
        now = self._get("mcp.servers.executor")
        by_command = Path(str(dig(now, "command"))).name == "executor" and dig(now, "args") == ["mcp"]
        url = dig(now, "url")  # as in Hermes._executor
        ours = by_command or bool(url) and (bool(self.rec.get("executor")) or url == want.get("executor_url"))
        if want["executor"] and (not now or ours and self._executor_moved(now)):
            rows.append(change(self.target, "mcp.servers.executor", "connected" if now else None, self._executor_shown()))
        elif now and not ours and (want["executor"] or self.rec.get("executor")):
            raise ApiError("conflict", "OpenClaw already has an MCP server of yours named executor. It won't be changed.")
        elif not want["executor"] and ours and self.rec.get("executor"):
            rows.append(change(self.target, "mcp.servers.executor", "connected", None))
        return rows

    def apply(self, job: Job, want: dict[str, Any], keys: set[str]) -> None:
        if want["search"] == "searxng" and any(k.startswith(("tools.", "plugins.")) for k in keys):
            # First: OpenClaw checks a plugin's settings against the plugin
            self.must(job, [self.binary, "plugins", "install", "@openclaw/searxng-plugin"],
                      "OpenClaw couldn't install its SearXNG plugin", timeout=600)
        patch = self._patch(want)[0]
        if patch:
            self._apply_patch(job, patch)
        if "mcp.servers.executor" in keys:
            if want["executor"] and self.apps.executor.external_url:
                self._executor_over_http(job, want)
            elif want["executor"]:
                # --no-probe: OpenClaw refuses to test a server while its gateway runs
                self.must(job, [
                    self.binary, "mcp", "add", "executor", "--command", self.apps.executor.command(), "--arg", "mcp", "--no-probe",
                ], "OpenClaw couldn't connect Executor")
            else:
                self.must(job, [self.binary, "mcp", "unset", "executor"], "OpenClaw couldn't disconnect Executor")
        self.must(job, [self.binary, "config", "validate"], "OpenClaw's settings aren't valid")

    def _executor_over_http(self, job: Job, want: dict[str, Any]) -> None:
        """In a file and not with `mcp add`, which would have the key on a command line."""
        url, key = self.apps.executor.endpoint()
        if self._get("mcp.servers.executor"):
            self.must(job, [self.binary, "mcp", "unset", "executor"], "OpenClaw couldn't change its MCP servers")
        server: dict[str, Any] = {"url": url, "transport": "streamable-http"}  # without it, it expects SSE
        if key:
            server["headers"] = {"Authorization": f"Bearer {key}"}
        self._apply_patch(job, {"mcp": {"servers": {"executor": server}}})
        want["executor_url"] = url

    def _apply_patch(self, job: Job, patch: dict[str, Any]) -> None:
        fd, name = tempfile.mkstemp(dir=self.store.root, prefix=".openclaw-", suffix=".json5")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(patch, f)  # JSON is JSON5
            argv = [self.binary, "config", "patch", "--file", name]
            self.must(job, [*argv, "--dry-run"], "OpenClaw refused the new settings")
            self.must(job, argv, "OpenClaw couldn't save the new settings")
        finally:
            Path(name).unlink(missing_ok=True)

    def resize(self, job: Job, rec: dict[str, Any], context: int, vision: bool) -> None:
        now = self._get("models.providers.exl3")
        if dig(now, "baseUrl") != self.apps.base_url:
            job.log("OpenClaw doesn't have the local model any more, so its settings were left alone")
            return
        models = self._provider(now, context, vision)["models"]
        if dig(now, "models") == models:
            return
        self._apply_patch(job, {"models": {"providers": {"exl3": {"models": models}}}})
        self.must(job, [self.binary, "config", "validate"], "OpenClaw's settings aren't valid")
        if dig(self._get("models.providers.exl3"), "models") != models:
            raise JobFailed("OpenClaw didn't keep the model's size", "app_refused")
