"""The model profiles in profiles.json, and which one suits a machine."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Mapping

from . import ApiError

SSD_OK = ("ssd", "unknown")
SIMD_AVX2 = ("avx2", "avx512", "avx512-vbmi")
DESKTOP, FULL_GPU = "desktop", "full_gpu"
MODES = (DESKTOP, FULL_GPU)
# What to suggest first. The last two also run on less RAM or next to a busier desktop.
PICKS = ("nemochonk-256k", "glimmer-256k", "qwen4-256k", "qwen38-96k")
# With this much of the card's memory in use, there is a desktop on it. Without one it is around 57 MiB.
DESKTOP_HELD_MIB = 200


class Profile:
    def __init__(self, data: dict[str, Any]) -> None:
        self.data = data
        self.id: str = data["id"]
        self.name: str = data["name"]
        self.backend: str = data.get("backend", "tabby")

    def __getitem__(self, key: str) -> Any:
        return self.data[key]

    # ---- Launch settings ----

    def recipe(self, mode: str) -> dict[str, Any]:
        """
        The profile's settings for one mode:
          env, context, slots   what it runs with
          fit                   how well it runs when it has the room; none if the profile has no such mode
          max_held_mib          memory that other apps may use. More rules out desktop, and full_gpu asks first.
          speed_tps             measured speed on code; None if nobody measured this mode's settings
          note                  what the mode does, for the user
        """
        return {"context": self["context"], "slots": self["slots"], "speed_tps": self["speed_tps"], **self["modes"][mode]}

    def free_ram_gib(self, mode: str) -> float:
        """Free RAM it needs to start. Some modes need more than the others."""
        return self["modes"][mode].get("available_gib", self["requires"]["available_gib"])

    def settings(self, mode: str, overrides: Mapping[str, str] = {}) -> dict[str, str]:
        """The environment for container/run.sh."""
        return {**self["env"], **self["modes"][mode]["env"], **overrides}

    def expected(self, mode: str, env: Mapping[str, str]) -> dict[str, Any]:
        """Context size and vision with these settings, for when the model server can't be asked."""
        k = re.fullmatch(r"(\d+)k", env.get("CTX", ""))
        return {
            "context": int(k[1]) * 1024 - 256 if k else self.recipe(mode)["context"],
            "vision": self["vision"] and env.get("VISION") != "0",
        }

    def mode_of(self, env: Mapping[str, str]) -> str | None:
        """The mode that a container of this profile was started in, or None for settings of the user's own."""
        # container/run.sh leaves out what wasn't set, and then every model except Qwen3.8 (always sets CTX) and
        # profiles with explicit container_defaults (e.g. NemoChonk's 380/12288) runs as in full_gpu.
        defaults = self.data.get("container_defaults", self["modes"][FULL_GPU]["env"])
        env = {**{k: v.lower() for k, v in defaults.items()}, **{k: v.lower() for k, v in env.items()}}
        fits = (m for m in MODES if self["modes"][m]["fit"] != "none")
        return next((m for m in fits if all(env.get(k) == v for k, v in self["modes"][m]["env"].items())), None)

    def check_overrides(self, overrides: Any) -> dict[str, str]:
        """Only this profile's own settings, with values it allows, reach container/run.sh."""
        if not isinstance(overrides, dict):
            raise ApiError("bad_request", "overrides must be an object")
        out: dict[str, str] = {}
        for key, raw in overrides.items():
            rule = self["overrides"].get(key)
            if rule is None:
                raise ApiError("bad_request", f"{self.name} has no setting {str(key)[:40]!r}")
            if isinstance(raw, bool) or not isinstance(raw, (str, int)):
                raise ApiError("bad_request", f"{key} must be a string")
            value = str(raw)
            if "values" in rule:
                ok = value in rule["values"]
                want = ", ".join(rule["values"])
            else:
                ok = value.isascii() and value.isdigit() and len(value) <= 4 and rule["min"] <= int(value) <= rule["max"]
                want = f"{rule['min']} to {rule['max']}"
                value = str(int(value)) if ok else value
            if not ok:
                raise ApiError("bad_request", f"{key} for {self.name} must be {want}")
            out[key] = value
        return out

    def matches(self, env: Mapping[str, str]) -> bool:
        """Whether a container started with this environment serves this profile."""
        is_1m = env.get("CTX", "").lower() == "1m"
        return env.get("MODEL") == self["container_model"] and is_1m == (self["env"].get("CTX") == "1m")

    # ---- Files ----

    def files(self, env: Mapping[str, str]) -> list[dict[str, Any]]:
        return [f for f in self["files"] if env.get("DRAFT") not in f.get("unless_draft", ())]

    def total_bytes(self, env: Mapping[str, str] = {}) -> int:
        return sum(f["bytes"] for f in self.files(env))

    def downloaded(self, models_dir: Path, env: Mapping[str, str] = {}) -> bool:
        """The same checks as container/run.sh, so the GUI and the script agree on what still has to download."""
        for f in self.files(env):
            folder = models_dir / f["dir"]
            try:
                stamp = folder / ".download-complete"
                if self.backend == "radiance":
                    # One .rad per recipe. Older drafters had exactly the same byte count.
                    model = folder / f["needs"][0]
                    if any(p.is_symlink() or not p.is_file() for p in (stamp, model)):
                        return False
                    if stamp.read_bytes().rstrip(b"\n") != f["marker"].encode() or model.stat().st_size != f["bytes"]:
                        return False
                    continue
                marker = stamp.read_text(encoding="utf-8", errors="replace")
                if "previous_revisions" in f:
                    repo = f["marker"].split("@")[0]
                    allowed = {f["marker"], *(f"{repo}@{rev}" for rev in f["previous_revisions"])}
                    if marker.rstrip("\n") not in allowed:
                        return False
                elif f["marker"] and f["marker"] not in marker:
                    return False
                if not all((folder / n).is_file() for n in f["needs"]):
                    return False
            except OSError:
                return False
        return True

    def disk_bytes(self, models_dir: Path, env: Mapping[str, str] = {}) -> int:
        """Bytes on disk, including files still downloading. A preallocated file counts only what was written."""
        total = 0
        for f in self.files(env):
            if self.backend == "radiance":
                # Ignore unrelated files, including quants set aside after a failed hash check.
                for suffix in ("", ".part"):
                    path = models_dir / f["dir"] / (f["needs"][0] + suffix)
                    try:
                        if path.is_file() and not path.is_symlink():
                            st = path.stat()
                            total += min(st.st_size, st.st_blocks * 512, f["bytes"])
                            break
                    except OSError:
                        continue
                continue
            stack = [models_dir / f["dir"]]
            while stack:
                try:
                    entries = list(stack.pop().iterdir())
                except OSError:
                    continue
                for entry in entries:
                    try:
                        if entry.is_symlink():
                            continue
                        if entry.is_dir():
                            stack.append(entry)
                        else:
                            st = entry.stat()
                            total += min(st.st_size, st.st_blocks * 512)
                    except OSError:  # renamed when its download finished
                        continue
        return total

    # ---- Fit ----

    def card_is_shared(self, m: Mapping[str, Any], mode: str) -> bool:
        """Whether other apps use more of the card than full_gpu was made for."""
        return mode == FULL_GPU and (m["held_mib"] or 0) > self["modes"][mode]["max_held_mib"]

    def fit(self, m: Mapping[str, Any], card_mib: int, mode: str) -> dict[str, Any]:
        """
        m: gpu_ok, vram_total_mib, held_mib (None if unknown), ram_gib, available_gib (None to skip), storage, simd.
        Returns fit (good, tight or none) and the reason if it isn't good.
        """

        def no(reason: str) -> dict[str, Any]:
            return {"fit": "none", "reason": reason}

        req = self["requires"]
        if not m["gpu_ok"]:
            return no("Needs an RX 9070 or RX 9070 XT")
        # A card that reports a little less than the tested one is fine; a 12 GB one isn't
        if (m["vram_total_mib"] or 0) < card_mib - 400:
            return no("Needs a 16 GB card")
        if m["ram_gib"] < req["ram_gib"]:
            return no(f"Needs {self['min_ram_gb']} GB of RAM")
        if req.get("avx2") and m["simd"] not in SIMD_AVX2:
            return no("Needs a CPU with AVX2")
        if req.get("ssd") and m["storage"] not in SSD_OK:
            return no("Needs the models folder on an SSD")
        recipe = self["modes"][mode]
        if recipe["fit"] == "none":
            return no(recipe["note"])
        held = m["held_mib"] or 0
        others = f"Other apps are using {held / 1024:.1f} GB of the graphics card's memory"
        if mode == DESKTOP and held > recipe["max_held_mib"]:
            return no(others)
        fit, reason = recipe["fit"], recipe["note"] if recipe["fit"] == "tight" else None
        if self.card_is_shared(m, mode):  # a warning and not a no: the user may be about to close them
            fit, reason = "tight", f"{others}, and this needs all of it"
        elif m["available_gib"] is not None and m["available_gib"] < self.free_ram_gib(mode):
            fit, reason = "tight", f"Needs about {self.free_ram_gib(mode)} GB of free RAM, and {m['available_gib']:.1f} GB is free; close other apps first"
        elif req.get("ssd") and m["storage"] == "unknown":
            fit, reason = "tight", "Couldn't tell whether the models folder is on an SSD, which this model needs"
        return {"fit": fit, "reason": reason}


class Catalog:
    def __init__(self, path: Path | None = None) -> None:
        data = json.loads((path or Path(__file__).with_name("profiles.json")).read_text(encoding="utf-8"))
        self.card_mib: int = data["card_mib"]
        self.profiles = [Profile(p) for p in data["profiles"]]
        self._by_id = {p.id: p for p in self.profiles}

    def get(self, profile_id: str | None) -> Profile | None:
        return self._by_id.get(profile_id or "")

    def require(self, profile_id: str) -> Profile:
        profile = self.get(profile_id)
        if profile is None:
            raise ApiError("not_found", f"No model {profile_id[:60]!r}")
        return profile

    @staticmethod
    def default_mode(m: Mapping[str, Any]) -> str:
        return DESKTOP if (m["held_mib"] or 0) >= DESKTOP_HELD_MIB else FULL_GPU

    def start_mode(self, profile: Profile, m: Mapping[str, Any]) -> str:
        """For a start that doesn't say which mode it wants, as from the tray."""
        mode = self.default_mode(m)
        return mode if profile["modes"][mode]["fit"] != "none" else FULL_GPU

    def fits(self, m: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
        """How each profile fits in the default mode."""
        mode = self.default_mode(m)
        return {p.id: p.fit(m, self.card_mib, mode) for p in self.profiles}

    def recommend(self, m: Mapping[str, Any]) -> dict[str, Any]:
        """The first of PICKS that the machine has room for, else one that fits once other apps are closed."""
        fits, mode = self.fits(m), self.default_mode(m)
        can = [i for i in PICKS if fits[i]["fit"] != "none"]
        free = m["available_gib"] if m["available_gib"] is not None else m["ram_gib"] - 6  # a model is running, and hides it
        pick = next((i for i in can if free >= self.require(i).free_ram_gib(mode)), can[-1] if can else None)
        others = [p.id for p in self.profiles if p.id != pick and fits[p.id]["fit"] != "none"]
        if pick is None:
            why = [fits["qwen38-96k"]["reason"]]
            if m["gpu_ok"] and (m["held_mib"] or 0) > 2100:
                why.append("Close apps that use the GPU, or connect the display to the motherboard's video output")
            return {"profile_id": None, "mode": mode, "env": {}, "fit": "none", "reasons": why, "download_gb": None, "alternatives": others}
        profile = self.require(pick)
        fit = fits[pick]
        reasons = [f"{m['ram_class_gb']} GB RAM"]
        reasons += {"ssd": ["SSD"], "hdd": ["Hard drive"], "network": ["Models folder on the network"]}.get(m["storage"], [])
        if m["held_mib"] is not None:
            held = m["held_mib"]
            reasons.append("Almost all VRAM is free" if held <= 300 else f"{held / 1024:.1f} GB of VRAM is used by other apps")
        if fit["reason"]:
            reasons.append(fit["reason"])
        return {
            "profile_id": pick, "mode": mode, "env": profile.settings(mode), "fit": fit["fit"], "reasons": reasons,
            "download_gb": profile["download_gb"], "alternatives": others,
        }
