#!/usr/bin/env python3
"""
Core security, recipe/launcher, and smoke tests for serve/controller.py and serve/companion/.
Standard library only; no GPU, container engine, or network needed.

    python3 serve/test_controller.py
"""

from __future__ import annotations

import http.client
import json
import os
import re
import stat
import sys
import tempfile
import textwrap
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest import mock

SERVE = Path(__file__).resolve().parent
REPO = SERVE.parent
sys.path[:0] = [str(SERVE), str(REPO / "dashboard/scripts")]

import controller  # noqa: E402
import mock_tabby  # noqa: E402
from companion import ApiError, CONTAINER  # noqa: E402
from companion.detect import System, choose_models_dir, list_folder  # noqa: E402
from companion.jobs import Jobs  # noqa: E402
from companion.proc import clean_env, redact, run  # noqa: E402
from companion.profiles import MODES, Catalog  # noqa: E402
from companion.state import Store  # noqa: E402

MIB = 1024 * 1024
CATALOG = Catalog()


def write(path: Path, text: str, mode: int | None = None) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    if mode is not None:
        path.chmod(mode)
    return path


def link(path: Path, target: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.symlink_to(target)


class FakeMachine:
    """/sys, /proc and /dev of a 9700X with an RX 9070 XT and an iGPU."""

    def __init__(self, root: Path, held_mib: int = 57, total_kib: int = 31_684_334, avail_kib: int = 21_810_000) -> None:
        self.root = root
        pci = root / "sys/devices/pci0000:00"
        self.card, igpu = pci / "0000:03:00.0", pci / "0000:13:00.0"
        for dev, device_id, total, used in ((self.card, "0x7550", 16304, held_mib), (igpu, "0x13c0", 512, 20)):
            write(dev / "vendor", "0x1002\n")
            write(dev / "device", device_id + "\n")
            write(dev / "mem_info_vram_total", str(total * MIB))
            write(dev / "mem_info_vram_used", str(used * MIB))
        write(self.card / "pp_od_clk_voltage", "OD_SCLK_OFFSET:\n0Mhz\nOD_VDDGFX_OFFSET:\n0mV\n")
        write(self.card / "hwmon/hwmon4/power1_cap", "304000000")
        write(self.card / "hwmon/hwmon4/power1_cap_default", "304000000")
        link(root / "sys/class/drm/card1/device", self.card)
        link(root / "sys/class/drm/card2/device", igpu)
        for n, (version, location) in enumerate(((0, 0), (100306, 0x1300), (120001, 0x300))):
            write(root / f"sys/class/kfd/kfd/topology/nodes/{n}/properties", f"gfx_target_version {version}\nlocation_id {location}\ndomain 0\n")
        disk = root / "sys/devices/nvme/nvme1n1"
        write(disk / "queue/rotational", "0\n")
        write(disk / "nvme1n1p3/partition", "3\n")
        link(root / "sys/class/block/nvme1n1", disk)
        link(root / "sys/class/block/nvme1n1p3", disk / "nvme1n1p3")
        for name in ("kfd", "dri/renderD128", "nvme1n1p3"):
            write(root / "dev" / name, "")
        self.memory(total_kib, avail_kib)
        write(root / "proc/cpuinfo", "model name\t: AMD Ryzen 7 9700X 8-Core Processor\nflags\t\t: fpu avx2 avx512f avx512_vbmi\n")
        write(root / "proc/self/mountinfo", "65 46 0:38 /home / rw,relatime shared:173 - btrfs /dev/nvme1n1p3 rw,ssd,subvol=/home\n")

    def memory(self, total_kib: int, avail_kib: int) -> None:
        write(self.root / "proc/meminfo", f"MemTotal: {total_kib} kB\nMemAvailable: {avail_kib} kB\nSwapTotal: 8388604 kB\n")

    def system(self) -> System:
        r = self.root
        return System(drm_root=str(r / "sys/class/drm"), proc=str(r / "proc"), sys_root=str(r / "sys"), dev=str(r / "dev"))


class TempCase(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(prefix="exl3-companion-test-")
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name).resolve()


# ---------------------------------------------------------------------------
# Hardware detection, recommendations, and profile/launcher alignment
# ---------------------------------------------------------------------------


class DetectAndRecommendTest(TempCase):
    BASE = {
        "gpu_ok": True, "vram_total_mib": 16304, "held_mib": 57, "ram_gib": 30.2, "ram_class_gb": 32,
        "available_gib": 20.8, "storage": "ssd", "simd": "avx512-vbmi",
    }

    def test_detect_gpu_ram_cpu_and_folders(self) -> None:
        system = FakeMachine(self.tmp, held_mib=1200).system()
        gpu = system.gpu()
        self.assertEqual((gpu["name"], gpu["gfx"], gpu["supported"]), ("Radeon RX 9070 XT", "gfx1201", True))
        self.assertEqual((gpu["vram_total_mib"], gpu["vram_used_mib"], gpu["vram_free_mib"]), (16304, 1200, 15104))
        self.assertEqual(system.ram(), {"total_gib": 30.2, "available_gib": 20.8, "class_gb": 32})
        self.assertEqual(system.cpu(), {"name": "Ryzen 7 9700X", "simd": "avx512-vbmi"})

        home = self.tmp / "home"
        for name in ("Models", "apps", ".hidden"):
            (home / name).mkdir(parents=True)
        got = list_folder(system, str(home), home)
        self.assertEqual([e["name"] for e in got["entries"]], ["apps", "Models"])
        self.assertEqual((got["path"], got["parent"], got["writable"], got["kind"]), (str(home), str(self.tmp), True, "ssd"))
        # 2_500_000 * 4096 = 10_240_000_000 bytes -> 10.2 GB decimal (vs 9.5 GiB binary)
        with mock.patch("companion.detect.os.statvfs", return_value=SimpleNamespace(f_bavail=2_500_000, f_frsize=4096)):
            self.assertEqual(system.folder(home)["free_gb"], 10.2)
        for bad in ("relative", "/proc/1", "/sys", str(home / "x\0y")):
            with self.assertRaises(ApiError):
                list_folder(system, bad, home)
        for bad in (None, "", "models", "/", str(self.tmp / "a:b")):
            with self.assertRaises(ApiError):
                choose_models_dir(bad)

    def test_recommendations_and_cutoffs(self) -> None:
        def pick(**changes: Any) -> tuple[Any, Any, str]:
            r = CATALOG.recommend({**self.BASE, **changes})
            return r["profile_id"], r["env"].get("SPLIT"), r["fit"]

        for changes, want in (
            ({}, ("glimmer-256k", None, "tight")),
            ({"available_gib": 25.2}, ("nemochonk-256k", "368", "tight")),
            ({"held_mib": 951}, ("qwen4-256k", "160", "good")),
            ({"held_mib": 1001, "ram_gib": 27.9}, ("qwen38-96k", None, "good")),
            ({"held_mib": 2201}, (None, None, "none")),
            ({"gpu_ok": False}, (None, None, "none")),
        ):
            with self.subTest(changes):
                self.assertEqual(pick(**changes), want)
        self.assertEqual(CATALOG.require("qwen4-1m").fit(self.BASE, CATALOG.card_mib, "desktop")["fit"], "none")


class ProfilesTest(unittest.TestCase):
    RUN_SH = "\n".join((REPO / "container" / name).read_text(encoding="utf-8") for name in ("run.sh", "glimmer.sh"))

    def test_match_the_launcher(self) -> None:
        ids = ["qwen4-256k", "qwen4-1m", "glimmer-256k", "glimmer-128k", "qwen38-96k", "inkling-128k", "nemochonk-256k"]
        self.assertEqual([p.id for p in CATALOG.profiles if p.backend == "tabby"], ids)
        for p in CATALOG.profiles:
            if p.backend == "radiance":  # .github/scripts/test_radiance.py exercises these downloads
                continue
            self.assertIn(p["served_model"], self.RUN_SH)
            for f in p["files"]:
                self.assertIn(f["dir"].split("/")[-1], self.RUN_SH)
                if f["marker"]:
                    self.assertIn(f["marker"], self.RUN_SH)
            self.assertAlmostEqual(p.total_bytes() / 1e9, p["download_gb"], delta=0.15, msg=p.id)

    def test_radiance_files_and_quant_identity(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            selectors = {p["env"]["MODEL"]: p for p in CATALOG.profiles if p.backend == "radiance"}
            self.assertEqual(set(selectors), {"radiance-iq4r", "radiance-iq3r", "radiance-glimmer", "radiance-breadchonk",
                                              "radiance-glimmer-wave3", "radiance-breadchonk-wave3"})
            for selector, p in selectors.items():
                if selector.endswith("-wave3"):
                    self.assertEqual(p.files({}), selectors[selector.removesuffix("-wave3")].files({}))
                self.assertEqual([x for x in selectors.values() if x.matches({"MODEL": selector})], [p])
                self.assertAlmostEqual(p.total_bytes() / 1e9, p["download_gb"], delta=0.05)
                self.assertFalse(p.matches({"MODEL": "qwen4"}))
                artifact, = p.files({})
                folder = root / artifact["dir"]
                stamp = write(folder / ".download-complete", artifact["marker"] + "\n")
                model = write(folder / artifact["needs"][0], "incomplete")
                self.assertFalse(p.downloaded(root))
                with model.open("wb") as f:
                    f.truncate(artifact["bytes"])
                self.assertTrue(p.downloaded(root))
                stamp.write_text("older drafter")
                self.assertFalse(p.downloaded(root))

    def test_two_modes_and_allowlist(self) -> None:
        for p in CATALOG.profiles:
            for env in [r["env"] for r in map(p.recipe, MODES)] + [x["overrides"] for x in p["presets"]]:
                own = {k: v for k, v in env.items() if k not in p["env"]}
                self.assertEqual(p.check_overrides(own), own, p.id)
        nemo = CATALOG.require("nemochonk-256k")
        self.assertIsNone(nemo.mode_of({"MODEL": "nemochonk"}))
        self.assertEqual(nemo.mode_of({"MODEL": "nemochonk", "SPLIT": "368", "CHUNK": "8192"}), "full_gpu")
        self.assertEqual(nemo.mode_of({"MODEL": "nemochonk", "SPLIT": "400", "CHUNK": "8192"}), "desktop")

    def test_glimmer_ablation_and_revisions(self) -> None:
        for profile in CATALOG.profiles:
            if profile.id in ("qwen4-256k", "qwen4-1m"):
                self.assertEqual(profile.check_overrides({"EXL3_ABLATION": 1}), {"EXL3_ABLATION": "1"})
                continue
            if profile.id not in ("glimmer-256k", "glimmer-128k"):
                with self.assertRaises(ApiError):
                    profile.check_overrides({"EXL3_ABLATION": "1"})
                continue
            for switch in ("0", "1"):
                flag = {"EXL3_ABLATION": switch}
                self.assertEqual(profile.check_overrides(flag), flag)
                self.assertNotIn("EXL3_ABLATION", profile.settings("desktop"))
            for value in ("yes", "2", True, 123):
                with self.assertRaises(ApiError):
                    profile.check_overrides({"EXL3_ABLATION": value})
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                item = profile["files"][0]
                folder = root / item["dir"]
                write(folder / "config.json", "{}")
                repo, current = item["marker"].split("@")
                for revision in [current, *item["previous_revisions"]]:
                    self.assertIn(revision, self.RUN_SH)
                    stamp = write(folder / ".download-complete", f"{repo}@{revision}\n")
                    self.assertTrue(profile.downloaded(root, {"DRAFT": "none"}))
                    self.assertFalse(profile.downloaded(root))
                    stamp.write_text(f"different-repo@{revision}\n")
                    self.assertFalse(profile.downloaded(root, {"DRAFT": "none"}))

    def test_overrides_are_an_allowlist(self) -> None:
        p = CATALOG.require("qwen4-256k")
        self.assertEqual(p.check_overrides({"SPLIT": 144}), {"SPLIT": "144"})
        for bad in ({"IMAGE": "evil"}, {"MODELS": "/"}, {"EXL3_X": "1"}, {"SPLIT": "256"}, {"SPLIT": "1;id"}, {"SPLIT": True}, {"SPLIT": "١٤٤"}, []):
            with self.assertRaises(ApiError, msg=bad):
                p.check_overrides(bad)


# ---------------------------------------------------------------------------
# Private state, secrets, and HTTP server harness
# ---------------------------------------------------------------------------


class StateTest(TempCase):
    def wait_saved(self, folder: Path, job: Any, timeout: float = 5.0) -> dict[str, Any]:
        path = folder / f"{job.id}.json"
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if job.finished and path.exists():
                try:
                    view = json.loads(path.read_text(encoding="utf-8"))
                    if view.get("state") in ("succeeded", "failed", "cancelled"):
                        return view
                except (OSError, ValueError):
                    pass
            time.sleep(0.01)
        self.fail(f"job {job.id} did not persist terminal state in {timeout}s")

    def test_private_state_files_and_secret_redaction(self) -> None:
        store = Store(self.tmp / "state")
        store.set(onboarding_complete=True)
        store.secret("webui", lambda: "hunter2hunter2")
        for name in ("control.token", "companion.json", "secrets.json"):
            self.assertEqual(stat.S_IMODE((store.root / name).stat().st_mode), 0o600, name)
        self.assertEqual(stat.S_IMODE(store.root.stat().st_mode), 0o700)
        self.assertEqual(Store(store.root).secret("webui", lambda: "other"), "hunter2hunter2")

        text = redact("Bearer abc.def hf_abcdefghijk \x1b[31mapi_key: s3cret, my-own-token-value", ["my-own-token-value"])
        for leaked in ("abc.def", "hf_abc", "s3cret", "my-own", "\x1b"):
            self.assertNotIn(leaked, text)
        with mock.patch.dict(os.environ, LD_LIBRARY_PATH="/x", PYTHONHOME="/x", EXL3_TUNING="0"):
            self.assertEqual({k for k in clean_env() if k.startswith(("LD_", "PYTHON", "EXL3_"))}, set())

        jobs = Jobs(self.tmp / "jobs", lambda: ["my-own-secret-value"])
        job = jobs.start("start_model", None, lambda j: (_ for _ in ()).throw(RuntimeError("refused my-own-secret-value")), ("start_model",), "Done")
        view = self.wait_saved(self.tmp / "jobs", job)
        self.assertEqual(view["error"]["message"], "refused <redacted>")
        self.assertNotIn("my-own-secret", json.dumps(jobs.list()) + "\n".join(job.lines()))

    def test_who_has_the_port(self) -> None:
        def table(*rows: tuple[str, int, str, int]) -> str:
            lines = [f"   {n}: {a}:{p:04X} 00000000:0000 {st} 00000000:00000000 00:00000000 00000000  {uid}        0 1" for n, (a, p, st, uid) in enumerate(rows)]
            return "\n".join(["  sl  local_address ...", *lines]) + "\n"

        me, other = os.getuid(), os.getuid() + 1
        loopback, anywhere, lan = "0100007F", "00000000", "0501A8C0"
        for v4, v6, ours in (
            ([(loopback, 8097, "0A", me)], [], True), ([(loopback, 8097, "0A", other)], [], False),
            ([(lan, 8097, "0A", me)], [], False), ([(anywhere, 8097, "0A", me)], [], True),
            ([(loopback, 8097, "0A", other)], [("0" * 32, 8097, "0A", me)], False),
        ):
            write(self.tmp / "net/tcp", table(*v4))
            write(self.tmp / "net/tcp6", table(*v6))
            self.assertEqual(controller.listener_is_ours(8097, self.tmp), ours, (v4, v6))


FAKE_PODMAN = """\
#!/bin/bash
here=$(dirname "$0"); echo "$*" >> "$here/calls"
case $1 in
    --version) echo "podman version 6.2.1" ;;
    info) echo crun ;;
    image) cat "$here/image-tree" ;;
    inspect) [ -f "$here/container.json" ] && cat "$here/container.json" ;;
    ps) echo '[]' ;;
    logs) echo "Using draft model: x" ;;
    rm) rm -f "$here/container.json" ;;
esac
"""

FAKE_RUN_SH = """\
#!/bin/bash
here=$(cat "$(dirname "$0")/bin"); env > "$here/env"
[ "$MODEL" = qwen38 ] && MODEL=qwen
cat > "$here/container.json" <<END
[{"Id": "c$RANDOM$RANDOM$RANDOM", "State": {"Running": true, "ExitCode": 0, "StartedAt": "$(date -u +%Y-%m-%dT%H:%M:%SZ)"},
  "Config": {"Labels": {"io.exl3.companion": "1"}, "Env": ["MODEL=$MODEL", "CTX=$CTX", "SPLIT=$SPLIT", "EXL3_ABLATION=$EXL3_ABLATION"]}}]
END
echo "starting exl3-rdna4 ($CT, $MODEL, ${CTX:-default} context)"
echo "ready: $MODEL on http://127.0.0.1:$PORT/v1 (OpenAI-compatible, no API key; local only)"
"""


class MockServer(mock_tabby.MockState):
    """Loaded exactly while the fake container exists."""

    container: Path

    @property
    def loaded(self) -> bool:  # type: ignore[override]
        return self.container.exists()

    @loaded.setter
    def loaded(self, value: bool) -> None:
        pass


class ServerCase(TempCase):
    held_mib = 57

    def setUp(self) -> None:
        super().setUp()
        self.bin = self.tmp / "bin"
        write(self.bin / "podman", FAKE_PODMAN, 0o755)
        write(self.bin / "docker", "#!/bin/sh\nexit 1\n", 0o755)
        write(self.tmp / "recipe/container/run.sh", FAKE_RUN_SH, 0o755)
        write(self.tmp / "recipe/container/bin", str(self.bin))
        write(self.tmp / "recipe/triage.sh", textwrap.dedent("""\
            f=$(mktemp "${TMPDIR:-/tmp}/exl3-rdna4-triage.XXXXXX.md")
            printf 'prompt\\n### System\\npassword=letmein123\\nkey executors-own-key\\n' > "$f"; echo "$f"
            """))
        patch = mock.patch.dict(os.environ, PATH=f"{self.bin}:{os.environ['PATH']}", HOME=str(self.tmp / "home"), EXL3_TUNING="0")
        patch.start()
        self.addCleanup(patch.stop)
        os.environ.pop("XDG_CACHE_HOME", None)

        self.machine = FakeMachine(self.tmp / "machine", held_mib=self.held_mib)
        self.models_dir = self.tmp / "models"
        self.models_dir.mkdir()
        # Scope fake free space strictly to self.tmp; all other paths delegate to real os.statvfs.
        real_statvfs, tmp_root = os.statvfs, self.tmp

        def scoped_statvfs(path: os.PathLike[str] | str) -> Any:
            p = Path(os.path.realpath(path))
            if p == tmp_root or tmp_root in p.parents:
                return SimpleNamespace(f_bavail=500 * 1024**3 // 4096, f_frsize=4096)
            return real_statvfs(path)

        self.enterContext(mock.patch("companion.detect.os.statvfs", side_effect=scoped_statvfs))

        self.tabby = MockServer("Qwen4-35B-A3B-EXL3-3.65bpw", 261888, None, 200.0, 20.0, None)
        self.tabby.container = self.bin / "container.json"
        upstream = mock_tabby.make_server("127.0.0.1", 0, self.tabby)
        self.serve(upstream)

        args = controller.parse_args([
            "--listen", "127.0.0.1:0", "--upstream", f"http://127.0.0.1:{upstream.server_address[1]}", "--no-browser",
            "--state-dir", str(self.tmp / "state"), "--models-dir", str(self.models_dir), "--recipe", str(self.tmp / "recipe"),
        ])
        self.state, server = controller.make_companion(args, self.machine.system())
        self.port = server.server_address[1]
        self.token = self.state.store.token
        self.serve(server)
        self.addCleanup(self.state.stop)
        self.addCleanup(self.state.jobs.stop_all)

    def serve(self, server: Any) -> None:
        threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

    def installed(self, *profile_ids: str) -> None:
        for profile_id in profile_ids:
            for f in CATALOG.require(profile_id)["files"]:
                write(self.models_dir / f["dir"] / ".download-complete", (f["marker"] or "x") + "\n")
                for name in f["needs"]:
                    write(self.models_dir / f["dir"] / name, "{}")

    def request(self, method: str, path: str, body: Any = None, headers: dict[str, str] | None = None, token: bool = True) -> tuple[int, http.client.HTTPMessage, bytes]:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
        send = {"X-EXL3-Token": self.token} if token else {}
        data = None
        if body is not None:
            data = body if isinstance(body, bytes) else json.dumps(body).encode()
            send["Content-Type"] = "application/json"
        send.update(headers or {})
        try:
            conn.request(method, path, data, {k: v for k, v in send.items() if v is not None})
            r = conn.getresponse()
            return r.status, r.headers, r.read()
        finally:
            conn.close()

    def get(self, path: str, **kw: Any) -> Any:
        code, _, raw = self.request("GET", path, **kw)
        self.assertEqual(code, 200, raw)
        return json.loads(raw)

    def post(self, path: str, body: Any = None, want: int = 202) -> Any:
        code, _, raw = self.request("POST", path, {} if body is None else body)
        self.assertEqual(code, want, raw)
        return json.loads(raw)

    def wait_job(self, job_id: str, timeout: float = 20.0) -> dict[str, Any]:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            view = self.get(f"/api/jobs/{job_id}")
            if view["state"] in ("succeeded", "failed", "cancelled"):
                return view
            time.sleep(0.02)
        self.fail(f"job still {view}")

    def start_model(self, profile_id: str, **body: Any) -> dict[str, Any]:
        view = self.wait_job(self.post(f"/api/models/{profile_id}/start", body)["job_id"])
        self.assertEqual(view["state"], "succeeded", view)
        return view

    def run_env(self) -> dict[str, str]:
        return dict(line.split("=", 1) for line in (self.bin / "env").read_text().splitlines() if "=" in line)


class SecurityTest(ServerCase):
    CHANGES = ("/api/models/glimmer-256k/ablation", "/api/system/onboarding", "/api/models/qwen4-256k/start", "/api/models/stop", "/api/apps/open-webui/install", "/api/system/launch-code")

    def assert_refused(self, want: int, code: str, *args: Any, **kw: Any) -> None:
        status_, headers, raw = self.request(*args, **kw)
        self.assertEqual((status_, json.loads(raw)["error"]["code"]), (want, code), (args, kw))
        self.assertEqual([k for k in headers if k.lower().startswith("access-control-")], [])

    def test_only_listens_on_this_computer(self) -> None:
        for listen in ("0.0.0.0:8097", "192.168.1.5:8097", "[::]:8097", "example.com:8097", "127.0.0.1:x"):
            with self.assertRaises(SystemExit), mock.patch("sys.stderr"):
                controller.parse_args(["--listen", listen])

    def test_wrong_host_and_foreign_origin_refused(self) -> None:
        for host in ("evil.example", f"127.0.0.1:{self.port}.evil.example", "127.0.0.1:1"):
            self.assert_refused(403, "forbidden_origin", "GET", "/api/models", headers={"Host": host})
            self.assert_refused(403, "forbidden_origin", "POST", "/api/models/stop", {}, headers={"Host": host})
        for origin in ("https://evil.example", "null", f"https://127.0.0.1:{self.port}"):
            self.assert_refused(403, "forbidden_origin", "GET", "/api/logs", headers={"Origin": origin})
            self.assert_refused(403, "forbidden_origin", "POST", "/api/models/stop", {}, headers={"Origin": origin})
        self.assert_refused(403, "forbidden_origin", "GET", "/api/logs", headers={"Sec-Fetch-Site": "cross-site"})
        self.assertEqual(self.request("GET", "/api/jobs", headers={"Host": f"localhost:{self.port}"})[0], 200)

    def test_changes_require_token_and_json(self) -> None:
        for path in self.CHANGES:
            self.assert_refused(401, "token_required", "POST", path, {}, token=False)
            self.assert_refused(401, "token_required", "POST", path, {}, headers={"X-EXL3-Token": "wrong"})
            self.assert_refused(400, "bad_request", "POST", path, b"{}", headers={"Content-Type": "text/plain"})
        self.assert_refused(401, "token_required", "GET", "/api/system/folders?path=/", token=False)
        for body in (b"{", b"[]", b"{" + b" " * 70_000 + b"}"):
            self.assert_refused(400, "bad_request", "POST", "/api/system/onboarding", body)

    def test_launch_code_single_use_and_never_leaks_token(self) -> None:
        code = self.post("/api/system/launch-code", {}, 200)["code"]
        own = {"Origin": f"http://127.0.0.1:{self.port}", "Sec-Fetch-Site": "same-origin"}
        status_, headers, raw = self.request("POST", "/api/system/redeem", {"code": code}, headers=own, token=False)
        self.assertEqual((status_, headers["Cache-Control"]), (200, "no-store"))
        session = json.loads(raw)["token"]
        self.assertNotIn(session, (self.token, code))
        self.assert_refused(401, "token_required", "POST", "/api/system/redeem", {"code": code}, headers=own, token=False)
        self.assertEqual(self.get("/api/system/auth", headers={"X-EXL3-Token": session}), {"writable": True})
        self.assertEqual(self.get("/api/system/auth", token=False), {"writable": False})
        with mock.patch.object(controller.webbrowser, "open", return_value=True) as browser, mock.patch("builtins.print"):
            self.assertEqual(controller.main(["--listen", f"127.0.0.1:{self.port}", "--state-dir", str(self.tmp / "state")]), 0)
            url = browser.call_args.args[0]
            self.assertRegex(url, rf"^http://127\.0\.0\.1:{self.port}/#c=[\w-]{{40,}}$")
            self.assertNotIn(self.token, url)

    def test_shared_interface_and_legacy_urls(self) -> None:
        code, headers, page = self.request("GET", "/", token=False)
        self.assertEqual(code, 200)
        self.assertIn(b'data-runtime="local"', page)
        self.assertIn(b'href="#activity"', page)
        self.assertIn(b'href="#benchmarks"', page)
        self.assertIn("connect-src 'self';", headers["Content-Security-Policy"])
        self.assertEqual(self.request("GET", "/advanced/")[2], page)
        for path in ("ui/app.js", "ui/api.js", "ui/styles.css", "ui/nemo.png", "app.js", "styles.css", "data/recipes.json"):
            status, _, asset = self.request("GET", "/" + path, token=False)
            self.assertEqual(status, 200, path)
            self.assertEqual(asset, self.request("GET", "/advanced/" + path)[2])
        for old in ("/ui/", "/ui/index.html"):
            status, headers, _ = self.request("GET", old)
            self.assertEqual((status, headers["Location"]), (301, "/"))

    def test_static_files_stay_in_their_folder(self) -> None:
        for path in ("/ui/../profiles.json", "/ui/%2e%2e/profiles.json", "/ui/../state.py", "/ui/%2e%2e/state.py", "/advanced/../serve/controller.py", "/advanced/scripts/mock_tabby.py"):
            self.assertNotEqual(self.request("GET", path)[0], 200, path)
        _, headers, page = self.request("GET", "/advanced/")
        self.assertIn(b"<html", page)
        self.assertIn("frame-ancestors 'none'", headers["Content-Security-Policy"])


class ControllerSmokeTest(ServerCase):
    def test_wave3_needs_matching_local_image(self) -> None:
        version = (REPO / "container/wave3/version.sh").read_text()
        write(self.tmp / "recipe/container/wave3/version.sh", version)

        def modes():
            rows = self.get("/api/models")["models"]
            return [row["modes"]["full_gpu"] for row in rows if "wave3" in row["id"]]

        write(self.bin / "image-tree", "other build")
        blocked = modes()
        self.assertEqual(len(blocked), 2)
        self.assertTrue(all(m["fit"] == "none" and "container/wave3/build.sh" in m["fit_reason"] for m in blocked))
        write(self.bin / "image-tree", version.split("WAVE3_TREE=")[1].strip())
        ready = modes()
        self.assertEqual(sorted(m["slots"] for m in ready), [1, 2])
        self.assertEqual(sorted(m["draft"] for m in ready), ["dflash2", "mtp"])
        self.assertTrue(all(m["fit"] == "tight" and m["vision"] and m["context"] == 524288 for m in ready))

    def test_radiance_discovery_metrics_and_switch_back(self) -> None:
        model = "qwen4-35b-a3b"
        card = {"id": model, "state": "resident", "owned_by": "radiance", "max_model_len": 262144,
                "capabilities": {"image": False}}
        health = {"models": {model: "resident"}}
        metrics = """
radiance:prefill_tokens_total{model_name="qwen4-35b-a3b",engine="0"} 402
radiance:decode_tokens_total{model_name="qwen4-35b-a3b",engine="0"} 100
vllm:request_success_total{model_name="qwen4-35b-a3b",engine="0",finished_reason="stop"} 3
vllm:request_success_total{model_name="qwen4-35b-a3b",engine="0",finished_reason="length"} 1
vllm:num_requests_running{model_name="qwen4-35b-a3b",engine="0"} 2
radiance:decode_tokens_per_second{model_name="qwen4-35b-a3b",engine="0"} 131.7
"""
        replies = {"/health": health, "/v1/models": {"data": [{**card, "id": "x", "parent": model}, card]},
                   "/metrics": metrics}

        def fetch(path, *args, **kwargs):
            return (200 if path in replies else 404, replies.get(path), None, 1)

        with mock.patch.object(self.state, "fetch_upstream_json", fetch):
            self.assertEqual(self.state.poll_status_once(), "ok")
            self.assertEqual(self.get("/v1/models")["data"][0]["max_model_len"], 262144)
            self.assertEqual(len(self.get("/v1/models")["data"]), 1)
            replies["/v1/models"]["data"].append({**card, "state": None, "id": model + ":edited", "parent": model})
            self.assertEqual([m["id"] for m in self.get("/v1/models")["data"]], ["exl3-local", model + ":edited"])
            self.assertEqual(self.get("/api/usage/bar")["speed"]["jobs"], 2)
            self.assertEqual(self.state.models.model_card()["served_model"], model)
            self.assertEqual(self.state.usage.counters, (100, 402, 4))
            self.assertEqual(self.get("/api/usage/bar")["speed"]["now_tps"], 131.7)
            self.assertEqual(self.request("POST", "/run/test/admin/reload", {})[0], 404)
            health["models"][model] = card["state"] = "loading"
            self.assertEqual(self.state.poll_status_once(), "down")
            self.assertFalse(self.get("/v1/models")["data"])
            replies["/v1/models"] = {"data": [{"id": "tabby-model"}]}
            replies["/v1/model"] = {"id": "tabby-model", "parameters": {"max_seq_len": 98048}}
            self.assertEqual(self.get("/v1/models")["data"][0]["max_model_len"], 98048)
            self.assertFalse(self.state.radiance)
            # A status poll can also be the first request after a CLI switch.
            self.state.radiance = True
            replies.update({"/health": {"status": "healthy"}, "/v1/status": {"model": "tabby-model"}})
            self.assertEqual(self.state.poll_status_once(), "ok")
            self.assertFalse(self.state.radiance)
            self.assertEqual(self.state.usage.model, "tabby-model")

    def test_live_control_requires_an_owned_matching_server(self) -> None:
        endpoint = "/api/models/glimmer-256k/ablation"
        self.post(endpoint, {"enabled": "false"}, 400)
        self.post(endpoint, {"enabled": True}, 409)
        self.installed("glimmer-256k")
        self.start_model("glimmer-256k", mode="desktop")
        self.post(endpoint, {"enabled": True}, 409)
        server = self.state.models.container(max_age=0)
        server["live"] = True
        with mock.patch.object(self.state.models, "container", return_value=server), mock.patch.object(
            self.state.models, "_control", return_value="on"
        ) as control:
            self.post("/api/models/glimmer-128k/ablation", {"enabled": True}, 409)
            result = self.post(endpoint, {"enabled": True}, 200)
            self.assertTrue(result["ablation"])
            control.assert_called_once_with("podman", server["id"], "on")

    def test_qwen_catalog_only_offers_profiles_with_local_vectors(self) -> None:
        def available():
            return {m["id"] for m in self.get("/api/models")["models"] if m["ablation_profile"]}
        glimmer = {"glimmer-256k", "glimmer-128k"}
        self.assertEqual(available(), glimmer)
        write(self.models_dir / "ablation/qwen4-35b-a3b.gguf", "fixture")
        radiance = {"qwen4-radiance-iq4r-256k", "qwen4-radiance-iq3r-256k"}
        self.assertEqual(available(), glimmer | radiance)
        write(self.models_dir / "ablation/qwen4-35b-a3b.safetensors", "fixture")
        self.assertEqual(available(), glimmer | radiance | {"qwen4-256k", "qwen4-1m"})

    def test_restart_preserves_idle_switch(self) -> None:
        self.installed("glimmer-256k")
        self.start_model("glimmer-256k", mode="desktop", overrides={"EXL3_ABLATION": "1"})
        server = self.state.models.container(max_age=0)
        server.update(live=True)
        with mock.patch.object(self.state.models, "container", return_value=server), mock.patch.object(
            self.state.models, "_control", side_effect=["off", None]
        ) as control:
            self.get("/api/usage/bar")
            control.assert_not_called()
            self.assertFalse(self.get("/api/models")["active"]["ablation"])
            job = self.post("/api/models/glimmer-256k/start", {"restart": True, "confirm": ["replace_running"]})
            self.assertEqual(control.call_count, 2)
        self.assertEqual(self.wait_job(job["job_id"])["state"], "succeeded")
        self.assertEqual(self.run_env()["EXL3_ABLATION"], "0")
        self.assertEqual(self.run_env()["EXL3_LIVE_ABLATION"], "1")

    def test_glimmer_restart_toggles_ablation(self) -> None:
        self.installed("glimmer-256k")
        self.start_model("glimmer-256k", mode="desktop", overrides={"EXL3_ABLATION": "1", "CTX": "64k"})
        self.assertTrue(self.get("/api/models")["active"]["ablation"])
        self.start_model("glimmer-256k", restart=True, overrides={"EXL3_ABLATION": "0"}, confirm=["replace_running"])
        self.assertFalse(self.get("/api/models")["active"]["ablation"])
        self.assertEqual(self.run_env()["CTX"], "64k")

    def test_start_switch_stop_usage_bar_and_proxy(self) -> None:
        self.installed("qwen4-256k", "qwen38-96k")
        view = self.start_model("qwen4-256k")
        self.assertEqual(view["result"], {"profile_id": "qwen4-256k", "alias": "exl3-local", "context": 261888})
        env = self.run_env()
        self.assertEqual((env["MODEL"], env["SPLIT"], env["CT"]), ("qwen4", "128", "podman"))
        self.assertNotIn("EXL3_TUNING", env)
        catalog = self.get("/api/models")
        active = catalog["active"]
        self.assertEqual((active["mode"], active["context"], active["slots"]), ("full_gpu", 261888, 4))
        inkling = next(m for m in catalog["models"] if m["id"] == "inkling-128k")
        desktop = inkling["modes"]["desktop"]
        self.assertEqual(desktop["draft"], "mtp")
        self.assertGreater(desktop["free_ram_gib"], 0)
        self.assertGreater(desktop["max_held_mib"], 0)
        self.assertEqual([m["id"] for m in self.get("/v1/models")["data"]], ["exl3-local"])

        err = self.post("/api/models/qwen38-96k/start", {}, 409)["error"]
        self.assertEqual((err["code"], err["confirm"]), ("needs_confirm", ["replace_running"]))
        self.start_model("qwen38-96k", confirm=["replace_running"])
        self.assertEqual(self.get("/api/models")["active"]["id"], "qwen38-96k")

        self.tabby.active_jobs["x"] = {"stage": "generating", "tokens_per_second": 141.84, "prompt_tokens": 9, "gen_tokens": 5}
        self.state.poll_status_once()
        bar = self.get("/api/usage/bar")
        self.assertEqual((bar["state"], bar["speed"]["now_tps"]), ("generating", 141.8))

        code, _, raw = self.request("POST", "/v1/chat/completions", {"model": "exl3-local", "messages": [{"role": "user", "content": "hi"}], "max_tokens": 4}, token=False)
        self.assertEqual((code, json.loads(raw)["object"]), (200, "chat.completion"))
        self.assertEqual(len(self.get("/api/logs", token=False)["requests"]), 1)
        self.assertEqual(self.get("/api/metrics/summary?window=1h", token=False)["requests"], 1)
        series = self.get("/api/metrics/series?window=1h&step=30s", token=False)
        self.assertIn("gen_tps", series)
        self.assertIn("ttft_ms", series)

        self.assertEqual(self.post("/api/models/stop", {}, 409)["error"]["confirm"], ["requests_in_flight"])
        self.assertEqual(self.wait_job(self.post("/api/models/stop", {"confirm": ["requests_in_flight"]})["job_id"])["state"], "succeeded")
        self.assertEqual(self.get("/api/models")["active"]["state"], "stopped")
        self.post("/api/models/stop", {}, 409)

    def test_custom_launch_without_server_limits(self) -> None:
        models = self.state.models
        env = {"MODEL": "qwen4", "CTX": "64k", "BATCH": "1", "SPLIT": "144"}
        with (mock.patch.object(self.state.usage, "snapshot", return_value={"ready": True, "since_ms": 1}),
              mock.patch.object(models, "model_card", return_value={}),
              mock.patch.object(models, "container", return_value={"running": True, "env": env})):
            live = models.active()
            self.assertEqual((live["mode"], live["context"], live["slots"]), (None, 64 * 1024 - 256, 1))

    def test_detect_storage_space_and_diagnostics(self) -> None:
        d = self.get("/api/system/detect")
        self.assertEqual((d["gpu"]["held_mib"], d["engine"]["selected"], d["recommendation"]["profile_id"]), (57, "podman", "glimmer-256k"))
        self.assertEqual(self.post("/api/system/onboarding", {"complete": True}, 200), {"onboarding_complete": True})
        folder = self.tmp / "other"
        self.assertEqual(self.post("/api/system/storage", {"models_dir": str(folder)}, 200)["models_dir"], str(folder))
        with mock.patch.object(System, "folder", return_value={"writable": True, "free_gb": 12.0, "kind": "ssd", "fs": "btrfs"}):
            self.assertIn("only 12 GB is free", self.post("/api/models/qwen4-256k/download", {}, 409)["error"]["message"])
        report = self.post("/api/diagnostics/run", {"deep": False}, 200)
        with mock.patch.object(self.state.apps.executor, "secrets", return_value=["executors-own-key"]):
            code, _, text = self.request("GET", f"/api/diagnostics/{report['report_id']}")
        self.assertEqual(code, 200)
        self.assertIn(b"### System", text)
        self.assertNotIn(b"letmein123", text)
        self.assertNotIn(b"executors-own-key", text)


class LauncherTest(TempCase):
    def test_download_subcommand(self) -> None:
        """The real container/run.sh with a fake podman: downloads and never touches the server container."""
        fake = write(self.tmp / "podman", '#!/bin/bash\necho "$*" >> "$(dirname "$0")/calls"\n', 0o755)
        env = {"PATH": f"{fake.parent}:/usr/bin:/bin", "HOME": str(self.tmp), "CT": "podman", "MODEL": "qwen38", "MODELS": str(self.tmp / "m"), "COMPANION_JOB": "a" * 32}
        code, out, err = run(["bash", str(REPO / "container/run.sh"), "download"], timeout=20, env=env)
        self.assertEqual((code, err), (0, ""))
        self.assertRegex(out, r"(?m)^downloaded: qwen38 is ready")
        calls = (self.tmp / "calls").read_text().splitlines()
        labels = f"--label io.exl3.companion=1 --label io.exl3.companion.job={'a' * 32} "
        self.assertTrue(any(re.search(rf"^run --rm --name exl3-rdna4-download {labels}.* download qwen$", c) for c in calls), calls)
        self.assertFalse([c for c in calls if re.search(rf"(--name|rm -f) {CONTAINER}( |$)", c)], calls)

    def test_qwen4_image_probe_pull_and_error(self) -> None:
        """require_image_feature pulls once on probe exit 1, fails if still missing, and fails fast on exit 125."""
        fake = write(self.tmp / "podman", textwrap.dedent("""\
            #!/bin/bash
            here=$(dirname "$0"); echo "$*" >> "$here/calls"
            case $1 in
                image) exit 0 ;;
                pull) touch "$here/pulled"; exit 0 ;;
                run)
                    if [ "$3" = "--entrypoint" ]; then
                        [ -f "$here/runtime-err" ] && { echo "Error: cannot start container" >&2; exit 125; }
                        [ -f "$here/always-missing" ] && exit 1
                        [ -f "$here/pulled" ] && exit 0 || exit 1
                    fi
                    exit 0 ;;
            esac
            """), 0o755)
        env = {"PATH": f"{fake.parent}:/usr/bin:/bin", "HOME": str(self.tmp), "CT": "podman", "MODEL": "qwen4", "MODELS": str(self.tmp / "m"), "NO_TRIAGE": "1"}

        code, out, err = run(["bash", str(REPO / "container/run.sh"), "download"], timeout=20, env=env)
        self.assertEqual(code, 0, err)
        self.assertIn("pulling ", out)
        calls = (self.tmp / "calls").read_text().splitlines()
        probe_idxs = [i for i, c in enumerate(calls) if "--entrypoint sh" in c]
        pull_idxs = [i for i, c in enumerate(calls) if c.startswith("pull ")]
        self.assertEqual((len(probe_idxs), len(pull_idxs)), (2, 1), calls)
        self.assertTrue(probe_idxs[0] < pull_idxs[0] < probe_idxs[1], calls)
        for idx in probe_idxs:
            self.assertIn("has_qwen4 /opt/recipe/container/config.qwen4.yml", calls[idx])

        (self.tmp / "calls").unlink()
        (self.tmp / "pulled").unlink()
        write(self.tmp / "always-missing", "1")
        code, out, err = run(["bash", str(REPO / "container/run.sh"), "download"], timeout=20, env=env)
        self.assertEqual(code, 1)
        self.assertIn("has no Qwen4 3.65 bpw DFlash2 support", err)
        calls = (self.tmp / "calls").read_text().splitlines()
        probe_idxs = [i for i, c in enumerate(calls) if "--entrypoint sh" in c]
        pull_idxs = [i for i, c in enumerate(calls) if c.startswith("pull ")]
        self.assertEqual((len(probe_idxs), len(pull_idxs)), (2, 1), calls)
        self.assertTrue(probe_idxs[0] < pull_idxs[0] < probe_idxs[1], calls)

        (self.tmp / "calls").unlink()
        (self.tmp / "always-missing").unlink()
        write(self.tmp / "runtime-err", "1")
        code, _, err = run(["bash", str(REPO / "container/run.sh"), "download"], timeout=20, env=env)
        self.assertEqual(code, 1)
        self.assertIn("failed to inspect", err)
        self.assertIn("exit 125", err)
        self.assertIn("Error: cannot start container", err)
        self.assertEqual([c for c in (self.tmp / "calls").read_text().splitlines() if c.startswith("pull ")], [])


if __name__ == "__main__":
    unittest.main()
