"""Health checks with a fix for each problem, and a report to paste into an issue. Nothing is sent anywhere."""

from __future__ import annotations

import collections
import http.client
import json
import os
import re
import secrets
import socket
import threading
from pathlib import Path
from typing import TYPE_CHECKING, Any

import tabby_telemetry

from . import CONTAINER, ApiError
from .apps import listening
from .jobs import Job, JobFailed
from .proc import redact, run

if TYPE_CHECKING:
    from .apps import Apps
    from .models import Models

KEEP_REPORTS = 10
# The filter triage.sh uses on the kernel log
KERNEL_SOURCE = re.compile(r"amdgpu|kfd|\[drm", re.I)
KERNEL_ERROR = re.compile(r"\b(error|fail\w*|fault|reset|hang|timeout|timed out|wedged|lost|corrupt\w*)\b", re.I)


def anonymous(text: str) -> str:
    """Without the names of the user and the computer: people paste reports in public."""
    home = Path.home()
    if home.name:
        text = re.sub(rf"{re.escape(str(home))}(?![\w-]|\.\w)", "~", text)
    text = re.sub(r"(\[\s*\d+\.\d+\]) \S+ (?=kernel:)", r"\1 this-computer ", text)  # the kernel log names the computer
    names = {home.name: "user", os.environ.get("USER", ""): "user", socket.gethostname().split(".")[0]: "this-computer"}
    for name, instead in names.items():
        if len(name) >= 4 and name.lower() not in ("root", "user", "home", "linux", "fedora", "ubuntu", "localhost"):
            text = re.sub(rf"(?<![\w]){re.escape(name)}(?![\w])", instead, text, flags=re.I)
    return text


class Diagnostics:
    def __init__(self, models: Models, apps: Apps, port: int) -> None:
        self.models, self.apps, self.port = models, apps, port
        self._lock = threading.Lock()
        self._writing = threading.Lock()  # held while triage.sh runs, up to 90 s; _lock isn't, so new checks don't wait
        self._reports: collections.OrderedDict[str, dict[str, Any]] = collections.OrderedDict()

    # ---- Checks ----

    def _kernel_errors(self) -> tuple[str, str]:
        text = ""
        for argv in (["journalctl", "-k", "-b", "0", "--no-pager", "-q", "-o", "short-monotonic"], ["dmesg"]):
            code, out, _ = run(argv, timeout=15)
            if code == 0 and out.strip():
                text = out
                break
        if not text:
            return "skip", "Your account can't read the kernel log"
        bad = [line for line in text.splitlines() if KERNEL_SOURCE.search(line) and KERNEL_ERROR.search(line)]
        return ("warn", f"{len(bad)} since startup. Latest: {redact(bad[-1])[:200]}") if bad else ("pass", "None since startup")

    def checks(self) -> list[dict[str, Any]]:
        models = self.models
        d = models.detect(refresh=True)
        gpu, ram, storage, engine = d["gpu"], d["ram"], d["storage"], d["engine"]
        active = models.active()
        out: list[dict[str, Any]] = []

        def add(check_id: str, status: str, title: str, detail: str = "", label: str | None = None, command: str | None = None) -> None:
            fix = {"label": label, "command": command} if label else None
            out.append({"id": check_id, "status": status, "title": title, "detail": detail, "fix": fix})

        if gpu["found"]:
            add("gpu_present", "pass", "Graphics card found", gpu["name"])
        else:
            add("gpu_present", "fail", "No AMD graphics card found", "RDNA4 Lab needs an RX 9070 or RX 9070 XT.")
        if gpu["found"]:
            ok = gpu["supported"]
            add("gpu_supported", "pass" if ok else "fail", "Graphics card is supported" if ok else "Graphics card isn't supported", gpu["gfx"] or "Unknown type")

        kfd, dri = models.system.dev / "kfd", models.system.dev / "dri"
        have = kfd.exists() and any(dri.glob("renderD*"))
        add("device_access", "pass" if have else "fail", "Compute driver is loaded" if have else "Compute driver isn't loaded",
            "" if have else "/dev/kfd or /dev/dri/renderD* is missing. Update the kernel, or check that the card is seated.")
        name = (engine["selected"] or "").capitalize()
        if engine["ready"]:
            add("engine", "pass", f"{name} is ready", engine[engine["selected"]])
        else:
            add("engine", "fail", engine["issue"], "Models run in a container.", "Show the command" if engine["fix"] else None, engine["fix"])

        if gpu["found"]:
            if gpu["not_stock"]:
                add("gpu_stock", "warn", "Graphics card isn't at stock settings", ", ".join(gpu["not_stock"]), "Reset it in LACT or CoreCtrl")
            else:
                add("gpu_stock", "pass", "Graphics card is at stock settings")

        small = ram["class_gb"] < 16
        add("ram", "fail" if small else "pass", "Not enough RAM" if small else "RAM",
            f"{ram['class_gb']} GB, {ram['available_gib']:.1f} GiB available")
        swap = models.system.meminfo().get("SwapTotal", 0.0)
        if swap or ram["class_gb"] > 32:
            add("swap", "pass", "Swap", f"{swap:.1f} GiB")
        else:
            add("swap", "warn", "No swap", "If RAM runs out, the system stops apps instead of slowing down.")

        profile = models.catalog.get(d["recommendation"]["profile_id"])
        free = storage["free_gb"]
        left = 0.0
        if profile and not profile.downloaded(models.models_dir):
            left = max(0, profile.total_bytes() - profile.disk_bytes(models.models_dir)) / 1e9
        if free is None or not storage["writable"]:
            add("disk_space", "fail", "Can't use the models folder", storage["models_dir"], "Choose another folder")
        elif free < left + 1:
            add("disk_space", "warn", "Low on disk space", f"{free:.0f} GB free; {profile.name} needs {left:.1f} GB more", "Choose another folder")
        else:
            add("disk_space", "pass", "Disk space", f"{free:.0f} GB free")
        kinds = {
            "ssd": ("pass", "Models are on an SSD", ""),
            "hdd": ("warn", "Models are on a hard drive", "Qwen4 reads from disk as it runs and needs an SSD."),
            "network": ("warn", "Models are on a network drive", "Loading will be slow, and Qwen4 needs a local SSD."),
        }
        status, title, detail = kinds.get(storage["kind"], ("skip", "Couldn't tell the disk type", storage["fs"] or ""))
        add("disk_type", status, title, detail, "Choose another folder" if status == "warn" else None)

        simd = d["cpu"]["simd"]
        if simd in ("none", "avx2"):
            add("cpu_simd", "warn", "CPU will slow down Qwen4 and NemoChonk", f"{d['cpu']['name']} has {'AVX2 but no AVX-512' if simd == 'avx2' else 'no AVX2'}")
        else:
            add("cpu_simd", "pass", "CPU", f"{d['cpu']['name']}, {simd}")

        held = gpu["held_mib"]
        if held is None:
            add("vram_held", "skip", "Graphics memory used by other apps", "Unknown until the model is stopped once")
        else:
            add("vram_held", "warn" if held > 2100 else "pass", "Graphics memory used by other apps", f"{held / 1024:.1f} GB",
                "Close apps that use the GPU" if held > 2100 else None)

        state = active["state"]
        if state == "failed":
            add("model_container", "fail", "The model stopped", active["error"]["message"])
        elif state == "stopped":
            add("model_container", "skip", "No model is running")
        else:
            add("model_container", "pass", "Model server", {"ready": "Running", "starting": "Starting"}.get(state, state.capitalize()))
        ready = state == "ready"
        if ready:
            code, _, err, ms = models.state.fetch_upstream_json("/health", timeout=10.0)
            add("model_api", "pass" if code == 200 else "fail", "Model answers" if code == 200 else "Model isn't answering", f"{ms:.0f} ms" if code == 200 else err or f"HTTP {code}")
        else:
            add("model_api", "skip", "Model answers", "No model is running")
        add("draft_loaded", *self._draft(ready, engine["selected"]))
        add("kernel_gpu_errors", *(lambda s, text: (s, "Graphics driver errors", text))(*self._kernel_errors()))

        port = models.state.upstream_parsed.port or 80
        if state in ("stopped", "failed") and listening(port):
            add("ports", "warn", f"Something else is using port {port}", "Models can't start until it stops.", "See what it is", f"ss -ltnp 'sport = :{port}'")
        else:
            add("ports", "pass", "Ports are free")
        up = [a["name"] for a in self.apps.list()["apps"] if a["state"] in ("running", "installed", "external")]
        add("apps", "pass" if up else "skip", "Apps", ", ".join(up) if up else "None found")
        return out

    def _draft(self, ready: bool, engine: str | None) -> tuple[str, str, str]:
        title = "Speculative decoding"
        c = self.models.container()
        if not ready or not c or not c["running"] or not engine:
            return "skip", title, "No model is running"
        if c["env"].get("MODEL", "").startswith("radiance-"):
            return "skip", title, "The Radiance file includes its drafter"
        if c["env"].get("DRAFT") == "none":
            return "skip", title, "Turned off"
        code, out, err = run([engine, "logs", CONTAINER], timeout=15)
        if code:
            return "skip", title, "Couldn't read the server log"
        found = re.search(r"Using draft model|Using main model MTP component", out + err)
        return ("pass", title, "On") if found else ("warn", title, "The server log doesn't mention a drafter, so decoding will be slow")

    # ---- Reports ----

    def run_basic(self) -> dict[str, Any]:
        return self._store(self.checks())

    def _store(self, checks: list[dict[str, Any]]) -> dict[str, Any]:
        statuses = {c["status"] for c in checks}
        report = {
            "overall": next((s for s in ("fail", "warn") if s in statuses), "pass"),
            "checks": checks, "report_id": secrets.token_hex(16), "created_at": tabby_telemetry.utc_now_iso(),
        }
        with self._lock:
            self._reports[report["report_id"]] = {**report, "text": None}
            while len(self._reports) > KEEP_REPORTS:
                self._reports.popitem(last=False)
        return report

    def run_deep(self, job: Job) -> dict[str, Any]:
        """The basic checks, then a real coding request and a real tool call through the proxy."""
        job.update(message="Checking this computer")
        checks = self.checks()
        ready = self.models.active()["state"] == "ready"
        for kind, title in (("code", "Model writes code"), ("tool", "Model calls tools")):
            job.check_cancelled()
            if not ready:
                checks.append({"id": f"probe_{kind}", "status": "skip", "title": title, "detail": "No model is running", "fix": None})
                continue
            job.update(phase="verifying", message=f"Testing: {title.lower()}")
            result = self._probe(kind)
            speed = f"{result['gen_tps']} tok/s" if result.get("gen_tps") else ""
            checks.append({
                "id": f"probe_{kind}", "status": "pass" if result.get("ok") else "fail", "title": title,
                "detail": speed if result.get("ok") else redact(str(result.get("error") or "No valid tool call"))[:300], "fix": None,
            })
        return self._store(checks)

    def _probe(self, kind: str) -> dict[str, Any]:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=180)
        try:
            headers = {"Content-Type": "application/json", "X-EXL3-Token": self.models.store.token}
            conn.request("POST", "/api/probe", json.dumps({"kind": kind}), headers)
            return json.loads(conn.getresponse().read())
        except (OSError, ValueError, http.client.HTTPException) as exc:
            raise JobFailed(f"The test request failed: {exc}", "probe_failed") from None
        finally:
            conn.close()

    def report_text(self, report_id: str) -> str:
        """The checks, then what ./triage.sh --print collects."""
        with self._lock:
            report = self._reports.get(report_id)
        if report is None:
            raise ApiError("not_found", "That report is gone. Run the checks again.")
        with self._writing:  # two requests for one report share one run of triage.sh
            if report["text"] is None:
                lines = ["RDNA4 Lab health report", f"Created {report['created_at']}", ""]
                for c in report["checks"]:
                    lines.append(f"[{c['status']}] {c['title']}" + (f": {c['detail']}" if c["detail"] else ""))
                report["text"] = anonymous(redact("\n".join(lines + ["", self._triage()]), self.models.state._secret_values()))
            return report["text"]

    def _triage(self) -> str:
        code, out, _ = run(["bash", str(self.models.recipe / "triage.sh"), "--print"], timeout=90)
        path = Path(out.strip().splitlines()[-1]) if code == 0 and out.strip() else None
        if path is None or not path.name.startswith("exl3-rdna4-triage."):
            return "(./triage.sh --print didn't finish)"
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
            path.unlink()
        except OSError:
            return "(./triage.sh --print left no report)"
        # Its opening is a prompt for a coding agent; the details start at the first section
        return text[text.find("### "):] if "### " in text else text
