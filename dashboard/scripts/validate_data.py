#!/usr/bin/env python3
"""Validate dashboard/data/recipes.json schema, field types, finite numbers, and commit parity."""
from __future__ import annotations

import json
import math
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DATA_PATH = ROOT / "dashboard" / "data" / "recipes.json"
VERSIONS_PATH = ROOT / "setup" / "versions.sh"

FORBIDDEN_TOKENS = ("TODO", "TBD", "FIXME", "PLACEHOLDER", "LOREM")
SHA40_RE = re.compile(r"^[0-9a-f]{40}$")


def fail(msg: str) -> None:
    print(f"ERROR: {msg}", file=sys.stderr)
    sys.exit(1)


def is_num(val) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool)


def check_num(obj: dict, key: str, path: str, nullable: bool = False) -> None:
    if key not in obj:
        fail(f"{path} missing numeric field {key}")
    val = obj[key]
    if val is None and nullable:
        return
    if not is_num(val):
        fail(f"{path}.{key} must be a number{' or null' if nullable else ''}, got {type(val).__name__}: {val!r}")
    if isinstance(val, float) and (math.isnan(val) or math.isinf(val)):
        fail(f"{path}.{key} is non-finite: {val}")


def walk_strings(obj, path="root"):
    if isinstance(obj, str):
        yield path, obj
    elif isinstance(obj, dict):
        for k, v in obj.items():
            yield from walk_strings(v, f"{path}.{k}")
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from walk_strings(v, f"{path}[{i}]")


def walk_numbers(obj, path="root"):
    if isinstance(obj, bool):
        return
    if isinstance(obj, (int, float)):
        yield path, obj
    elif isinstance(obj, dict):
        for k, v in obj.items():
            yield from walk_numbers(v, f"{path}.{k}")
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from walk_numbers(v, f"{path}[{i}]")


def parse_versions_sh() -> dict[str, str]:
    if not VERSIONS_PATH.exists():
        fail(f"missing versions file: {VERSIONS_PATH}")
    txt = VERSIONS_PATH.read_text()
    out = {}
    for var in ("EXLLAMAV3_COMMIT", "TABBY_COMMIT"):
        m = re.search(rf"^{var}=\$\{{{var}:-([0-9a-f]{{40}})\}}", txt, re.MULTILINE)
        if not m:
            fail(f"could not parse 40-char {var} from {VERSIONS_PATH}")
        out[var] = m.group(1)
    return out


def main() -> None:
    if not DATA_PATH.exists():
        fail(f"missing dataset: {DATA_PATH}")

    data = json.loads(DATA_PATH.read_text())

    # 1. Top-level keys
    for key in ("meta", "hardware", "profiles", "benchmarks", "comparison", "troubleshooting"):
        if key not in data:
            fail(f"missing top-level key: {key}")

    # 2. No placeholder tokens anywhere
    for path, s in walk_strings(data):
        upper = s.upper()
        for tok in FORBIDDEN_TOKENS:
            if tok in upper:
                fail(f"forbidden placeholder token {tok!r} at {path}: {s!r}")

    # 2b. No literal escape sequences that would render as text (e.g. "\\n" shown as backslash-n)
    for path, s in walk_strings(data):
        if "\\n" in s or "\\t" in s:
            fail(f"literal backslash escape at {path}: {s!r}")

    # 3. No NaN / Inf numbers
    for path, num in walk_numbers(data):
        if isinstance(num, float) and (math.isnan(num) or math.isinf(num)):
            fail(f"non-finite number at {path}: {num}")

    # 4. Exact 40-char commit alignment with setup/versions.sh
    versions = parse_versions_sh()
    meta = data["meta"]
    for key, var in (("exllamav3_commit", "EXLLAMAV3_COMMIT"), ("tabby_commit", "TABBY_COMMIT")):
        val = meta.get(key)
        if not isinstance(val, str) or not SHA40_RE.match(val):
            fail(f"meta.{key} must be a full 40-char lowercase hex SHA, got {val!r}")
        if val != versions[var]:
            fail(f"meta.{key}={val!r} does not match setup/versions.sh {var}={versions[var]!r}")
    check_num(meta, "patch_commit_count", "meta")

    # Every model link in the comparison should open a real library entry.
    catalog = json.loads((ROOT / "serve/companion/profiles.json").read_text())["profiles"]
    ids = {p["id"] for p in catalog}
    comparison = data["comparison"]
    if not isinstance(comparison, list) or not comparison:
        fail("expected a nonempty model comparison")
    for i, row in enumerate(comparison):
        if not isinstance(row, dict) or row.get("id") not in ids:
            fail(f"comparison[{i}] has no matching model")
        ids.remove(row["id"])
        for field in ("model", "variant"):
            if not isinstance(row.get(field), str) or not row[field].strip():
                fail(f"comparison[{i}] missing {field}")
        for metric in ("kld", "decode", "prefill"):
            check_num(row, metric, f"comparison[{i}]")
            if row[metric] < 0:
                fail(f"comparison[{i}].{metric} must be nonnegative")

    # 5. Validate profiles + strict numeric field types
    profiles = data["profiles"]
    if not isinstance(profiles, list) or len(profiles) < 5:
        fail(f"expected at least 5 profiles, found {len(profiles) if isinstance(profiles, list) else type(profiles)}")

    seen_ids = set()
    radiance = {p["id"]: p for p in catalog if p.get("backend") == "radiance"}
    req_profile_fields = (
        "id",
        "name",
        "family",
        "model",
        "quant",
        "context_label",
        "context_tokens",
        "max_batch_size",
        "drafter",
        "vram_after_load_mib",
        "vram_peak_mib",
        "min_ram_gb",
        "max_desktop_vram_gb",
        "workloads",
        "disk_gb",
        "metrics",
        "commands",
        "source",
    )
    for i, p in enumerate(profiles):
        ppath = f"profiles[{i}]"
        for f in req_profile_fields:
            if f not in p:
                fail(f"{ppath} ({p.get('id', '?')}) missing field {f}")
        pid = p["id"]
        if pid in seen_ids:
            fail(f"duplicate profile id: {pid}")
        seen_ids.add(pid)
        family = data.get("serving", {}).get("families", {}).get(p["family"], {})
        rad = family.get("backend") == "radiance"
        for nf in ("context_tokens", "max_batch_size", "min_ram_gb", "max_desktop_vram_gb", "disk_gb"):
            check_num(p, nf, ppath)
        for nf in ("vram_after_load_mib", "vram_peak_mib"):
            check_num(p, nf, ppath, nullable=rad)
        check_num(p["metrics"], "code_1x_tps", f"{ppath}.metrics", nullable=True)
        check_num(p["metrics"], "code_max_batch_tps", f"{ppath}.metrics", nullable=True)
        commands = ("install", "container", "host")
        if rad:
            commands = ("container",) if family.get("local_build") else ("install", "container")
        for cmd_key in commands:
            if not isinstance(p["commands"].get(cmd_key), str) or not p["commands"][cmd_key].strip():
                fail(f"{ppath} missing commands.{cmd_key}")
        if rad:
            recipe = radiance.pop(pid, None)
            if not recipe or family.get("served_model") != recipe["served_model"] or any(p.get(k) != recipe[v] for k, v in (
                ("max_seq_len", "context"), ("context_tokens", "context"), ("max_batch_size", "slots"),
                ("disk_gb", "download_gb"), ("min_ram_gb", "min_ram_gb"), ("tools", "tools"), ("vision", "vision"),
                ("vram_peak_mib", "vram_peak_mib")
            )):
                fail(f"{ppath} disagrees with the Radiance companion catalog")
            if p["metrics"]["code_1x_tps"] != recipe["speed_tps"]:
                fail(f"{ppath} coding median disagrees with the Radiance companion catalog")
            metrics = p["metrics"]
            for key in ("code_1x_tps", "cold_prompt_tokens", "cold_prefill_tps"):
                check_num(metrics, key, f"{ppath}.metrics")
            if not 0 < metrics["cold_prompt_tokens"] < p["max_seq_len"] or metrics["cold_prefill_tps"] <= 0:
                fail(f"{ppath} invalid cold prompt measurement")
            model = f"MODEL={recipe['env']['MODEL']}"
            if (set(p["commands"]) != set(commands) or p["commands"]["container"] != f"{model} container/run.sh"
                    or bool(family.get("local_build")) != model.endswith("-wave3")
                    or ("install" in commands and not p["commands"]["install"].endswith(f"| {model} bash"))):
                fail(f"{ppath} invalid Radiance commands")
        if not isinstance(p["source"], str) or not p["source"].strip():
            fail(f"{ppath} missing source citation")

    if radiance:
        fail(f"missing Radiance profiles: {', '.join(radiance)}")
    missing = {"qwen4", "qwen38", "inkling", "glimmer", "glimmer35", "nemochonk"} - {p["family"] for p in profiles}
    if missing:
        fail(f"no profile for container/run.sh MODEL: {', '.join(sorted(missing))}")

    # 6. Validate benchmark sections + row numeric types
    benchmarks = data["benchmarks"]
    bench_schemas: dict[str, dict[str, bool]] = {
        "context_scaling_1m": {
            "tokens_c1024": False,
            "tokens_c2048": False,
            "prefill_c2048_tps": False,
            "prefill_c1024_tps": False,
            "prefill_ba40190_tps": False,
            "code_decode_c1024_tps": False,
            "code_decode_c2048_tps": True,
            "prose_decode_c1024_t07_tps": True,
            "peak_vram_c1024_mib": False,
            "peak_vram_c2048_mib": True,
        },
        "chunk_size_ab": {
            "chunk_1024_tps": False,
            "chunk_2048_tps": False,
            "gain_pct": False,
        },
        "split_desktop_ab": {
            "split": False,
            "gpu_experts": False,
            "cpu_experts": False,
            "server_vram_mib": False,
            "peak_free_card_mib": False,
            "peak_1900_mib_desktop": True,
            "spare_1900_mib": True,
            "code_1x_tps": False,
            "code_4x_tps": False,
            "ram_drop_gb": False,
        },
        "drafter_ab": {
            "code_1x_tps": False,
            "code_max_batch_tps": False,
            "vram_load_mib": False,
        },
        "version_progression": {
            "patch_commits": False,
            "qwen4_code_1x_tps": False,
            "qwen4_code_4x_tps": False,
            "qwen4_prose_t07_tps": False,
            "qwen4_prefill_64k_tps": True,
            "qwen4_prefill_128k_tps": True,
            "qwen4_load_vram_mib": False,
            "qwen38_prefill_30k_tps": True,
            "inkling_prefill_64k_tps": True,
        },
        "radiance_h2h": {
            "exl3_e900f844": False,
            "radiance_iq4r": False,
            "radiance_iq3r": False,
        },
        "gpqa_diamond": {
            "score_pct": False,
            "correct": False,
            "total": False,
            "hit_cap": True,
            "median_time_s": True,
        },
    }
    for bkey, num_fields in bench_schemas.items():
        if bkey not in benchmarks:
            fail(f"benchmarks missing required dataset: {bkey}")
        section = benchmarks[bkey]
        if not isinstance(section.get("source"), str) or not section["source"].strip():
            fail(f"benchmarks.{bkey} missing source citation")
        rows = section.get("rows")
        if not isinstance(rows, list) or not rows:
            fail(f"benchmarks.{bkey} has no rows")
        for ri, row in enumerate(rows):
            for nf, nullable in num_fields.items():
                check_num(row, nf, f"benchmarks.{bkey}.rows[{ri}]", nullable=nullable)

    # 7. Validate troubleshooting entries
    ts = data["troubleshooting"]
    if not isinstance(ts.get("checks"), list) or len(ts["checks"]) < 6:
        fail("troubleshooting.checks must contain at least 6 diagnostic checks")
    for chk in ts["checks"]:
        for f in ("id", "title", "category", "severity", "symptom", "cause", "fix", "command"):
            if not isinstance(chk.get(f), str) or not chk[f].strip():
                fail(f"troubleshooting check {chk.get('id', '?')} missing {f}")
    group_ids = [g.get("id") for g in ts.get("groups", [])]
    if not group_ids or not all(isinstance(g, str) and g for g in group_ids):
        fail("troubleshooting.groups must list symptom groups with ids")
    for chk in ts["checks"]:
        gs = chk.get("groups")
        if not isinstance(gs, list) or not gs or any(g not in group_ids for g in gs):
            fail(f"troubleshooting check {chk.get('id', '?')} must name groups from troubleshooting.groups")
    for g in group_ids:
        if not any(g in chk["groups"] for chk in ts["checks"]):
            fail(f"troubleshooting group {g!r} has no checks")

    # 8. Serving facts used by the Live Monitor and Harness Setup tabs must match serve/config*.yml
    serving = data.get("serving")
    if not isinstance(serving, dict):
        fail("missing top-level key: serving")
    if serving.get("api_base_default") != meta.get("endpoint_default"):
        fail("serving.api_base_default must equal meta.endpoint_default")
    fams = serving.get("families")
    if not isinstance(fams, dict) or not fams:
        fail("serving.families must be a non-empty object")
    for fam in sorted({p["family"] for p in profiles}):
        if fam not in fams:
            fail(f"serving.families missing profile family {fam!r}")
    for fam, f in fams.items():
        fpath = f"serving.families.{fam}"
        for key in ("served_model", "draft_model", "config", "tool_format", "source"):
            if not isinstance(f.get(key), str) or not f[key].strip():
                fail(f"{fpath} missing {key}")
        efforts = f.get("reasoning_efforts")
        if not isinstance(efforts, list) or not all(isinstance(e, str) and e for e in efforts):
            fail(f"{fpath}.reasoning_efforts must be a list of strings")
        sugg = f.get("reasoning_effort_suggested")
        if sugg is not None and sugg not in efforts:
            fail(f"{fpath}.reasoning_effort_suggested {sugg!r} is not in reasoning_efforts")
        cfg = ROOT / f["config"]
        if not cfg.exists():
            fail(f"{fpath}.config {f['config']} does not exist")
        txt = cfg.read_text()
        if f.get("backend") == "radiance":
            if not f.get("requirements") or "    aliases: [exl3-local, x]" not in txt.splitlines():
                fail(f"{fpath} missing hardware notes or Radiance aliases")
            if not re.search(rf"^  {re.escape(f['served_model'])}:$", txt, re.MULTILINE):
                fail(f"{fpath}.served_model does not match {cfg}")
            for p in profiles:
                if p["family"] != fam:
                    continue
                if p["vision"] != ("    vision-tower-placement: disk" in txt.splitlines()):
                    fail(f"{p['id']}.vision does not match {cfg}")
                for key, field in (("max-model-len", "max_seq_len"), ("max-num-seqs", "max_batch_size"),
                                   ("max-num-batched-tokens", "chunk_size"), ("kv-cache-dtype", "kv_cache")):
                    if f"    {key}: {p[field]}" not in txt.splitlines():
                        fail(f"{p['id']}.{field} does not match {cfg}")
            continue
        m = re.search(r"^  prompt_template: (\S+)\s*$", txt, re.MULTILINE)
        if (m.group(1) if m else None) != f.get("prompt_template"):
            fail(f"{fpath}.prompt_template={f.get('prompt_template')!r} does not match {f['config']} ({m.group(1) if m else None!r})")
        # Another quant of the same config (Muse-Glimmer 3.5 bpw): its launcher swaps model_name, so check it there
        launcher = f.get("launcher")
        if launcher is not None:
            lpath = ROOT / launcher
            if not lpath.exists() or f"quant_model={f['served_model']} " not in lpath.read_text():
                fail(f"{fpath}.served_model={f['served_model']!r} is not a quant_model in {launcher}")
        m = re.search(r"^  draft_mode: (\S+)\s*$", txt, re.MULTILINE)
        if (m.group(1) if m else None) != f.get("draft_mode", "model"):
            fail(f"{fpath}.draft_mode={f.get('draft_mode', 'model')!r} does not match {f['config']}")
        for opt, val in (f.get("draft_options") or {}).items():
            m = re.search(rf"^  {re.escape(opt)}: (\S+)\s*$", txt, re.MULTILINE)
            if not m or m.group(1) != json.dumps(val):
                fail(f"{fpath}.draft_options.{opt}={val!r} does not match {f['config']}")
        for key, yml in (("served_model", "model_name"), ("draft_model", "draft_model_name"), ("tool_format", "tool_format")):
            if key == "served_model" and launcher is not None:
                continue
            m = re.search(rf"^  {yml}: (\S+)\s*$", txt, re.MULTILINE)
            if not m or m.group(1) != f[key]:
                fail(f"{fpath}.{key}={f[key]!r} does not match {yml} in {f['config']} ({m.group(1) if m else 'missing'!r})")

    print(
        f"OK: {DATA_PATH.relative_to(ROOT)} validated "
        f"({len(profiles)} profiles, {len(benchmarks)} benchmark tables, "
        f"{len(ts['checks'])} troubleshooting checks, {len(fams)} served models; "
        f"exl3={meta['exllamav3_commit'][:8]}, tabby={meta['tabby_commit'][:7]})"
    )


if __name__ == "__main__":
    main()
