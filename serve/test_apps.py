#!/usr/bin/env python3
"""
Core security, don't-brick, and happy-path smoke tests for serve/companion/app_adapters/.
Standard library only; no container engine, network, or real app needed.

    python3 serve/test_apps.py
"""

from __future__ import annotations

import http.server
import json
import os
import shutil
import socket
import stat
import sys
import unittest
import urllib.request
from pathlib import Path
from typing import Any
from unittest import mock

from test_controller import ServerCase, TempCase, write
from test_helpers import serve_http

from companion.app_adapters import base, open_webui
from companion.proc import stream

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
elif args[0] == "pull": (HERE / "pulled").touch(); print("pulled")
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
    containers[n] = {"image": args[-1], "running": True, "labels": label, "args": args,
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
"""

FAKE_EXECUTOR = FAKE_HEAD + f"""
data, up = HOME / ".executor/v2/cli", HERE / "executor-up"
if args == ["--version"]: print("executor v2.0.0-beta.104")
elif args == ["service", "status"]: print("http://127.0.0.1:4312 (version 2.0.0-beta.104, process 42)" if up.exists() else "stopped")
elif args == ["service", "start"]:
    if not data.exists():
        data.mkdir(parents=True)
        if os.environ.get("EXECUTOR_KEY_STORAGE") == "file":
            (data / "keys.json").write_text(json.dumps({{"apiKey": "{EXECUTOR_KEY}", "encryptionKey": "00"}}))
    up.touch(); print("http://127.0.0.1:4312"); print("debug {EXECUTOR_KEY}")
elif args == ["service", "stop"]: up.unlink(missing_ok=True)
"""

FAKE_HERMES = FAKE_HEAD + """
path, env = HOME / ".hermes/config.yaml", HOME / ".hermes/.env"
path.parent.mkdir(exist_ok=True)
text = path.read_text() if path.exists() else ""
config = json.loads("\\n".join(l for l in text.splitlines() if not l.startswith("#")) or "{}")
def env_set(key, value):
    lines = [l for l in (env.read_text().splitlines() if env.exists() else []) if not l.startswith(key + "=")]
    env.write_text("\\n".join([*lines, f"{key}={value}"]) + "\\n")
def mask(v):
    return {k: "exl***" if k == "api_key" else mask(x) for k, x in v.items()} if isinstance(v, dict) else v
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
    if key.endswith(".api_key"): env_set(key.upper().replace(".", "_"), raw); value = "${" + key.upper().replace(".", "_") + "}"
    node = config
    *parents, leaf = key.split(".")
    for part in parents: node = node.setdefault(part, {})
    if key in ("model.provider", "model.base_url", "model.default") and node.get(leaf) != value: node.pop("context_length", None)
    node[leaf] = value
    path.write_text(json.dumps(config, indent=1))
elif args[:2] == ["config", "unset"]:
    node = config
    *parents, leaf = args[2].split(".")
    for part in parents: node = node[part]
    del node[leaf]; path.write_text(json.dumps(config, indent=1))
elif args[:2] == ["mcp", "test"]:
    sys.exit(0 if args[2] in config.get("mcp_servers", {}) else 3)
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
    merge(config, json.loads(Path(args[3]).read_text() if args[2] == "--file" else sys.stdin.read()))
    if flag("openclaw-invalid"): fail("config schema validation failed")
    if "--dry-run" not in args: path.write_text(json.dumps(config, indent=1))
elif args == ["config", "validate"]:
    if flag("openclaw-invalid-later"): fail("invalid")
elif args[:2] == ["mcp", "add"]:
    config.setdefault("mcp", {}).setdefault("servers", {})[args[2]] = {"command": args[args.index("--command") + 1], "args": [args[args.index("--arg") + 1]]}
    path.write_text(json.dumps(config, indent=1))
elif args[:2] == ["mcp", "unset"]:
    del config["mcp"]["servers"][args[2]]; path.write_text(json.dumps(config, indent=1))
else: fail("unknown command")
"""

TOOLS = ("bash", "sh", "env", "cat", "date", "mkdir", "head", "sleep", "dirname", "touch", "cp", "chmod", "rm", "mktemp")
HERMES_CONFIG = '# comment\n{"model": {"provider": "openrouter", "default": "big/model", "context_length": 1000000}, "ui": {"theme": "x"}}\n'
HERMES_ENV = "OPENROUTER_API_KEY=sk-user-key\n"
OPENCLAW_CONFIG = json.dumps({
    "agents": {"defaults": {"model": {"primary": "anthropic/claude", "fallbacks": ["openai/gpt"]}}},
    "models": {"providers": {"exl3": {"baseUrl": "http://old", "models": [{"id": "custom-model", "name": "Mine"}]}}},
}, indent=1)


class MockWebUI:
    def __init__(self, case: AppCase) -> None:
        self.case, self.db, self.token = case, None, "jwt"

    def handle(self, method: str, path: str, body: Any, token: str) -> tuple[int, Any]:
        if not self.case.is_up("exl3-open-webui"):
            return 503, {}
        if self.db is None:
            env = self.case.containers()["exl3-open-webui"]["env"]
            self.db = {
                "email": env["WEBUI_ADMIN_EMAIL"], "password": env["WEBUI_ADMIN_PASSWORD"],
                "openai": {"ENABLE_OPENAI_API": True, "OPENAI_API_BASE_URLS": [env["OPENAI_API_BASE_URL"]], "OPENAI_API_KEYS": [env["OPENAI_API_KEY"]], "OPENAI_API_CONFIGS": {}},
                "connectors": [], "web": {"ENABLE_WEB_SEARCH": False, "WEB_SEARCH_ENGINE": "", "SEARXNG_QUERY_URL": ""},
            }
        if path == "/health":
            return 200, {"status": True}
        if path == "/api/v1/auths/signin":
            return (200, {"token": self.token}) if body == {"email": self.db["email"], "password": self.db["password"]} else (400, {})
        if token != f"Bearer {self.token}":
            return 401, {}
        routes = {
            ("GET", "/openai/config"): lambda: self.db["openai"],
            ("POST", "/openai/config/update"): lambda: (self.db.__setitem__("openai", body), body)[1],
            ("GET", "/api/v1/configs/connectors"): lambda: {"TOOL_SERVER_CONNECTIONS": self.db["connectors"]},
            ("POST", "/api/v1/configs/connectors"): lambda: (self.db.__setitem__("connectors", body["TOOL_SERVER_CONNECTIONS"]), body)[1],
            ("GET", "/api/v1/retrieval/config"): lambda: {"TOP_K": 3, "web": self.db["web"]},
            ("POST", "/api/v1/retrieval/config/update"): lambda: (self.db["web"].update(body["web"]), {})[1],
        }
        return (200, routes[(method, path)]()) if (method, path) in routes else (404, {})


class AppCase(ServerCase):
    def setUp(self) -> None:
        super().setUp()
        self.home = self.tmp / "home"
        self.home.mkdir(exist_ok=True)
        for tool in TOOLS:
            (self.bin / tool).symlink_to(shutil.which(tool))
        self.fake("podman", FAKE_PODMAN)
        self.enterContext(mock.patch.dict(os.environ, PATH=str(self.bin)))

        self.webui = MockWebUI(self)
        self.webui_port = self.http(self.webui.handle)
        self.search_port = self.http(self.search)
        self.installers: dict[str, bytes] = {}
        self.apps = self.state.apps
        for patch in (
            mock.patch.object(base, "port_free", lambda port: True),
            mock.patch("companion.app_adapters.searxng.port_free", lambda port: True),
            mock.patch.object(base, "POLL_S", 0.02),
            mock.patch.object(base, "download", lambda url, timeout=30.0: self.installers[url]),
            mock.patch.object(open_webui, "lan_address", lambda: "192.168.1.20"),
            mock.patch.object(self.apps.chat, "first_port", self.webui_port, create=True),
            mock.patch.object(self.apps.searxng, "first_port", self.search_port, create=True),
        ):
            self.enterContext(patch)

    def fake(self, name: str, source: str, folder: Path | None = None) -> Path:
        return write((folder or self.bin) / name, source.replace("@BIN@", repr(str(self.bin))), 0o755)

    def http(self, handle: Any) -> int:
        class Handler(http.server.BaseHTTPRequestHandler):
            def _do(self, method: str) -> None:
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(n)) if n else None
                code, out = handle(method, self.path, body, self.headers.get("Authorization") or "")
                raw = json.dumps(out).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            do_GET = lambda self: self._do("GET")
            do_POST = lambda self: self._do("POST")
            log_message = lambda self, *a: None

        return self.enterContext(serve_http(Handler, threaded=True))

    def containers(self) -> dict[str, Any]:
        p = self.bin / "containers.json"
        return json.loads(p.read_text()) if p.exists() else {}

    def is_up(self, name: str) -> bool:
        return bool(self.containers().get(name, {}).get("running"))

    def app(self, app_id: str, **kw: Any) -> dict[str, Any]:
        return next(a for a in self.get("/api/apps", **kw)["apps"] if a["id"] == app_id)

    def do(self, app_id: str, action: str, body: dict[str, Any] | None = None, want: str = "succeeded") -> dict[str, Any]:
        view = self.wait_job(self.post(f"/api/apps/{app_id}/{action}", body)["job_id"])
        self.assertEqual(view["state"], want, view)
        return view

    def search(self, method: str, path: str, body: Any, token: str) -> tuple[int, Any]:
        if not self.is_up("exl3-searxng"):
            return 503, {}
        if "q=" in path:
            return 200, {"results": []}
        if path == "/search?format=json":
            return 400, {"error": "No query"}
        return (200, "OK") if path == "/healthz" else (404, {})

    def configure(self, app_id: str, want: str = "succeeded", confirm: tuple[str, ...] = (), **body: Any) -> dict[str, Any]:
        return self.do(app_id, "configure", {**body, "confirm": ["apply_changes", *confirm]}, want=want)


class AdaptersTest(AppCase):
    def test_open_webui_install_local_only_and_stop(self) -> None:
        self.do("open-webui", "install")
        c = self.containers()["exl3-open-webui"]
        self.assertEqual(c["labels"], {"io.exl3.companion": "1"})
        self.assertEqual((c["env"]["HOST"], c["env"]["PORT"]), ("127.0.0.1", str(self.webui_port)))
        self.assertEqual(self.app("open-webui")["state"], "running")
        self.assertEqual(self.app("open-webui")["credentials_once"]["password"], c["env"]["WEBUI_ADMIN_PASSWORD"])
        self.assertNotIn("credentials_once", self.app("open-webui", token=False))
        self.post("/api/apps/open-webui/acknowledge", {}, 200)
        self.assertNotIn("credentials_once", self.app("open-webui"))
        self.do("open-webui", "stop")
        self.assertEqual(self.app("open-webui")["state"], "stopped")

    def test_refuses_unlabelled_container_or_volume(self) -> None:
        write(self.bin / "containers.json", json.dumps({"exl3-open-webui": {"image": "x", "running": True, "labels": {}, "args": [], "env": {}}}))
        self.assertEqual(self.post("/api/apps/open-webui/install", {}, 409)["error"]["code"], "conflict")
        (self.bin / "containers.json").unlink()
        write(self.bin / "volumes.json", json.dumps({"exl3-open-webui-data": {}}))
        self.assertEqual(self.do("open-webui", "install", want="failed")["error"]["code"], "conflict")

    def test_searxng_install_and_stop(self) -> None:
        self.do("searxng", "install")
        c = self.containers()["exl3-searxng"]
        self.assertIn(f"127.0.0.1:{self.search_port}:8080", c["args"])
        settings = self.tmp / "state/searxng/settings.yml"
        self.assertEqual((stat.S_IMODE(settings.stat().st_mode), stat.S_IMODE(settings.parent.stat().st_mode)), (0o644, 0o700))
        self.do("searxng", "stop")
        self.assertEqual(self.app("searxng")["state"], "stopped")

    def test_executor_install_start_stop_and_no_secret_leak(self) -> None:
        self.installers["https://executor.sh/docs/install.sh"] = (
            f"#!/bin/sh\ncp {self.bin}/fake-executor {self.home}/.local/bin/executor\nchmod +x {self.home}/.local/bin/executor\n".encode()
        )
        self.fake("fake-executor", FAKE_EXECUTOR)
        (self.home / ".local/bin").mkdir(parents=True)
        self.assertEqual(self.post("/api/apps/executor/install", {}, 409)["error"]["confirm_code"], "remote_installer")
        view = self.do("executor", "install", RUN_IT)
        self.assertEqual(self.app("executor")["state"], "running")
        self.assertNotIn(EXECUTOR_KEY, json.dumps(self.get(f"/api/jobs/{view['id']}/logs")) + json.dumps(self.get("/api/apps")))
        self.do("executor", "stop")
        self.assertEqual(self.app("executor")["state"], "stopped")

    def test_installer_cannot_use_sudo_and_local_key_loopback_only(self) -> None:
        self.installers["https://executor.sh/docs/install.sh"] = b"#!/bin/sh\nset -e\nsudo -n touch /etc/x\n"
        self.fake("sudo", f"#!/bin/bash\ntouch {self.bin}/system-changed\n")
        self.assertEqual(self.do("executor", "install", RUN_IT, want="failed")["error"]["code"], "needs_action")
        self.assertFalse((self.bin / "system-changed").exists())
        write(self.home / ".executor/v2/cli/keys.json", json.dumps({"apiKey": EXECUTOR_KEY}))
        self.assertEqual(self.apps.executor._local_key("http://127.0.0.1:4312"), EXECUTOR_KEY)
        self.assertIsNone(self.apps.executor._local_key("https://executor.example.com"))
        self.assertIsNone(self.apps.executor._local_key("http://127.0.0.1.example.com"))

    def test_hermes_preserves_config_and_undo_is_exact(self) -> None:
        self.fake("hermes", FAKE_HERMES)
        cfg, env = self.home / ".hermes/config.yaml", self.home / ".hermes/.env"
        write(cfg, HERMES_CONFIG, 0o600)
        write(env, HERMES_ENV, 0o600)
        self.installed("qwen4-256k")
        self.start_model("qwen4-256k")
        self.configure("hermes", mode="add")
        got = json.loads(cfg.read_text())
        self.assertEqual(got["model"]["provider"], "openrouter")
        self.assertEqual(got["providers"]["exl3"]["models"]["exl3-local"]["context_length"], CONTEXT)
        self.do("hermes", "undo")
        self.assertEqual((cfg.read_text(), env.read_text()), (HERMES_CONFIG, HERMES_ENV))
        self.assertEqual((stat.S_IMODE(cfg.stat().st_mode), stat.S_IMODE(env.stat().st_mode)), (0o600, 0o600))
        self.configure("hermes", mode="add")
        cfg.write_text(cfg.read_text() + "\n# user edit\n")
        self.assertEqual(self.post("/api/apps/hermes/undo", {}, 409)["error"]["code"], "conflict")

    def test_hermes_refuses_users_executor_and_rolls_back(self) -> None:
        self.fake("hermes", FAKE_HERMES)
        self.fake("executor", FAKE_EXECUTOR, self.home / ".local/bin")
        cfg = self.home / ".hermes/config.yaml"
        write(cfg, json.dumps({"mcp_servers": {"executor": {"url": "https://theirs.example/mcp"}}}))
        self.installed("qwen4-256k")
        self.start_model("qwen4-256k")
        self.assertEqual(self.post("/api/apps/hermes/configure", {"mode": "add", "executor": True}, 409)["error"]["code"], "conflict")
        write(cfg, HERMES_CONFIG)
        write(self.bin / "hermes-refuses-providers.exl3.models.exl3-local.context_length", "1")
        self.configure("hermes", want="failed", mode="add")
        self.assertEqual(cfg.read_text(), HERMES_CONFIG)

    def test_openclaw_preserves_models_refuses_executor_and_rolls_back(self) -> None:
        self.fake("openclaw", FAKE_OPENCLAW)
        self.fake("executor", FAKE_EXECUTOR, self.home / ".local/bin")
        cfg = self.home / ".openclaw/openclaw.json"
        write(cfg, OPENCLAW_CONFIG, 0o600)
        self.installed("qwen4-256k")
        self.start_model("qwen4-256k")
        self.configure("openclaw", mode="add")
        models = json.loads(cfg.read_text())["models"]["providers"]["exl3"]["models"]
        self.assertEqual([m["id"] for m in models], ["exl3-local", "custom-model"])
        self.do("openclaw", "undo")
        self.assertEqual(cfg.read_text(), OPENCLAW_CONFIG)
        write(self.bin / "openclaw-invalid-later", "1")
        self.configure("openclaw", want="failed", mode="add")
        self.assertEqual(cfg.read_text(), OPENCLAW_CONFIG)
        (self.bin / "openclaw-invalid-later").unlink()
        write(cfg, json.dumps({"mcp": {"servers": {"executor": {"url": "https://theirs.example/mcp"}}}}))
        self.assertEqual(self.post("/api/apps/openclaw/configure", {"mode": "add", "executor": True}, 409)["error"]["code"], "conflict")

    def test_model_switch_syncs_agents_and_undo_still_works(self) -> None:
        self.fake("hermes", FAKE_HERMES)
        self.fake("openclaw", FAKE_OPENCLAW)
        hermes, openclaw = self.home / ".hermes/config.yaml", self.home / ".openclaw/openclaw.json"
        write(hermes, HERMES_CONFIG)
        write(openclaw, OPENCLAW_CONFIG)
        self.installed("qwen4-256k", "qwen38-96k")
        self.start_model("qwen4-256k")
        self.configure("hermes", mode="add")
        self.configure("openclaw", mode="add")
        self.tabby.max_seq_len, self.tabby.use_vision = 98304, False
        self.start_model("qwen38-96k", confirm=["replace_running"])
        self.assertEqual(json.loads(hermes.read_text())["providers"]["exl3"]["models"]["exl3-local"]["context_length"], 98304)
        self.assertEqual(json.loads(openclaw.read_text())["models"]["providers"]["exl3"]["models"][0]["input"], ["text"])
        self.do("hermes", "undo")
        self.do("openclaw", "undo")
        self.assertEqual((hermes.read_text(), openclaw.read_text()), (HERMES_CONFIG, OPENCLAW_CONFIG))

    def test_connect_refuses_bad_urls(self) -> None:
        for bad in (None, "", "127.0.0.1:3000", "file:///etc/passwd", "ftp://host", "javascript:alert(1)", "http://user@host", "http://host:99999"):
            self.assertEqual(self.post("/api/apps/searxng/connect", {"url": bad}, 400)["error"]["code"], "bad_request", bad)


class HelpersTest(TempCase):
    def test_insecure_redirect_never_followed(self) -> None:
        asked: list[str] = []

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                asked.append(self.path)
                self.send_response(302 if self.path == "/start" else 200)
                self.send_header("Location", "/evil")
                self.send_header("Content-Length", "0")
                self.end_headers()

            log_message = lambda self, *a: None

        with serve_http(Handler) as port:
            url = f"http://127.0.0.1:{port}/start"
            with self.assertRaisesRegex(OSError, "insecure"):
                urllib.request.build_opener(base.HttpsRedirects).open(url, timeout=5)
            with self.assertRaisesRegex(OSError, "isn't secure"):
                base.download(url)
            self.assertEqual(asked, ["/start"])
        with self.assertRaisesRegex(OSError, "insecure"):
            base.HttpsRedirects().redirect_request(urllib.request.Request("https://a.example/x"), None, 302, "", {}, "http://b.example/y")
        ok = base.HttpsRedirects().redirect_request(urllib.request.Request("https://a.example/x"), None, 302, "", {}, "https://b.example/y")
        self.assertEqual(ok.full_url, "https://b.example/y")

    def test_stream_timeout_and_port_free(self) -> None:
        self.assertEqual(stream(["bash", "-c", "echo hi; sleep 20"], timeout=0.3), (124, "hi"))
        self.assertEqual(stream(["/does/not/exist"], timeout=1)[0], 127)
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            s.listen()
            port = s.getsockname()[1]
            self.assertFalse(base.port_free(port))
            self.assertNotEqual(base.next_port(port), port)


if __name__ == "__main__":
    unittest.main()
