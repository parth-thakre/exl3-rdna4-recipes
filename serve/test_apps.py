#!/usr/bin/env python3
"""
Tests for the app adapters (serve/companion/apps.py and app_adapters/). Standard library only; no container engine,
network or real app needed.

    python3 serve/test_apps.py

The controller runs as in test_controller.py. Home is a temporary folder and PATH holds only fakes: podman, tailscale,
hermes, openclaw and executor here keep their state in files, and refuse what the real ones refuse. Open WebUI and
SearXNG are small HTTP servers that answer while their fake container runs.
"""

from __future__ import annotations

import contextlib
import http.server
import json
import os
import shutil
import stat
import subprocess
import sys
import time
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

from test_controller import ServerCase, TempCase, write

from companion import ApiError
from companion.app_adapters import base, open_webui
from companion import jobs
from companion.jobs import Cancelled, JobFailed
from companion.proc import stream

LABEL = {"io.exl3.companion": "1"}
EXECUTOR_KEY = "local-key-7f3a9c"
RUN_IT = {"confirm": ["remote_installer"]}
CONTEXT = 261888

FAKE_HEAD = f"""#!{sys.executable} -IS
import json, os, sys
from pathlib import Path
HERE = Path(@BIN@)
HOME = Path(os.environ["HOME"])
args = sys.argv[1:]
name = Path(sys.argv[0]).name
with open(HERE / "app-calls", "a") as f:
    f.write(json.dumps([name, *args]) + "\\n")
def load(path, default):
    return json.loads(path.read_text()) if path.exists() else default
def flag(text):
    return (HERE / text).exists()
def fail(text, code=1):
    print(text, file=sys.stderr); sys.exit(code)
"""

FAKE_PODMAN = FAKE_HEAD + """
db, vols = HERE / "containers.json", HERE / "volumes.json"
containers, volumes = load(db, {}), load(vols, {})
if args[0] == "--version": print("podman version 6.2.1")
elif args[0] == "info": print("crun")
elif args[0] == "inspect":
    if args[-1] == "exl3-rdna4":
        model = HERE / "container.json"
        print(model.read_text()) if model.exists() else sys.exit(1)
    elif args[-1] in containers:
        c = containers[args[-1]]
        print(json.dumps([{"Config": {"Labels": c["labels"]}, "State": {"Running": c["running"]}}]))
    else: fail("no such container")
elif args[0] == "ps":
    print(json.dumps([{"Names": [n], "Image": c["image"], "State": "running" if c["running"] else "exited", "Labels": c["labels"]}
                      for n, c in containers.items()]))
elif args[:2] == ["image", "inspect"]: sys.exit(0 if flag("pulled") else 1)
elif args[0] == "pull": (HERE / "pulled").touch(); print("Copying blob 1"); print("pulled")
elif args[0] == "volume":
    if args[1] == "inspect":
        if args[2] not in volumes: fail("no such volume")
        print(json.dumps([{"Labels": volumes[args[2]]}]))
    else: volumes[args[-1]] = dict([args[args.index("--label") + 1].split("=")]); vols.write_text(json.dumps(volumes))
elif args[0] == "run":
    n = args[args.index("--name") + 1]
    if n in containers: fail("name in use")
    label = dict([args[args.index("--label") + 1].split("=")]) if "--label" in args else {}
    env = Path(args[args.index("--env-file") + 1]).read_text() if "--env-file" in args else ""
    containers[n] = {"image": args[-1], "running": not flag("crash"), "labels": label, "args": args,
                     "env": dict(l.split("=", 1) for l in env.splitlines())}
    db.write_text(json.dumps(containers)); print("abc")
elif args[0] in ("stop", "rm"):
    n = args[-1]
    if n == "exl3-rdna4": (HERE / "container.json").unlink(missing_ok=True) if args[0] == "rm" else None
    elif n not in containers: fail("no such container")
    else:
        if args[0] == "rm": del containers[n]
        else: containers[n]["running"] = False
        db.write_text(json.dumps(containers))
elif args[0] == "logs": print("starting up")
"""

FAKE_TAILSCALE = FAKE_HEAD + """
db = HERE / "serve.json"
config = load(db, {})
host = "pc.tail1234.ts.net"
if args == ["status", "--json"]:
    print(json.dumps({"BackendState": "Stopped" if flag("ts-down") else "Running", "Self": {"DNSName": host + "."}}))
elif args == ["serve", "status", "--json"]: print(json.dumps(config))
elif args[0] == "serve":
    if flag("ts-denied"):
        fail("sending serve config: Access denied: serve config denied\\n\\nUse 'sudo tailscale serve' or 'sudo tailscale set --operator=$USER'")
    port = next(a for a in args if a.startswith("--https=")).split("=")[1]
    if args[-1] == "off":
        del config["TCP"][port]; del config["Web"][f"{host}:{port}"]
    else:
        config.setdefault("TCP", {})[port] = {"HTTPS": True}
        config.setdefault("Web", {})[f"{host}:{port}"] = {"Handlers": {"/": {"Proxy": args[-1]}}}
    db.write_text(json.dumps(config))
"""

FAKE_EXECUTOR = FAKE_HEAD + f"""
data = HOME / ".executor/v2/cli"
up = HERE / "executor-up"
if args == ["--version"]: print("executor v1.6.11" if flag("executor-v1") else "executor v2.0.0-beta.104")
elif args == ["service", "status"]: print("http://127.0.0.1:4312 (version 2.0.0-beta.104, process 42)" if up.exists() else "stopped")
elif args == ["service", "start"]:
    if not data.exists():
        data.mkdir(parents=True)
        if os.environ.get("EXECUTOR_KEY_STORAGE") == "file":
            (data / "keys.json").write_text(json.dumps({{"apiKey": "{EXECUTOR_KEY}", "encryptionKey": "00"}}))
    up.touch(); print("http://127.0.0.1:4312"); print("debug {EXECUTOR_KEY}")
elif args == ["service", "stop"]: up.unlink(missing_ok=True)
"""

# config.yaml holds JSON, which is YAML. Like the real one, it rewrites the file (losing comments), keeps keys in .env,
# masks them, and drops the context size when the provider, address or model changes.
FAKE_HERMES = FAKE_HEAD + """
path, env = HOME / ".hermes/config.yaml", HOME / ".hermes/.env"
path.parent.mkdir(exist_ok=True)
text = path.read_text() if path.exists() else ""
config = json.loads("\\n".join(l for l in text.splitlines() if not l.startswith("#")) or "{}")
def env_set(key, value):
    lines = [l for l in (env.read_text().splitlines() if env.exists() else []) if not l.startswith(key + "=")]
    env.write_text("\\n".join([*lines, f"{key}={value}"]) + "\\n")
def mask(v):
    if isinstance(v, dict): return {k: "exl***" if k == "api_key" else mask(x) for k, x in v.items()}
    return v
if args == ["--version"]: print("hermes 1.0")
elif args[:2] == ["config", "get"]:
    key = args[2]
    if key.isupper():
        found = dict(l.split("=", 1) for l in (env.read_text().splitlines() if env.exists() else []) if "=" in l).get(key)
        if found is None: fail("Config key not set")
        print(json.dumps(found)); sys.exit()
    node = config
    for part in key.split("."):
        if not isinstance(node, dict) or part not in node: fail(f"Config key not set: {key}")
        node = node[part]
    print(json.dumps(mask(node)))
elif args[:2] == ["config", "set"]:
    key, raw = args[2:4]
    if flag("hermes-refuses-" + key): fail(f"✗ {key} is managed")
    if key.isupper(): env_set(key, raw); sys.exit()
    try: value = json.loads(raw)
    except ValueError: value = raw
    if isinstance(value, list) and flag("hermes-old"): fail("✗ lists are not supported")
    if key.endswith(".api_key"): env_set(key.upper().replace(".", "_"), raw); value = "${" + key.upper().replace(".", "_") + "}"
    node = config
    *parents, leaf = key.split(".")
    for part in parents: node = node.setdefault(part, {})
    if key in ("model.provider", "model.base_url", "model.default") and node.get(leaf) != value: node.pop("context_length", None)
    node[leaf] = value
    path.write_text(json.dumps(config, indent=1)); print("✓ Set " + key)
elif args[:2] == ["config", "unset"]:
    node = config
    *parents, leaf = args[2].split(".")
    for part in parents: node = node[part]
    del node[leaf]; path.write_text(json.dumps(config, indent=1))
elif args[:2] == ["mcp", "test"]:
    sys.exit(3 if args[2] not in config.get("mcp_servers", {}) else 1 if flag("mcp-broken") else 0)
else: fail("unknown command")
"""

FAKE_OPENCLAW = FAKE_HEAD + """
path = HOME / ".openclaw/openclaw.json"
path.parent.mkdir(exist_ok=True)
config = load(path, {})
def merge(into, patch):
    for k, v in patch.items():
        if v is None: into.pop(k, None)
        elif isinstance(v, dict) and isinstance(into.get(k), dict): merge(into[k], v)
        else: into[k] = v
def check(c):
    if flag("openclaw-invalid"): fail("config schema validation failed: models")
    if "searxng" in c.get("plugins", {}).get("entries", {}) and not flag("plugin"): fail("unknown plugin searxng")
    for p in c.get("models", {}).get("providers", {}).values():
        if not p.get("baseUrl"): fail("custom model providers must declare baseUrl")
def hide(v):
    if isinstance(v, dict): return {k: "__OPENCLAW_REDACTED__" if k == "apiKey" else hide(x) for k, x in v.items()}
    return [hide(x) for x in v] if isinstance(v, list) else v
if args[:2] == ["config", "get"]:
    node = hide(config)
    for part in args[2].split("."):
        if not isinstance(node, dict) or part not in node: print(json.dumps({"error": "not set"})); sys.exit(1)
        node = node[part]
    print(json.dumps(node))
elif args[:3] in (["config", "patch", "--file"], ["config", "patch", "--stdin"]):
    merge(config, json.loads(Path(args[3]).read_text() if args[2] == "--file" else sys.stdin.read())); check(config)
    if "--dry-run" not in args: path.write_text(json.dumps(config, indent=1))
elif args == ["config", "validate"]:
    check(config)
    if flag("openclaw-invalid-later"): fail("invalid")
elif args[:2] == ["mcp", "add"]:
    if "--no-probe" not in args: fail("stop the gateway first")
    servers = config.setdefault("mcp", {}).setdefault("servers", {})
    if args[2] in servers: fail("MCP server already exists.")
    servers[args[2]] = {"command": args[args.index("--command") + 1], "args": [args[args.index("--arg") + 1]]}
    path.write_text(json.dumps(config, indent=1))
elif args[:2] == ["mcp", "unset"]: del config["mcp"]["servers"][args[2]]; path.write_text(json.dumps(config, indent=1))
elif args == ["plugins", "install", "@openclaw/searxng-plugin"]: (HERE / "plugin").touch()
else: fail("unknown command")
"""

TOOLS = ("bash", "sh", "env", "cat", "date", "mkdir", "head", "sleep", "dirname", "touch", "cp", "chmod", "rm", "mktemp")


class MockWebUI:
    """The admin API of Open WebUI, as in v0.14.3: the environment seeds an empty database, and only that."""

    def __init__(self, case: AppCase) -> None:
        self.case = case
        self.db: dict[str, Any] | None = None
        self.token = "jwt"

    def is_up(self) -> bool:
        return self.case.is_up("exl3-open-webui")

    def seed(self) -> dict[str, Any]:
        env = self.case.webui_env()
        return {
            "email": env["WEBUI_ADMIN_EMAIL"], "password": env["WEBUI_ADMIN_PASSWORD"],
            "openai": {
                "ENABLE_OPENAI_API": True, "OPENAI_API_BASE_URLS": [env["OPENAI_API_BASE_URL"]],
                "OPENAI_API_KEYS": [env["OPENAI_API_KEY"]], "OPENAI_API_CONFIGS": {},
            },
            "connectors": [],
            "web": {"ENABLE_WEB_SEARCH": env["ENABLE_WEB_SEARCH"] == "true", "WEB_SEARCH_ENGINE": "", "SEARXNG_QUERY_URL": "",
                    "BRAVE_SEARCH_API_KEY": "users-brave-key"},
        }

    def handle(self, method: str, path: str, body: Any, token: str) -> tuple[int, Any]:
        if not self.is_up():
            return 503, {}
        if self.db is None:
            self.db = self.seed()
        db = self.db
        if path == "/health":
            return 200, {"status": True}
        if path == "/api/v1/auths/signin":
            good = body == {"email": db["email"], "password": db["password"]}
            return (200, {"token": self.token}) if good else (400, {"detail": "wrong"})
        if token != f"Bearer {self.token}":
            return 401, {}
        route = (method, path)
        if route == ("GET", "/openai/config"):
            return 200, db["openai"]
        if route == ("POST", "/openai/config/update"):
            db["openai"] = body
            return 200, body
        if route == ("GET", "/api/v1/configs/connectors"):
            return 200, {"TOOL_SERVER_CONNECTIONS": db["connectors"]}
        if route == ("POST", "/api/v1/configs/connectors"):
            db["connectors"] = body["TOOL_SERVER_CONNECTIONS"]
            return 200, body
        if route == ("GET", "/api/v1/retrieval/config"):
            return 200, {"TOP_K": 3, "web": db["web"]}
        if route == ("POST", "/api/v1/retrieval/config/update"):
            db["web"].update(body["web"])  # model_dump(exclude_unset=True)
            return 200, {}
        return 404, {}


class TheirWebUI(MockWebUI):
    """The user's own, with settings of their own, an API key next to the sign-in, and only the older name for connectors."""

    KEY, SESSION = "sk-their-admin-api-key", "eyJ.their-session.token"

    def __init__(self, case: AppCase) -> None:
        super().__init__(case)
        self.token = self.SESSION
        self.reaches_us = True
        self.requests: list[tuple[str, str]] = []
        self.db = {
            "email": "me@example.test", "password": "their-own-password",
            "openai": {
                "ENABLE_OPENAI_API": True, "OPENAI_API_BASE_URLS": ["https://api.openai.com/v1", "https://api.anthropic.com/v1"],
                "OPENAI_API_KEYS": ["sk-their-openai-key", "sk-ant-their-key"],
                "OPENAI_API_CONFIGS": {"0": {"enable": True, "prefix_id": "oa"}, "1": {"enable": False}},
            },
            "connectors": [{"type": "openapi", "url": "http://tools", "auth_type": "none", "key": "", "config": {}}],
            "web": {"ENABLE_WEB_SEARCH": True, "WEB_SEARCH_ENGINE": "brave", "SEARXNG_QUERY_URL": "", "BRAVE_SEARCH_API_KEY": "their-brave-key"},
        }

    def is_up(self) -> bool:
        return True

    def handle(self, method: str, path: str, body: Any, token: str) -> tuple[int, Any]:
        self.requests.append((method, path))
        if path == "/api/v1/configs/connectors":
            return 404, {}
        if token == f"Bearer {self.KEY}":
            token = f"Bearer {self.token}"
        if path == "/openai/verify" and token == f"Bearer {self.token}":
            assert body == {"url": self.case.base_url, "key": "exl3-local"}, body
            return (200, {"data": []}) if self.reaches_us else (500, {"detail": "Server Connection Error"})
        return super().handle(method, path.replace("/tool_servers", "/connectors"), body, token)


class AppCase(ServerCase):
    def setUp(self) -> None:
        super().setUp()
        self.home = self.tmp / "home"
        self.home.mkdir(exist_ok=True)
        for tool in TOOLS:
            real = shutil.which(tool)
            assert real, tool
            (self.bin / tool).symlink_to(real)
        self.fake("podman", FAKE_PODMAN)
        self.fake("tailscale", FAKE_TAILSCALE)
        env = mock.patch.dict(os.environ, PATH=str(self.bin))  # nothing real can be reached by name
        env.start()
        self.addCleanup(env.stop)

        self.webui = MockWebUI(self)
        self.search_formats = ("html", "json")
        self.searches: list[str] = []
        self.base_url = f"http://127.0.0.1:{self.port}/v1"
        self.webui_port, self.search_port = self.http(self.webui.handle), self.http(self.search)
        self.busy: set[int] = set()
        self.installers: dict[str, bytes] = {}
        self.downloads: list[str] = []
        self.apps = self.state.apps
        for patch in (
            mock.patch.object(base, "port_free", lambda port: port not in self.busy),
            mock.patch("companion.app_adapters.searxng.port_free", lambda port: port not in self.busy),
            mock.patch.object(base, "POLL_S", 0.02),
            mock.patch.object(base, "download", self.download),
            mock.patch.object(open_webui, "lan_address", lambda: "192.168.1.20"),
            mock.patch.object(self.apps.chat, "first_port", self.webui_port, create=True),
            mock.patch.object(self.apps.searxng, "first_port", self.search_port, create=True),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    # ---- Fakes ----

    def fake(self, name: str, source: str, folder: Path | None = None) -> Path:
        return write((folder or self.bin) / name, source.replace("@BIN@", repr(str(self.bin))), 0o755)

    def http(self, handle: Any) -> int:
        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                size = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(size)) if size else None
                code, data = handle(self.command, self.path, body, self.headers.get("Authorization") or "")
                raw = json.dumps(data).encode()
                self.send_response(code)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            do_POST = do_GET

            def log_message(self, *args: Any) -> None:
                pass

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.serve(server)
        return server.server_address[1]

    def search(self, method: str, path: str, body: Any, token: str) -> tuple[int, Any]:
        """As in searx/webapp.py: a query goes out to the search engines, and without one it says so."""
        if not self.is_up("exl3-searxng"):
            return 503, {}
        if "q=" in path:
            self.searches.append(path)
            return 200, {"results": []}
        if path == "/search?format=json":
            return (400, {"error": "No query"}) if "json" in self.search_formats else (403, {})
        return (200, "OK") if path == "/healthz" else (404, {})

    def download(self, url: str) -> bytes:
        self.downloads.append(url)
        return self.installers[url]

    def flag(self, name: str, on: bool = True) -> None:
        (self.bin / name).touch() if on else (self.bin / name).unlink()

    def calls(self, name: str) -> list[list[str]]:
        file = self.bin / "app-calls"
        rows = [json.loads(line) for line in file.read_text().splitlines()] if file.exists() else []
        return [row[1:] for row in rows if row[0] == name]

    def containers(self) -> dict[str, Any]:
        file = self.bin / "containers.json"
        return json.loads(file.read_text()) if file.exists() else {}

    def add_container(self, name: str, image: str, running: bool = False, labels: dict[str, str] = {}) -> dict[str, Any]:
        row = {"image": image, "running": running, "labels": labels, "args": ["theirs"]}
        write(self.bin / "containers.json", json.dumps({**self.containers(), name: row}))
        return row

    def is_up(self, name: str) -> bool:
        return self.containers().get(name, {}).get("running", False)

    def webui_env(self) -> dict[str, str]:
        return self.containers()["exl3-open-webui"]["env"]

    def password(self) -> str:
        return self.state.store.secret(open_webui.PASSWORD) or ""

    # ---- Requests ----

    def app(self, app_id: str, **kw: Any) -> dict[str, Any]:
        self.apps._forget()
        return next(a for a in self.get("/api/apps", **kw)["apps"] if a["id"] == app_id)

    def do(self, app_id: str, action: str, body: dict[str, Any] | None = None, want: str = "succeeded") -> dict[str, Any]:
        view = self.wait_job(self.post(f"/api/apps/{app_id}/{action}", body or {})["job_id"])
        self.assertEqual(view["state"], want, (view, self.get(f"/api/jobs/{view['id']}/logs")["lines"]))
        return view

    def refused(self, app_id: str, action: str, body: dict[str, Any] | None = None, status: int = 409) -> dict[str, Any]:
        return self.post(f"/api/apps/{app_id}/{action}", body or {}, status)["error"]

    def preview(self, app_id: str, **body: Any) -> dict[str, tuple[Any, Any]]:
        data = self.post(f"/api/apps/{app_id}/configure?dry_run=1", body, 200)
        for row in data["changes"]:
            self.assertEqual(set(row), {"target", "key", "from", "to"})
        return {row["key"]: (row["from"], row["to"]) for row in data["changes"]}

    def configure(self, app_id: str, want: str = "succeeded", confirm: tuple[str, ...] = (), **body: Any) -> dict[str, Any]:
        return self.do(app_id, "configure", {**body, "confirm": ["apply_changes", *confirm]}, want)

    def everything_written(self) -> str:
        """What a secret must never be in: job logs, job files, and every answer that needs no token."""
        texts = []
        for path in (self.tmp / "state/jobs").iterdir():
            with contextlib.suppress(FileNotFoundError):  # a job file's temporary copy, renamed since the listing
                texts.append(path.read_text())
        for path in ("/api/apps", "/api/jobs"):
            texts.append(self.request("GET", path, token=False)[2].decode())
        return "\n".join(texts)

    def executor_installed(self) -> None:
        self.fake("fake-executor", FAKE_EXECUTOR)
        self.installers["https://executor.sh/docs/install.sh"] = (
            f'#!/bin/sh\necho "$1" > "{self.bin}/executor-version"\n'
            'mkdir -p "$HOME/.local/bin" "$HOME/.executor/v2/runtime"\n'
            f'cp "{self.bin}/fake-executor" "$HOME/.local/bin/executor"\n'
        ).encode()
        self.do("executor", "install", RUN_IT)

    def paste(self, command: str) -> str:
        """Run it as the user would, in a shell of their own."""
        env = {"HOME": str(self.home), "PATH": f"{self.bin}:/usr/bin:/bin"}
        return subprocess.run(["bash", "-c", command], env=env, check=True, capture_output=True, text=True, timeout=30).stdout

    def last_ran(self, profile_id: str = "qwen4-256k") -> None:
        self.state.store.set(last_start={"profile_id": profile_id, "env": {}, "at": ""})


# ---------------------------------------------------------------------------
# Containers: Open WebUI and SearXNG
# ---------------------------------------------------------------------------


class OpenWebUITest(AppCase):
    def test_install_is_local_only_and_labelled(self) -> None:
        self.assertEqual(self.app("open-webui")["actions"], ["install", "connect"])
        self.do("open-webui", "install")
        env = self.webui_env()
        port = str(self.webui_port)
        self.assertEqual(
            {k: v for k, v in env.items() if k not in ("WEBUI_SECRET_KEY", "WEBUI_ADMIN_PASSWORD")},
            {
                "HOST": "127.0.0.1", "PORT": port, "CORS_ALLOW_ORIGIN": f"http://127.0.0.1:{port};http://localhost:{port}",
                "OPENAI_API_BASE_URL": self.base_url, "OPENAI_API_KEY": "exl3-local", "ENABLE_OLLAMA_API": "false",
                "DEFAULT_MODELS": "exl3-local", "ENABLE_WEB_SEARCH": "false", "ENABLE_VERSION_UPDATE_CHECK": "false",
                "WEBUI_ADMIN_EMAIL": "admin@localhost",
            },
        )
        self.assertGreaterEqual(len(env["WEBUI_ADMIN_PASSWORD"]), 20)
        self.assertFalse((self.tmp / "state/open-webui.env").exists(), "it has the password")
        args = self.containers()["exl3-open-webui"]["args"]
        for pair in (["--network", "host"], ["--restart", "unless-stopped"], ["--label", "io.exl3.companion=1"],
                     ["-v", "exl3-open-webui-data:/app/backend/data"]):
            self.assertEqual(args[args.index(pair[0]) + 1], pair[1])
        self.assertRegex(args[-1], r"^ghcr\.io/open-webui/open-webui@sha256:[0-9a-f]{64}$")
        self.assertNotIn(env["WEBUI_ADMIN_PASSWORD"], " ".join(args))
        app = self.app("open-webui")
        self.assertEqual((app["state"], app["owned"], app["url"], app["share"]), ("running", True, f"http://127.0.0.1:{port}", "off"))
        self.assertEqual(app["wired"], {"model": True, "executor": False, "search": "off"})
        self.assertEqual(app["actions"], ["open", "stop", "configure"])

    def test_sign_in_is_shown_until_saved_and_only_with_the_token(self) -> None:
        self.do("open-webui", "install")
        password = self.webui_env()["WEBUI_ADMIN_PASSWORD"]
        for _ in range(2):
            self.assertEqual(self.app("open-webui")["credentials_once"], {"email": "admin@localhost", "password": password})
        self.assertNotIn("credentials_once", self.app("open-webui", token=False))
        self.assertNotIn(password, self.everything_written())
        self.post("/api/apps/open-webui/acknowledge", {}, 200)
        self.assertNotIn("credentials_once", self.app("open-webui"))
        self.do("open-webui", "stop")
        self.do("open-webui", "start")
        self.assertEqual([k for k in self.webui_env() if "ADMIN" in k], [], "the account is there already")
        self.assertEqual(self.password(), password)
        self.assertNotIn("credentials_once", self.app("open-webui"))

    def test_a_first_start_that_fails_still_gets_its_account(self) -> None:
        """Without one, the first visitor could make themselves the administrator."""
        self.flag("crash")
        self.do("open-webui", "install", want="failed")
        self.assertFalse((self.tmp / "state/open-webui.env").exists())
        self.flag("crash", False)
        self.do("open-webui", "start")
        self.assertEqual(self.webui_env()["WEBUI_ADMIN_PASSWORD"], self.password())
        self.assertEqual(self.app("open-webui")["credentials_once"]["password"], self.password())

    def test_search_that_was_changed_in_open_webui(self) -> None:
        self.do("open-webui", "install")
        web = self.webui.db["web"]
        for engine, shown in (("duckduckgo", "duckduckgo"), ("brave", "other"), ("searxng", "other")):
            web.update(ENABLE_WEB_SEARCH=True, WEB_SEARCH_ENGINE=engine, SEARXNG_QUERY_URL="http://my.searx/search?q=<query>")
            self.assertEqual(self.preview("open-webui"), {}, "nothing was asked to change")
            self.assertEqual((self.app("open-webui")["wired"]["search"], self.get("/api/apps")["web_search"]), (shown, shown))
        self.assertEqual(self.preview("open-webui", search="off"), {"search": ("other", "off")})
        self.configure("open-webui", search="off")
        self.assertFalse(web["ENABLE_WEB_SEARCH"], "our record said it was off, so this used to do nothing")
        web.update(ENABLE_WEB_SEARCH=True, WEB_SEARCH_ENGINE="duckduckgo")
        self.do("open-webui", "stop")
        self.do("open-webui", "start")
        self.assertEqual(self.app("open-webui")["wired"]["search"], "duckduckgo")

    def test_the_users_own_copies_are_left_alone(self) -> None:
        mine = self.add_container("open-webui", "ghcr.io/open-webui/open-webui:v0.12.0", running=True)
        old = self.add_container("open-webui-prev-1214", "ghcr.io/open-webui/open-webui:main")
        app = self.app("open-webui")
        self.assertEqual((app["state"], app["owned"], app["actions"]), ("external", False, ["install", "connect"]))
        self.busy = {self.webui_port - 1}
        with mock.patch.object(self.apps.chat, "first_port", self.webui_port - 1):
            self.do("open-webui", "install")
        self.assertEqual(self.webui_env()["PORT"], str(self.webui_port), "the next free port")
        self.do("open-webui", "stop")
        got = self.containers()
        self.assertEqual((got["open-webui"], got["open-webui-prev-1214"]), (mine, old))

    def test_a_container_or_volume_with_our_name_but_no_label(self) -> None:
        theirs = self.add_container("exl3-open-webui", "ghcr.io/open-webui/open-webui:main")
        app = self.app("open-webui")
        self.assertEqual((app["state"], app["actions"]), ("external", ["connect"]))
        for action in ("install", "start", "stop"):
            self.assertEqual(self.refused("open-webui", action)["code"], "conflict")
        with self.assertRaises(JobFailed):
            self.apps.chat.remove()
        self.assertEqual(self.containers()["exl3-open-webui"], theirs)
        (self.bin / "containers.json").unlink()
        write(self.bin / "volumes.json", json.dumps({"exl3-open-webui-data": {}}))
        self.assertIn("volume", self.do("open-webui", "install", want="failed")["error"]["message"])
        self.assertEqual(self.containers(), {})

    def test_settings_are_merged_through_the_admin_api(self) -> None:
        self.do("open-webui", "install")
        self.executor_installed()
        db = self.webui.db
        db["openai"]["OPENAI_API_BASE_URLS"] = ["https://api.openai.com/v1"]
        db["openai"]["OPENAI_API_KEYS"] = ["sk-users-own-key"]
        db["openai"]["OPENAI_API_CONFIGS"] = {"0": {"enable": True, "prefix_id": "oa"}}
        theirs = {"type": "openapi", "url": "http://tools", "path": "openapi.json", "auth_type": "none", "key": "", "config": {}, "x": 1}
        db["connectors"] = [theirs]

        body = {"search": "duckduckgo", "executor": True, "share": "off"}
        rows = self.preview("open-webui", **body)
        self.assertEqual((rows["search"], rows["executor"]), (("off", "duckduckgo"), (False, True)))
        self.assertNotIn(EXECUTOR_KEY, json.dumps(rows))
        self.assertFalse(db["web"]["ENABLE_WEB_SEARCH"], "a dry run changes nothing")
        error = self.refused("open-webui", "configure", body)
        self.assertEqual((error["code"], error["confirm_code"]), ("needs_confirm", "apply_changes"))

        self.configure("open-webui", **body, model=True)
        self.assertEqual(db["openai"]["OPENAI_API_BASE_URLS"], ["https://api.openai.com/v1", self.base_url])
        self.assertEqual(db["openai"]["OPENAI_API_KEYS"], ["sk-users-own-key", "exl3-local"])
        self.assertEqual(db["openai"]["OPENAI_API_CONFIGS"], {"0": {"enable": True, "prefix_id": "oa"}})
        self.assertEqual((db["web"]["ENABLE_WEB_SEARCH"], db["web"]["WEB_SEARCH_ENGINE"]), (True, "duckduckgo"))
        self.assertEqual(db["web"]["BRAVE_SEARCH_API_KEY"], "users-brave-key")
        self.assertEqual(db["connectors"], [theirs, {
            "type": "mcp", "url": "http://127.0.0.1:4312/mcp", "path": "", "auth_type": "bearer", "key": EXECUTOR_KEY,
            "config": {"enable": True}, "info": {"id": "executor", "name": "Executor"},
        }])
        self.assertEqual(self.app("open-webui")["wired"], {"model": True, "executor": True, "search": "duckduckgo"})
        self.assertEqual(self.get("/api/apps")["web_search"], "duckduckgo")
        self.assertEqual(self.preview("open-webui", **body), {})

        self.configure("open-webui", search="off", executor=False, share="off")
        self.assertEqual((db["connectors"], db["web"]["ENABLE_WEB_SEARCH"]), ([theirs], False))
        self.assertNotIn(EXECUTOR_KEY, self.everything_written())

    def test_private_search_is_installed_when_chosen(self) -> None:
        self.do("open-webui", "install")
        self.assertEqual(self.preview("open-webui", search="searxng")["container"], ("not installed", "running"))
        self.configure("open-webui", search="searxng")
        self.assertEqual(self.webui.db["web"]["SEARXNG_QUERY_URL"], f"http://127.0.0.1:{self.search_port}/search?q=<query>")
        self.assertEqual(self.app("searxng")["state"], "running")

    def test_a_changed_password_needs_the_user(self) -> None:
        self.do("open-webui", "install")
        self.webui.db["password"] = "changed"
        view = self.configure("open-webui", "failed", search="duckduckgo")
        self.assertEqual(view["error"]["code"], "needs_action")
        app = self.app("open-webui")
        self.assertEqual((app["state"], app["wired"]["search"]), ("needs_action", "off"))
        self.assertIn("password", app["notice"]["message"])
        self.assertIn("stop", app["actions"])
        self.webui.db["password"] = self.password()
        self.assertEqual(list(self.preview("open-webui")), ["connection"])
        self.configure("open-webui")
        self.assertEqual(self.app("open-webui")["state"], "running")

    def test_share_on_the_local_network(self) -> None:
        self.do("open-webui", "install")
        volumes = (self.bin / "volumes.json").read_text()
        body = {"share": "lan", "confirm": ["apply_changes"]}
        self.assertEqual(self.refused("open-webui", "configure", body)["confirm_code"], "lan_http_warning")
        self.assertEqual(self.webui_env()["HOST"], "127.0.0.1")
        self.configure("open-webui", confirm=("lan_http_warning",), share="lan")
        env = self.webui_env()
        self.assertEqual(env["HOST"], "0.0.0.0")
        self.assertIn(f"http://192.168.1.20:{self.webui_port}", env["CORS_ALLOW_ORIGIN"].split(";"))
        self.assertEqual((self.bin / "volumes.json").read_text(), volumes)
        app = self.app("open-webui")
        self.assertEqual((app["share"], app["share_url"]), ("lan", f"http://192.168.1.20:{self.webui_port}"))
        self.configure("open-webui", share="off")
        self.assertEqual((self.webui_env()["HOST"], self.app("open-webui")["share_url"]), ("127.0.0.1", None))

    def test_a_slow_start_on_the_network_still_shows_as_shared(self) -> None:
        self.do("open-webui", "install")
        self.flag("crash")
        self.configure("open-webui", "failed", confirm=("lan_http_warning",), share="lan")
        self.assertEqual(self.app("open-webui")["share"], "lan")

    def test_share_on_tailscale_keeps_other_entries(self) -> None:
        host, port = "pc.tail1234.ts.net", self.webui_port
        theirs = {
            "TCP": {str(port): {"HTTPS": True}, "443": {"HTTPS": True}},
            "Web": {f"{host}:{port}": {"Handlers": {"/": {"Proxy": "http://127.0.0.1:9999"}}},
                    f"{host}:443": {"Handlers": {"/": {"Text": "hi"}}}},
            "AllowFunnel": {f"{host}:{port + 1}": True},
        }
        write(self.bin / "serve.json", json.dumps(theirs))
        self.do("open-webui", "install")
        self.configure("open-webui", share="tailscale")
        config = json.loads((self.bin / "serve.json").read_text())
        ours = f"{host}:{port + 2}"  # port is taken, and port + 1 is open to the internet
        self.assertEqual(config["Web"][ours]["Handlers"]["/"]["Proxy"], f"http://127.0.0.1:{port}")
        self.assertEqual(config["Web"][f"{host}:{port}"], theirs["Web"][f"{host}:{port}"])
        env = self.webui_env()
        self.assertEqual(env["HOST"], "127.0.0.1")
        self.assertIn(f"https://{ours}", env["CORS_ALLOW_ORIGIN"].split(";"), "its websocket checks the origin")
        self.assertEqual(self.app("open-webui")["share_url"], f"https://{ours}")
        self.do("open-webui", "stop")
        self.assertEqual(json.loads((self.bin / "serve.json").read_text()), theirs)
        self.do("open-webui", "start")
        self.assertEqual(self.app("open-webui")["share"], "tailscale")
        self.do("open-webui", "stop")
        self.flag("ts-down")
        self.do("open-webui", "start")
        self.assertEqual((self.app("open-webui")["state"], self.app("open-webui")["share"]), ("running", "off"))

    def test_an_entry_for_chat_that_is_there_already_is_turned_off_too(self) -> None:
        self.do("open-webui", "install")
        host, port = "pc.tail1234.ts.net", self.webui_port
        entry = {"TCP": {"443": {"HTTPS": True}}, "Web": {f"{host}:443": {"Handlers": {"/": {"Proxy": f"http://127.0.0.1:{port}"}}}}}
        write(self.bin / "serve.json", json.dumps(entry))
        self.configure("open-webui", share="tailscale")
        self.assertEqual(self.app("open-webui")["share_url"], f"https://{host}:443")
        self.configure("open-webui", share="off")
        self.assertEqual(json.loads((self.bin / "serve.json").read_text()), {"TCP": {}, "Web": {}})

    def test_tailscale_entries_in_an_unknown_form(self) -> None:
        host = "pc.tail1234.ts.net"
        odd = {"TCP": {"https": {}, "443": {}}, "Web": {host: {"Handlers": {"/": {"Proxy": "http://127.0.0.1:1"}}}, f"{host}:443": {"Handlers": {"/": None}}}}
        with mock.patch.object(self.apps.chat, "_tailscale", return_value=odd):
            self.assertEqual(self.apps.chat._shared(host), ({443}, {}))
        with mock.patch.object(self.apps.chat, "_tailscale_host", return_value=host), mock.patch.object(
            self.apps.chat, "_shared", return_value=(set(range(65530, 65536)), {})
        ), self.assertRaisesRegex(JobFailed, "in use"):
            self.apps.chat._tailscale_address(65530)

    def test_an_entry_that_could_not_be_removed_still_shows_as_shared(self) -> None:
        self.do("open-webui", "install")
        self.configure("open-webui", share="tailscale")
        self.flag("ts-down")
        self.do("open-webui", "stop")
        self.do("open-webui", "start")
        self.assertEqual(self.app("open-webui")["share"], "tailscale")
        self.flag("ts-down", False)
        self.configure("open-webui", share="off")
        self.assertEqual(json.loads((self.bin / "serve.json").read_text()), {"TCP": {}, "Web": {}})
        self.assertEqual(self.app("open-webui")["share"], "off")

    def test_tailscale_without_operator_rights(self) -> None:
        self.do("open-webui", "install")
        self.flag("ts-denied")
        error = self.configure("open-webui", "failed", share="tailscale")["error"]
        self.assertEqual(error["code"], "needs_action")
        self.assertIn("sudo tailscale set --operator=", error["action"]["command"])
        app = self.app("open-webui")
        self.assertEqual((app["state"], app["share"], app["share_url"]), ("needs_action", "off", None))
        self.assertTrue(self.is_up("exl3-open-webui"))

    def test_what_is_refused(self) -> None:
        self.assertEqual(self.refused("open-webui", "configure", {"search": "off"})["code"], "conflict")
        self.do("open-webui", "install")
        self.assertEqual(self.refused("open-webui", "install")["code"], "conflict")
        self.assertIn("Install Executor", self.refused("open-webui", "configure", {"executor": True})["message"])
        for bad in ({"search": "google"}, {"share": "public"}, {"executor": "yes"}, {"other": 1}):
            self.refused("open-webui", "configure", bad, 400)
        self.refused("open-webui", "undo")
        self.refused("open-webui", "install?dry_run=1", status=400)
        self.refused("nothing", "install", status=404)

    def test_a_container_that_stops_at_once(self) -> None:
        self.flag("crash")
        view = self.do("open-webui", "install", want="failed")
        self.assertEqual(view["error"]["code"], "not_answering")
        self.assertIn("starting up", self.get(f"/api/jobs/{view['id']}/logs")["lines"])


class SearXNGTest(AppCase):
    def test_install(self) -> None:
        self.do("searxng", "install")
        settings = self.tmp / "state/searxng/settings.yml"
        text = settings.read_text()
        self.assertRegex(text, r'secret_key: "[\w-]{40,}"')
        for line in ("use_default_settings: true", "  limiter: false", "    - html", "    - json"):
            self.assertIn(line, text.splitlines())
        # Readable in the container, where it isn't root, but not by other users here
        self.assertEqual((stat.S_IMODE(settings.stat().st_mode), stat.S_IMODE(settings.parent.stat().st_mode)), (0o644, 0o700))
        args = self.containers()["exl3-searxng"]["args"]
        self.assertEqual(args[args.index("-p") + 1], f"127.0.0.1:{self.search_port}:8080")
        self.assertEqual(args[args.index("-v") + 1], f"{settings}:/etc/searxng/settings.yml:ro,Z")
        self.assertEqual(args[args.index("--label") + 1], "io.exl3.companion=1")
        self.assertRegex(args[-1], r"^docker\.io/searxng/searxng@sha256:[0-9a-f]{64}$")
        self.assertEqual(self.app("searxng")["actions"], ["open", "stop"])
        self.refused("searxng", "configure", {}, 400)

    def test_the_json_api_must_answer(self) -> None:
        with mock.patch.object(self.apps.searxng, "answers", side_effect=[False, False, True]) as answers:
            self.do("searxng", "install")
        self.assertEqual(answers.call_count, 3)
        self.assertTrue(self.apps.searxng.answers())
        self.search_formats = ("html",)
        self.assertFalse(self.apps.searxng.answers(), "403, as without json in formats")

    def test_starting_searches_nothing(self) -> None:
        self.do("searxng", "install")
        self.do("searxng", "stop")
        self.do("searxng", "start")
        self.assertEqual(self.searches, [])

    def test_keeps_the_port_that_apps_use(self) -> None:
        self.do("searxng", "install")
        self.do("searxng", "stop")
        self.busy = {self.search_port}
        self.state.store.update_app("hermes", search="searxng")
        self.assertIn("Hermes", self.do("searxng", "start", want="failed")["error"]["message"])


# ---------------------------------------------------------------------------
# Executor
# ---------------------------------------------------------------------------


class ExecutorTest(AppCase):
    def test_install_start_stop(self) -> None:
        self.executor_installed()
        self.assertEqual((self.bin / "executor-version").read_text().strip(), "2.0.0-beta.104")
        app = self.app("executor")
        self.assertEqual((app["state"], app["owned"], app["url"]), ("running", True, "http://127.0.0.1:4312"))
        self.assertIn("approvals go to the model", app["notice"])
        self.assertEqual(app["commands"][0]["command"], f"claude mcp add --scope user executor -- {self.home}/.local/bin/executor mcp")
        self.assertEqual(self.apps.executor.endpoint(), ("http://127.0.0.1:4312/mcp", EXECUTOR_KEY))
        self.assertNotIn(EXECUTOR_KEY, self.everything_written(), "it is printed by the fake, and must be redacted")
        self.do("executor", "stop")
        self.assertEqual(self.app("executor")["actions"], ["start"])

    def test_starts_again_with_the_controller_if_it_was_on(self) -> None:
        self.executor_installed()
        up = self.bin / "executor-up"
        up.unlink()  # a reboot
        self.apps.resume()
        deadline = time.monotonic() + 10
        while not up.exists() and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertTrue(up.exists())
        while self.state.jobs.active(("start_app",)):
            time.sleep(0.02)
        self.do("executor", "stop")
        self.apps.resume()
        self.assertIsNone(self.state.jobs.active(("start_app",)))
        self.assertFalse(up.exists(), "the user turned it off")

    def test_an_existing_one_is_external(self) -> None:
        for make in (
            lambda: (self.home / ".executor/v2/cli").mkdir(parents=True),
            lambda: write(self.home / ".executor/data.db", "v1"),
            lambda: self.fake("executor", FAKE_EXECUTOR),
        ):
            shutil.rmtree(self.home / ".executor", ignore_errors=True)
            make()
            app = self.app("executor")
            self.assertEqual((app["state"], app["owned"]), ("external", False))
            self.assertNotIn("install", app["actions"])
            for action in ("install", "start", "stop"):
                self.assertEqual(self.refused("executor", action)["code"], "conflict")
        self.assertEqual(self.downloads, [])

    def test_version_1_is_not_connected(self) -> None:
        self.fake("executor", FAKE_EXECUTOR)
        self.flag("executor-v1")
        with self.assertRaisesRegex(ApiError, "version 1"):
            self.apps.executor.command()

    def test_running_an_installer_is_asked_first(self) -> None:
        for app_id, url in (
            ("executor", "https://executor.sh/docs/install.sh"), ("hermes", "https://hermesagent.com/install.sh"), ("openclaw", "https://openclaw.ai/install-cli.sh"),
        ):
            error = self.refused(app_id, "install")
            self.assertEqual((error["code"], error["confirm_code"], error["confirm"]), ("needs_confirm", "remote_installer", ["remote_installer"]))
            self.assertIn(url, error["message"])
            self.assertRegex(error["message"], r"It installs .+ in ~/\.|It installs OpenClaw with npm")
        self.assertEqual(self.downloads, [])

    def test_an_installer_cannot_use_sudo(self) -> None:
        self.fake("sudo", "#!/bin/bash\ntouch @BIN@/system-changed\n".replace("@BIN@", str(self.bin)))  # needs no password
        for command in ("sudo -n touch /etc/x", "pkexec true", 'bash -c "sudo apt-get install -y nodejs"'):
            self.installers["https://executor.sh/docs/install.sh"] = f"#!/bin/sh\nset -e\n{command}\n".encode()
            error = self.do("executor", "install", RUN_IT, want="failed")["error"]
            self.assertEqual((error["code"], error["action"]["command"]),
                             ("needs_action", "curl -fsSL https://executor.sh/docs/install.sh | sh -s -- 2.0.0-beta.104"))
        self.assertFalse((self.bin / "system-changed").exists())
        self.assertEqual(self.app("executor")["state"], "needs_action")

    def test_an_installer_shows_what_it_does_and_when_it_is_stuck(self) -> None:
        seen: list[str] = []
        real = jobs.Job.update
        def update(job: Any, **values: Any) -> None:
            seen.append(values.get("message") or "")
            real(job, **values)
        self.installers["https://executor.sh/docs/install.sh"] = (
            b"#!/bin/sh\necho '  python:  22.0%  16.0 MiB / 72.7 MiB'\nsleep 1\necho 'error: no space on the device'\n"
            b"echo 'network request failed; retrying in 2s (1/4)'\nexit 1\n"
        )
        with mock.patch.object(jobs.Job, "update", update), mock.patch.object(base, "QUIET_S", 0.3):
            view = self.do("executor", "install", RUN_IT, want="failed")
        self.assertIn("Installing Executor: python:  22.0%  16.0 MiB / 72.7 MiB", seen)
        self.assertTrue(any("slow or stuck" in m for m in seen), seen)
        self.assertIn("no space on the device", view["message"])  # and not the retry, which it got over

    def test_an_interrupted_install_is_not_the_users_own(self) -> None:
        self.fake("fake-executor", FAKE_EXECUTOR)
        self.installers["https://executor.sh/docs/install.sh"] = (
            '#!/bin/sh\nmkdir -p "$HOME/.local/bin" "$HOME/.executor/v2/runtime" "$HOME/.executor/tmp"\n'
            f'cp "{self.bin}/fake-executor" "$HOME/.local/bin/executor"\nexit 1\n'
        ).encode()
        self.do("executor", "install", RUN_IT, want="failed")
        self.assertEqual((self.app("executor")["state"], self.app("executor")["actions"]), ("not_installed", ["install", "connect"]))
        self.executor_installed()
        self.assertEqual((self.app("executor")["state"], self.app("executor")["owned"]), ("running", True))
        # The same leftovers, but put there long after our attempt: the user's
        self.state.store.update_app("executor", owned=None, installing=time.time() - 2 * base.INSTALL_TIMEOUT_S)
        self.assertEqual(self.app("executor")["state"], "external")

    def test_one_that_stopped_has_no_address(self) -> None:
        self.executor_installed()
        (self.bin / "executor-up").unlink()
        with self.assertRaisesRegex(ApiError, "Start Executor first"):
            self.apps.executor.endpoint()

    def test_one_that_never_worked_is_not_started_again(self) -> None:
        self.executor_installed()
        self.do("executor", "stop")
        with mock.patch.object(self.apps.executor, "_key", return_value=None):
            self.do("executor", "start", want="failed")
        self.assertIsNone(self.apps.executor.rec.get("enabled"))

    def test_bad_downloads_are_never_run(self) -> None:
        for data in (b"", b"<html>not found</html>", b"#!" + b"x" * base.MAX_INSTALLER):
            self.installers["https://executor.sh/docs/install.sh"] = data
            self.assertEqual(self.do("executor", "install", RUN_IT, want="failed")["error"]["code"], "download_failed")
        self.assertFalse((self.home / ".local").exists())


# ---------------------------------------------------------------------------
# Hermes and OpenClaw
# ---------------------------------------------------------------------------

HERMES_CONFIG = '# my settings\n{"model": {"provider": "openrouter", "default": "big/model", "context_length": 200000}, "ui": {"theme": "x"}}\n'
HERMES_ENV = "OPENROUTER_API_KEY=sk-or-users-secret\n"


class HermesTest(AppCase):
    def setUp(self) -> None:
        super().setUp()
        self.config, self.env = self.home / ".hermes/config.yaml", self.home / ".hermes/.env"
        self.last_ran()

    def theirs(self) -> None:
        self.fake("hermes", FAKE_HERMES)
        write(self.config, HERMES_CONFIG, 0o640)
        write(self.env, HERMES_ENV, 0o600)

    def yaml(self) -> dict[str, Any]:
        return json.loads(self.config.read_text())

    def test_add_leaves_the_users_model_alone_and_undo_is_exact(self) -> None:
        self.theirs()
        app = self.app("hermes")
        self.assertEqual((app["state"], app["actions"], app["wired"]["model"]), ("external", ["configure"], False))
        rows = self.preview("hermes", executor=False, search="unchanged")  # add is the default for an existing config
        self.assertEqual(rows["providers.exl3.models.exl3-local.context_length"], (None, CONTEXT))
        self.assertEqual(rows["providers.exl3.api_key"], (None, base.MASK))
        self.assertEqual((self.config.read_text(), self.env.read_text()), (HERMES_CONFIG, HERMES_ENV))
        self.assertEqual(self.refused("hermes", "configure", {"mode": "add"})["confirm_code"], "apply_changes")

        self.configure("hermes", mode="add", executor=False, search="unchanged")
        got = self.yaml()
        self.assertEqual(got["model"], {"provider": "openrouter", "default": "big/model", "context_length": 200000})
        self.assertEqual(got["ui"], {"theme": "x"})
        self.assertEqual((got["providers"]["exl3"]["api"], got["providers"]["exl3"]["models"]),
                         (self.base_url, {"exl3-local": {"supports_vision": True, "context_length": CONTEXT}}))
        self.assertEqual(self.preview("hermes", mode="add"), {})
        self.assertEqual([c[2] for c in self.calls("hermes") if c[:2] == ["config", "set"]], list(rows), "what was reviewed, no more")
        app = self.app("hermes")
        self.assertEqual((app["actions"], app["wired"]["model"], app["wired"]["mode"]), (["configure", "undo"], True, "add"))

        self.do("hermes", "undo")
        self.assertEqual((self.config.read_text(), self.env.read_text()), (HERMES_CONFIG, HERMES_ENV))
        self.assertEqual((stat.S_IMODE(self.config.stat().st_mode), stat.S_IMODE(self.env.stat().st_mode)), (0o640, 0o600))
        self.assertEqual((self.app("hermes")["actions"], self.app("hermes")["wired"]["model"]), (["configure"], False))
        self.refused("hermes", "undo")

    def test_paste_adds_the_model_to_one_we_dont_manage(self) -> None:
        missing = self.app("hermes")  # it may be in a container or under another user, so it's offered here too
        self.assertEqual((missing["state"], len(missing["commands"])), ("not_installed", 1))
        self.theirs()
        self.paste(self.app("hermes")["commands"][0]["command"])
        got = self.yaml()
        self.assertEqual(got["model"], {"provider": "openrouter", "default": "big/model", "context_length": 200000})
        self.assertEqual(got["ui"], {"theme": "x"})
        self.assertEqual((got["providers"]["exl3"]["api"], got["providers"]["exl3"]["models"]),
                         (self.base_url, {"exl3-local": {"supports_vision": True, "context_length": CONTEXT}}))
        self.assertEqual(self.preview("hermes", mode="add"), {}, "the same as Configure would set")
        self.configure("hermes", mode="default")
        self.assertEqual(self.app("hermes")["commands"], [], "Configure keeps it up to date from here on")

    def test_paste_leaves_a_provider_of_theirs_alone(self) -> None:
        self.theirs()
        for provider in ('{"api": "http://nas:9/v1", "api_key": "mine"}', '{"base_url": "http://nas:9/v1"}', '{"api": "%s/other"}' % self.base_url):
            write(self.config, HERMES_CONFIG.replace('"ui"', '"providers": {"exl3": %s}, "ui"' % provider), 0o640)
            before = self.config.read_text()
            with self.subTest(provider):
                self.assertIn("left alone", self.paste(self.app("hermes")["commands"][0]["command"]))
                self.assertEqual(self.config.read_text(), before)

    def test_paste_needs_to_know_the_context(self) -> None:
        self.theirs()
        with mock.patch.object(self.state.models, "limits", return_value=(63_999, True)):
            self.assertEqual(self.app("hermes")["commands"], [], "Hermes refuses less than 64,000")
        self.state.store.set(last_start=None)
        self.assertEqual(self.app("hermes")["commands"], [])

    def test_default_mode(self) -> None:
        self.theirs()
        self.configure("hermes", mode="default")
        self.assertEqual(self.yaml()["model"], {
            "provider": "custom", "base_url": self.base_url, "default": "exl3-local", "api_key": "${MODEL_API_KEY}",
            "supports_vision": True, "context_length": CONTEXT,
        })
        self.assertIn("sk-or-users-secret", self.env.read_text())

    def test_only_what_changed_is_written(self) -> None:
        self.theirs()
        self.configure("hermes", mode="default")
        config = self.yaml()
        config["model"]["default"] = "big/model"
        write(self.config, json.dumps(config))
        self.env.write_text(self.env.read_text().replace("MODEL_API_KEY=exl3-local", "MODEL_API_KEY=the-users-own"))
        rows = self.preview("hermes", mode="default")
        self.assertEqual(rows, {"model.default": ("big/model", "exl3-local")})
        before = len(self.calls("hermes"))
        self.configure("hermes", mode="default")
        written = [c[2] for c in self.calls("hermes")[before:] if c[:2] == ["config", "set"]]
        self.assertEqual(written, ["model.default", "model.context_length"], "Hermes drops the context size with the model")
        self.assertEqual(self.yaml()["model"]["context_length"], CONTEXT)
        self.assertIn("MODEL_API_KEY=the-users-own", self.env.read_text())

    def test_a_change_after_the_review_is_not_made(self) -> None:
        self.theirs()
        real = self.apps.hermes.plan

        def plan(body: dict[str, Any]) -> Any:
            planned = real(body)
            planned[0]["reviewed"].discard("providers.exl3.api")  # as if it had been right when the user looked
            return planned

        with mock.patch.object(self.apps.hermes, "plan", plan):
            self.assertIn("after you reviewed", self.configure("hermes", "failed", mode="add")["error"]["message"])
        self.assertEqual(self.config.read_text(), HERMES_CONFIG)

    def test_undo_checks_while_nothing_else_can_change_the_files(self) -> None:
        self.theirs()
        self.configure("hermes", mode="add")
        held: list[bool] = []
        real = base.ConfigFiles.require_unchanged
        with mock.patch.object(base.ConfigFiles, "require_unchanged", lambda files: (held.append(self.apps.changing._is_owned()), real(files))):
            self.do("hermes", "undo")
        self.assertEqual(held, [False, True], "once to refuse at once, once to be sure")

    def test_undo_refuses_after_an_edit(self) -> None:
        self.theirs()
        self.configure("hermes", mode="add")
        for file in (self.config, self.env):
            ours = file.read_text()
            file.write_text(ours + "\n")
            error = self.refused("hermes", "undo")
            self.assertEqual(error["code"], "conflict")
            self.assertEqual(file.read_text(), ours + "\n")
            file.write_text(ours)
        self.do("hermes", "undo")

    def test_a_failure_halfway_puts_everything_back(self) -> None:
        self.theirs()
        self.flag("hermes-refuses-providers.exl3.models.exl3-local.context_length")
        view = self.configure("hermes", "failed", mode="add")
        self.assertIn("context_length", view["error"]["message"])
        self.assertEqual((self.config.read_text(), self.env.read_text()), (HERMES_CONFIG, HERMES_ENV))
        self.assertEqual(self.app("hermes")["actions"], ["configure"])
        self.assertEqual(list((self.tmp / "state/backups").iterdir()), [])

    def test_too_little_context(self) -> None:
        self.theirs()
        for context, ok in ((63_999, False), (64_000, True)):
            with mock.patch.object(self.state.models, "limits", return_value=(context, True)):
                if ok:
                    self.preview("hermes")
                else:
                    self.assertIn("64,000", self.refused("hermes", "configure?dry_run=1")["message"])
        self.state.store.set(last_start=None)
        self.assertIn("Start a model", self.refused("hermes", "configure?dry_run=1")["message"])

    def test_executor_and_private_search(self) -> None:
        self.theirs()
        self.assertIn("Install Executor", self.refused("hermes", "configure", {"executor": True})["message"])
        self.executor_installed()
        self.configure("hermes", mode="add", executor=True, search="searxng")
        got = self.yaml()
        self.assertEqual(got["mcp_servers"]["executor"], {"command": f"{self.home}/.local/bin/executor", "args": ["mcp"]})
        self.assertEqual(got["web"]["search_backend"], "searxng")
        self.assertIn(f"SEARXNG_URL=http://127.0.0.1:{self.search_port}", self.env.read_text().splitlines())
        self.assertIn(["mcp", "test", "executor"], self.calls("hermes"))
        wired = self.app("hermes")["wired"]
        self.assertEqual((wired["executor"], wired["search"]), (True, "searxng"))
        self.configure("hermes", mode="add", executor=False)
        self.assertEqual(self.yaml()["mcp_servers"], {})

    def test_an_older_hermes_uses_http_without_exposing_the_key(self) -> None:
        self.theirs()
        self.executor_installed()
        self.flag("hermes-old")
        self.configure("hermes", mode="add", executor=True)
        self.assertEqual(self.yaml()["mcp_servers"]["executor"], {
            "url": "http://127.0.0.1:4312/mcp", "headers": {"Authorization": "Bearer ${EXL3_EXECUTOR_KEY}"},
        })
        self.assertIn(f"EXL3_EXECUTOR_KEY={EXECUTOR_KEY}", self.env.read_text().splitlines())
        self.assertNotIn(EXECUTOR_KEY, json.dumps(self.calls("hermes")), "command lines are public")
        self.assertNotIn(EXECUTOR_KEY, self.everything_written())
        self.assertTrue(self.app("hermes")["wired"]["executor"])
        self.assertEqual(self.preview("hermes", mode="add", executor=True), {})
        self.do("hermes", "undo")
        self.assertEqual(self.env.read_text(), HERMES_ENV)

    def test_an_executor_that_fails_its_test(self) -> None:
        self.theirs()
        self.executor_installed()
        self.flag("mcp-broken")
        for old in (False, True):  # over HTTP as well
            if old:
                self.flag("hermes-old")
            self.configure("hermes", "failed", mode="add", executor=True)
            self.assertEqual((self.config.read_text(), self.env.read_text()), (HERMES_CONFIG, HERMES_ENV))
            self.assertFalse(self.app("hermes")["wired"]["executor"])
            self.assertIsNone(self.apps.hermes.rec.get("executor"))

    def test_the_users_own_server_named_executor(self) -> None:
        self.theirs()
        self.executor_installed()
        write(self.config, '{"mcp_servers": {"executor": {"command": "/opt/mine"}}}')
        self.assertIn("yours", self.refused("hermes", "configure", {"executor": True})["message"])
        self.configure("hermes", mode="add", executor=False)
        self.assertEqual(self.yaml()["mcp_servers"], {"executor": {"command": "/opt/mine"}})

    def test_install_keeps_earlier_settings(self) -> None:
        write(self.config, HERMES_CONFIG)
        self.fake("fake-hermes", FAKE_HERMES)
        url = "https://hermesagent.com/install.sh"
        self.installers[url] = (
            f'#!/usr/bin/env bash\necho "$*" > "{self.bin}/hermes-args"\nmkdir -p "$HOME/.local/bin"\n'
            f'cp "{self.bin}/fake-hermes" "$HOME/.local/bin/hermes"\n'
        ).encode()
        self.assertIn("~/.hermes", self.app("hermes")["notice"])
        self.do("hermes", "install", RUN_IT)
        self.assertEqual((self.bin / "hermes-args").read_text().strip(), "--non-interactive --no-gateway-service")
        app = self.app("hermes")
        self.assertEqual((app["state"], app["owned"], app["actions"]), ("installed", True, ["configure"]))
        copies = list((self.tmp / "state/backups").glob("before-hermes-install-*/config.yaml"))
        self.assertEqual([c.read_text() for c in copies], [HERMES_CONFIG])

    def test_an_installer_that_needs_a_password(self) -> None:
        url = "https://openclaw.ai/install-cli.sh"
        self.installers[url] = b"#!/bin/bash\necho 'sudo: a terminal is required to read the password'\nexit 1\n"
        error = self.do("openclaw", "install", RUN_IT, want="failed")["error"]
        self.assertEqual(error["code"], "needs_action")
        self.assertEqual(error["action"]["command"], f"curl -fsSL {url} | bash -s -- --no-onboard")
        app = self.app("openclaw")
        self.assertEqual((app["state"], app["actions"]), ("needs_action", ["install"]))
        self.fake("openclaw", FAKE_OPENCLAW)  # they ran it
        self.assertEqual(self.app("openclaw")["state"], "external")

    def test_a_config_behind_a_symlink(self) -> None:
        self.theirs()
        real = write(self.home / "dotfiles/hermes.yaml", HERMES_CONFIG)
        self.config.unlink()
        self.config.symlink_to(real)
        self.configure("hermes", mode="add")
        self.do("hermes", "undo")
        self.assertTrue(self.config.is_symlink())
        self.assertEqual(real.read_text(), HERMES_CONFIG)


OPENCLAW_CONFIG = """{"gateway": {"mode": "local"}, "agents": {"defaults": {"model": {"primary": "openai/big", "fallbacks": ["a/b"]}}},
  "models": {"providers": {"mine": {"baseUrl": "http://x/v1", "apiKey": "sk-users-openclaw-key"}}}}
"""


class OpenClawTest(AppCase):
    def setUp(self) -> None:
        super().setUp()
        self.config = self.home / ".openclaw/openclaw.json"
        self.fake("openclaw", FAKE_OPENCLAW)
        write(self.config, OPENCLAW_CONFIG, 0o600)
        self.last_ran()

    def json(self) -> dict[str, Any]:
        return json.loads(self.config.read_text())

    def test_add_validate_and_undo(self) -> None:
        rows = self.preview("openclaw", mode="add", executor=False, search="unchanged")
        self.assertEqual(rows["models.providers.exl3.baseUrl"], (None, self.base_url))
        self.assertEqual(rows["models.providers.exl3.apiKey"], (None, base.MASK))
        self.assertEqual(self.config.read_text(), OPENCLAW_CONFIG)
        self.configure("openclaw", mode="add")
        got = self.json()
        self.assertEqual(got["models"]["mode"], "merge")
        self.assertEqual(got["models"]["providers"]["mine"]["apiKey"], "sk-users-openclaw-key")
        self.assertEqual(got["models"]["providers"]["exl3"], {
            "baseUrl": self.base_url, "api": "openai-completions", "timeoutSeconds": 600, "apiKey": "exl3-local",
            "models": [{
                "name": "EXL3 (local)", "reasoning": True, "cost": {"input": 0, "output": 0, "cacheRead": 0, "cacheWrite": 0},
                "maxTokens": 16384, "id": "exl3-local", "input": ["text", "image"], "contextWindow": CONTEXT,
            }],
        })
        self.assertEqual(got["agents"]["defaults"]["model"]["primary"], "openai/big")
        writes = [c for c in self.calls("openclaw") if c[1] in ("patch", "validate")]
        self.assertEqual([c[1] + (" dry" if "--dry-run" in c else "") for c in writes], ["patch dry", "patch", "validate"])
        self.assertTrue(writes[0][3].endswith(".json5"))
        self.assertFalse(Path(writes[0][3]).exists())
        self.assertEqual(self.preview("openclaw", mode="add"), {})
        self.do("openclaw", "undo")
        self.assertEqual(self.config.read_text(), OPENCLAW_CONFIG)

    def test_paste_adds_the_model_to_one_we_dont_manage(self) -> None:
        before = self.json()
        self.paste(self.app("openclaw")["commands"][0]["command"])
        got = self.json()
        provider = got["models"]["providers"].pop("exl3")
        self.assertEqual((provider["baseUrl"], provider["models"][0]["contextWindow"]), (self.base_url, CONTEXT))
        self.assertEqual(got, before, "everything else is as it was, the default model too")
        self.assertNotIn("models.providers.exl3.models", self.preview("openclaw", mode="add"), "the same as Configure would set")
        self.configure("openclaw", mode="add")
        self.assertEqual(self.app("openclaw")["commands"], [], "Configure keeps it up to date from here on")

    def test_paste_leaves_a_provider_of_theirs_alone(self) -> None:
        got = self.json()
        for url in ("http://nas:9/v1", "${MY_URL}", self.base_url + "/other"):
            got["models"]["providers"]["exl3"] = {"baseUrl": url, "apiKey": "mine", "models": [{"id": "x", "baseUrl": self.base_url}]}
            write(self.config, json.dumps(got))
            with self.subTest(url):
                self.assertIn("left alone", self.paste(self.app("openclaw")["commands"][0]["command"]))
                self.assertEqual(self.json(), got)

    def test_the_patch_is_what_was_reviewed(self) -> None:
        self.configure("openclaw", mode="add")
        got = self.json()
        got["models"]["providers"]["exl3"]["apiKey"] = "the-users-own"
        got["models"]["providers"]["exl3"]["timeoutSeconds"] = 5
        write(self.config, json.dumps(got))
        rows = self.preview("openclaw", mode="add")
        self.assertEqual(rows, {"models.providers.exl3.timeoutSeconds": (5, 600)})
        patches: list[Any] = []
        real = self.apps.openclaw._apply_patch
        with mock.patch.object(self.apps.openclaw, "_apply_patch", lambda job, patch: (patches.append(patch), real(job, patch))):
            self.configure("openclaw", mode="add")
        self.assertEqual(patches, [{"models": {"providers": {"exl3": {"timeoutSeconds": 600}}}}])
        self.assertEqual(self.json()["models"]["providers"]["exl3"]["apiKey"], "the-users-own")

    def test_default_keeps_fallbacks(self) -> None:
        self.assertEqual(self.preview("openclaw", mode="default")["agents.defaults.model.primary"], ("openai/big", "exl3/exl3-local"))
        self.configure("openclaw", mode="default")
        self.assertEqual(self.json()["agents"]["defaults"]["model"], {"primary": "exl3/exl3-local", "fallbacks": ["a/b"]})

    def test_refused_or_invalid_settings_are_rolled_back(self) -> None:
        for name in ("openclaw-invalid", "openclaw-invalid-later"):
            self.flag(name)
            self.configure("openclaw", "failed", mode="add")
            self.assertEqual(self.config.read_text(), OPENCLAW_CONFIG, name)
            self.flag(name, False)

    def test_undo_removes_a_file_that_was_not_there(self) -> None:
        self.config.unlink()
        self.configure("openclaw", mode="add")
        self.assertTrue(self.config.exists())
        self.do("openclaw", "undo")
        self.assertFalse(self.config.exists())

    def test_undo_refuses_after_an_edit(self) -> None:
        self.configure("openclaw", mode="add")
        self.config.write_text(self.config.read_text() + " ")
        self.assertEqual(self.refused("openclaw", "undo")["code"], "conflict")

    def test_executor_and_private_search(self) -> None:
        self.executor_installed()
        self.configure("openclaw", mode="add", executor=True, search="searxng")
        got = self.json()
        self.assertEqual(got["mcp"]["servers"]["executor"], {"command": f"{self.home}/.local/bin/executor", "args": ["mcp"]})
        self.assertEqual(got["tools"]["web"]["search"]["provider"], "searxng")
        self.assertEqual(got["plugins"]["entries"]["searxng"]["config"]["webSearch"]["baseUrl"], f"http://127.0.0.1:{self.search_port}")
        self.assertEqual(self.preview("openclaw", mode="add", executor=True, search="searxng"), {})
        self.configure("openclaw", mode="add", executor=False)
        self.assertEqual(self.json()["mcp"]["servers"], {})

    def test_models_the_user_added_to_our_provider_stay(self) -> None:
        self.configure("openclaw", mode="add")
        got = self.json()
        got["models"]["providers"]["exl3"]["models"][0]["maxTokens"] = 999
        got["models"]["providers"]["exl3"]["models"].append({"id": "other", "name": "Other"})
        write(self.config, json.dumps(got))
        with mock.patch.object(self.state.models, "limits", return_value=(98304, False)):
            self.configure("openclaw", mode="add")
        models = self.json()["models"]["providers"]["exl3"]["models"]
        self.assertEqual((models[0]["maxTokens"], models[0]["contextWindow"], models[0]["input"]), (999, 98304, ["text"]))
        self.assertEqual(models[1], {"id": "other", "name": "Other"})


class ConnectTest(AppCase):
    """The user's own copies, connected by their address. Companion uses them, and never starts, stops or replaces them."""

    THEIR_KEY = "their-executor-key-91"

    def setUp(self) -> None:
        super().setUp()
        self.theirs = TheirWebUI(self)
        self.theirs_url = f"http://127.0.0.1:{self.http(self.theirs.handle)}"
        self.search_requests: list[str] = []
        self.search_code = 400
        self.their_search = f"http://127.0.0.1:{self.http(self.handle_search)}/searx"
        self.mcp_requests: list[tuple[str, str, str]] = []
        self.mcp_key = self.THEIR_KEY
        self.their_executor = f"http://127.0.0.1:{self.http(self.handle_mcp)}"

    def handle_search(self, method: str, path: str, body: Any, token: str) -> tuple[int, Any]:
        self.search_requests.append(path)
        return self.search_code, {}

    def handle_mcp(self, method: str, path: str, body: Any, token: str) -> tuple[int, Any]:
        self.mcp_requests.append((method, path, token))
        if path != "/mcp":
            return 404, {}
        return (200, {"jsonrpc": "2.0", "id": 1, "result": {}}) if token == (f"Bearer {self.mcp_key}" if self.mcp_key else "") else (401, {})

    def stored(self) -> dict[str, str]:
        file = self.tmp / "state/secrets.json"
        if not file.exists():
            return {}
        self.assertEqual(stat.S_IMODE(file.stat().st_mode), 0o600)
        return json.loads(file.read_text())

    def failure(self, app_id: str, **body: Any) -> dict[str, Any]:
        """Connecting fails, and leaves nothing behind."""
        error = self.do(app_id, "connect", body, want="failed")["error"]
        self.assertEqual((self.app(app_id)["connected"], self.stored()), (False, {}))
        return error

    def link_webui(self, **extra: Any) -> dict[str, Any]:
        self.do("open-webui", "connect", {"url": self.theirs_url, "api_key": TheirWebUI.KEY, **extra})
        return self.app("open-webui")

    def assert_nothing_ran(self) -> None:
        self.assertEqual([c for c in self.calls("podman") if c[0] in ("run", "stop", "rm", "pull", "volume")], [])

    # ---- Addresses ----

    def test_addresses(self) -> None:
        for bad in (
            None, 5, "", "   ", "127.0.0.1:3000", "file:///etc/passwd", "ftp://host", "javascript:alert(1)", "http://", "https:///path",
            "http://:3000", "http://user:pass-word@host", "http://user@host", "http://host:99999", "http://host:x", "http://ho st",
            "http://host/a b", "http://host/?q=1", "http://host/#x", "http://[::1", "http://[::1]x:80", "http://host\\@evil", "http://h\u00f6st", "http://host/\r\nX: y",
        ):
            for app_id in ("open-webui", "searxng", "executor"):
                error = self.refused(app_id, "connect", {"url": bad, **({"api_key": "k"} if app_id == "open-webui" else {})}, 400)
                self.assertEqual(error["code"], "bad_request", bad)
                self.assertNotIn("pass-word", json.dumps(error))
        for given, want in (
            (" http://127.0.0.1:3000/ ", "http://127.0.0.1:3000"), ("HTTPS://Chat.Example.com/Base//", "https://chat.example.com/Base"),
            ("http://[::1]:8080", "http://[::1]:8080"), ("http://nas.local:/", "http://nas.local"),
        ):
            self.assertEqual(base.app_url(given), want)
        self.assertEqual(self.get("/api/jobs")["jobs"], [], "refused before anything was asked")

    def test_other_bad_requests(self) -> None:
        url = {"url": self.theirs_url}
        for body in (url, {**url, "email": "a@b.c"}, {**url, "password": "x"}, {**url, "api_key": 5}, {**url, "api_key": "a\nb"}, {**url, "api_key": "k", "x": 1}):
            self.refused("open-webui", "connect", body, 400)
        self.refused("searxng", "connect", {"url": self.their_search, "api_key": "x"}, 400)
        for app_id in ("hermes", "openclaw"):
            self.refused(app_id, "connect", url)
        for app_id in ("open-webui", "searxng", "executor"):
            self.refused(app_id, "disconnect")
        self.do("searxng", "install")
        self.refused("searxng", "connect", {"url": self.their_search})  # ours is there

    def test_https_and_redirects(self) -> None:
        with mock.patch("http.client.HTTPSConnection") as https:
            https.return_value.request.side_effect = OSError
            self.assertEqual(base.http_json("GET", "https://chat.example.com/health"), (None, None))
        self.assertEqual(https.call_args.args, ("chat.example.com", None))
        self.search_code = 302
        self.assertIn("redirects", self.failure("searxng", url=self.their_search)["message"])

    # ---- Open WebUI ----

    def test_open_webui_with_an_api_key(self) -> None:
        mine = self.add_container("open-webui", "ghcr.io/open-webui/open-webui:v0.12.0", running=True)
        before = json.loads(json.dumps(self.theirs.db))
        app = self.link_webui()
        db = self.theirs.db
        self.assertEqual(db["openai"], {
            "ENABLE_OPENAI_API": True, "OPENAI_API_BASE_URLS": [*before["openai"]["OPENAI_API_BASE_URLS"], self.base_url],
            "OPENAI_API_KEYS": [*before["openai"]["OPENAI_API_KEYS"], "exl3-local"],
            "OPENAI_API_CONFIGS": before["openai"]["OPENAI_API_CONFIGS"],
        })
        self.assertEqual({k: v for k, v in db.items() if k != "openai"}, {k: v for k, v in before.items() if k != "openai"})
        writes = [r for r in self.theirs.requests if r[0] == "POST"]
        self.assertEqual(writes, [("POST", "/openai/config/update"), ("POST", "/openai/verify")])

        self.assertEqual((app["state"], app["owned"], app["connected"], app["url"]), ("running", False, True, self.theirs_url))
        self.assertEqual(app["actions"], ["open", "configure", "disconnect"])
        self.assertEqual((app["wired"], app["notice"]), ({"model": True, "executor": False, "search": "other"}, None))
        self.assertNotIn("credentials_once", app)
        for action in ("stop", "start", "install", "connect"):
            self.assertEqual(self.refused("open-webui", action, {"url": self.theirs_url, "api_key": "k"})["code"], "conflict")
        self.assertEqual(self.containers(), {"open-webui": mine})
        self.assert_nothing_ran()

        self.assertEqual(self.stored(), {open_webui.EXTERNAL_TOKEN: TheirWebUI.KEY})
        self.assertIn(TheirWebUI.KEY, self.state.store.secret_values())
        self.assertNotIn(TheirWebUI.KEY, (self.tmp / "state/companion.json").read_text())
        job = self.state.jobs.start("test", None, lambda job: job.log(f"got {TheirWebUI.KEY}"), (), "done")
        self.wait_job(job.id)
        for secret in (TheirWebUI.KEY, "sk-their-openai-key", "sk-ant-their-key", "their-brave-key"):
            self.assertNotIn(secret, self.everything_written())

        after = json.loads(json.dumps(db))
        self.do("open-webui", "disconnect")
        self.assertEqual((self.stored(), self.apps.chat.rec), ({}, {}))
        self.assertEqual(db, after, "disconnecting changes nothing there")
        self.assertEqual((self.app("open-webui")["actions"], self.get("/api/apps")["web_search"]), (["install", "connect"], "off"))
        self.link_webui()
        self.assertEqual(db, after, "it isn't added twice")

    def test_open_webui_with_an_email_and_password(self) -> None:
        sign_in = {"url": self.theirs_url + "/", "email": "me@example.test", "password": "their-own-password"}
        self.assertIn("email and password", self.failure("open-webui", **{**sign_in, "password": "wrong-password"})["message"])
        providers = json.loads(json.dumps(self.theirs.db["openai"]))
        self.do("open-webui", "connect", sign_in)
        openai = self.theirs.db["openai"]
        self.assertEqual((openai["OPENAI_API_BASE_URLS"][:2], openai["OPENAI_API_KEYS"][:2], openai["OPENAI_API_CONFIGS"]),
                         (providers["OPENAI_API_BASE_URLS"], providers["OPENAI_API_KEYS"], providers["OPENAI_API_CONFIGS"]))
        self.assertEqual(self.stored(), {open_webui.EXTERNAL_TOKEN: TheirWebUI.SESSION}, "the password isn't kept")
        for secret in ("their-own-password", "wrong-password", TheirWebUI.SESSION):
            self.assertNotIn(secret, self.everything_written())
        self.assertNotIn("their-own-password", (self.tmp / "state/companion.json").read_text())
        self.assertNotIn("stop", self.app("open-webui")["actions"])
        self.do("open-webui", "disconnect")
        self.assertEqual(self.stored(), {})

    def test_open_webui_that_cannot_be_connected(self) -> None:
        self.assertIn("administrator", self.failure("open-webui", url=self.theirs_url, api_key="sk-not-an-admin")["message"])
        error = self.failure("open-webui", url="http://127.0.0.1:9", api_key="k")
        self.assertEqual((error["code"], "http://127.0.0.1:9" in error["message"]), ("not_answering", True))
        self.assertIn("HTTP 404", self.failure("open-webui", url=self.their_executor, api_key="k")["message"])
        with mock.patch.object(self.apps.chat, "_connect_model", side_effect=JobFailed("refused", "app_refused")):
            self.failure("open-webui", url=self.theirs_url, api_key=TheirWebUI.KEY)

    def test_providers_the_user_turned_off_stay_off(self) -> None:
        self.theirs.db["openai"]["ENABLE_OPENAI_API"] = False
        self.link_webui()
        openai = self.theirs.db["openai"]
        self.assertTrue(openai["ENABLE_OPENAI_API"], "one switch for all, and ours needs it")
        self.assertEqual(openai["OPENAI_API_CONFIGS"], {"0": {"enable": False, "prefix_id": "oa"}, "1": {"enable": False}, "2": {"enable": True}})
        self.assertEqual(openai["OPENAI_API_KEYS"][:2], ["sk-their-openai-key", "sk-ant-their-key"])

    def test_an_open_webui_that_cannot_reach_the_model_says_so(self) -> None:
        self.theirs.reaches_us = False
        app = self.link_webui()
        self.assertIn("host networking", app["notice"])
        self.theirs.reaches_us = True
        self.assertEqual(self.preview("open-webui"), {})
        self.assertIsNone(self.app("open-webui")["notice"])

    def test_an_older_open_webui_without_these_settings(self) -> None:
        self.theirs.db["web"] = None
        with mock.patch.object(self.apps.chat, "_connectors", side_effect=JobFailed("404")), mock.patch.object(
            self.apps.chat, "_read_search", side_effect=JobFailed("404")
        ):
            self.assertEqual(self.link_webui()["wired"], {"model": True, "executor": False, "search": "unknown"})

    def test_settings_of_a_connected_open_webui(self) -> None:
        self.executor_installed()
        self.link_webui()
        db, others = self.theirs.db, list(self.theirs.db["connectors"])
        for share in ("lan", "tailscale"):
            error = self.refused("open-webui", "configure", {"share": share, "confirm": ["apply_changes", "lan_http_warning"]})
            self.assertEqual(error["message"], "Manage sharing on your own Open WebUI setup")
        rows = self.preview("open-webui", search="duckduckgo", executor=True, share="off")
        self.assertEqual((rows["search"], rows["executor"]), (("other", "duckduckgo"), (False, True)))
        self.configure("open-webui", search="duckduckgo", executor=True)
        self.assertEqual((db["web"]["WEB_SEARCH_ENGINE"], db["web"]["BRAVE_SEARCH_API_KEY"]), ("duckduckgo", "their-brave-key"))
        self.assertEqual((db["connectors"][:-1], db["connectors"][-1]["url"]), (others, "http://127.0.0.1:4312/mcp"))
        self.assertEqual(self.app("open-webui")["wired"], {"model": True, "executor": True, "search": "duckduckgo"})
        self.configure("open-webui", search="off", executor=False)
        self.assertEqual((db["connectors"], db["web"]["ENABLE_WEB_SEARCH"]), (others, False))
        self.assert_nothing_ran()

    def test_a_sign_in_that_ran_out(self) -> None:
        self.link_webui()
        with mock.patch.object(TheirWebUI, "KEY", "sk-another-key"):
            self.assertIn("connect it again", self.refused("open-webui", "configure?dry_run=1")["message"])
        real = self.apps.chat._sign_in
        with mock.patch.object(self.apps.chat, "_sign_in", side_effect=[real(), JobFailed(open_webui.SIGNED_OUT, "needs_action")]):
            self.configure("open-webui", "failed", search="off")
        app = self.app("open-webui")
        self.assertEqual((app["state"], app["actions"]), ("needs_action", ["open", "configure", "disconnect"]))
        self.do("open-webui", "disconnect")
        self.assertEqual(self.app("open-webui")["state"], "not_installed")

    # ---- SearXNG ----

    def test_searxng_is_reused_by_every_app(self) -> None:
        mine = self.add_container("searxng", "docker.io/searxng/searxng:latest", running=True)
        self.do("searxng", "connect", {"url": self.their_search + "/"})
        app = self.app("searxng")
        self.assertEqual((app["state"], app["owned"], app["connected"], app["url"]), ("running", False, True, self.their_search))
        self.assertEqual(app["actions"], ["open", "disconnect"])
        for action in ("install", "start", "stop"):
            self.refused("searxng", action)

        self.last_ran()
        self.fake("hermes", FAKE_HERMES)
        self.fake("openclaw", FAKE_OPENCLAW)
        write(self.home / ".openclaw/openclaw.json", OPENCLAW_CONFIG, 0o600)
        self.link_webui()
        for app_id in ("open-webui", "hermes", "openclaw"):
            self.assertNotIn("container", self.preview(app_id, search="searxng"), "nothing is installed")
            self.configure(app_id, search="searxng")
            self.assertEqual(self.app(app_id)["wired"]["search"], "searxng")
        self.assertEqual(self.theirs.db["web"]["SEARXNG_QUERY_URL"], f"{self.their_search}/search?q=<query>")
        self.assertIn(f"SEARXNG_URL={self.their_search}", (self.home / ".hermes/.env").read_text().splitlines())
        claw = json.loads((self.home / ".openclaw/openclaw.json").read_text())
        self.assertEqual(claw["plugins"]["entries"]["searxng"]["config"]["webSearch"]["baseUrl"], self.their_search)
        self.assertEqual(self.containers(), {"searxng": mine})
        self.assert_nothing_ran()
        self.assertEqual(set(self.search_requests), {"/searx/search?format=json"}, "never a query")

        self.search_code = 500
        self.configure("open-webui", search="off")
        self.assertEqual(self.configure("open-webui", "failed", search="searxng")["error"]["code"], "not_answering")
        self.assert_nothing_ran()

        self.do("searxng", "disconnect")
        app = self.app("searxng")
        self.assertEqual((app["connected"], app["actions"], self.apps.searxng.rec), (False, ["install", "connect"], {}))
        self.assertEqual(self.apps.searxng.url, f"http://127.0.0.1:{self.search_port}")
        self.assertEqual(self.containers(), {"searxng": mine})

    def test_searxng_that_cannot_be_used(self) -> None:
        for code, text in (
            (403, "JSON output is disabled on this SearXNG instance — add 'json' to search.formats in settings.yml"),
            (429, "limits requests"), (200, "HTTP 200"),
        ):
            self.search_code = code
            self.assertIn(text, self.failure("searxng", url=self.their_search)["message"])
        self.assertEqual([p for p in self.search_requests if "q=" in p], [])

    # ---- Executor ----

    def test_executor_is_used_by_every_app(self) -> None:
        self.assertIn("needs an API key", self.failure("executor", url=self.their_executor)["message"])
        self.assertIn("didn't accept", self.failure("executor", url=self.their_executor, api_key="wrong-key-123")["message"])
        self.do("executor", "connect", {"url": self.their_executor + "/mcp/", "api_key": self.THEIR_KEY})
        app = self.app("executor")
        self.assertEqual((app["state"], app["owned"], app["connected"], app["url"]), ("running", False, True, self.their_executor))
        self.assertEqual(app["actions"], ["open", "disconnect"])
        for action in ("install", "start", "stop"):
            self.refused("executor", action)
        self.assertFalse(self.apps.executor.resume())
        self.assertEqual(self.stored(), {"executor_external_key": self.THEIR_KEY})
        self.assertIn(self.THEIR_KEY, self.apps.executor.secrets())
        url = f"{self.their_executor}/mcp"
        self.assertEqual(self.apps.executor.endpoint(), (url, self.THEIR_KEY))

        self.last_ran()
        self.fake("hermes", FAKE_HERMES)
        self.fake("openclaw", FAKE_OPENCLAW)
        write(self.home / ".openclaw/openclaw.json", OPENCLAW_CONFIG, 0o600)
        self.link_webui()
        for app_id in ("open-webui", "hermes", "openclaw"):
            self.assertNotIn(self.THEIR_KEY, json.dumps(self.preview(app_id, executor=True)))
            self.configure(app_id, executor=True)
            self.assertTrue(self.app(app_id)["wired"]["executor"])
            self.assertEqual(self.preview(app_id, executor=True), {}, app_id)
        ours = self.theirs.db["connectors"][-1]
        self.assertEqual((ours["type"], ours["url"], ours["auth_type"], ours["key"]), ("mcp", url, "bearer", self.THEIR_KEY))
        hermes = json.loads((self.home / ".hermes/config.yaml").read_text())
        self.assertEqual(hermes["mcp_servers"]["executor"], {"url": url, "headers": {"Authorization": "Bearer ${EXL3_EXECUTOR_KEY}"}})
        claw = json.loads((self.home / ".openclaw/openclaw.json").read_text())
        self.assertEqual(claw["mcp"]["servers"]["executor"], {
            "url": url, "transport": "streamable-http", "headers": {"Authorization": f"Bearer {self.THEIR_KEY}"},
        })
        self.assertNotIn(self.THEIR_KEY, (self.bin / "app-calls").read_text(), "command lines are public")
        self.assertNotIn(self.THEIR_KEY, self.everything_written())

        self.do("executor", "disconnect")
        self.assertNotIn("executor_external_key", self.stored())
        self.assertEqual((self.app("executor")["actions"], self.apps.executor.url), (["install", "connect"], "http://127.0.0.1:4312"))
        for app_id in ("open-webui", "hermes", "openclaw"):
            self.configure(app_id, executor=False)  # each can still let go of it
        self.assertEqual(len(self.theirs.db["connectors"]), 1)

    def test_apps_move_to_the_connected_executor(self) -> None:
        self.last_ran()
        self.fake("hermes", FAKE_HERMES)
        self.fake("openclaw", FAKE_OPENCLAW)
        write(self.home / ".openclaw/openclaw.json", OPENCLAW_CONFIG, 0o600)
        self.fake("executor", FAKE_EXECUTOR)  # the user's, on this computer
        write(self.home / ".executor/v2/cli/keys.json", json.dumps({"apiKey": EXECUTOR_KEY}))
        self.flag("executor-up")
        self.link_webui()
        for app_id in ("open-webui", "hermes", "openclaw"):
            self.configure(app_id, executor=True)
        self.assertEqual(self.app("executor")["actions"], ["open", "connect"])
        self.do("executor", "connect", {"url": self.their_executor, "api_key": self.THEIR_KEY})
        for app_id in ("open-webui", "hermes", "openclaw"):
            self.assertTrue(self.preview(app_id, executor=True), app_id)
            self.configure(app_id, executor=True)
            self.assertEqual(self.preview(app_id, executor=True), {}, app_id)
        url = f"{self.their_executor}/mcp"
        self.assertEqual([c["url"] for c in self.theirs.db["connectors"]], ["http://tools", url])
        self.assertEqual(json.loads((self.home / ".hermes/config.yaml").read_text())["mcp_servers"]["executor"]["url"], url)
        self.assertNotIn("command", json.loads((self.home / ".openclaw/openclaw.json").read_text())["mcp"]["servers"]["executor"])

    def test_the_local_key_is_only_for_this_computer(self) -> None:
        write(self.home / ".executor/v2/cli/keys.json", json.dumps({"apiKey": EXECUTOR_KEY}))
        self.mcp_key = EXECUTOR_KEY
        self.do("executor", "connect", {"url": self.their_executor})
        self.assertEqual((self.stored(), self.apps.executor.endpoint()[1]), ({}, EXECUTOR_KEY))
        self.assertIsNone(self.apps.executor._local_key("https://executor.example.com"))
        self.assertIsNone(self.apps.executor._local_key("http://127.0.0.1.example.com"))
        self.do("executor", "disconnect")
        self.assertTrue((self.home / ".executor/v2/cli/keys.json").exists())

    def test_an_executor_that_needs_no_key(self) -> None:
        self.mcp_key = ""
        self.do("executor", "connect", {"url": self.their_executor})
        self.assertEqual(self.mcp_requests, [("POST", "/mcp", "")])
        self.link_webui()
        self.configure("open-webui", executor=True)
        self.assertEqual((self.theirs.db["connectors"][-1]["auth_type"], self.theirs.db["connectors"][-1]["key"]), ("none", ""))


class ModelSwitchTest(AppCase):
    """Starting a model through the controller updates the agents that use it."""

    def setUp(self) -> None:
        super().setUp()
        self.fake("hermes", FAKE_HERMES)
        self.fake("openclaw", FAKE_OPENCLAW)
        self.hermes, self.openclaw = self.home / ".hermes/config.yaml", self.home / ".openclaw/openclaw.json"
        write(self.hermes, HERMES_CONFIG)
        write(self.openclaw, OPENCLAW_CONFIG)
        self.installed("qwen4-256k", "qwen38-96k")
        self.start_model("qwen4-256k")

    def switch(self, context: int, vision: bool) -> None:
        self.tabby.max_seq_len, self.tabby.use_vision = context, vision
        self.start_model("qwen38-96k", confirm=["replace_running"])

    def sizes(self) -> tuple[Any, Any]:
        h = json.loads(self.hermes.read_text())["providers"]["exl3"]["models"]["exl3-local"]
        o = json.loads(self.openclaw.read_text())["models"]["providers"]["exl3"]["models"][0]
        return (h["context_length"], h["supports_vision"]), (o["contextWindow"], o["input"])

    def test_context_and_vision_follow_the_model_and_undo_still_works(self) -> None:
        self.configure("hermes", mode="add")
        self.configure("openclaw", mode="add")
        self.assertEqual(self.sizes(), ((CONTEXT, True), (CONTEXT, ["text", "image"])))
        self.switch(98304, False)
        self.assertEqual(self.sizes(), ((98304, False), (98304, ["text"])))
        self.do("hermes", "undo")
        self.do("openclaw", "undo")
        self.assertEqual((self.hermes.read_text(), self.openclaw.read_text()), (HERMES_CONFIG, OPENCLAW_CONFIG))

    def test_a_failed_sync_only_leaves_a_notice(self) -> None:
        self.configure("hermes", mode="add")
        self.configure("openclaw", mode="add")
        self.flag("openclaw-invalid")
        self.switch(32768, True)  # too small for Hermes, and OpenClaw refuses
        self.assertEqual(self.get("/api/models")["active"]["state"], "ready")
        self.assertEqual(self.sizes()[0], (CONTEXT, True))
        self.assertIn("64,000", self.app("hermes")["notice"])
        self.assertIn("earlier model", self.app("openclaw")["notice"])

    def test_a_sync_that_fails_halfway_is_rolled_back(self) -> None:
        """And undo still works: what is there is still exactly what we left."""
        self.configure("hermes", mode="add")
        self.configure("openclaw", mode="add")
        ours = self.hermes.read_text(), self.openclaw.read_text()
        backups = sorted((self.tmp / "state/backups").iterdir())
        self.flag("hermes-refuses-providers.exl3.models.exl3-local.context_length")  # after it took supports_vision
        self.flag("openclaw-invalid-later")  # after it saved the patch
        self.switch(98304, False)
        self.assertEqual((self.hermes.read_text(), self.openclaw.read_text()), ours)
        self.assertEqual(sorted((self.tmp / "state/backups").iterdir()), backups)
        for app_id in ("hermes", "openclaw"):
            self.assertIn("earlier model", self.app(app_id)["notice"])
            self.do(app_id, "undo")
        self.assertEqual((self.hermes.read_text(), self.openclaw.read_text()), (HERMES_CONFIG, OPENCLAW_CONFIG))

    def test_a_sync_that_is_cancelled_is_rolled_back(self) -> None:
        self.configure("hermes", mode="add")
        ours = self.hermes.read_text()
        real = self.apps.hermes._set

        def stop_after_one(job: Any, key: str, value: Any) -> None:
            real(job, key, value)
            raise Cancelled

        with mock.patch.object(self.apps.hermes, "_set", stop_after_one):
            self.switch(98304, False)
        self.assertEqual(self.hermes.read_text(), ours)
        self.assertIn("was stopped", self.app("hermes")["notice"])

    def test_agents_that_moved_on_are_left_alone(self) -> None:
        self.configure("hermes", mode="default")
        config = json.loads(self.hermes.read_text())
        config["model"].update(provider="openrouter", default="big/model", context_length=1_000_000)
        write(self.hermes, json.dumps(config))
        before = self.openclaw.read_text()  # never connected
        self.switch(98304, False)
        self.assertEqual(json.loads(self.hermes.read_text()), config)
        self.assertEqual(self.openclaw.read_text(), before)


class HelpersTest(TempCase):
    def test_an_insecure_redirect_is_never_followed(self) -> None:
        import threading
        import urllib.request

        asked: list[str] = []

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                asked.append(self.path)
                self.send_response(302 if self.path == "/start" else 200)
                self.send_header("Location", "/evil")
                self.send_header("Content-Length", "0")
                self.end_headers()

            def log_message(self, *args: Any) -> None:
                pass

        server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        url = f"http://127.0.0.1:{server.server_address[1]}/start"
        with self.assertRaisesRegex(OSError, "insecure"):
            urllib.request.build_opener(base.HttpsRedirects).open(url, timeout=5)
        self.assertEqual(asked, ["/start"])
        with self.assertRaisesRegex(OSError, "isn't secure"):
            base.download(url)
        self.assertEqual(asked, ["/start"])
        ok = base.HttpsRedirects().redirect_request(urllib.request.Request("https://a.example/x"), None, 302, "", {}, "https://b.example/y")
        self.assertEqual(ok.full_url, "https://b.example/y")

    def test_stream_doesnt_wait_for_a_daemon_that_keeps_the_pipe(self) -> None:
        began = time.monotonic()
        code, out = stream(["bash", "-c", "echo started; sleep 20 & disown"], timeout=15)
        self.assertEqual((code, out), (0, "started"))
        self.assertLess(time.monotonic() - began, 5)

    def test_stream_stops_on_timeout_or_cancel(self) -> None:
        self.assertEqual(stream(["bash", "-c", "echo hi; sleep 20"], timeout=0.5), (124, "hi"))
        self.assertEqual(stream(["/does/not/exist"], timeout=1)[0], 127)

        class Stop(Exception):
            pass

        def check() -> None:
            raise Stop

        with self.assertRaises(Stop):
            stream(["sleep", "20"], timeout=30, check=check)

    def test_ports_in_use_are_seen(self) -> None:
        import socket

        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            s.listen()
            port = s.getsockname()[1]
            self.assertFalse(base.port_free(port))
            self.assertNotEqual(base.next_port(port), port)


if __name__ == "__main__":
    unittest.main()
