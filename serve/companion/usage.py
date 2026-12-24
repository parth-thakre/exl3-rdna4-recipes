"""The usage bar: one small object that says what the model is doing now and did in the last hour."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Iterable, Mapping

import tabby_telemetry

from .models import Models

if TYPE_CHECKING:
    from controller import CompanionState


FAILURES = 3  # in a row, before we say that the model has stopped answering


def failing(newest_first: Iterable[Mapping[str, Any]], since_ms: int | None) -> bool:
    """
    Whether the running model fails every request, as after it ran out of graphics memory. The server still says that it
    is ready then. Requests that the client gave up on or got wrong don't count.
    """
    failures = 0
    for r in newest_first:
        if since_ms is None or r["ts_ms"] < since_ms:  # an earlier model's, which may have ended late
            continue
        if r["error"] == "client disconnected" or 400 <= r["status"] < 500:
            continue
        if not r["error"] and r["status"] < 500:
            return False
        failures += 1
        if failures == FAILURES:
            return True
    return False


def bar_state(active: str, stages: list[str], in_flight: int) -> str:
    if active in ("starting", "stopping"):
        return "loading"
    if active == "failed":
        return "error"
    if active != "ready":
        return "off"
    if "generating" in stages:
        return "generating"
    # Queued, prefill, or accepted by the proxy but not yet reported by TabbyAPI
    return "reading" if stages or in_flight else "idle"


def usage_bar(state: CompanionState, models: Models) -> dict[str, Any]:
    snap = state.usage.snapshot()
    active = models.active()
    profile = models.catalog.get(active["id"])
    with state.lock:
        sample = dict(state.gpu_ring[-1]) if state.gpu_ring else {}
        stuck = active["state"] == "ready" and failing(reversed(state.req_ring), snap["since_ms"])
    crit = state.gpu_reader.read_crits_c()
    sensor = "junction" if sample.get("temp_junction_c") is not None else "edge"
    since = snap["since_ms"]
    return {
        "state": bar_state(active["state"], snap["stages"], state.in_flight), "failing": stuck,
        "speed": {k: snap[k] for k in ("now_tps", "last_tps", "jobs", "prefill_pct")},
        "hour": snap["hour"],
        "server": {
            "on_s": snap["on_s"], "since": tabby_telemetry.epoch_ms_to_iso(since) if since else None,
            **{k: snap[k] for k in ("active_pct", "generating_pct", "observed_pct")},
        },
        "gpu": {
            "vram_used_mib": sample.get("vram_used_mib"), "vram_total_mib": sample.get("vram_total_mib"),
            "temp_c": sample.get(f"temp_{sensor}_c"), "temp_crit_c": crit.get(f"temp_{sensor}_crit_c"),
            "busy_pct": sample.get("busy_pct"), "power_w": sample.get("power_w"),
        },
        "model": {"id": active["id"], "name": profile.name if profile else active["id"]} if active["id"] else None,
    }
