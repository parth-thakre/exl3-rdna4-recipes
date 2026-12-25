#!/usr/bin/env python3
"""
Tests for serve/controller.py and serve/companion/. Standard library only; no GPU, container engine or network needed.

    python3 serve/test_controller.py

The controller runs in this process on a free port, against dashboard/scripts/mock_tabby.py, a fake /sys and /proc, a
fake podman, and a fake container/run.sh that prints the real one's lines.
"""

from __future__ import annotations

import http.client
import json
import os
import re
import shutil
import socket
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
from urllib.parse import urlsplit

SERVE = Path(__file__).resolve().parent
REPO = SERVE.parent
sys.path[:0] = [str(SERVE), str(REPO / "dashboard/scripts")]

import controller  # noqa: E402
import mock_tabby  # noqa: E402
import tabby_telemetry  # noqa: E402
from companion import ApiError, CONTAINER  # noqa: E402
from companion.diagnostics import anonymous  # noqa: E402
from companion.detect import System, choose_models_dir, list_folder, ram_class  # noqa: E402
from companion.jobs import Jobs  # noqa: E402
from companion.proc import clean_env, redact, run  # noqa: E402
from companion.profiles import MODES, Catalog  # noqa: E402
from companion.state import Sessions, Store  # noqa: E402
from companion.usage import bar_state, failing  # noqa: E402

MIB = 1024 * 1024
HOUR_MS = 3_600_000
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
    """/sys, /proc and /dev of a 9700X with a 9070 XT, laid out as on the real one: symlinks, and an iGPU."""

    def __init__(self, root: Path, held_mib: int = 57, total_kib: int = 31_684_334, avail_kib: int = 21_810_000, rotational: int = 0) -> None:
        self.root = root
        pci = root / "sys/devices/pci0000:00"
        self.card, igpu = pci / "0000:03:00.0", pci / "0000:13:00.0"
        for dev, device_id, total, used in ((self.card, "0x7550", 16304, held_mib), (igpu, "0x13c0", 512, 20)):
            write(dev / "vendor", "0x1002\n")
            write(dev / "device", device_id + "\n")
            write(dev / "mem_info_vram_total", str(total * MIB))
            write(dev / "mem_info_vram_used", str(used * MIB))
        write(self.card / "pp_od_clk_voltage", "OD_SCLK_OFFSET:\n0Mhz\nOD_VDDGFX_OFFSET:\n0mV\nOD_RANGE:\nVDDGFX_OFFSET:    -200mv          0mv\n")
        write(self.card / "hwmon/hwmon4/power1_cap", "304000000")
        write(self.card / "hwmon/hwmon4/power1_cap_default", "304000000")
        link(root / "sys/class/drm/card1/device", self.card)
        link(root / "sys/class/drm/card2/device", igpu)
        for n, (version, location) in enumerate(((0, 0), (100306, 0x1300), (120001, 0x300))):
            write(root / f"sys/class/kfd/kfd/topology/nodes/{n}/properties", f"gfx_target_version {version}\nlocation_id {location}\ndomain 0\n")
        disk = root / "sys/devices/nvme/nvme1n1"
        write(disk / "queue/rotational", f"{rotational}\n")
        write(disk / "nvme1n1p3/partition", "3\n")
        link(root / "sys/class/block/nvme1n1", disk)
        link(root / "sys/class/block/nvme1n1p3", disk / "nvme1n1p3")
        for name in ("kfd", "dri/renderD128", "nvme1n1p3"):
            write(root / "dev" / name, "")
        self.memory(total_kib, avail_kib)
        write(root / "proc/cpuinfo", "model name\t: AMD Ryzen 7 9700X 8-Core Processor\nflags\t\t: fpu avx2 avx512f avx512_vbmi\n")
        self.mounts("65 46 0:38 /home / rw,relatime shared:173 - btrfs /dev/nvme1n1p3 rw,ssd,subvol=/home")

    def memory(self, total_kib: int, avail_kib: int) -> None:
        write(self.root / "proc/meminfo", f"MemTotal: {total_kib} kB\nMemAvailable: {avail_kib} kB\nSwapTotal: 8388604 kB\n")

    def mounts(self, *lines: str) -> None:
        write(self.root / "proc/self/mountinfo", "\n".join(lines) + "\n")

    def held(self, mib: int) -> None:
        write(self.card / "mem_info_vram_used", str(mib * MIB))

    def system(self) -> System:
        r = self.root
        return System(drm_root=str(r / "sys/class/drm"), proc=str(r / "proc"), sys_root=str(r / "sys"), dev=str(r / "dev"))


class TempCase(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory(prefix="exl3-companion-test-")
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name).resolve()


# ---------------------------------------------------------------------------
# Hardware detection and recommendations
# ---------------------------------------------------------------------------


class DetectTest(TempCase):
    def test_ram_class_is_the_size_on_the_box(self) -> None:
        for gib, size in ((30.2, 32), (28.0, 32), (27.9, 24), (15.1, 16), (14.0, 16), (13.9, 12), (62.5, 64), (1.0, 4)):
            self.assertEqual(ram_class(gib), size, gib)

    def test_reads_the_card_not_the_igpu(self) -> None:
        system = FakeMachine(self.tmp, held_mib=1200).system()
        gpu = system.gpu()
        self.assertEqual((gpu["name"], gpu["gfx"], gpu["supported"]), ("Radeon RX 9070 XT", "gfx1201", True))
        self.assertEqual((gpu["vram_total_mib"], gpu["vram_used_mib"], gpu["vram_free_mib"]), (16304, 1200, 15104))
        self.assertEqual(system.ram(), {"total_gib": 30.2, "available_gib": 20.8, "class_gb": 32})
        self.assertEqual(system.cpu(), {"name": "Ryzen 7 9700X", "simd": "avx512-vbmi"})

    def test_drm_root_from_the_environment(self) -> None:
        FakeMachine(self.tmp)
        with mock.patch.dict(os.environ, EXL3_DRM_ROOT=str(self.tmp / "sys/class/drm")):
            self.assertEqual(System().gpu()["vram_total_mib"], 16304)
        with mock.patch.dict(os.environ, EXL3_DRM_ROOT=str(self.tmp / "nowhere")):
            self.assertFalse(System().gpu()["found"])

    def test_undervolt_and_power_cap(self) -> None:
        machine = FakeMachine(self.tmp)
        self.assertEqual(machine.system().gpu()["not_stock"], [])
        write(machine.card / "pp_od_clk_voltage", "OD_SCLK_OFFSET:\n0Mhz\nOD_VDDGFX_OFFSET:\n-60mV\n")
        write(machine.card / "hwmon/hwmon4/power1_cap", "275000000")
        self.assertEqual(machine.system().gpu()["not_stock"], ["Voltage offset -60mV", "Power cap 275 W of 304 W"])

    def test_disk_kinds(self) -> None:
        machine = FakeMachine(self.tmp)
        system = machine.system()
        self.assertEqual(system.disk_kind(*system.mount_of(Path("/home/u/models"))), "ssd")  # btrfs has no usable st_dev
        write(self.tmp / "sys/devices/nvme/nvme1n1/queue/rotational", "1\n")
        self.assertEqual(system.disk_kind(*system.mount_of(Path("/home/u"))), "hdd")
        machine.mounts(
            "1 0 0:1 / / rw - btrfs /dev/nvme1n1p3 rw",
            "2 1 0:2 / /mnt/my\\040disk rw - autofs systemd-1 rw",
            "3 1 0:3 / /mnt/my\\040disk rw - fuse.sshfs host:/x rw",
            "4 1 0:4 / /tmp rw - tmpfs tmpfs rw",
        )
        self.assertEqual(system.disk_kind(*system.mount_of(Path("/mnt/my disk/a"))), "network")
        self.assertEqual(system.mount_of(Path("/mnt/my diskette"))[0], "btrfs")
        self.assertEqual(system.disk_kind(*system.mount_of(Path("/tmp"))), "unknown")

    def test_luks_on_an_ssd(self) -> None:
        machine = FakeMachine(self.tmp)
        write(self.tmp / "sys/devices/virtual/dm-0/slaves/nvme1n1p3", "")
        link(self.tmp / "sys/class/block/dm-0", self.tmp / "sys/devices/virtual/dm-0")
        write(self.tmp / "dev/dm-0", "")
        link(self.tmp / "dev/mapper/luks-1", self.tmp / "dev/dm-0")
        self.assertEqual(machine.system().disk_kind("ext4", "/dev/mapper/luks-1"), "ssd")

    def test_btrfs_across_an_ssd_and_a_hard_drive(self) -> None:
        machine = FakeMachine(self.tmp)
        write(self.tmp / "sys/devices/sda/queue/rotational", "1\n")
        link(self.tmp / "sys/class/block/sda", self.tmp / "sys/devices/sda")
        for name in ("nvme1n1p3", "sda"):
            write(self.tmp / "sys/fs/btrfs/uuid/devices" / name, "")
        self.assertEqual(machine.system().disk_kind("btrfs", "/dev/nvme1n1p3"), "hdd")

    def test_a_filesystem_that_goes_away_meanwhile(self) -> None:
        system = FakeMachine(self.tmp).system()
        write(self.tmp / "sys/fs/btrfs/gone/devices/sdb", "")
        with mock.patch("companion.detect.os.listdir", side_effect=FileNotFoundError):
            self.assertEqual(system.disk_kind("btrfs", "/dev/nvme1n1p3"), "ssd")

    def test_a_folder_that_cannot_be_read(self) -> None:
        system = FakeMachine(self.tmp).system()
        (self.tmp / "a").mkdir()
        for target, error in (("companion.detect.os.scandir", OSError(5, "Input/output error")), ("companion.detect.os.statvfs", OSError(116, "Stale file handle"))):
            with self.subTest(target), mock.patch(target, side_effect=error), self.assertRaisesRegex(ApiError, error.strerror):
                list_folder(system, str(self.tmp), self.tmp)

    def test_a_download_needs_no_working_card(self) -> None:
        system = FakeMachine(self.tmp).system()
        (self.tmp / "dev/kfd").unlink()
        for name, text in (("podman", "echo podman version 6.2.1"), ("docker", "exit 1")):
            write(self.tmp / "bin" / name, f"#!/bin/bash\n{text}\n", 0o755)
        with mock.patch.dict(os.environ, PATH=f"{self.tmp}/bin:{os.environ['PATH']}"):
            engine = system.engine()
        self.assertEqual((engine["selected"], engine["ready"], engine["can_download"]), ("podman", False, True))
        self.assertIn("/dev/kfd", engine["issue"])

    def test_folders(self) -> None:
        system = FakeMachine(self.tmp).system()
        home = self.tmp / "home"
        for name in ("Models", "apps", ".hidden"):
            (home / name).mkdir(parents=True)
        write(home / "file.txt", "x")
        got = list_folder(system, str(home), home)
        self.assertEqual([e["name"] for e in got["entries"]], ["apps", "Models"])
        self.assertEqual((got["path"], got["parent"], got["writable"], got["kind"]), (str(home), str(self.tmp), True, "ssd"))
        # 2_500_000 * 4096 = 10_240_000_000 bytes -> 10.2 GB decimal (vs 9.5 GiB binary)
        with mock.patch("companion.detect.os.statvfs", return_value=SimpleNamespace(f_bavail=2_500_000, f_frsize=4096)):
            self.assertEqual(system.folder(home)["free_gb"], 10.2)
        self.assertEqual(list_folder(system, None, home / "not/yet")["path"], str(home))
        self.assertIsNone(list_folder(system, "/", home)["parent"])
        for bad in ("relative", "/proc/1", "/sys", str(home / "x\0y")):
            with self.assertRaises(ApiError):
                list_folder(system, bad, home)

    def test_choosing_a_models_folder(self) -> None:
        self.assertEqual(choose_models_dir(str(self.tmp / "new")), self.tmp / "new")
        write(self.tmp / "a-file", "")
        for bad in (None, "", "models", "/", str(self.tmp / "a:b"), str(self.tmp / "no/such/parent"), str(self.tmp / "a-file")):
            with self.assertRaises(ApiError, msg=bad):
                choose_models_dir(bad)


class RecommendationTest(unittest.TestCase):
    BASE = {
        "gpu_ok": True, "vram_total_mib": 16304, "held_mib": 57, "ram_gib": 30.2, "ram_class_gb": 32, "available_gib": 20.8,
        "storage": "ssd", "simd": "avx512-vbmi",
    }

    def pick(self, **changes: Any) -> tuple[Any, Any, str]:
        r = CATALOG.recommend({**self.BASE, **changes})
        return r["profile_id"], r["env"].get("SPLIT"), r["fit"]

    def test_cutoffs(self) -> None:
        nemochonk, glimmer = ("nemochonk-256k", "368", "tight"), ("glimmer-256k", None, "tight")
        for changes, want in (
            ({}, glimmer),
            ({"available_gib": 25.1}, glimmer),
            ({"available_gib": 25.2}, nemochonk),
            ({"available_gib": 26.9, "held_mib": 200}, glimmer),  # its Desktop mode keeps more in RAM
            ({"available_gib": 27, "held_mib": 200}, ("nemochonk-256k", "400", "tight")),
            ({"available_gib": 60, "held_mib": 1101}, ("qwen4-256k", "160", "good")),
            ({"held_mib": 950}, glimmer),
            ({"held_mib": 951}, ("qwen4-256k", "160", "good")),
            ({"held_mib": 2200}, ("qwen4-256k", "160", "good")),
            ({"held_mib": 2201}, (None, None, "none")),
            ({"held_mib": 1001, "ram_gib": 27.9}, ("qwen38-96k", None, "good")),
            ({"held_mib": 1001, "available_gib": 15.9}, ("qwen38-96k", None, "good")),
            ({"held_mib": 1001, "storage": "hdd"}, ("qwen38-96k", None, "good")),
            ({"ram_gib": 15.1}, glimmer),
            ({"ram_gib": 15.1, "held_mib": 2100}, ("qwen38-96k", None, "good")),
            ({"ram_gib": 15.1, "held_mib": 2101}, (None, None, "none")),
            ({"ram_gib": 13.9}, (None, None, "none")),
            ({"available_gib": 5}, ("qwen38-96k", None, "tight")),
            ({"available_gib": None, "held_mib": None}, glimmer),  # a model is running
            ({"available_gib": None, "ram_gib": 62}, nemochonk),
            ({"available_gib": 26, "simd": "none"}, glimmer),
            ({"gpu_ok": False}, (None, None, "none")),
            ({"vram_total_mib": 12272}, (None, None, "none")),
        ):
            with self.subTest(changes):
                self.assertEqual(self.pick(**changes), want)

    def test_says_how_much_ram_each_mode_needs(self) -> None:
        p = CATALOG.require("nemochonk-256k")
        for mode, need in (("full_gpu", 25.2), ("desktop", 27)):
            reason = p.fit({**self.BASE, "available_gib": need - 0.1}, CATALOG.card_mib, mode)["reason"]
            self.assertIn(f"Needs about {need} GB of free RAM, and {need - 0.1:.1f} GB is free", reason)
        self.assertIn("nemochonk-256k", CATALOG.recommend(self.BASE)["alternatives"])

    def test_the_million_token_profile_needs_a_free_card(self) -> None:
        p = CATALOG.require("qwen4-1m")
        fits = {held: [p.fit({**self.BASE, "held_mib": held}, CATALOG.card_mib, mode)["fit"] for mode in MODES] for held in (57, 400, 1200)}
        self.assertEqual(fits, {57: ["none", "good"], 400: ["none", "tight"], 1200: ["none", "tight"]})
        self.assertEqual(CATALOG.fits({**self.BASE, "held_mib": 400})["qwen4-1m"], {"fit": "none", "reason": "1M context needs the full GPU"})

    def test_a_full_card_is_a_warning_and_a_busy_desktop_a_no(self) -> None:
        p = CATALOG.require("qwen4-256k")
        for mode, held, fit, shared in (
            ("full_gpu", 900, "good", False), ("full_gpu", 901, "tight", True), ("full_gpu", 5000, "tight", True),
            ("desktop", 57, "good", False), ("desktop", 2200, "good", False), ("desktop", 2201, "none", False),
        ):
            m = {**self.BASE, "held_mib": held}
            self.assertEqual((p.fit(m, CATALOG.card_mib, mode)["fit"], p.card_is_shared(m, mode)), (fit, shared), (mode, held))


class ProfilesTest(unittest.TestCase):
    RUN_SH = (REPO / "container/run.sh").read_text(encoding="utf-8")
    # What each mode changes, its context and its requests at once
    RECIPES = {
        "nemochonk-256k": (({"SPLIT": "400"}, 261888, 2), ({"SPLIT": "368"}, 261888, 2)),
        "glimmer-256k": (({"CTX": "128k"}, 130816, 2), ({"CTX": "256k"}, 261888, 2)),
        "glimmer-128k": (({"CTX": "64k"}, 65280, 2), ({"CTX": "128k"}, 130816, 2)),
        "qwen38-96k": (({"CTX": "96k"}, 98048, 3), ({"CTX": "128k"}, 130816, 3)),
        "inkling-128k": (({"BATCH": "1", "DRAFT": "mtp"}, 130816, 1), ({"BATCH": "3", "DRAFT": "dflash2"}, 130816, 3)),
        "qwen4-256k": (({"SPLIT": "160"}, 261888, 4), ({"SPLIT": "128"}, 261888, 4)),
        "qwen4-1m": (({}, 1048320, 1), ({"CTX": "1m", "SPLIT": "240"}, 1048320, 1)),
    }

    def test_two_modes_for_every_profile(self) -> None:
        self.assertEqual({p.id for p in CATALOG.profiles}, set(self.RECIPES))
        for p in CATALOG.profiles:
            got = tuple((r["env"], r["context"], r["slots"]) for r in map(p.recipe, MODES))
            self.assertEqual(got, self.RECIPES[p.id], p.id)

    def test_the_mode_of_a_container(self) -> None:
        for profile_id, env, mode in (
            ("qwen4-256k", {"SPLIT": "160"}, "desktop"), ("qwen4-256k", {"SPLIT": "128", "VISION": "0"}, "full_gpu"),
            ("qwen4-256k", {}, "full_gpu"), ("qwen4-256k", {"SPLIT": "144"}, None),  # run.sh by hand
            ("qwen38-96k", {"CTX": "96k"}, "desktop"), ("qwen38-96k", {"CTX": "128K"}, "full_gpu"), ("qwen38-96k", {"CTX": "64k"}, None),
            ("inkling-128k", {"BATCH": "1", "DRAFT": "mtp"}, "desktop"), ("inkling-128k", {"BATCH": "1"}, None),
            ("qwen4-1m", {"CTX": "1m"}, "full_gpu"),
        ):
            self.assertEqual(CATALOG.require(profile_id).mode_of(env), mode, (profile_id, env))

    def test_match_the_launcher(self) -> None:
        ids = ["qwen4-256k", "qwen4-1m", "glimmer-256k", "glimmer-128k", "qwen38-96k", "inkling-128k", "nemochonk-256k"]
        self.assertEqual([p.id for p in CATALOG.profiles], ids)
        self.assertEqual({p.id: p["env"]["MODEL"] for p in CATALOG.profiles if "glimmer" in p.id},
                         {"glimmer-256k": "glimmer", "glimmer-128k": "glimmer35"})
        for p in CATALOG.profiles:
            self.assertIn(p["served_model"], self.RUN_SH)
            for f in p["files"]:
                self.assertIn(f["dir"].split("/")[-1], self.RUN_SH)
                if f["marker"]:
                    self.assertIn(f["marker"], self.RUN_SH)
            self.assertAlmostEqual(p.total_bytes() / 1e9, p["download_gb"], delta=0.15, msg=p.id)

    def test_every_setting_is_accepted_by_its_own_allowlist(self) -> None:
        for p in CATALOG.profiles:
            for env in [r["env"] for r in map(p.recipe, MODES)] + [x["overrides"] for x in p["presets"]]:
                own = {k: v for k, v in env.items() if k not in p["env"]}  # the 1M profile is its CTX
                self.assertEqual(p.check_overrides(own), own, p.id)

    def test_overrides_are_an_allowlist(self) -> None:
        p = CATALOG.require("qwen4-256k")
        self.assertEqual(p.check_overrides({"SPLIT": 144}), {"SPLIT": "144"})
        for bad in (
            {"IMAGE": "evil"}, {"MODELS": "/"}, {"EXL3_X": "1"}, {"SPLIT": "256"}, {"SPLIT": "1;id"}, {"SPLIT": "-1"},
            {"SPLIT": True}, {"SPLIT": ["144"]}, {"SPLIT": "١٤٤"}, {"CTX": "4k"}, {"CTX": "1m"}, [], "SPLIT=144",
        ):
            with self.assertRaises(ApiError, msg=bad):
                p.check_overrides(bad)


# ---------------------------------------------------------------------------
# Usage math
# ---------------------------------------------------------------------------


def status(gen: int = 0, read: int = 0, done: int = 0, jobs: tuple[dict[str, Any], ...] = (), model: str | None = "m") -> dict[str, Any]:
    return {"generated_tokens": gen, "prefilled_tokens": read, "completed": done, "jobs": list(jobs), "model": model}


def generating(tps: float | None) -> dict[str, Any]:
    return {"stage": "generating", "tokens_per_second": tps, "prompt_tokens": 10, "prefill_tokens": 10}


class UsageTest(TempCase):
    def setUp(self) -> None:
        super().setUp()
        self.file = str(self.tmp / "usage-session.json")
        self.u = tabby_telemetry.UsageTracker(self.file)
        self.mono, self.now = 1000.0, 1_800_000_000_000

    def tick(self, st: dict[str, Any] | None, dt: float = 2.0, kind: str = "ok", in_flight: int = 0, hint: Any = None, awake: float | None = None) -> dict[str, Any]:
        self.mono += dt if awake is None else awake
        self.now += int(dt * 1000)
        self.u.observe(kind, st, self.mono, self.now, 2.0, in_flight, hint)
        return self.u.snapshot(self.now)

    def test_live_speed_is_the_sum_over_jobs(self) -> None:
        self.tick(status())
        snap = self.tick(status(jobs=(generating(80.0), generating(61.8), generating(None))))
        self.assertEqual((snap["now_tps"], snap["jobs"]), (141.8, 3))
        snap = self.tick(status())
        self.assertEqual((snap["now_tps"], snap["last_tps"]), (None, 141.8))
        snap = self.tick(status(jobs=({"stage": "prefill", "prompt_tokens": 1000, "prefill_tokens": 250},)))
        self.assertEqual(snap["prefill_pct"], 25.0)

    def test_hour_counts_increases_in_five_minute_buckets(self) -> None:
        snap = self.tick(status(gen=5000, read=9000, done=7))
        self.assertEqual(snap["hour"]["tokens"], 0, "tokens from before monitoring started have no known time")
        self.tick(status(gen=5100, read=9300, done=8))
        snap = self.tick(status(gen=5150, read=9300, done=9), dt=640)
        self.assertEqual({k: snap["hour"][k] for k in ("tokens", "generated", "read", "requests")},
                         {"tokens": 450, "generated": 150, "read": 300, "requests": 2})
        self.assertEqual(snap["hour"]["buckets"], [0] * 9 + [400, 0, 50])
        snap = self.tick(status(gen=5150, read=9300, done=9), dt=3100)
        self.assertEqual(snap["hour"]["tokens"], 50, "older than an hour drops out")

    def test_restarted_server_counts_from_zero(self) -> None:
        self.tick(status(gen=1000, read=1000, done=5))
        first = self.tick(status(gen=1100, read=1000, done=6))
        snap = self.tick(status(gen=30, read=20, done=1))
        self.assertEqual((snap["hour"]["generated"], snap["hour"]["read"], snap["hour"]["requests"]), (130, 20, 2))
        self.assertGreater(snap["since_ms"], first["since_ms"], "a restart starts a new session")

    def test_overlapping_jobs_count_once(self) -> None:
        self.tick(status())
        for _ in range(5):
            self.tick(status(jobs=(generating(50.0), generating(50.0))), in_flight=2)
        for _ in range(5):
            snap = self.tick(status())
        self.assertEqual((snap["active_pct"], snap["generating_pct"], snap["observed_pct"]), (50.0, 50.0, 100.0))

    def test_suspend_is_not_active_time(self) -> None:
        self.tick(status())
        self.tick(status(jobs=(generating(50.0),)))
        self.tick(status(jobs=(generating(50.0),)), dt=8 * 3600)
        self.assertLessEqual(self.u.session["active_s"], 2.0 + 6.0)

    def test_slow_reply_during_prefill_is_busy_not_down(self) -> None:
        self.tick(status())
        self.tick(status(jobs=({"stage": "prefill"},)))
        snap = self.tick(None, kind="busy")
        self.assertTrue(snap["ready"])
        self.assertEqual((snap["active_pct"], snap["stages"]), (100.0, ["prefill"]))
        self.assertFalse(self.tick(None, kind="down")["ready"])

    def test_session_survives_a_controller_restart(self) -> None:
        run = ("abc:1", self.now - 60_000)
        self.tick(status(), hint=run)
        before = self.tick(status(jobs=(generating(1.0),)))
        self.assertEqual(before["on_s"], 64)
        self.u.save(self.now)
        self.u = tabby_telemetry.UsageTracker(self.file)
        after = self.tick(status(), hint=run)
        self.assertEqual((after["since_ms"], after["active_pct"]), (before["since_ms"], 100.0))
        self.u = tabby_telemetry.UsageTracker(self.file)
        self.assertEqual(self.tick(status(), hint=("def:2", self.now))["on_s"], 2, "another container is another session")

    def test_history_comes_back_from_saved_samples(self) -> None:
        def sample(ago_ms: int, gen: int) -> dict[str, int]:
            return {"t": self.now - ago_ms, "generated_tokens": gen, "prefilled_tokens": 0, "completed": 0}

        self.u.seed([sample(2 * HOUR_MS, 1), sample(1_200_000, 100), sample(600_000, 150), sample(300_000, 20)], self.now)
        self.assertEqual(self.u.snapshot(self.now)["hour"]["generated"], 70)

    def test_reports_dont_name_the_user_or_computer(self) -> None:
        env = {"HOME": "/home/janedoe", "USER": "janedoe"}
        with mock.patch.dict(os.environ, env), mock.patch("socket.gethostname", return_value="janes-rig.lan"):
            got = anonymous("uid=1000(janedoe) /home/janedoe/models on janes-rig kernel 7.3 janedoes")
        self.assertEqual(got, "uid=1000(user) ~/models on this-computer kernel 7.3 janedoes")
        with mock.patch.dict(os.environ, {"HOME": "/home/ann", "USER": "ann"}):
            self.assertEqual(anonymous("/home/ann/x /home/annabel/x\n[    1.5] pc kernel: amdgpu"), "~/x /home/annabel/x\n[    1.5] this-computer kernel: amdgpu")
            self.assertEqual(anonymous("Latest: [   12.25] pc kernel: amdgpu in /home/ann."), "Latest: [   12.25] this-computer kernel: amdgpu in ~.")

    def test_a_model_that_fails_every_request(self) -> None:
        ok, bad = {"ts_ms": 9, "error": None, "status": 200}, {"ts_ms": 9, "error": "Chat completion aborted.", "status": 200}
        gone, wrong = {**ok, "error": "client disconnected"}, {**ok, "status": 400, "error": "HTTP 400"}
        for newest_first, want in (
            ([], False), ([bad, bad], False), ([bad] * 3, True), ([bad, gone, wrong, bad, bad, ok], True), ([bad, bad, ok, bad], False),
            ([ok, bad, bad, bad], False), ([gone] * 3, False), ([wrong] * 3, False),
            ([{**ok, "status": 503}] * 3, True), ([bad, bad, {**bad, "ts_ms": 4}], False), ([bad, {**ok, "ts_ms": 4}, bad, bad], True),  # an earlier model's
        ):
            with self.subTest(newest_first):
                self.assertEqual(failing(newest_first, 5), want)
        self.assertFalse(failing([bad] * 3, None))

    def test_bar_states(self) -> None:
        for args, want in (
            (("stopped", [], 0), "off"), (("starting", [], 0), "loading"), (("failed", [], 0), "error"), (("ready", [], 0), "idle"),
            (("ready", ["prefill"], 1), "reading"), (("ready", [], 1), "reading"), (("ready", ["prefill", "generating"], 2), "generating"),
        ):
            self.assertEqual(bar_state(*args), want)


# ---------------------------------------------------------------------------
# State files and secrets
# ---------------------------------------------------------------------------


class StateTest(TempCase):
    def test_files_are_private_and_settings_persist(self) -> None:
        store = Store(self.tmp / "state")
        store.set(onboarding_complete=True)
        store.secret("webui", lambda: "hunter2hunter2")
        for name in ("control.token", "companion.json", "secrets.json"):
            self.assertEqual(stat.S_IMODE((store.root / name).stat().st_mode), 0o600, name)
        self.assertEqual(stat.S_IMODE(store.root.stat().st_mode), 0o700)
        again = Store(store.root)
        self.assertEqual((again.token, again.get("onboarding_complete"), again.get("web_search")), (store.token, True, "off"))
        self.assertEqual(again.secret("webui", lambda: "other"), "hunter2hunter2")

    def test_unreadable_settings_are_kept_aside(self) -> None:
        write(self.tmp / "companion.json", "{broken")
        self.assertFalse(Store(self.tmp).get("onboarding_complete"))
        self.assertEqual(len(list(self.tmp.glob("companion.json.corrupt-*"))), 1)

    def test_redaction(self) -> None:
        text = redact("Bearer abc.def hf_abcdefghijk \x1b[31mapi_key: s3cret, my-own-token-value", ["my-own-token-value"])
        for leaked in ("abc.def", "hf_abc", "s3cret", "my-own", "\x1b"):
            self.assertNotIn(leaked, text)

    def test_environment_for_containers(self) -> None:
        with mock.patch.dict(os.environ, LD_LIBRARY_PATH="/x", PYTHONHOME="/x", EXL3_TUNING="0", XDG_RUNTIME_DIR="/run/u"):
            env = clean_env({"MODEL": "qwen4"})
        self.assertEqual({k for k in env if k.startswith(("LD_", "PYTHON", "EXL3_"))}, set())
        self.assertEqual((env["XDG_RUNTIME_DIR"], env["MODEL"]), ("/run/u", "qwen4"))

    def test_engine_and_proxy_settings_reach_containers(self) -> None:
        keep = {
            "DOCKER_HOST": "unix:///run/user/1000/docker.sock", "DOCKER_CONTEXT": "rootless", "DOCKER_CONFIG": "/etc/d",
            "CONTAINER_HOST": "unix:///run/podman.sock", "HTTPS_PROXY": "http://proxy:3128", "http_proxy": "http://proxy:3128",
        }
        with mock.patch.dict(os.environ, {**keep, "NO_PROXY": "corp.example,localhost"}, clear=True):
            env = clean_env()
        self.assertEqual({k: env[k] for k in keep}, keep)
        # Else run.sh would ask the proxy whether the model on this computer is up
        self.assertEqual((env["NO_PROXY"], env["no_proxy"]), ("corp.example,localhost,127.0.0.1,::1",) * 2)
        with mock.patch.dict(os.environ, {"HOME": "/h"}, clear=True):
            self.assertEqual(set(clean_env()), {"HOME", "PATH"})

    def test_launch_codes_work_once_and_not_for_long(self) -> None:
        sessions = Sessions()
        code = sessions.new_code()
        token = sessions.redeem(code)
        self.assertTrue(token and sessions.valid(token.encode()))
        for bad in (code, "", token):
            self.assertIsNone(sessions.redeem(bad))
        self.assertFalse(sessions.valid(code.encode()))
        old = sessions.new_code()
        with mock.patch("companion.state.time.monotonic", return_value=time.monotonic() + Sessions.CODE_S + 1):
            self.assertIsNone(sessions.redeem(old))
        codes = [sessions.new_code()] * 20
        got: list[str | None] = []
        threads = [threading.Thread(target=lambda c=c: got.append(sessions.redeem(c))) for c in codes]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(len([t for t in got if t]), 1, "even when asked at the same moment")

    def test_who_has_the_port(self) -> None:
        def table(*rows: tuple[str, int, str, int]) -> str:
            lines = [f"   {n}: {a}:{p:04X} 00000000:0000 {st} 00000000:00000000 00:00000000 00000000  {uid}        0 1" for n, (a, p, st, uid) in enumerate(rows)]
            return "\n".join(["  sl  local_address ...", *lines]) + "\n"

        me, other = os.getuid(), os.getuid() + 1
        loopback, anywhere, lan = "0100007F", "00000000", "0501A8C0"
        for v4, v6, ours in (
            ([(loopback, 8097, "0A", me)], [], True), ([(loopback, 8097, "0A", other)], [], False), ([], [], False),
            ([(loopback, 8097, "01", me)], [], False), ([(loopback, 8096, "0A", me)], [], False), ([(lan, 8097, "0A", me)], [], False),
            ([(anywhere, 8097, "0A", me)], [], True), ([], [("0" * 32, 8097, "0A", other)], False),
            ([(lan, 8097, "0A", other), (loopback, 8097, "0A", me)], [], True),
            ([(loopback, 8097, "0A", other)], [("0" * 32, 8097, "0A", me)], False),
        ):
            write(self.tmp / "net/tcp", table(*v4))
            write(self.tmp / "net/tcp6", table(*v6))
            self.assertEqual(controller.listener_is_ours(8097, self.tmp), ours, (v4, v6))

    def wait_saved(self, folder: Path, job: Any, timeout: float = 5.0) -> dict[str, Any]:
        """Wait until the worker finishes AND persists its terminal state JSON (avoiding tmp cleanup races)."""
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

    def test_a_job_that_cannot_be_set_up_blocks_nothing(self) -> None:
        jobs = Jobs(self.tmp / "jobs", lambda: [])
        for target in ("companion.jobs.Path.touch", "companion.jobs.Path.iterdir"):
            with self.subTest(target), mock.patch(target, side_effect=OSError(28, "No space left on device")), self.assertRaises(OSError):
                jobs.start("start_model", None, lambda job: None, ("start_model",), "Done")
            self.assertIsNone(jobs.active(("start_model",)))
        with mock.patch("companion.jobs.threading.Thread.start", side_effect=RuntimeError("can't start new thread")), self.assertRaises(RuntimeError):
            jobs.start("start_model", None, lambda job: None, ("start_model",), "Done")
        job = jobs.start("start_model", None, lambda job: None, ("start_model",), "Done")  # not "busy"
        view = self.wait_saved(self.tmp / "jobs", job)
        self.assertEqual((job.state, view["state"]), ("succeeded", "succeeded"))
        self.assertEqual(stat.S_IMODE((self.tmp / f"jobs/{job.id}.log").stat().st_mode), 0o600)

    def test_secrets_stay_out_of_unexpected_errors(self) -> None:
        jobs = Jobs(self.tmp, lambda: ["my-own-secret-value"])

        def work(job: Any) -> None:
            raise RuntimeError("refused my-own-secret-value")

        job = jobs.start("start_model", None, work, ("start_model",), "Done")
        view = self.wait_saved(self.tmp, job)
        self.assertEqual(view["error"]["message"], "refused <redacted>")
        self.assertEqual(job.view()["error"]["message"], "refused <redacted>")
        self.assertNotIn("my-own-secret", json.dumps(jobs.list()) + "\n".join(job.lines()))

    def test_interrupted_job_is_marked_failed(self) -> None:
        job_id = "a" * 32
        write(self.tmp / f"{job_id}.json", json.dumps({"id": job_id, "state": "running", "kind": "download_model", "created_at": "2026"}))
        view = Jobs(self.tmp, lambda: []).require_view(job_id)
        self.assertEqual((view["state"], view["error"]["code"]), ("failed", "interrupted"))


# ---------------------------------------------------------------------------
# The controller over HTTP
# ---------------------------------------------------------------------------

FAKE_PODMAN = """\
#!/bin/bash
here=$(dirname "$0"); echo "$*" >> "$here/calls"
case $1 in
    --version) echo "podman version 6.2.1" ;;
    info) echo crun ;;
    inspect) [ -f "$here/container.json" ] && cat "$here/container.json" ;;
    ps) all=$*; case $all in
        *" --filter label=io.exl3.companion.job="*)  # the download container that run.sh started for this job
            [ "$(cat "$here/download-job" 2>/dev/null)" = "${all##*job=}" ] && printf 'd%.0s' {1..64} ;;
        *) echo '[{"Names":["my-webui"],"Image":"ghcr.io/open-webui/open-webui:main","State":"exited","Labels":{}}]' ;;
        esac ;;
    logs) echo "Using draft model: x" ;;
    stop) case $* in *dddddddd) touch "$here/download-stopped" ;; esac ;;
    rm) case $* in *dddddddd) rm -f "$here/download-job" ;; *) rm -f "$here/container.json" ;; esac ;;
esac
"""

# The real script's lines. $here/script is the scenario.
FAKE_RUN_SH = """\
#!/bin/bash
here=$(cat "$(dirname "$0")/bin"); env > "$here/env"; echo "${1:-serve}" > "$here/subcommand"
read -r scenario < "$here/scenario"
echo "$scenario ${1:-serve}" >> "$here/runs"
case $scenario in
    checking-hang)  # before it has printed anything, but its container is there already
        echo "$COMPANION_JOB" > "$here/download-job"
        while [ ! -e "$here/download-stopped" ]; do sleep 0.05; done; exit 1 ;;
    fail) echo "torch: Insufficient VRAM in split for model and cache"; echo "run.sh: the server exited" >&2; exit 1 ;;
    fail-draft) echo "ValueError: Required tensor x.weight not found in any *.safetensors file in /models/draft/Qwen4-35B-A3B-DFlash2-bf16"; echo "run.sh: the server exited" >&2; exit 1 ;;
    fail-files) echo "ValueError: Required tensor model.x.weight not found in any *.safetensors file in /models/Qwen4-35B-A3B-EXL3-3.65bpw"; echo "run.sh: the server exited" >&2; exit 1 ;;
    fail-ram) echo "RuntimeError: only 2281 MiB is available and EXL3_HOST_MEM_RESERVE_MB = 2048 MiB is kept free."; echo "run.sh: the server exited" >&2; exit 1 ;;
    download*)
        echo "downloading Qwen3.8-27B and its drafter into $MODELS (about 14.3 GB)"
        echo "auth token: hf_abcdefghijklmnop"
        d="$MODELS/Qwen3.8-27B-EXL3-SC3.0bpw-H4"; mkdir -p "$d/.cache/huggingface/download"
        head -c 3000000 /dev/zero > "$d/.cache/huggingface/download/x.incomplete"
        printf ' 10%%|#   | 1/10\\r 20%%|##  | 2/10\\n'
        if [ "$scenario" = download-hang ]; then
            echo "$COMPANION_JOB" > "$here/download-job"
            while [ ! -e "$here/download-stopped" ]; do sleep 0.05; done
            echo "run.sh: the model download failed (rerun to resume)" >&2; exit 1
        fi
        sleep 1.5
        for x in "$d" "$MODELS/draft/Qwen3.8-27B-DFlash2-EXL3-3.0bpw"; do mkdir -p "$x"; echo done > "$x/.download-complete"; done ;;
esac
[ "${1:-}" = download ] && { echo "downloaded: $MODEL is ready in $MODELS"; exit 0; }
[ "$MODEL" = qwen38 ] && MODEL=qwen
cat > "$here/container.json" <<END
[{"Id": "c$RANDOM$RANDOM$RANDOM", "State": {"Running": true, "ExitCode": 0, "StartedAt": "$(date -u +%Y-%m-%dT%H:%M:%SZ)"},
  "Config": {"Env": ["MODEL=$MODEL", "CTX=$CTX", "SPLIT=$SPLIT"]}}]
END
echo "starting exl3-rdna4 ($CT, $MODEL, ${CTX:-default} context); loading takes a few minutes from a cold disk cache"
sleep 0.2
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
            printf x >> "$(dirname "$0")/../triage-runs"
            f=$(mktemp "${TMPDIR:-/tmp}/exl3-rdna4-triage.XXXXXX.md")
            printf 'prompt\\n### System\\npassword=letmein123\\nkey executors-own-key\\n' > "$f"; sleep 0.2; echo "$f"
            """))
        self.scenario("ok")
        patch = mock.patch.dict(os.environ, PATH=f"{self.bin}:{os.environ['PATH']}", HOME=str(self.tmp / "home"), EXL3_TUNING="0")
        patch.start()
        self.addCleanup(patch.stop)
        os.environ.pop("XDG_CACHE_HOME", None)  # restored with the rest

        self.machine = FakeMachine(self.tmp / "machine", held_mib=self.held_mib)
        self.models_dir = self.tmp / "models"
        self.models_dir.mkdir()
        # Keep controller tests independent of host /tmp free space (e.g. small tmpfs) only for self.tmp;
        # all other paths delegate to real os.statvfs, and DetectTest tests real statvfs + free_gb math.
        real_statvfs = os.statvfs
        tmp_root = self.tmp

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

    def scenario(self, name: str) -> None:
        write(self.bin / "scenario", name + "\n")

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
            time.sleep(0.05)
        self.fail(f"job still {view}")

    def start_model(self, profile_id: str, **body: Any) -> dict[str, Any]:
        view = self.wait_job(self.post(f"/api/models/{profile_id}/start", body)["job_id"])
        self.assertEqual(view["state"], "succeeded", view)
        return view

    def run_env(self) -> dict[str, str]:
        return dict(line.split("=", 1) for line in (self.bin / "env").read_text().splitlines() if "=" in line)

    def events(self, job_id: str, last_id: int | None = None) -> list[tuple[str | None, str, Any]]:
        headers = {"Last-Event-ID": str(last_id)} if last_id is not None else {}
        code, _, raw = self.request("GET", f"/api/jobs/{job_id}/events", headers=headers, token=False)
        self.assertEqual(code, 200)
        out = []
        for block in raw.decode().strip().split("\n\n"):
            fields = dict(line.split(": ", 1) for line in block.splitlines() if not line.startswith(":"))
            if fields:
                out.append((fields.get("id"), fields["event"], json.loads(fields["data"])))
        return out


class SecurityTest(ServerCase):
    CHANGES = (
        "/api/system/onboarding", "/api/system/storage", "/api/models/qwen4-256k/start", "/api/models/qwen4-256k/download",
        "/api/models/stop", f"/api/jobs/{'a' * 32}/cancel", "/api/diagnostics/run", "/api/apps/open-webui/install", "/api/probe",
        "/api/system/launch-code", "/api/not/there",
    )
    READS = (
        "/", "/ui/", "/advanced/", "/advanced/data/recipes.json", "/api/system/auth", "/api/system/detect", "/api/models",
        "/api/jobs", "/api/usage/bar", "/api/apps", "/api/status", "/api/logs", "/api/health", "/metrics",
    )
    PROXIED = (
        ("GET", "/v1/models"), ("GET", "/run/x/v1/models"), ("GET", "/v1/model"), ("GET", "/health"), ("GET", "/upstream/metrics"),
        ("POST", "/v1/chat/completions"), ("POST", "/run/x/v1/chat/completions"), ("POST", "/v1/model/unload"), ("OPTIONS", "/v1/chat/completions"),
    )

    def assert_refused(self, want: int, code: str, *args: Any, **kw: Any) -> None:
        status_, headers, raw = self.request(*args, **kw)
        self.assertEqual((status_, json.loads(raw)["error"]["code"]), (want, code), (args, kw))
        self.assert_no_cors(headers)

    def assert_no_cors(self, headers: http.client.HTTPMessage) -> None:
        self.assertEqual([k for k in headers if k.lower().startswith("access-control-")], [])

    def test_wrong_host_is_refused_everywhere(self) -> None:
        for host in ("evil.example", f"evil.example:{self.port}", "127.0.0.1", "127.0.0.1:1", f"127.0.0.1:{self.port}.evil.example"):
            for path in self.READS:
                self.assert_refused(403, "forbidden_origin", "GET", path, headers={"Host": host})
            for path in self.CHANGES:
                self.assert_refused(403, "forbidden_origin", "POST", path, {}, headers={"Host": host})
            for method, path in self.PROXIED:
                self.assert_refused(403, "forbidden_origin", method, path, {} if method == "POST" else None, headers={"Host": host})
        self.assertEqual(self.request("GET", "/api/jobs", headers={"Host": f"localhost:{self.port}"})[0], 200)

    def test_foreign_origin_is_refused(self) -> None:
        for origin in ("https://evil.example", "null", "http://127.0.0.1:3080", f"https://127.0.0.1:{self.port}"):
            for path in self.CHANGES:
                self.assert_refused(403, "forbidden_origin", "POST", path, {}, headers={"Origin": origin})
            self.assert_refused(403, "forbidden_origin", "GET", "/api/logs", headers={"Origin": origin})
            self.assert_refused(403, "forbidden_origin", "POST", "/api/system/redeem", {}, headers={"Origin": origin})
            for method, path in self.PROXIED:
                self.assert_refused(403, "forbidden_origin", method, path, {} if method == "POST" else None, headers={"Origin": origin})
        self.assert_refused(403, "forbidden_origin", "GET", "/api/logs", headers={"Sec-Fetch-Site": "cross-site"})
        own = {"Origin": f"http://127.0.0.1:{self.port}", "Sec-Fetch-Site": "same-origin"}
        self.assertEqual(self.request("GET", "/api/system/auth", headers=own)[0], 200)

    def test_changes_need_the_token(self) -> None:
        for path in self.CHANGES:
            self.assert_refused(401, "token_required", "POST", path, {}, token=False)
            for bad in ("wrong", "", "\xff", self.token[:-1]):
                self.assert_refused(401, "token_required", "POST", path, {}, headers={"X-EXL3-Token": bad})
        self.assert_refused(401, "token_required", "GET", "/api/system/folders?path=/", token=False)
        self.assert_refused(401, "token_required", "GET", f"/api/diagnostics/{'c' * 32}", token=False)
        self.assertEqual(self.tabby.active_jobs, {}, "no probe reached the model")

    def test_the_page_trades_a_launch_code_for_a_token_of_its_own(self) -> None:
        code = self.post("/api/system/launch-code", {}, 200)["code"]
        own = {"Origin": f"http://127.0.0.1:{self.port}", "Sec-Fetch-Site": "same-origin"}
        for body in ({}, {"code": 1}, {"code": code[:-1]}, {"code": self.token}):
            self.assert_refused(401, "token_required", "POST", "/api/system/redeem", body, headers=own, token=False)
        for kind in ("text/plain", None):
            self.assert_refused(400, "bad_request", "POST", "/api/system/redeem", b"{}", headers={"Content-Type": kind}, token=False)
        status_, headers, raw = self.request("POST", "/api/system/redeem", {"code": code}, headers=own, token=False)
        self.assertEqual((status_, headers["Cache-Control"]), (200, "no-store"))
        session = json.loads(raw)["token"]
        self.assertNotIn(session, (self.token, code))
        self.assert_refused(401, "token_required", "POST", "/api/system/redeem", {"code": code}, headers=own, token=False)
        self.assertEqual(self.get("/api/system/auth", headers={"X-EXL3-Token": session}), {"writable": True})
        for wrong in (code, session[:-1]):
            self.assertEqual(self.get("/api/system/auth", headers={"X-EXL3-Token": wrong}), {"writable": False})
        self.assertIn(session, self.state._secret_values(), "kept out of job logs")

    def test_the_browser_gets_a_code_and_never_the_token(self) -> None:
        with mock.patch.object(controller.webbrowser, "open", return_value=True) as browser, mock.patch("builtins.print"):
            args = ["--listen", f"127.0.0.1:{self.port}", "--state-dir", str(self.tmp / "state")]
            self.assertEqual(controller.main(args), 0)  # one is running already
            url = browser.call_args.args[0]
            self.assertRegex(url, rf"^http://127\.0\.0\.1:{self.port}/#c=[\w-]{{40,}}$")
            self.assertNotIn(self.token, url)
            self.post("/api/system/redeem", {"code": url.partition("#c=")[2]}, 200)
            browser.reset_mock()
            with mock.patch("sys.stderr"):
                with mock.patch.object(controller, "listener_is_ours", return_value=False):
                    self.assertEqual(controller.main(args), 1)
                self.assertEqual(controller.main([*args[:3], str(self.tmp / "other-state")]), 1)
            browser.assert_not_called()

    def test_a_full_disk_is_not_a_lost_connection(self) -> None:
        with mock.patch("companion.state.write_private", side_effect=OSError(28, "No space left on device")):
            status_, _, raw = self.request("POST", "/api/system/onboarding", {"complete": True})
        error = json.loads(raw)["error"]
        self.assertEqual((status_, error["code"]), (500, "internal"))
        self.assertIn("No space left on device", error["message"])

    def test_a_closed_page_is_quiet(self) -> None:
        with mock.patch.object(self.state.models, "list", return_value={}), mock.patch.object(
            controller.CompanionHandler, "_send_json", side_effect=BrokenPipeError
        ), mock.patch("socketserver.BaseServer.handle_error") as crashed, self.assertRaises(http.client.RemoteDisconnected):
            self.request("GET", "/api/models")
        crashed.assert_not_called()

    def test_changes_need_json(self) -> None:
        for path in self.CHANGES:
            for kind in ("text/plain", "application/x-www-form-urlencoded", None):
                self.assert_refused(400, "bad_request", "POST", path, b"{}", headers={"Content-Type": kind})
        for body in (b"{", b"[]", b"1", b"\xff", b"{" + b" " * 70_000 + b"}"):
            self.assert_refused(400, "bad_request", "POST", "/api/system/onboarding", body)

    def test_no_cors_headers(self) -> None:
        for path in self.READS:
            code, headers, _ = self.request("GET", path)
            self.assertIn(code, (200, 404), path)  # 404 while the page isn't built
            self.assert_no_cors(headers)
        for path in ("/api/models/stop", "/api/status", "/api/jobs"):
            code, headers, _ = self.request("OPTIONS", path, headers={"Access-Control-Request-Method": "POST"})
            self.assertGreaterEqual(code, 400)
            self.assert_no_cors(headers)

    def test_auth_says_whether_changes_are_allowed(self) -> None:
        self.assertEqual(self.get("/api/system/auth"), {"writable": True})
        self.assertEqual(self.get("/api/system/auth", token=False), {"writable": False})
        self.assertEqual(self.get("/api/system/auth", headers={"X-EXL3-Token": "wrong"}), {"writable": False})

    def test_only_listens_on_this_computer(self) -> None:
        for listen in ("0.0.0.0:8097", "192.168.1.5:8097", "[::]:8097", "example.com:8097", "127.0.0.1:x"):
            with self.assertRaises(SystemExit), mock.patch("sys.stderr"):
                controller.parse_args(["--listen", listen])

    def test_static_files_stay_in_their_folder(self) -> None:
        for path in ("/ui/../state.py", "/ui/%2e%2e/state.py", "/advanced/../serve/controller.py", "/advanced/scripts/mock_tabby.py", "/advanced//etc/passwd"):
            self.assertNotEqual(self.request("GET", path)[0], 200, path)
        _, headers, page = self.request("GET", "/advanced/")
        self.assertIn(b"<html", page)
        policy = headers["Content-Security-Policy"]
        self.assertIn("frame-ancestors 'none'", policy)
        self.assertNotIn("googleapis", policy)
        self.assertRegex(policy, r"script-src 'self' 'sha256-")

    def test_page_is_served_at_the_root_and_under_ui(self) -> None:
        ui = self.tmp / "ui"
        write(ui / "index.html", "<html>hello</html>")
        write(ui / "views/models.js", "export {}")
        with mock.patch.object(controller, "UI_DIR", ui):
            for path in ("/", "/ui/", "/ui/index.html"):
                self.assertEqual(self.request("GET", path)[2], b"<html>hello</html>", path)
            for path in ("/views/models.js", "/ui/views/models.js"):
                code, headers, _ = self.request("GET", path)
                self.assertEqual((code, headers.get_content_type()), (200, "text/javascript"), path)
            self.assertEqual(json.loads(self.request("GET", "/health")[2])["status"], "healthy", "other paths reach TabbyAPI")


class ControllerTest(ServerCase):
    def test_detect(self) -> None:
        d = self.get("/api/system/detect")
        self.assertEqual(d["gpu"]["held_mib"], 57)
        self.assertEqual(d["gpu"]["held_source"], "live")
        self.assertEqual((d["engine"]["selected"], d["engine"]["ready"], d["engine"]["docker"]), ("podman", True, None))
        self.assertEqual(d["recommendation"]["profile_id"], "glimmer-256k")
        self.assertEqual((d["recommendation"]["mode"], d["recommendation"]["env"]), ("full_gpu", {"MODEL": "glimmer", "CTX": "256k"}))
        self.assertEqual((d["blockers"], d["onboarding_complete"], d["storage"]["writable"]), ([], False, True))
        self.assertEqual(self.post("/api/system/onboarding", {"complete": True}, 200), {"onboarding_complete": True})
        self.assertTrue(self.get("/api/system/detect")["onboarding_complete"])
        self.assertTrue(json.loads((self.tmp / "state/companion.json").read_text())["onboarding_complete"])

    def test_storage_is_saved(self) -> None:
        folder = self.tmp / "other"
        self.assertEqual(self.post("/api/system/storage", {"models_dir": str(folder)}, 200)["models_dir"], str(folder))
        self.assertEqual(self.get("/api/system/detect")["storage"]["models_dir"], str(folder))
        self.post("/api/system/storage", {"models_dir": "relative"}, 400)
        self.assertIn({"name": "other", "path": str(folder)}, self.get(f"/api/system/folders?path={self.tmp}")["entries"])

    def test_start_switch_and_stop(self) -> None:
        self.installed("qwen4-256k", "qwen38-96k")
        self.assertEqual(self.get("/v1/models")["data"], [])
        view = self.start_model("qwen4-256k")
        self.assertEqual(view["result"], {"profile_id": "qwen4-256k", "alias": "exl3-local", "context": 261888})
        env = self.run_env()
        self.assertEqual((env["MODEL"], env["SPLIT"], env["CT"], env["MODELS"]), ("qwen4", "128", "podman", str(self.models_dir)))
        self.assertEqual(env["PORT"], str(self.state.upstream_parsed.port))
        self.assertNotIn("EXL3_TUNING", env)
        self.assertEqual((env["NO_TRIAGE"], env["ALLOW_NOT_STOCK"], env["COMPANION_JOB"]), ("1", "1", view["id"]))

        listing = self.get("/api/models")
        self.assertEqual({k: listing["active"][k] for k in ("id", "state", "context", "error")},
                         {"id": "qwen4-256k", "state": "ready", "context": 261888, "error": None})
        self.assertEqual([m["id"] for m in self.get("/v1/models")["data"]], ["exl3-local"])
        self.assertEqual([m["id"] for m in self.get("/run/x/v1/models")["data"]], ["exl3-local"])

        # The card now shows the model's own memory, so the recommendation uses what was held before
        self.machine.held(14800)
        gpu = self.get("/api/system/detect")["gpu"]
        self.assertEqual((gpu["held_mib"], gpu["held_source"]), (57, "last_idle"))
        self.assertEqual(self.get("/api/system/detect")["recommendation"]["profile_id"], "glimmer-256k")

        err = self.post("/api/models/qwen38-96k/start", {}, 409)["error"]
        self.assertEqual((err["code"], err["confirm_code"], err["confirm"]), ("needs_confirm", "replace_running", ["replace_running"]))
        self.start_model("qwen38-96k", confirm=["replace_running"])
        self.assertEqual(self.get("/api/models")["active"]["id"], "qwen38-96k")

        self.machine.held(300)
        self.assertEqual(self.wait_job(self.post("/api/models/stop")["job_id"])["state"], "succeeded")
        self.assertEqual(self.get("/api/models")["active"]["state"], "stopped")
        self.assertEqual(self.state.store.get("last_idle")["held_mib"], 300)
        self.assertEqual(self.get("/v1/models")["data"], [])
        self.post("/api/models/stop", {}, 409)

    def test_two_modes(self) -> None:
        listing = self.get("/api/models")
        self.assertEqual((listing["default_mode"], listing["active"]["mode"]), ("full_gpu", None))
        for m in listing["models"]:
            self.assertEqual(list(m["modes"]), ["desktop", "full_gpu"])
            for recipe in m["modes"].values():
                self.assertEqual(set(recipe), {"fit", "fit_reason", "context", "slots", "speed_tps", "vision", "env", "note"})
            self.assertEqual((m["fit"], m["fit_reason"]), (m["modes"]["full_gpu"]["fit"], m["modes"]["full_gpu"]["fit_reason"]))
        self.machine.held(1300)
        listing = self.get("/api/models")
        rows = {m["id"]: m for m in listing["models"]}
        self.assertEqual(listing["default_mode"], "desktop")
        self.assertEqual((rows["qwen4-256k"]["fit"], rows["qwen4-256k"]["advanced"]), ("good", {"SPLIT": "160"}))
        speeds = {i: tuple(r["speed_tps"] for r in m["modes"].values()) for i, m in rows.items()}
        self.assertEqual((speeds["qwen4-256k"], rows["qwen4-256k"]["speed_tps"]), ((117.4, 162), 117.4))
        self.assertEqual((speeds["qwen38-96k"], speeds["nemochonk-256k"]), ((162.3, 155.0), (None, 97)), "None: not measured")
        one_m = rows["qwen4-1m"]["modes"]
        self.assertEqual((one_m["desktop"]["fit"], one_m["desktop"]["fit_reason"]), ("none", "1M context needs the full GPU"))
        self.assertEqual((one_m["full_gpu"]["fit"], one_m["full_gpu"]["env"]), ("tight", {"CTX": "1m", "SPLIT": "240"}))
        self.assertIn("1.3 GB", one_m["full_gpu"]["fit_reason"])

    def test_the_mode_decides_and_not_the_moment(self) -> None:
        self.installed("qwen4-256k", "qwen4-1m", "inkling-128k")
        self.start_model("qwen4-256k", mode="desktop")  # with the card free
        self.assertEqual((self.run_env()["SPLIT"], self.get("/api/models")["active"]["mode"]), ("160", "desktop"))
        self.start_model("qwen4-256k", mode="full_gpu", confirm=["replace_running"])
        self.assertEqual((self.run_env()["SPLIT"], self.get("/api/models")["active"]["mode"]), ("128", "full_gpu"))
        self.start_model("qwen4-256k", mode="desktop", overrides={"SPLIT": "144"}, confirm=["replace_running"])
        self.assertEqual((self.run_env()["SPLIT"], self.get("/api/models")["active"]["mode"]), ("144", "desktop"))
        self.start_model("qwen4-256k", mode="full_gpu", restart=True, confirm=["replace_running"])  # the page is on the other mode
        self.assertEqual((self.run_env()["SPLIT"], self.get("/api/models")["active"]["mode"]), ("144", "desktop"))
        self.start_model("inkling-128k", mode="desktop", confirm=["replace_running"])
        env = self.run_env()
        self.assertEqual((env["BATCH"], env["DRAFT"]), ("1", "mtp"))
        self.post("/api/models/qwen4-256k/start", {"mode": "both"}, 400)

    def test_the_full_card_next_to_a_desktop_is_asked_first(self) -> None:
        self.installed("qwen4-256k", "qwen4-1m")
        self.machine.held(1300)
        path = "/api/models/qwen4-256k/start"
        error = self.post(path, {"mode": "full_gpu"}, 409)["error"]
        self.assertEqual((error["code"], error["confirm_code"], error["confirm"]), ("needs_confirm", "desktop_vram_held", ["desktop_vram_held"]))
        self.assertIn("1.3 GB", error["message"])
        self.assertFalse((self.bin / "env").exists())
        self.start_model("qwen4-256k", mode="full_gpu", confirm=["desktop_vram_held"])
        self.assertEqual(self.run_env()["SPLIT"], "128")
        self.wait_job(self.post("/api/models/stop")["job_id"])
        self.start_model("qwen4-256k")  # as from the tray: desktop, because there is one
        self.assertEqual(self.run_env()["SPLIT"], "160")
        self.wait_job(self.post("/api/models/stop")["job_id"])
        error = self.post("/api/models/qwen4-1m/start", {"mode": "desktop", "overrides": {"SPLIT": "255"}}, 409)["error"]
        self.assertEqual((error["code"], "1M context needs the full GPU" in error["message"]), ("conflict", True))
        self.assertEqual(self.post("/api/models/qwen4-1m/start", {}, 409)["error"]["confirm_code"], "desktop_vram_held")

    def test_what_a_model_can_do_is_remembered(self) -> None:
        self.installed("qwen4-256k")
        self.tabby.max_seq_len, self.tabby.use_vision = 65280, False
        self.start_model("qwen4-256k", mode="desktop", overrides={"CTX": "64k", "VISION": "0"})
        last = self.state.store.get("last_start")
        self.assertEqual({k: last[k] for k in ("profile_id", "mode", "context", "vision")},
                         {"profile_id": "qwen4-256k", "mode": "desktop", "context": 65280, "vision": False})
        self.wait_job(self.post("/api/models/stop")["job_id"])
        self.assertEqual(self.state.models.limits(), (65280, False))

    def test_a_busy_server_keeps_its_model_in_the_list(self) -> None:
        self.installed("qwen4-256k")
        self.start_model("qwen4-256k")
        with socket.create_server(("127.0.0.1", 0)) as silent, mock.patch.object(controller, "MODEL_TIMEOUT_S", 0.2):
            address = urlsplit(f"http://127.0.0.1:{silent.getsockname()[1]}")
            with mock.patch.object(self.state, "upstream_parsed", address):  # it takes the request and says nothing
                rows = self.get("/v1/models")["data"]
                self.assertEqual([(m["id"], m["max_model_len"]) for m in rows], [("exl3-local", 261888)])
                with mock.patch.object(self.state.usage, "ready", False):
                    self.assertEqual(self.get("/v1/models")["data"], [])
        with mock.patch.object(self.state, "upstream_parsed", address):  # now nobody is there
            self.assertEqual(self.get("/v1/models")["data"], [])

    def test_what_is_refused_or_asked_first(self) -> None:
        self.post("/api/models/nope/start", {}, 404)
        self.post("/api/models/qwen4-256k/start", {"overrides": {"IMAGE": "x"}}, 400)
        self.post("/api/models/qwen4-256k/start", {"confirm": "yes"}, 400)
        write(self.machine.card / "pp_od_clk_voltage", "OD_VDDGFX_OFFSET:\n-60mV\n")
        self.machine.memory(31_684_334, 8_000_000)
        path = "/api/models/qwen4-256k/start"
        err = self.post(path, {}, 409)["error"]
        self.assertEqual(err["confirm"], ["gpu_not_stock", "low_ram", "large_download"])
        self.assertIn("-60mV", err["message"])
        self.assertEqual(self.post(path, {"confirm": ["gpu_not_stock"]}, 409)["error"]["confirm_code"], "low_ram")
        err = self.post(path, {"confirm": ["gpu_not_stock", "low_ram"]}, 409)["error"]
        self.assertEqual(err["confirm_code"], "large_download")
        self.assertIn("39.6 GB", err["message"])
        self.machine.held(3000)
        self.assertEqual(self.post(path, {}, 409)["error"]["code"], "conflict")
        with mock.patch.object(System, "folder", return_value={"writable": True, "free_gb": 12.0, "kind": "ssd", "fs": "btrfs"}):
            self.machine.held(57)
            self.assertIn("only 12 GB is free", self.post("/api/models/qwen4-256k/download", {}, 409)["error"]["message"])
        self.assertFalse((self.bin / "env").exists(), "nothing may start before every question is answered")

    def test_running_requests_are_protected(self) -> None:
        self.installed("qwen4-256k")
        self.start_model("qwen4-256k")
        self.state.begin_request("req-1", "", "curl", None, None, None)
        self.assertEqual(self.post("/api/models/stop", {}, 409)["error"]["confirm_code"], "requests_in_flight")
        err = self.post("/api/models/qwen4-256k/start", {}, 409)["error"]
        self.assertEqual(err["confirm"], ["requests_in_flight", "replace_running"])
        self.assertTrue((self.bin / "container.json").exists())
        self.wait_job(self.post("/api/models/stop", {"confirm": ["requests_in_flight"]})["job_id"])
        self.assertFalse((self.bin / "container.json").exists())

    def test_someone_elses_server_is_left_alone(self) -> None:
        with mock.patch.object(MockServer, "loaded", True):
            self.state.poll_status_once()
            self.installed("qwen4-256k")
            active = self.get("/api/models")["active"]
            self.assertEqual((active["id"], active["state"]), ("qwen4-256k", "ready"))
            self.assertEqual(self.post("/api/models/stop", {}, 409)["error"]["code"], "conflict")
            self.assertEqual(self.post("/api/models/qwen4-256k/start", {}, 409)["error"]["code"], "conflict")

    def test_download_events(self) -> None:
        self.scenario("download")
        job_id = self.post("/api/models/qwen38-96k/download")["job_id"]
        self.assertEqual(self.post("/api/models/qwen4-256k/download", {}, 409)["error"], {
            "code": "busy", "message": "Another task is still running. Wait for it or cancel it first.", "action": None, "job_id": job_id,
        })
        events = self.events(job_id)
        kinds = [e[1] for e in events]
        self.assertEqual((kinds[0], kinds[-1]), ("snapshot", "done"))
        self.assertEqual(events[-1][2]["state"], "succeeded")
        downloading = [e[2] for e in events if e[1] == "progress" and e[2]["phase"] == "downloading_model"]
        self.assertTrue(any(p["done_bytes"] == 3_000_000 for p in downloading), "counts files that are still incomplete")
        self.assertEqual(downloading[-1]["total_bytes"], CATALOG.require("qwen38-96k").total_bytes())
        ids = [int(e[0]) for e in events]
        self.assertEqual(ids, sorted(ids))
        self.assertEqual((self.bin / "subcommand").read_text().strip(), "download")

        log = self.get(f"/api/jobs/{job_id}/logs")
        self.assertEqual(log["job_id"], job_id)
        text = "\n".join(log["lines"])
        self.assertIn("downloading Qwen3.8-27B", text)
        self.assertNotIn("hf_abcdefghijklmnop", text)
        self.assertNotIn("|##", text)
        self.assertNotIn("hf_abc", (self.tmp / f"state/jobs/{job_id}.log").read_text())

        model = next(m for m in self.get("/api/models")["models"] if m["id"] == "qwen38-96k")
        self.assertTrue(model["downloaded"])
        self.assertFalse((self.bin / "container.json").exists(), "downloading doesn't start anything")
        self.post("/api/models/qwen38-96k/download", {}, 409)

    def test_reconnecting_to_events(self) -> None:
        self.scenario("download")
        job_id = self.post("/api/models/qwen38-96k/download")["job_id"]
        self.wait_job(job_id)
        replay = self.events(job_id, last_id=1)
        self.assertEqual((replay[0][1], replay[-1][1]), ("snapshot", "done"))
        self.assertIn("log", [e[1] for e in replay])
        last = int(replay[-1][0])
        self.assertEqual(self.request("GET", f"/api/jobs/{job_id}/events", headers={"Last-Event-ID": str(last)})[0], 204)
        self.assertEqual(self.request("GET", f"/api/jobs/{'b' * 32}/events")[0], 404)

    def test_cancel_keeps_the_partial_download(self) -> None:
        self.scenario("download-hang")
        job_id = self.post("/api/models/qwen38-96k/download")["job_id"]
        deadline = time.monotonic() + 10
        while self.get(f"/api/jobs/{job_id}")["done_bytes"] != 3_000_000 and time.monotonic() < deadline:
            time.sleep(0.05)
        self.post(f"/api/jobs/{job_id}/cancel")
        view = self.wait_job(job_id)
        self.assertEqual((view["state"], view["error"]), ("cancelled", None))
        self.assertIn("stop -t 5 " + "d" * 64, (self.bin / "calls").read_text())
        partial = self.models_dir / "Qwen3.8-27B-EXL3-SC3.0bpw-H4/.cache/huggingface/download/x.incomplete"
        self.assertEqual(partial.stat().st_size, 3_000_000)
        self.post(f"/api/jobs/{job_id}/cancel", {}, 409)

    def test_cancelling_before_the_download_shows(self) -> None:
        """The container can be there before run.sh has said so. And nothing may touch a model that runs meanwhile."""
        self.installed("qwen4-256k")
        self.start_model("qwen4-256k")
        self.scenario("checking-hang")
        (self.bin / "calls").unlink()
        job_id = self.post("/api/models/qwen38-96k/download")["job_id"]
        deadline = time.monotonic() + 10
        while not (self.bin / "download-job").exists() and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertEqual(self.get(f"/api/jobs/{job_id}")["phase"], "checking")
        self.post(f"/api/jobs/{job_id}/cancel")
        self.assertEqual(self.wait_job(job_id)["state"], "cancelled")
        self.assertTrue((self.bin / "download-stopped").exists())
        changes = [c for c in (self.bin / "calls").read_text().splitlines() if c.startswith(("stop", "rm"))]
        self.assertEqual({c.split()[-1] for c in changes}, {"d" * 64}, changes)
        self.assertEqual(self.get("/api/models")["active"]["id"], "qwen4-256k")

    def test_someone_elses_download_is_left_alone(self) -> None:
        write(self.bin / "download-job", "started-in-a-terminal")
        self.scenario("fail")
        self.wait_job(self.post("/api/models/qwen38-96k/download")["job_id"])
        self.assertTrue((self.bin / "download-job").exists())
        self.assertFalse((self.bin / "download-stopped").exists())

    def test_requests_that_came_during_the_download_are_protected(self) -> None:
        self.installed("qwen4-256k")
        self.start_model("qwen4-256k")
        self.state.begin_request("req-old", "", "curl", None, None, None)
        path = "/api/models/qwen38-96k/start"
        confirm = ["requests_in_flight", "replace_running", "large_download"]
        self.scenario("download")  # takes 1.5 s
        job_id = self.post(path, {"confirm": confirm})["job_id"]
        self.state.begin_request("req-new", "", "curl", None, None, None)
        view = self.wait_job(job_id)
        self.assertEqual((view["state"], view["error"]["code"]), ("failed", "requests_in_flight"))
        self.assertIn("2 requests are running now", view["error"]["message"])
        self.assertEqual((self.bin / "runs").read_text().splitlines()[-1], "download download", "it never came to replacing")
        active = self.get("/api/models")["active"]
        self.assertEqual((active["id"], active["state"], active["error"]), ("qwen4-256k", "ready", None))
        self.assertEqual(self.post(path, {"confirm": ["replace_running"]}, 409)["error"]["confirm_code"], "requests_in_flight")
        self.scenario("ok")
        self.start_model("qwen38-96k", confirm=confirm)  # nothing left to download, so what they saw is what they get
        self.assertEqual(self.get("/api/models")["active"]["id"], "qwen38-96k")

    def test_requests_the_user_agreed_to_interrupt_dont_ask_again(self) -> None:
        self.installed("qwen4-256k")
        self.start_model("qwen4-256k")
        self.state.begin_request("req-old", "", "curl", None, None, None)
        self.scenario("download")
        self.start_model("qwen38-96k", confirm=["requests_in_flight", "replace_running", "large_download"])
        self.assertEqual((self.bin / "runs").read_text().splitlines()[-2:], ["download download", "download serve"])

    def test_cancelling_a_download_leaves_the_running_model(self) -> None:
        self.installed("qwen4-256k")
        self.start_model("qwen4-256k")
        self.scenario("download-hang")
        job_id = self.post("/api/models/qwen38-96k/start", {"confirm": ["replace_running", "large_download"]})["job_id"]
        deadline = time.monotonic() + 10
        while self.get(f"/api/jobs/{job_id}")["phase"] != "downloading_model" and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertEqual(self.get("/api/models")["active"]["state"], "ready")
        self.post(f"/api/jobs/{job_id}/cancel")
        self.assertEqual(self.wait_job(job_id)["state"], "cancelled")
        self.assertEqual(self.get("/api/models")["active"]["id"], "qwen4-256k")

    def test_a_downloaded_model_runs_while_another_downloads(self) -> None:
        self.installed("qwen4-256k")
        self.scenario("download-hang")
        job_id = self.post("/api/models/qwen38-96k/download")["job_id"]
        deadline = time.monotonic() + 10
        while self.get(f"/api/jobs/{job_id}")["phase"] != "downloading_model" and time.monotonic() < deadline:
            time.sleep(0.05)
        self.scenario("ok")
        self.start_model("qwen4-256k")
        self.assertEqual(self.get("/api/models")["active"]["state"], "ready")
        for path in ("inkling-128k/start", "inkling-128k/download"):  # these would download too
            self.assertEqual(self.post(f"/api/models/{path}", {"confirm": ["large_download", "replace_running"]}, 409)["error"]["code"], "busy")
        self.assertEqual(self.wait_job(self.post("/api/models/stop")["job_id"])["state"], "succeeded")
        self.assertEqual(self.get(f"/api/jobs/{job_id}")["state"], "running")
        self.post(f"/api/jobs/{job_id}/cancel")
        self.assertEqual(self.wait_job(job_id)["state"], "cancelled")

    def test_a_killed_model_says_why(self) -> None:
        self.installed("qwen4-256k")
        self.start_model("qwen4-256k")
        file = self.bin / "container.json"
        info = json.loads(file.read_text())
        self.enterContext(mock.patch.object(MockServer, "loaded", False))
        now = time.time()
        for code, finished, want in ((137, now, "failed"), (137, now - 10 * 365 * 86400, "stopped"), (143, now, "stopped"), (139, now, "failed")):
            info[0]["State"].update(Running=False, ExitCode=code, FinishedAt=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(finished)))
            file.write_text(json.dumps(info))
            self.state.models.container(max_age=0)
            self.state.poll_status_once()
            active = self.get("/api/models")["active"]
            with self.subTest((code, finished)):
                self.assertEqual(active["state"], want)
                self.assertEqual("out of RAM" in ((active["error"] or {}).get("message") or ""), want == "failed" and code == 137)

    def test_a_failed_start_says_why(self) -> None:
        self.installed("qwen4-256k")
        self.scenario("fail")
        view = self.wait_job(self.post("/api/models/qwen4-256k/start")["job_id"])
        self.assertEqual((view["state"], view["error"]["code"]), ("failed", "insufficient_vram"))
        active = self.get("/api/models")["active"]
        self.assertEqual((active["state"], active["id"], active["error"]["code"]), ("failed", "qwen4-256k", "insufficient_vram"))
        self.assertEqual(self.get("/api/usage/bar")["state"], "error")
        self.scenario("fail-ram")
        error = self.wait_job(self.post("/api/models/qwen4-256k/start")["job_id"])["error"]
        self.assertEqual((error["code"], "free RAM" in error["message"]), ("insufficient_ram", True))
        for scenario, folder in (("fail-files", "models/Qwen4-35B-A3B-EXL3-3.65bpw, then"), ("fail-draft", "draft/Qwen4-35B-A3B-DFlash2-bf16, then")):
            self.scenario(scenario)
            error = self.wait_job(self.post("/api/models/qwen4-256k/start")["job_id"])["error"]
            self.assertEqual((error["code"], folder in error["message"]), ("model_damaged", True), error)
        self.scenario("ok")
        self.start_model("qwen4-256k")
        self.assertIsNone(self.get("/api/models")["active"]["error"])

    def test_usage_bar(self) -> None:
        bar = self.get("/api/usage/bar")
        self.assertEqual(set(bar), {"state", "failing", "speed", "hour", "server", "gpu", "model"})
        self.assertEqual((bar["state"], bar["model"], len(bar["hour"]["buckets"])), ("off", None, 12))
        self.installed("qwen4-256k")
        self.start_model("qwen4-256k")
        self.tabby.active_jobs["x"] = {"stage": "generating", "tokens_per_second": 141.84, "prompt_tokens": 9, "gen_tokens": 5}
        self.tabby.generated_tokens += 500
        self.state.poll_status_once()
        bar = self.get("/api/usage/bar")
        self.assertEqual((bar["state"], bar["speed"]["now_tps"], bar["speed"]["jobs"]), ("generating", 141.8, 1))
        self.assertEqual((bar["hour"]["tokens"], bar["hour"]["buckets"][-1]), (500, 500))
        self.assertEqual(bar["model"], {"id": "qwen4-256k", "name": "Qwen4 35B"})
        self.assertEqual((bar["gpu"]["vram_used_mib"], bar["gpu"]["vram_total_mib"]), (57, 16304))

    def test_stream_sends_the_bar_every_second(self) -> None:
        self.state.start()
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        self.addCleanup(conn.close)
        conn.request("GET", "/api/stream")
        r = conn.getresponse()
        self.assertEqual(r.headers.get_content_type(), "text/event-stream")
        seen, deadline = 0, time.monotonic() + 6
        while seen < 3 and time.monotonic() < deadline:
            if r.readline().strip() == b"event: bar":
                self.assertEqual(json.loads(r.readline().removeprefix(b"data: "))["state"], "off")
                seen += 1
        self.assertEqual(seen, 3)

    def test_apps_on_a_new_machine(self) -> None:
        """What each app does is in test_apps.py."""
        (self.tmp / "home/.hermes").mkdir(parents=True)
        with mock.patch.object(shutil, "which", return_value=None):
            listing = self.get("/api/apps")
        apps = {a["id"]: a for a in listing["apps"]}
        self.assertEqual(list(apps), ["open-webui", "executor", "searxng", "hermes", "openclaw"])
        self.assertEqual({a["state"] for a in apps.values()}, {"not_installed"})
        self.assertIn("my-webui", apps["open-webui"]["notice"])
        self.assertIn("~/.hermes", apps["hermes"]["notice"])
        self.assertEqual((listing["web_search"], apps["open-webui"]["wired"]["search"]), ("off", "off"))
        for app_id, app in apps.items():
            agent = app_id in ("hermes", "openclaw")
            self.assertEqual((app["actions"], app["connected"]), (["install"] if agent else ["install", "connect"], False))
        self.assertEqual(self.post("/api/apps/hermes/stop", {}, 409)["error"]["code"], "conflict")
        self.post("/api/apps/other/install", {}, 404)

    def test_diagnostics(self) -> None:
        report = self.post("/api/diagnostics/run", {"deep": False}, 200)
        ids = [c["id"] for c in report["checks"]]
        self.assertEqual(ids, [
            "gpu_present", "gpu_supported", "device_access", "engine", "gpu_stock", "ram", "swap", "disk_space", "disk_type", "cpu_simd",
            "vram_held", "model_container", "model_api", "draft_loaded", "kernel_gpu_errors", "ports", "apps",
        ])
        self.assertEqual({c["status"] for c in report["checks"]} - {"pass", "warn", "fail", "skip"}, set())
        path = f"/api/diagnostics/{report['report_id']}"
        self.assertEqual(self.request("GET", path, token=False)[0], 401)
        with mock.patch.object(self.state.apps.executor, "secrets", return_value=["executors-own-key"]):
            answers: list[tuple[int, http.client.HTTPMessage, bytes]] = []
            threads = [threading.Thread(target=lambda: answers.append(self.request("GET", path))) for _ in range(4)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
        self.assertEqual((self.tmp / "triage-runs").read_text(), "x", "one run for all of them")
        for code, headers, text in answers:
            self.assertEqual((code, headers.get_content_type()), (200, "text/plain"))
            self.assertIn(b"### System", text)
            self.assertNotIn(b"letmein123", text)
            self.assertNotIn(b"executors-own-key", text)
        self.assertEqual(self.request("GET", f"/api/diagnostics/{'c' * 32}")[0], 404)

    def test_an_unreadable_kernel_log_is_skipped_not_passed(self) -> None:
        with mock.patch("companion.diagnostics.run", return_value=(1, "", "no permission")):
            self.assertEqual(self.state.diagnostics._kernel_errors()[0], "skip")

    def test_deep_diagnostics_use_the_model(self) -> None:
        self.installed("qwen4-256k")
        self.start_model("qwen4-256k")
        view = self.wait_job(self.post("/api/diagnostics/run", {"deep": True})["job_id"])
        checks = {c["id"]: c["status"] for c in view["result"]["checks"]}
        self.assertEqual((checks["probe_code"], checks["probe_tool"], checks["draft_loaded"]), ("pass", "pass", "pass"))

    def test_requests_still_go_through_the_logging_proxy(self) -> None:
        self.installed("qwen4-256k")
        self.start_model("qwen4-256k")
        body = {"model": "exl3-local", "messages": [{"role": "user", "content": "hi"}], "max_tokens": 4}
        code, _, raw = self.request("POST", "/v1/chat/completions", body, token=False)
        self.assertEqual((code, json.loads(raw)["object"]), (200, "chat.completion"))
        self.assertEqual(len(self.get("/api/logs")["requests"]), 1)


class LauncherTest(TempCase):
    def test_download_subcommand(self) -> None:
        """The real container/run.sh with a fake podman: it downloads and never starts or replaces the server."""
        fake = write(self.tmp / "podman", '#!/bin/bash\necho "$*" >> "$(dirname "$0")/calls"\n', 0o755)
        env = {
            "PATH": f"{fake.parent}:/usr/bin:/bin", "HOME": str(self.tmp), "CT": "podman", "MODEL": "qwen38", "MODELS": str(self.tmp / "m"),
            "COMPANION_JOB": "a" * 32,
        }
        code, out, err = run(["bash", str(REPO / "container/run.sh"), "download"], timeout=20, env=env)
        self.assertEqual(code, 0, err)
        self.assertRegex(out, r"(?m)^downloading .+ into ")
        self.assertRegex(out, r"(?m)^downloaded: qwen38 is ready")
        calls = (self.tmp / "calls").read_text().splitlines()
        labels = f"--label io.exl3.companion=1 --label io.exl3.companion.job={'a' * 32} "
        self.assertTrue(any(re.search(rf"^run --rm --name exl3-rdna4-download {labels}.* download qwen$", c) for c in calls), calls)
        self.assertEqual(err, "")
        self.assertFalse([c for c in calls if re.search(rf"(--name|rm -f) {CONTAINER}( |$)", c)], calls)

    def test_qwen4_image_probe_pull_and_error(self) -> None:
        """require_image_feature pulls once on probe exit 1, fails if still missing, and fails fast on exit 125."""
        fake = write(self.tmp / "podman", textwrap.dedent("""\
            #!/bin/bash
            here=$(dirname "$0"); echo "$*" >> "$here/calls"
            case $1 in
                image) exit 0 ;;  # pretend image is already cached locally
                pull) touch "$here/pulled"; exit 0 ;;
                run)
                    if [ "$3" = "--entrypoint" ]; then
                        if [ -f "$here/runtime-err" ]; then
                            echo "Error: cannot start container" >&2; exit 125
                        fi
                        if [ -f "$here/always-missing" ]; then
                            exit 1
                        fi
                        [ -f "$here/pulled" ] && exit 0 || exit 1
                    fi
                    exit 0 ;;
            esac
            """), 0o755)
        env = {
            "PATH": f"{fake.parent}:/usr/bin:/bin", "HOME": str(self.tmp), "CT": "podman",
            "MODEL": "qwen4", "MODELS": str(self.tmp / "m"), "NO_TRIAGE": "1",
        }
        code, out, err = run(["bash", str(REPO / "container/run.sh"), "download"], timeout=20, env=env)
        self.assertEqual(code, 0, err)
        self.assertIn("pulling ", out)
        self.assertRegex(out, r"(?m)^downloaded: qwen4 is ready")
        calls = (self.tmp / "calls").read_text().splitlines()
        probe_idxs = [i for i, c in enumerate(calls) if "--entrypoint sh" in c]
        pull_idxs = [i for i, c in enumerate(calls) if c.startswith("pull ")]
        self.assertEqual((len(probe_idxs), len(pull_idxs)), (2, 1), calls)
        self.assertTrue(probe_idxs[0] < pull_idxs[0] < probe_idxs[1], calls)
        for idx in probe_idxs:
            self.assertIn("has_qwen4 /opt/recipe/container/config.qwen4.yml", calls[idx])

        # Still missing after pull: pulls once, re-probes, then fails with feature-missing error
        (self.tmp / "calls").unlink()
        (self.tmp / "pulled").unlink()
        write(self.tmp / "always-missing", "1")
        code, out, err = run(["bash", str(REPO / "container/run.sh"), "download"], timeout=20, env=env)
        self.assertEqual(code, 1)
        self.assertIn("pulling ", out)
        self.assertIn("has no Qwen4 3.65 bpw DFlash2 support", err)
        calls = (self.tmp / "calls").read_text().splitlines()
        probe_idxs = [i for i, c in enumerate(calls) if "--entrypoint sh" in c]
        pull_idxs = [i for i, c in enumerate(calls) if c.startswith("pull ")]
        self.assertEqual((len(probe_idxs), len(pull_idxs)), (2, 1), calls)
        self.assertTrue(probe_idxs[0] < pull_idxs[0] < probe_idxs[1], calls)

        # Runtime error (exit 125 with stderr) must fail immediately without pulling
        (self.tmp / "calls").unlink()
        (self.tmp / "always-missing").unlink()
        write(self.tmp / "runtime-err", "1")
        code, out, err = run(["bash", str(REPO / "container/run.sh"), "download"], timeout=20, env=env)
        self.assertEqual(code, 1)
        self.assertIn("failed to inspect", err)
        self.assertIn("exit 125", err)
        self.assertIn("Error: cannot start container", err)
        calls = (self.tmp / "calls").read_text().splitlines()
        self.assertEqual([c for c in calls if c.startswith("pull ")], [], calls)


if __name__ == "__main__":
    unittest.main()
