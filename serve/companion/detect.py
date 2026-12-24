"""What this machine has: GPU, RAM, CPU, disk and container engine. Read-only apart from choosing a models folder."""

from __future__ import annotations

import os
import re
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Callable, TypeVar

import tabby_telemetry

from . import ApiError
from .proc import run

T = TypeVar("T")
MIB = 1024 * 1024
RAM_CLASSES_GB = (4, 8, 12, 16, 24, 32, 48, 64, 96, 128, 192, 256, 512)
NETWORK_FS = {"nfs", "nfs4", "cifs", "smb3", "smbfs", "9p", "ceph", "glusterfs", "afs", "fuse.sshfs", "fuse.rclone", "fuse.glusterfs"}
GFX_BY_PCI_ID = {"0x7550": "gfx1201", "0x7551": "gfx1201", "0x7590": "gfx1200"}
SUPPORTED_GFX = "gfx1201"  # what the container image is built for
ENGINE_TTL_S = 60.0


def read(path: str | Path) -> str | None:
    try:
        return Path(path).read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return None


def read_int(path: str | Path) -> int | None:
    try:
        return int(read(path) or "")
    except ValueError:
        return None


def within(seconds: float, fn: Callable[[], T], message: str) -> T:
    """Run fn in a thread, so a dead network mount can't hang the request."""
    box: dict[str, Any] = {}

    def work() -> None:
        try:
            box["value"] = fn()
        except Exception as exc:
            box["error"] = exc

    thread = threading.Thread(target=work, daemon=True)
    thread.start()
    thread.join(seconds)
    if "error" in box:
        raise box["error"]
    if "value" not in box:
        raise ApiError("unavailable", message)
    return box["value"]


def ram_class(total_gib: float) -> int:
    """The size on the box. 32 GB of memory shows up as about 30.2 GiB, after the firmware and iGPU take their part."""
    fits = [size for size in RAM_CLASSES_GB if total_gib >= size * 0.875]
    return fits[-1] if fits else RAM_CLASSES_GB[0]


def unescape_mount(text: str) -> str:
    return re.sub(r"\\([0-7]{3})", lambda m: chr(int(m.group(1), 8)), text)


class System:
    """Paths are attributes so that tests can point them at a fake /sys and /proc."""

    def __init__(self, drm_root: str | None = None, proc: str = "/proc", sys_root: str = "/sys", dev: str = "/dev") -> None:
        self.gpu_reader = tabby_telemetry.GpuReader(drm_root=drm_root)  # drm_root defaults to EXL3_DRM_ROOT
        self.proc, self.sys, self.dev = Path(proc), Path(sys_root), Path(dev)
        self._engine: tuple[float, dict[str, Any]] | None = None
        self._engine_lock = threading.Lock()

    # ---- GPU ----

    def _gfx(self, device: Path) -> str | None:
        """From the KFD node at the card's PCI address; the first node can be the CPU's integrated GPU."""
        m = re.fullmatch(r"([0-9a-f]{4}):([0-9a-f]{2}):([0-9a-f]{2})\.([0-7])", os.path.basename(os.path.realpath(device)))
        if m:
            domain, bus, slot, fn = (int(x, 16) for x in m.groups())
            location = bus << 8 | slot << 3 | fn
            for node in sorted(self.sys.glob("class/kfd/kfd/topology/nodes/*/properties")):
                props = dict(line.split(None, 1) for line in (read(node) or "").splitlines() if " " in line)
                if int(props.get("location_id", -1)) == location and int(props.get("domain", 0)) == domain:
                    v = int(props.get("gfx_target_version", 0))
                    if v:
                        return f"gfx{v // 10000}{v // 100 % 100:x}{v % 100:x}"
        return GFX_BY_PCI_ID.get((read(device / "device") or "").lower())

    def _not_stock(self, device: Path) -> list[str]:
        """setup/gpu_check.sh's checks, for this card."""
        out = []
        table = (read(device / "pp_od_clk_voltage") or "").splitlines()
        for key, what in (("OD_VDDGFX_OFFSET:", "Voltage"), ("OD_SCLK_OFFSET:", "Clock")):
            for line, value in zip(table, table[1:]):
                value = value.replace(" ", "")
                if line.startswith(key) and value and not re.fullmatch(r"0[A-Za-z]*", value):
                    out.append(f"{what} offset {value}")
        for hwmon in sorted(device.glob("hwmon/hwmon*")):
            cap, default = read_int(hwmon / "power1_cap"), read_int(hwmon / "power1_cap_default")
            if cap is not None and default is not None and cap < default:
                out.append(f"Power cap {cap // 1_000_000} W of {default // 1_000_000} W")
        return out

    def vram_used_mib(self) -> int | None:
        r = self.gpu_reader
        used = read_int(Path(r.device_dir) / "mem_info_vram_used") if r.device_dir else None
        return round(used / MIB) if used is not None else None

    def gpu(self) -> dict[str, Any]:
        r = self.gpu_reader
        if not r.available or not r.device_dir:
            return {
                "found": False, "name": None, "gfx": None, "supported": False, "vram_total_mib": None,
                "vram_used_mib": None, "vram_free_mib": None, "not_stock": [],
            }
        device = Path(r.device_dir)
        gfx = self._gfx(device)
        total = round(r.vram_total_mib) if r.vram_total_mib else None
        used = self.vram_used_mib()
        return {
            "found": True, "name": r.name, "gfx": gfx, "supported": gfx == SUPPORTED_GFX, "vram_total_mib": total,
            "vram_used_mib": used, "vram_free_mib": total - used if total is not None and used is not None else None,
            "not_stock": self._not_stock(device),
        }

    # ---- RAM and CPU ----

    def meminfo(self) -> dict[str, float]:
        """GiB."""
        out = {}
        for line in (read(self.proc / "meminfo") or "").splitlines():
            key, _, value = line.partition(":")
            if value.split():
                out[key] = int(value.split()[0]) / MIB
        return out

    def ram(self) -> dict[str, Any]:
        m = self.meminfo()
        total = m.get("MemTotal", 0.0)
        return {"total_gib": round(total, 1), "available_gib": round(m.get("MemAvailable", 0.0), 1), "class_gb": ram_class(total)}

    def cpu(self) -> dict[str, str]:
        text = read(self.proc / "cpuinfo") or ""
        name = re.search(r"^model name\s*:\s*(.+)$", text, re.M)
        flags = re.search(r"^flags\s*:\s*(.+)$", text, re.M)
        have = set(flags.group(1).split()) if flags else set()
        simd = next((label for flag, label in (("avx512_vbmi", "avx512-vbmi"), ("avx512vbmi", "avx512-vbmi"),
                                               ("avx512f", "avx512"), ("avx2", "avx2")) if flag in have), "none")
        clean = re.sub(r"\((?:R|TM)\)|^AMD\s+|^Intel\s+|\s+\d+-Core Processor$|\s+CPU\b.*$", "", name.group(1)) if name else "Unknown CPU"
        return {"name": clean.strip(), "simd": simd}

    # ---- Disk ----

    def mount_of(self, path: Path) -> tuple[str, str]:
        """(filesystem type, source) of the mount that holds path."""
        best: tuple[int, str, str] = (-1, "unknown", "")
        target = str(path)
        for line in (read(self.proc / "self/mountinfo") or "").splitlines():
            left, sep, right = line.partition(" - ")
            fields, after = left.split(" "), right.split(" ")
            if not sep or len(fields) < 5 or len(after) < 2:
                continue
            point = unescape_mount(fields[4])
            if target == point or target.startswith(point.rstrip("/") + "/"):
                # Later lines cover earlier ones at the same place (an automount, then what it mounted)
                if len(point) >= best[0]:
                    best = (len(point), after[0], unescape_mount(after[1]))
        return best[1], best[2]

    def _disks(self, name: str, seen: set[str]) -> set[Path]:
        """The whole disks under a block device: partitions, then LVM, LUKS and RAID members."""
        if name in seen:
            return set()
        seen.add(name)
        node = self.sys / "class/block" / name
        if not node.exists():
            return set()
        try:
            members = sorted(os.listdir(node / "slaves"))
        except OSError:
            members = []
        if members:
            return set().union(*(self._disks(m, seen) for m in members))
        real = Path(os.path.realpath(node))
        return {real.parent if (real / "partition").exists() else real}

    def disk_kind(self, fs: str, source: str) -> str:
        if fs in NETWORK_FS:
            return "network"
        if not source.startswith("/dev/"):
            return "unknown"
        # Through the mapper's symlink (/dev/mapper/luks-... -> /dev/dm-0)
        name = os.path.basename(os.path.realpath(self.dev / source.removeprefix("/dev/")))
        names = [name]
        if fs == "btrfs":  # mountinfo names one device of a filesystem that can span several
            for devices in self.sys.glob("fs/btrfs/*/devices"):
                try:
                    listed = os.listdir(devices)
                except OSError:  # another filesystem, unmounted just now
                    continue
                if name in listed:
                    names = listed
        disks = set().union(*(self._disks(n, set()) for n in names))
        flags = {read(d / "queue/rotational") for d in disks}
        return "hdd" if "1" in flags else "ssd" if flags == {"0"} else "unknown"

    def folder(self, path: Path) -> dict[str, Any]:
        """Free space and disk type of a folder, or of its nearest parent that exists."""
        existing = Path(os.path.realpath(path))
        while not existing.is_dir() and existing != existing.parent:
            existing = existing.parent
        st = os.statvfs(existing)
        fs, source = self.mount_of(existing)
        return {
            "writable": os.access(existing, os.W_OK | os.X_OK),
            "free_gb": round(st.f_bavail * st.f_frsize / 1e9, 1),
            "kind": self.disk_kind(fs, source),
            "fs": fs,
        }

    def storage(self, models_dir: Path) -> dict[str, Any]:
        try:
            info = within(3.0, lambda: self.folder(models_dir), "")
        except (ApiError, OSError):
            info = {"writable": False, "free_gb": None, "kind": "unknown", "fs": None}
        return {"models_dir": str(models_dir), **info}

    # ---- Container engine ----

    def engine(self, preferred: str | None = None, refresh: bool = False) -> dict[str, Any]:
        with self._engine_lock:
            if self._engine is None or refresh or time.monotonic() - self._engine[0] > ENGINE_TTL_S:
                self._engine = (time.monotonic(), self._find_engine(preferred))
            return self._engine[1]

    def _find_engine(self, preferred: str | None) -> dict[str, Any]:
        """
        container/run.sh's order: Docker if it works, then Podman. can_download: it runs containers, which is enough to
        download a model. ready: they can use the graphics card too.
        """
        out: dict[str, Any] = {
            "selected": None, "ready": False, "can_download": False, "podman": None, "docker": None, "issue": None, "fix": None,
        }

        def version(name: str) -> str | None:
            code, text, _ = run([name, "--version"])
            m = re.search(r"\d+\.\d+(?:\.\d+)?", text)
            # podman-docker installs a docker command that is Podman, which run.sh would treat as Docker
            if code or not m or (name == "docker" and "podman" in text.lower()):
                return None
            return m.group(0)

        out["docker"], out["podman"] = version("docker"), version("podman")
        docker_issue = self._docker_issue() if out["docker"] else None
        candidates = [name for name in ("docker", "podman") if out[name] and not (name == "docker" and docker_issue)]
        if preferred in candidates:
            out["selected"] = preferred
        elif candidates:
            out["selected"] = candidates[0]
        elif out["docker"]:
            out["issue"], out["fix"] = docker_issue
            return out
        else:
            out["issue"], out["fix"] = "Podman or Docker isn't installed", "sudo dnf install podman   # or: sudo apt install podman"
            return out
        out["can_download"] = True
        problem = self._access_issue(out["selected"])
        out["issue"], out["fix"] = problem or (None, None)
        out["ready"] = problem is None
        return out

    def _docker_issue(self) -> tuple[str, str | None] | None:
        code, text, err = run(["docker", "info", "--format", "{{.OperatingSystem}}|{{json .SecurityOptions}}"])
        if code:
            if "permission denied" in err.lower():
                return "You don't have access to Docker", "sudo usermod -aG docker $USER   # then log in again"
            return "Docker isn't running", "sudo systemctl enable --now docker"
        if "Docker Desktop" in text:
            return "Docker Desktop can't reach the graphics card; use Podman or Docker Engine", None
        if "userns" in text and "rootless" not in text:
            return "Docker's user-namespace remapping isn't supported; use Podman", None
        self._docker_rootless = "rootless" in text
        return None

    def _access_issue(self, engine: str) -> tuple[str, str | None] | None:
        kfd = self.dev / "kfd"
        nodes = sorted((self.dev / "dri").glob("renderD*"))
        if not kfd.exists() or not nodes:
            return "The amdgpu driver isn't loaded (/dev/kfd is missing)", None
        if engine == "docker" and not getattr(self, "_docker_rootless", False):
            return None  # the daemon opens the devices
        if engine == "podman" and run(["podman", "info", "--format", "{{.Host.OCIRuntime.Name}}"])[1].strip() != "crun":
            return "Podman needs the crun runtime", "sudo dnf install crun   # or: sudo apt install crun"
        if not all(os.access(d, os.R_OK | os.W_OK) for d in (kfd, nodes[0])):
            return "You don't have access to the graphics card", "sudo usermod -aG render,video $USER   # then log in again"
        return None


# ---------------------------------------------------------------------------
# Choosing the models folder
# ---------------------------------------------------------------------------


def _absolute(raw: str) -> Path:
    if not raw or "\0" in raw or len(raw) > 4096:
        raise ApiError("bad_request", "Give a folder path")
    path = Path(os.path.expanduser(raw))
    if not path.is_absolute():
        raise ApiError("bad_request", "Give a full path, starting with /")
    path = Path(os.path.realpath(path))
    if path.parts[1:2] and path.parts[1] in ("proc", "sys", "dev"):
        raise ApiError("bad_request", f"{path} isn't a folder for files")
    return path


def list_folder(system: System, raw: str | None, default: Path) -> dict[str, Any]:
    """Folders inside a folder. Names only: never files, and hidden folders are left out."""

    def work() -> dict[str, Any]:
        path = _absolute(raw) if raw else default
        if not raw:
            while not path.is_dir() and path != path.parent:
                path = path.parent
        if not path.is_dir():
            raise ApiError("not_found", f"No folder {path}")
        entries = []

        def is_folder(entry: os.DirEntry[str]) -> bool:
            try:
                return entry.is_dir(follow_symlinks=entry.is_symlink())
            except OSError:  # such as a link to a drive that is gone
                return False

        try:
            with os.scandir(path) as it:
                for entry in it:
                    if not entry.name.startswith(".") and is_folder(entry):
                        entries.append({"name": entry.name, "path": str(path / entry.name)})
            info = system.folder(path)
        except OSError as exc:
            raise ApiError("bad_request", f"You can't open {path}: {exc.strerror}") from None
        entries.sort(key=lambda e: e["name"].lower())
        return {
            "path": str(path), "parent": str(path.parent) if path != path.parent else None,
            "writable": info["writable"], "free_gb": info["free_gb"], "kind": info["kind"], "entries": entries[:1000],
        }

    return within(5.0, work, "That folder isn't responding. Is a network drive offline?")


def choose_models_dir(raw: Any) -> Path:
    """Check that models can be stored in a folder, creating its last part if needed."""
    if not isinstance(raw, str):
        raise ApiError("bad_request", "models_dir must be a path")

    def work() -> Path:
        path = _absolute(raw)
        if re.search(r"[:,\x00-\x1f]", str(path)):
            raise ApiError("bad_request", "The path can't contain a colon, comma or line break; containers can't mount it")
        if path == Path("/"):
            raise ApiError("bad_request", "Choose a folder, not the whole disk")
        try:
            path.mkdir(exist_ok=True)
            with tempfile.TemporaryFile(dir=path):
                pass
        except FileNotFoundError:
            raise ApiError("bad_request", f"{path.parent} doesn't exist") from None
        except OSError as exc:
            raise ApiError("bad_request", f"Can't write to {path}: {exc.strerror}") from None
        return path

    return within(5.0, work, "That folder isn't responding. Is a network drive offline?")
