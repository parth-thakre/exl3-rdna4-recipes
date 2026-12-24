#!/usr/bin/env python3
"""
Tests for packaging/: the exl3-companion command, the AppDir, and the desktop and package files. Standard library only.

    python3 packaging/test_packaging.py

The command runs for real, with its own home folder and port, against the real service or a stand-in for one. systemd-run,
xdg-open, notify-send, podman and docker are replaced by scripts that write down how they were called.
"""

from __future__ import annotations

import configparser
import http.client
import importlib.util
import json
import os
import pty
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any
from unittest import mock

PACKAGING = Path(__file__).resolve().parent
REPO = PACKAGING.parent
COMMAND = PACKAGING / "exl3-companion"
TRAY = PACKAGING / "tray/target/release/exl3-tray"
VERSION = re.search(r'^VERSION = "(.+)"$', (REPO / "serve/tabby_telemetry.py").read_text(), re.M)[1]

RECORDER = """\
#!/bin/bash
printf '%s\\n' "$(basename "$0") $*" >> "$HOME/calls"
"""
# Like the real one: a clean environment with only what --setenv names, and the command keeps running
SYSTEMD_RUN = RECORDER + """\
[ -z "${NO_SYSTEMD:-}" ] || exit 1
if [ -n "${UNIT_TAKEN:-}" ] && [[ " $* " = *" --unit=exl3-companion "* ]]; then
    echo "Unit exl3-companion.service was already loaded or has a fragment file." >&2; exit 1
fi
keep=()
while [ "$1" != -- ]; do
    case $1 in --setenv=*) name=${1#*=}; keep+=("$name=${!name}") ;; esac
    shift
done
shift
setsid env -i "${keep[@]}" "$@" > "$HOME/service.log" 2>&1 < /dev/null &
"""
# Stands in for serve/controller.py: answers from a file and writes down every change it is asked for
SERVICE = """\
import http.server, json, sys, time
port, answers, log = int(sys.argv[1]), json.load(open(sys.argv[2])), sys.argv[3]
class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        if answers.get(self.path) == "hang": time.sleep(30)
        body = json.dumps(answers.get(self.path, {})).encode()
        self.send_response(200 if self.path in answers else 404)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"])).decode()
        with open(log, "a") as f:
            print(self.path, self.headers["X-EXL3-Token"], body, file=f)
        self.do_GET()
    def log_message(self, *args): pass
http.server.ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()
"""


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait_for(check, what: str, timeout: float = 15.0) -> Any:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = check()
        if value:
            return value
        time.sleep(0.05)
    raise AssertionError(f"timed out waiting for {what}")


class CommandCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="exl3-packaging-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.home, self.bin = self.tmp / "home", self.tmp / "bin"
        self.state = self.home / ".local/state/exl3-rdna4"
        self.home.mkdir()
        self.bin.mkdir()
        for name in ("xdg-open", "notify-send"):
            self.script(self.bin / name, RECORDER)
        for name in ("podman", "docker", "tailscale"):
            self.script(self.bin / name, "#!/bin/bash\nexit 1\n")
        self.script(self.bin / "systemd-run", SYSTEMD_RUN)
        self.port = free_port()
        self.env = {
            "HOME": str(self.home), "PATH": f"{self.bin}:/usr/bin:/bin", "USER": "someone", "LANG": "C.UTF-8",
            "EXL3_COMPANION_TEST_PORT": str(self.port), "DBUS_SESSION_BUS_ADDRESS": "unix:path=/nonexistent",
        }
        self.addCleanup(self.kill_listener)

    @staticmethod
    def script(path: Path, text: str) -> Path:
        path.write_text(text)
        path.chmod(0o755)
        return path

    def run_command(self, *args: str, command: Path = COMMAND, **env: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [str(command), *args], env={**self.env, **env}, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60
        )

    def ok(self, *args: str, **kwargs: Any) -> str:
        result = self.run_command(*args, **kwargs)
        log = self.home / "service.log"
        self.assertEqual(result.returncode, 0, result.stderr + (log.read_text() if log.exists() else ""))
        return result.stdout

    def calls(self, name: str) -> list[str]:
        path = self.home / "calls"
        lines = path.read_text().splitlines() if path.exists() else []
        return [line.removeprefix(name + " ") for line in lines if line.startswith(name + " ")]

    def get(self, path: str = "/api/status") -> dict[str, Any] | None:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            conn.request("GET", path)
            return json.loads(conn.getresponse().read())
        except (OSError, ValueError, http.client.HTTPException):
            return None
        finally:
            conn.close()

    def redeem(self, code: str) -> tuple[int, Any]:
        """What the page does with the code in its address."""
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            conn.request("POST", "/api/system/redeem", json.dumps({"code": code}), {
                "Content-Type": "application/json", "Origin": f"http://127.0.0.1:{self.port}",
            })
            response = conn.getresponse()
            return response.status, json.loads(response.read())
        finally:
            conn.close()

    def listener(self) -> int | None:
        """Not launcher.py's own way of finding it."""
        out = subprocess.run(["ss", "-Hltnp", f"sport = :{self.port}"], capture_output=True, text=True).stdout
        found = re.search(r"pid=(\d+)", out)
        return int(found[1]) if found else None

    def kill_listener(self) -> None:
        pid = self.listener()
        if pid:
            os.kill(pid, signal.SIGKILL)

    def background(self, *argv: str) -> subprocess.Popen[bytes]:
        proc = subprocess.Popen(argv, env=self.env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(proc.wait)
        self.addCleanup(proc.kill)
        wait_for(self.listener, argv[1])
        return proc

    def fake_service(
        self, version: str, state: str = "idle", jobs: list[dict[str, Any]] | None = None, **more: Any
    ) -> subprocess.Popen[bytes]:
        answers = {
            "/api/status": {"version": version, "companion": True},
            "/api/jobs": {"jobs": jobs or []},
            "/api/jobs/1": {"state": "succeeded"},
            "/api/usage/bar": {"state": state, "speed": {"now_tps": 141.8}, "model": {"name": "Qwen4 35B"}},
            "/api/apps": {"apps": [{"id": "open-webui", "state": "running", "owned": True, "url": "http://127.0.0.1:3080", "actions": ["open", "stop"]}]},
            "/api/models": {"active": {"id": "qwen4-256k", "state": "ready"}},
            "/api/apps/open-webui/stop": {"job_id": "1"},
            "/api/models/stop": {"job_id": "1"},
            "/api/system/launch-code": {"code": "a-code"},
            **{path: answer for path, answer in more.items() if answer is not None},
        }
        for path in (path for path, answer in more.items() if answer is None):
            del answers[path]
        self.state.mkdir(parents=True, exist_ok=True)
        (self.state / "control.token").write_text("t" * 43 + "\n")
        script, data = self.tmp / "controller.py", self.tmp / "answers.json"
        script.write_text(SERVICE)
        data.write_text(json.dumps(answers))
        return self.background(sys.executable, str(script), str(self.port), str(data), str(self.tmp / "changes"))


class Open(CommandCase):
    def test_start_reuse_status_stop(self) -> None:
        self.ok("open", LD_LIBRARY_PATH="/tmp/.mount_x/usr/lib", PYTHONHOME="/tmp/.mount_x", PYTHONPATH="/x", TABBY_API_KEY="key")
        status = self.get()
        self.assertEqual((status["companion"], status["version"]), (True, VERSION))
        pid = self.listener()

        token = (self.state / "control.token").read_text().strip()
        address, _, code = self.calls("xdg-open")[0].partition("#c=")
        self.assertEqual(address, f"http://127.0.0.1:{self.port}/")
        self.assertGreaterEqual(len(code), 32)
        self.assertNotIn(token, (self.home / "calls").read_text(), "command lines are public")
        self.assertEqual([self.redeem(code)[0] for _ in range(2)], [200, 401], "the code lets the page in, once")
        args = self.calls("systemd-run")[0]
        for part in ("--user", "--unit=exl3-companion", "-p KillMode=process", f"-- {COMMAND} daemon"):
            self.assertIn(part, args)
        self.assertNotIn("=key", args, "secrets stay out of command lines")
        env = Path(f"/proc/{pid}/environ").read_text()
        for name in ("LD_LIBRARY_PATH", "PYTHONHOME", "PYTHONPATH"):
            self.assertNotIn(name, env)
        self.assertIn("TABBY_API_KEY=key", env)

        self.ok("open")
        self.assertEqual(self.listener(), pid, "a running service is used again")
        self.assertEqual(len(self.calls("systemd-run")), 1)
        self.assertEqual(len(self.calls("xdg-open")), 2)

        out = self.ok("status")
        self.assertIn(f"running, version {VERSION}", out)
        self.assertRegex(out, r"Model: +stopped")

        self.ok("stop")
        self.assertIsNone(self.listener())
        result = self.run_command("status")
        self.assertEqual(result.returncode, 3)
        self.assertRegex(result.stdout, r"Service: +not running")
        self.assertIn("isn't running", self.ok("stop"))

    def test_a_unit_name_that_is_still_in_use(self) -> None:
        """Podman's network helpers outlive the service, and systemd keeps its name for them."""
        self.ok("open", UNIT_TAKEN="1")
        self.assertRegex(self.calls("systemd-run")[-1], r"--unit=exl3-companion-\d+ ")
        self.assertFalse((self.state / "companion.log").exists(), "it is still in systemd")

    def test_without_systemd(self) -> None:
        self.ok("open", NO_SYSTEMD="1", LD_LIBRARY_PATH="/x", PYTHONHOME="/x")
        self.assertTrue(self.get()["companion"])
        self.assertIn("EXL3 Companion: http://", (self.state / "companion.log").read_text())
        env = Path(f"/proc/{self.listener()}/environ").read_text()
        self.assertNotIn("LD_LIBRARY_PATH", env)
        self.assertNotIn("PYTHONHOME", env)

    def test_older_service_is_replaced(self) -> None:
        old = self.fake_service("0.9.9")
        self.assertIn("0.9.9 is older", self.ok("open"))
        self.assertEqual(old.wait(5), -signal.SIGTERM)
        self.assertEqual(self.get()["version"], VERSION)
        self.assertFalse((self.tmp / "changes").exists(), "the model wasn't touched")

    def assert_kept(self, **more: Any) -> None:
        service = self.fake_service("0.9.9", **more)
        out = self.ok("open")
        self.assertIn("doesn't say whether it is busy", out, more)
        self.assertIn("exl3-companion stop", out)
        self.assertIsNone(service.poll(), more)
        self.assertEqual(self.calls("systemd-run"), [])
        service.kill()
        service.wait()

    def test_an_older_service_that_does_not_answer_is_kept(self) -> None:
        """It may be reading a long prompt."""
        self.assert_kept(**{"/api/jobs": "hang"})

    def test_an_older_service_that_does_not_know_is_kept(self) -> None:
        for more in ({"/api/usage/bar": None}, {"/api/jobs": None}, {"/api/jobs": {}}):
            self.assert_kept(**more)

    def test_a_service_without_launch_codes_opens_read_only(self) -> None:
        self.fake_service(VERSION, **{"/api/system/launch-code": None})
        result = self.run_command("open")
        self.assertEqual((result.returncode, self.calls("xdg-open")), (0, [f"http://127.0.0.1:{self.port}"]))
        self.assertIn("can't let the page make changes", result.stderr)

    def test_the_state_folder_is_private(self) -> None:
        self.state.mkdir(parents=True)
        self.state.chmod(0o755)
        self.ok("open")
        self.assertEqual(self.state.stat().st_mode & 0o777, 0o700)

    def test_engine_and_proxy_settings_reach_the_service(self) -> None:
        settings = {
            "DOCKER_HOST": "unix:///run/user/1000/docker.sock", "DOCKER_CONTEXT": "rootless", "DOCKER_CONFIG": "/x", "CONTAINER_HOST": "unix:///y",
            "HTTPS_PROXY": "http://proxy:1", "http_proxy": "http://proxy:2", "NO_PROXY": "a", "no_proxy": "a",
        }
        self.ok("open", **settings)
        env = Path(f"/proc/{self.listener()}/environ").read_text().split("\0")
        self.assertLessEqual({f"{k}={v}" for k, v in settings.items()}, set(env))

    def test_same_or_newer_service_is_kept(self) -> None:
        for version in (VERSION, "99.0.0"):
            service = self.fake_service(version)
            self.ok("open")
            self.assertIsNone(service.poll())
            service.kill()
            service.wait()

    def test_busy_older_service_is_kept(self) -> None:
        for state, jobs in (("generating", []), ("off", [{"id": "1", "state": "running"}])):
            service = self.fake_service("0.9.9", state, jobs)
            self.assertIn("once the model is idle", self.ok("open"))
            self.assertIsNone(service.poll())
            service.kill()
            service.wait()

    def test_plain_collector(self) -> None:
        argv = (sys.executable, str(REPO / "serve/tabby_telemetry.py"), "--listen", f"127.0.0.1:{self.port}")
        collector = self.background(*argv)
        result = self.run_command("open")
        self.assertEqual(result.returncode, 1)
        self.assertIn("open --replace", result.stderr)
        self.assertIsNone(collector.poll(), "nobody agreed to stop it")
        self.assertEqual(self.calls("xdg-open"), [])
        self.assertIn("plain telemetry collector", self.run_command("status").stdout)

        for answer, code in (("n", 1), ("y", 0)):  # in a terminal it asks
            ours, theirs = pty.openpty()
            os.write(ours, f"{answer}\n".encode())
            result = subprocess.run([COMMAND, "open"], env=self.env, stdin=theirs, stdout=theirs, stderr=theirs, timeout=60)
            os.close(theirs)
            shown = os.read(ours, 4096).decode()
            os.close(ours)
            self.assertIn("Stop it and start EXL3 Companion instead? [y/N]", shown)
            self.assertEqual(result.returncode, code, shown)
            self.assertEqual(collector.poll() is None, answer == "n")
        self.assertTrue(self.get()["companion"])

    def test_plain_collector_with_replace(self) -> None:
        self.background(sys.executable, str(REPO / "serve/tabby_telemetry.py"), "--listen", f"127.0.0.1:{self.port}")
        self.ok("open", "--replace")
        self.assertTrue(self.get()["companion"])

    def test_port_used_by_something_else(self) -> None:
        other = self.background(sys.executable, "-m", "http.server", "--bind", "127.0.0.1", str(self.port))
        result = self.run_command("open", "--replace")
        self.assertEqual(result.returncode, 1)
        self.assertIn(f"Port {self.port} is used by", result.stderr)
        self.assertIn(f"(process {other.pid})", result.stderr)
        self.assertEqual(self.calls("notify-send"), ["EXL3 Companion " + result.stderr.strip().removeprefix("exl3-companion: ")])
        self.assertIsNone(other.poll())
        self.assertEqual(self.calls("systemd-run") + self.calls("xdg-open"), [])
        self.assertIn("isn't running", self.ok("stop"))
        self.assertIsNone(other.poll())


class WhoHasThePort(unittest.TestCase):
    """launcher.py's answer from tables like those in /proc. The real thing would need a second user."""

    def setUp(self) -> None:
        spec = importlib.util.spec_from_file_location("exl3_launcher", PACKAGING / "launcher.py")
        self.launcher = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.launcher)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.launcher.PROC = self.proc = Path(folder.name)
        for pid, inode in ((11, 1), (12, 2)):
            (self.proc / f"{pid}/fd").mkdir(parents=True)
            (self.proc / f"{pid}/fd/3").symlink_to(f"socket:[{inode}]")
        (self.proc / "net").mkdir()

    def pid(self, *rows: tuple[str, int, int]) -> int | None:
        """rows: address, user, inode."""
        for table, size in (("tcp", 8), ("tcp6", 32)):
            lines = [f"  0: {a}:{self.launcher.PORT:04X} 0:0 0A 0:0 0:0 0 {uid} 0 {inode} 1" for a, uid, inode in rows if len(a) == size]
            (self.proc / "net" / table).write_text("\n".join(["  sl  local_address", *lines]) + "\n")
        return self.launcher.listener()

    def test_listener(self) -> None:
        me, other = os.getuid(), os.getuid() + 1
        v4, any4, mapped, any6, v6 = self.launcher.LOCAL_ADDRESSES
        lan = "0501A8C0"
        self.assertIsNone(self.pid())
        for address in (v4, any4, mapped, any6, v6):
            self.assertEqual(self.pid((address, me, 1)), 11, address)
            self.assertIsNone(self.pid((address, other, 1)), address)
        self.assertIsNone(self.pid((lan, me, 1)), "it doesn't answer on 127.0.0.1")
        self.assertEqual(self.pid((lan, other, 1), (v4, me, 2)), 12)
        self.assertEqual(self.pid((v6, me, 1), (v4, me, 2)), 12, "the one that answers on 127.0.0.1")
        self.assertIsNone(self.pid((v6, me, 1), (v4, other, 2)), "ours next to someone else's")

    def test_the_token_stays_here_if_the_port_is_someone_elses(self) -> None:
        self.pid((self.launcher.LOCAL_ADDRESSES[0], os.getuid() + 1, 1))
        with mock.patch.object(self.launcher.http.client, "HTTPConnection") as connection, self.assertRaises(ValueError):
            self.launcher.request("POST", "/api/system/launch-code", {})
        connection.assert_not_called()


class StopAndTray(CommandCase):
    def test_stop_all_asks_the_service_first(self) -> None:
        service = self.fake_service(VERSION, "generating", [{"id": "1", "state": "running"}])
        self.assertIn("Qwen4 35B, generating at 142 tok/s", self.ok("status"))
        self.ok("stop", "--all")
        self.assertEqual(service.wait(5), -signal.SIGTERM)
        token = "t" * 43
        self.assertEqual((self.tmp / "changes").read_text().splitlines(), [
            f"/api/jobs/1/cancel {token} {{}}",
            f"/api/apps/open-webui/stop {token} {{}}",
            f'/api/models/stop {token} {{"confirm": ["requests_in_flight"]}}',
        ])

    def test_stop_leaves_the_model(self) -> None:
        self.fake_service(VERSION)
        self.assertIn("A running model stays up", self.ok("stop"))
        self.assertFalse((self.tmp / "changes").exists())

    def test_stop_all_without_the_service(self) -> None:
        result = self.run_command("stop", "--all")
        self.assertEqual(result.returncode, 1)
        self.assertIn("Open EXL3 Companion first", result.stderr)

    @unittest.skipUnless(TRAY.exists(), "exl3-tray isn't built")
    def test_tray_exits_quietly_without_a_desktop(self) -> None:
        self.ok("tray")


class AppDir(CommandCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.build = Path(tempfile.mkdtemp(prefix="exl3-appdir-"))
        cls.addClassCleanup(shutil.rmtree, cls.build, ignore_errors=True)
        env = {**os.environ, "BUILD": str(cls.build), "DIST": str(cls.build / "dist")}
        subprocess.run([str(PACKAGING / "build_appimage.sh"), "--dry-run"], env=env, check=True, stdout=subprocess.DEVNULL)
        cls.appdir = cls.build / "EXL3-Companion.AppDir"
        cls.app = cls.appdir / "usr/lib/exl3-companion"

    def test_contents(self) -> None:
        for name in ("AppRun", "exl3-companion.desktop", "exl3-companion.svg", ".DirIcon"):
            self.assertTrue((self.appdir / name).exists(), name)
        for name in (
            "serve/controller.py", "serve/companion/profiles.json", "serve/companion/ui/index.html", "container/run.sh",
            "container/image.sh", "setup/gpu_check.sh", "dashboard/index.html", "dashboard/data/recipes.json", "triage.sh", "LICENSE",
        ):
            self.assertTrue((self.app / "recipe" / name).is_file(), name)
        files = [str(p.relative_to(self.appdir)) for p in self.appdir.rglob("*")]
        self.assertEqual([f for f in files if re.search(r"__pycache__|/test_|\.git|\.pyc$", f)], [])
        self.assertEqual((self.app / "bin/exl3-tray").exists(), TRAY.exists())
        for path in (self.appdir / "AppRun", self.app / "bin/exl3-companion", self.app / "recipe/container/run.sh"):
            self.assertEqual(path.stat().st_mode & 0o777, 0o755)

    def test_opens_by_default_and_refers_to_the_image(self) -> None:
        image = self.script(self.tmp / "My EXL3.AppImage", textwrap.dedent(f"""\
            #!/bin/bash
            export APPIMAGE={str(self.tmp)!r}"/My EXL3.AppImage" APPDIR={self.appdir}
            exec {self.appdir}/AppRun "$@"
            """))
        self.ok(command=image)  # a double click
        self.assertIn(f"-- {image} daemon", self.calls("systemd-run")[0])
        self.assertNotIn(str(self.appdir), " ".join(self.calls("systemd-run")))
        self.assertEqual(len(self.calls("xdg-open")), 1)
        pid = self.listener()
        self.assertIn(str(self.app / "recipe/serve/controller.py"), Path(f"/proc/{pid}/cmdline").read_text())
        self.assertNotIn("APPIMAGE", Path(f"/proc/{pid}/environ").read_text())
        self.ok("stop", command=image)

    def test_another_appimage_isnt_ours(self) -> None:
        """Typed in a terminal that is itself an AppImage."""
        self.ok("open", APPIMAGE="/opt/Terminal.AppImage", APPDIR="/tmp/.mount_Termin")
        self.assertIn(f"-- {COMMAND} daemon", self.calls("systemd-run")[0])

    def test_nothing_starts_at_login(self) -> None:
        self.ok("open")
        self.assertFalse((self.home / ".config").exists())
        shipped = [p for p in self.appdir.rglob("*") if "autostart" in p.name]
        self.assertEqual(shipped, [])


class Files(unittest.TestCase):
    def test_desktop_entry(self) -> None:
        entry = configparser.ConfigParser(interpolation=None)
        entry.optionxform = str
        entry.read(PACKAGING / "exl3-companion.desktop")
        want = {
            "Type": "Application", "Name": "EXL3 Companion", "Exec": "exl3-companion open", "Terminal": "false",
            "Categories": "Utility;Development;", "Icon": "exl3-companion", "StartupNotify": "true",
        }
        self.assertEqual(want, {k: entry["Desktop Entry"].get(k) for k in want})
        if shutil.which("desktop-file-validate"):
            subprocess.run(["desktop-file-validate", str(PACKAGING / "exl3-companion.desktop")], check=True, stdout=subprocess.DEVNULL)

    def test_icon(self) -> None:
        root = ET.parse(PACKAGING / "exl3-companion.svg").getroot()
        fills = {e.get("fill") for e in root}
        self.assertLessEqual({"#101317", "#FF8A4C"}, fills)
        self.assertEqual({e.tag.rpartition("}")[2] for e in root}, {"rect"}, "packaging/tray/src/icon.rs only draws these")

    def test_nfpm_config(self) -> None:
        text = (PACKAGING / "nfpm.yaml").read_text()
        for line in (
            "name: exl3-companion", "arch: amd64", "version: ${VERSION}", "    dst: /usr/lib/exl3-companion/",
            "    dst: /usr/bin/exl3-companion", "    dst: /usr/share/applications/exl3-companion.desktop",
            "    dst: /usr/share/icons/hicolor/scalable/apps/exl3-companion.svg", "      - python3 >= 3.11", "      - python3 (>= 3.11)",
        ):
            self.assertIn(f"\n{line}\n", f"\n{text}")
        self.assertEqual(text.count("\n      - curl\n"), 2, "container/run.sh needs it, in both formats")
        with tempfile.TemporaryDirectory() as tmp:
            stage = f'source "{PACKAGING}/common.sh"; stage "$BUILD/packages"'
            subprocess.run(["bash", "-euc", stage], env={**os.environ, "BUILD": tmp}, check=True)
            for src in re.findall(r"- src: (\S+)", text):
                path = Path(tmp, src) if not src.startswith("/") else Path(tmp, "packages" + src)
                self.assertTrue(path.exists(), src)
        try:
            import yaml
        except ImportError:
            return
        self.assertEqual(set(yaml.safe_load(text)["overrides"]), {"rpm", "deb"})
        yaml.safe_load((REPO / ".github/workflows/companion-release.yml").read_text())

    def test_only_tracked_files_are_packaged(self) -> None:
        """A config or token that lies in the checkout, but isn't ignored, must not be shipped."""
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp, "repo")
            for name in ("packaging/common.sh", "packaging/exl3-companion", "packaging/launcher.py", "packaging/exl3-companion.desktop",
                         "packaging/exl3-companion.svg", "serve/tabby_telemetry.py", "serve/controller.py"):
                (repo / name).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(REPO / name, repo / name)
            for command in (["init", "-q"], ["add", "."]):
                subprocess.run(["git", "-C", str(repo), *command], check=True)
            (repo / "serve/api_tokens.yml").write_text("admin_key: secret\n")
            (repo / "serve/controller.py").write_text("# changed, not committed\n")
            stage = f'source "{repo}/packaging/common.sh"; stage "$BUILD/packages"'
            subprocess.run(["bash", "-euc", stage], env={**os.environ, "BUILD": tmp}, check=True)
            recipe = Path(tmp, "packages/usr/lib/exl3-companion/recipe")
            self.assertEqual({p.name for p in (recipe / "serve").iterdir()}, {"tabby_telemetry.py", "controller.py"})
            self.assertEqual((recipe / "serve/controller.py").read_text(), "# changed, not committed\n")

    def test_the_release_workflow(self) -> None:
        text = (REPO / ".github/workflows/companion-release.yml").read_text()
        self.assertLess(text.index("--no-install-recommends rpm"), text.index("rpm -qp"))
        case = textwrap.dedent(text[text.index("          case $GITHUB_REF_NAME in"):text.index("          gh release create")])
        for tag, want in (
            ("companion-v1.2.0", "--latest"), ("companion-v1.2.0-rc1", "--prerelease --latest=false"),
            ("companion-v1.2.0-beta.2", "--prerelease --latest=false"), ("companion-v1.2.0-alpha", "--prerelease --latest=false"),
        ):
            script = f'GITHUB_REF_NAME={tag}\n{case}echo "${{kind[@]}}"'
            self.assertEqual(subprocess.run(["bash", "-euc", script], capture_output=True, text=True, check=True).stdout.strip(), want, tag)

    def test_versions_agree(self) -> None:
        cargo = (PACKAGING / "tray/Cargo.toml").read_text()
        self.assertIn(f'\nversion = "{VERSION}"\n', cargo)

    def test_scripts_parse(self) -> None:
        for name in ("exl3-companion", "AppRun", "common.sh", "build_appimage.sh", "build_packages.sh"):
            subprocess.run(["bash", "-n", str(PACKAGING / name)], check=True)

    def test_packages_need_nfpm(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            for tool in ("bash", "dirname", "basename", "sed"):
                os.symlink(shutil.which(tool), Path(tmp, tool))
            result = subprocess.run([shutil.which("bash"), str(PACKAGING / "build_packages.sh")], env={"PATH": tmp}, capture_output=True, text=True)
        self.assertEqual(result.returncode, 1)
        self.assertIn("nfpm isn't installed", result.stderr)


if __name__ == "__main__":
    unittest.main()
