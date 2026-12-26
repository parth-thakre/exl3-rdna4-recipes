#!/usr/bin/env python3
"""
Core smoke, security, and packaging integrity tests for packaging/. Standard library only.

    python3 packaging/test_packaging.py
"""

from __future__ import annotations

import configparser
import http.client
import importlib.util
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

PACKAGING = Path(__file__).resolve().parent
REPO = PACKAGING.parent
sys.path.insert(0, str(REPO / "serve"))
from test_helpers import find_free_port as free_port  # noqa: E402

COMMAND = PACKAGING / "exl3-companion"
TRAY = PACKAGING / "tray/target" / os.environ.get("TRAY_TARGET", "") / "release/exl3-tray"
VERSION = re.search(r'^VERSION = "(.+)"$', (REPO / "serve/tabby_telemetry.py").read_text(), re.M)[1]

RECORDER = """\
#!/bin/bash
printf '%s\\n' "$(basename "$0") $*" >> "$HOME/calls"
"""
SYSTEMD_RUN = RECORDER + """\
keep=()
while [ "$1" != -- ]; do
    case $1 in --setenv=*) name=${1#*=}; keep+=("$name=${!name}") ;; esac
    shift
done
shift
setsid env -i "${keep[@]}" "$@" > "$HOME/service.log" 2>&1 < /dev/null &
"""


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

    def run_command(self, *args: str, **env: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [str(COMMAND), *args], env={**self.env, **env}, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60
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
        out = subprocess.run(["ss", "-Hltnp", f"sport = :{self.port}"], capture_output=True, text=True).stdout
        found = re.search(r"pid=(\d+)", out)
        return int(found[1]) if found else None

    def kill_listener(self) -> None:
        pid = self.listener()
        if not pid:
            return
        try:
            cmdline = Path(f"/proc/{pid}/cmdline").read_text(errors="replace")
            environ = Path(f"/proc/{pid}/environ").read_text(errors="replace").split("\0")
        except OSError:
            return
        if "controller.py" in cmdline and f"HOME={self.home}" in environ:
            os.kill(pid, signal.SIGKILL)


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
        self.assertEqual([self.redeem(code)[0] for _ in range(2)], [200, 401], "single-use launch code")
        args = self.calls("systemd-run")[0]
        for part in ("--user", "--unit=exl3-companion", "-p KillMode=process", f"-- {COMMAND} daemon"):
            self.assertIn(part, args)
        self.assertNotIn("=key", args, "secrets stay out of command lines")
        env = Path(f"/proc/{pid}/environ").read_text()
        for name in ("LD_LIBRARY_PATH", "PYTHONHOME", "PYTHONPATH"):
            self.assertNotIn(name, env)
        self.assertIn("TABBY_API_KEY=key", env)

        self.ok("open")
        self.assertEqual((self.listener(), len(self.calls("systemd-run")), len(self.calls("xdg-open"))), (pid, 1, 2))
        out = self.ok("status")
        self.assertIn(f"running, version {VERSION}", out)
        self.assertRegex(out, r"Model: +stopped")

        self.ok("stop")
        self.assertIsNone(self.listener())
        result = self.run_command("status")
        self.assertEqual(result.returncode, 3)
        self.assertRegex(result.stdout, r"Service: +not running")
        self.assertIn("isn't running", self.ok("stop"))

    def test_the_state_folder_is_private(self) -> None:
        self.state.mkdir(parents=True)
        self.state.chmod(0o755)
        self.ok("open")
        self.assertEqual(self.state.stat().st_mode & 0o777, 0o700)


class WhoHasThePort(unittest.TestCase):
    def test_the_token_stays_here_if_the_port_is_someone_elses(self) -> None:
        spec = importlib.util.spec_from_file_location("exl3_launcher", PACKAGING / "launcher.py")
        launcher = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(launcher)
        with tempfile.TemporaryDirectory() as folder:
            launcher.PROC = proc = Path(folder)
            (proc / "11/fd").mkdir(parents=True)
            (proc / "11/fd/3").symlink_to("socket:[1]")
            (proc / "net").mkdir()
            (proc / "net/tcp6").write_text("  sl  local_address\n")
            me, other = os.getuid(), os.getuid() + 1
            v4 = launcher.LOCAL_ADDRESSES[0]
            (proc / "net/tcp").write_text(f"  sl  local_address\n  0: {v4}:{launcher.PORT:04X} 0:0 0A 0:0 0:0 0 {me} 0 1 1\n")
            self.assertEqual(launcher.listener(), 11)
            (proc / "net/tcp").write_text(f"  sl  local_address\n  0: {v4}:{launcher.PORT:04X} 0:0 0A 0:0 0:0 0 {other} 0 1 1\n")
            self.assertIsNone(launcher.listener())
            with mock.patch.object(launcher.http.client, "HTTPConnection") as connection, self.assertRaises(ValueError):
                launcher.request("POST", "/api/system/launch-code", {})
            connection.assert_not_called()


class AppDir(unittest.TestCase):
    def test_contents(self) -> None:
        with tempfile.TemporaryDirectory(prefix="exl3-appdir-") as tmp:
            build = Path(tmp)
            env = {**os.environ, "BUILD": str(build), "DIST": str(build / "dist")}
            subprocess.run([str(PACKAGING / "build_appimage.sh"), "--dry-run"], env=env, check=True, stdout=subprocess.DEVNULL)
            appdir = build / "EXL3-Companion.AppDir"
            app = appdir / "usr/lib/exl3-companion"
            self.assertEqual((appdir / ".DirIcon").read_bytes(), (app / "recipe/dashboard/ui/nemo.svg").read_bytes())
            for name in ("AppRun", "exl3-companion.desktop", "exl3-companion.svg"):
                self.assertTrue((appdir / name).exists(), name)
            for name in (
                "serve/controller.py", "serve/companion/profiles.json", "dashboard/ui/app.js", "dashboard/ui/nemo.png",
                "dashboard/app.js", "dashboard/styles.css", "dashboard/ui/styles.css", "dashboard/ui/views/models.js",
                "container/run.sh", "container/glimmer.sh", "container/wave3/archive.sh",
                "serve/ablation/prepare.sh", "serve/ablation/glimmer.py", "serve/ablation/qwen4.py",
                "serve/ablation/live.py", "serve/ablation/sitecustomize.py",
                "container/image.sh", "container/radiance.sh", "container/radiance.yaml",
                "container/radiance-glimmer.yaml", "container/radiance-breadchonk.yaml",
                "container/wave3/glimmer.yaml", "container/wave3/breadchonk.yaml", "container/wave3/version.sh",
                "container/wave3/build.sh", "container/wave3/source.sh", "container/wave3/image.sh", "container/wave3/Containerfile",
                "setup/gpu_check.sh", "dashboard/index.html", "dashboard/data/recipes.json", "triage.sh", "LICENSE",
            ):
                self.assertTrue((app / "recipe" / name).is_file(), name)
            files = [str(p.relative_to(appdir)) for p in appdir.rglob("*")]
            self.assertEqual([f for f in files if re.search(r"__pycache__|/test_|\.git|\.pyc$", f)], [])
            self.assertEqual((app / "bin/exl3-tray").exists(), TRAY.exists())
            for path in (appdir / "AppRun", app / "bin/exl3-companion", app / "recipe/container/run.sh"):
                self.assertEqual(path.stat().st_mode & 0o777, 0o755)


class Files(unittest.TestCase):
    def test_desktop_entry(self) -> None:
        entry = configparser.ConfigParser(interpolation=None)
        entry.optionxform = str
        entry.read(PACKAGING / "exl3-companion.desktop")
        want = {
            "Type": "Application", "Name": "RDNA4 Lab", "Exec": "exl3-companion open", "Terminal": "false",
            "Categories": "Utility;Development;", "Icon": "exl3-companion", "StartupNotify": "true",
        }
        self.assertEqual(want, {k: entry["Desktop Entry"].get(k) for k in want})
        if shutil.which("desktop-file-validate"):
            subprocess.run(["desktop-file-validate", str(PACKAGING / "exl3-companion.desktop")], check=True, stdout=subprocess.DEVNULL)

    def test_nfpm_config(self) -> None:
        text = (PACKAGING / "nfpm.yaml").read_text()
        for line in (
            "name: exl3-companion", "arch: amd64", "version: ${VERSION}", "    dst: /usr/lib/exl3-companion/",
            "    dst: /usr/bin/exl3-companion", "    dst: /usr/share/applications/exl3-companion.desktop",
            "    dst: /usr/share/icons/hicolor/scalable/apps/exl3-companion.svg", "      - python3 >= 3.11", "      - python3 (>= 3.11)",
        ):
            self.assertIn(f"\n{line}\n", f"\n{text}")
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
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp, "repo")
            for name in ("packaging/common.sh", "packaging/exl3-companion", "packaging/launcher.py", "packaging/exl3-companion.desktop",
                         "dashboard/ui/nemo.svg", "serve/tabby_telemetry.py", "serve/controller.py"):
                (repo / name).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(REPO / name, repo / name)
            for command in (["init", "-q"], ["add", "."]):
                subprocess.run(["git", "-C", str(repo), *command], check=True)
            (repo / "serve/api_tokens.yml").write_text("admin_key: secret\n")
            (repo / "serve/controller.py").write_text("# changed, not committed\n")
            stage = f'source "{repo}/packaging/common.sh"; stage "$BUILD/packages"'
            subprocess.run(["bash", "-euc", stage], env={**os.environ, "BUILD": tmp}, check=True)
            recipe = Path(tmp, "packages/usr/lib/exl3-companion/recipe")
            self.assertEqual(
                {str(p.relative_to(recipe)) for p in recipe.rglob("*") if p.is_file()},
                {"serve/tabby_telemetry.py", "serve/controller.py", "dashboard/ui/nemo.svg"},
            )
            self.assertEqual((recipe / "serve/controller.py").read_text(), "# changed, not committed\n")

    def test_versions_agree(self) -> None:
        cargo = (PACKAGING / "tray/Cargo.toml").read_text()
        self.assertIn(f'\nversion = "{VERSION}"\n', cargo)

    def test_scripts_parse(self) -> None:
        for name in ("exl3-companion", "AppRun", "common.sh", "build_appimage.sh", "build_packages.sh", "build_release.sh"):
            subprocess.run(["bash", "-n", str(PACKAGING / name)], check=True)


if __name__ == "__main__":
    unittest.main()
