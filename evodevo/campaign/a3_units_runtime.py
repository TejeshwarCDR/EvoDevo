"""F6 run-time side of Amendment 3.1 work units (``design.format_version`` 2 only).

- **Screens.** A screen unit (``S-Carrier``) runs the registered E3 screen
  (3.0 section 3 E3, unchanged) on the campaign's own worker pool: six proxy
  learning curves to 2M steps, the D6 budget, four noise repeats at it (D16 K)
  and twelve random valid bodies at it (CEILING). A primary that fails a gate
  is followed by its fallback. The decisions file is written under
  ``screens/<id>/`` and locked: its sha256 goes into ``screen_lock.json`` with
  the resolved plan hash, and a resume refuses a changed file.
- **Automatic derive.** The pending phases of the screened slot are resolved
  with ``a3_alloc.resolve`` (the derive's own function) and the scheduler
  continues with the resolved plan.
- **Projections.** The block start rule uses the machine's measured throughput
  at the moment a block would start: the local bench cell or at least six
  comparable completed trainings from the campaign journal.
- **Capacity (Amendment 3.2 d).** E3's evaluations per run and CPU-time limit come from
  ``capacity_lock.json``, written once by ``amend3 capacity``; :func:`restore` applies it, and a plan
  that needs one does not start without it.
- **Release.** ``amend3 release`` asks the scheduler, through
  ``released_units.json``, to stop a unit at its next generation boundary;
  the scheduler acknowledges in ``release_receipts.json``.

Surrogate mode (tests, ``--mode surrogate``) measures nothing: it writes
synthetic screen rows (``surrogate_rows``) that the same registered rules then
judge. Their decisions file is labelled SURROGATE and cannot feed a production
derive.
"""
from __future__ import annotations

import datetime as dt
import json
import math
import os
import statistics
import time
from collections import deque
from pathlib import Path

from evodevo.platform import files as platform_files

from . import measure

LOCK = "screen_lock.json"
CAPACITY_LOCK = "capacity_lock.json"
CAPACITY_FORMAT = "evodevo-a3-capacity-lock-v1"
CHAMPION_KINDS = ("reevaluation", "robustness")  # unit kinds that train a finished run's champion again
RELEASES = "released_units.json"
RECEIPTS = "release_receipts.json"
SCREEN_DIR = "screens"
DECISIONS = "A3_SCREEN_DECISIONS.json"
SCREEN_FORMAT = "evodevo-a3-screen-decisions-v1"
MEASUREMENTS = ("curves.jsonl", "noise.jsonl", "random.jsonl")
# Test hook: {task: "pass" | "floor" | "ceiling"} for surrogate screens (default "pass").
SURROGATE_OUTCOMES: dict = {}


class ScreenLockError(RuntimeError):
    """A locked screen decision file changed, so the resolved plan would change."""


def design_of(plan) -> dict:
    return ((plan.amendment3 or {}).get("design") or {}) if plan is not None else {}


def is_v2(plan) -> bool:
    return design_of(plan).get("format_version") == 2


def _read_json(path, default=None):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _write_json(path, value):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    platform_files.atomic_write_text(path, json.dumps(value, indent=2, sort_keys=True) + "\n")


# --- lock and restore ----------------------------------------------------------------------------------

def screen_dir(root, screen_id) -> Path:
    return Path(root) / SCREEN_DIR / screen_id


def locked_records(root) -> dict:
    """{screen id: decisions record} of every locked screen, each checked against its recorded hash."""
    from evodevo.platform.hashing import file_sha256
    lock = _read_json(Path(root) / LOCK, {}) or {}
    records = {}
    for screen_id, entry in sorted((lock.get("screens") or {}).items()):
        path = Path(root) / entry["path"]
        if not path.is_file():
            raise ScreenLockError(f"{screen_id}: locked decisions {path} are missing; resume refused")
        if file_sha256(path) != entry["sha256"]:
            raise ScreenLockError(f"{screen_id}: decisions {path} changed after they were locked "
                                  f"(sha256 {entry['sha256']}); resume refused")
        records[screen_id] = json.loads(path.read_text(encoding="utf-8"))
    return records


def resolved_plan(plan, records):
    from evodevo.extension import a3_alloc
    spec = {k: v for k, v in plan.amendment3.items() if k in ("cache_enabled", "stop_dispatch_at",
                                                              "block_start_rule", "design")}
    return a3_alloc.plan_of(a3_alloc.resolve(spec, records))


def capacity_plan(plan, evaluations, timeout_s):
    """``plan`` with its "from capacity" phases made concrete (a3_alloc.resolve_capacity)."""
    from evodevo.extension import a3_alloc
    spec = {k: v for k, v in plan.amendment3.items() if k in ("cache_enabled", "stop_dispatch_at",
                                                              "block_start_rule", "design")}
    return a3_alloc.plan_of(a3_alloc.resolve_capacity(spec, evaluations, timeout_s))


def _restore_capacity(plan, root):
    rule = design_of(plan)["capacity"]
    machine = design_of(plan).get("machine")
    path = Path(root) / CAPACITY_LOCK
    if not path.is_file():
        raise ScreenLockError(f"E3's evaluations per run are not locked (no {CAPACITY_LOCK}): run "
                              f"python -m evodevo.extension amend3 capacity --machine {machine} on this machine first")
    value = _read_json(path, {}) or {}
    if value.get("format") != CAPACITY_FORMAT or value.get("config_hash") != plan.config_hash:
        raise ScreenLockError(f"{path} belongs to a different campaign config; start refused")
    count = value.get("evaluations")
    if not isinstance(count, int) or count % rule["step"] or not rule["floor"] <= count <= rule["maximum"]:
        raise ScreenLockError(f"{path}: {count!r} evaluations break the capacity rule; start refused")
    resolved = capacity_plan(plan, count, value["timeout_s"])
    if value.get("resolved_plan_hash") != resolved.config_hash:
        raise ScreenLockError(f"{path}: the plan it resolves differs from the one recorded "
                              f"({value.get('resolved_plan_hash')}); start refused")
    return resolved


def restore(plan, root):
    """The plan with its locked capacity and every locked screen applied; ``plan`` itself when it has neither."""
    if is_v2(plan) and design_of(plan).get("capacity"):
        return _restore_capacity(plan, root)
    if is_v2(plan) and design_of(plan).get("post_run_source"):
        from . import post_run  # Amendment 3.3 (b): CPU-time limits from champions.lock.json
        return post_run.restore(plan, root)
    if not is_v2(plan) or not design_of(plan).get("screens"):
        return plan
    records = locked_records(root)
    if not records:
        return plan
    lock = _read_json(Path(root) / LOCK, {})
    resolved = resolved_plan(plan, records)
    if lock.get("config_hash") != plan.config_hash:
        raise ScreenLockError("screen lock belongs to a different campaign config; resume refused")
    if lock.get("resolved_plan_hash") != resolved.config_hash:
        raise ScreenLockError("the plan resolved from the locked screen decisions differs from the one recorded "
                              f"({lock.get('resolved_plan_hash')}); resume refused")
    return resolved


def lock(root, plan, screen_id, path, resolved) -> dict:
    from evodevo.platform.hashing import file_sha256
    target = Path(root) / LOCK
    current = _read_json(target, {}) or {}
    screens = dict(current.get("screens") or {})
    screens[screen_id] = {"path": Path(path).relative_to(root).as_posix(), "sha256": file_sha256(path),
                          "locked_at": time.time()}
    value = {"format": "evodevo-a3-screen-lock-v1", "config_hash": plan.config_hash, "screens": screens,
             "resolved_plan_hash": resolved.config_hash,
             "resolved_lock_hash": resolved.amendment3["design"]["lock_hash"]}
    _write_json(target, value)
    return value


# --- releases -------------------------------------------------------------------------------------------

def release_requests(root) -> dict:
    return ((_read_json(Path(root) / RELEASES, {}) or {}).get("units") or {})


def request_release(root, units: dict, reason: str, now=None) -> dict:
    """units: {unit id: run key or None}; appended to released_units.json."""
    path = Path(root) / RELEASES
    current = _read_json(path, {}) or {}
    entries = dict(current.get("units") or {})
    for unit_id, run_key in units.items():
        entries.setdefault(unit_id, {"run_key": run_key, "requested_at": now or time.time(), "reason": reason})
    _write_json(path, {"format": "evodevo-a3-release-requests-v1", "units": entries})
    return entries


def receipts(root) -> dict:
    return ((_read_json(Path(root) / RECEIPTS, {}) or {}).get("units") or {})


def write_receipt(root, unit_id, **fields) -> dict:
    path = Path(root) / RECEIPTS
    current = _read_json(path, {}) or {}
    entries = dict(current.get("units") or {})
    entries[unit_id] = {**fields, "at": fields.get("at", time.time())}
    _write_json(path, {"format": "evodevo-a3-release-receipts-v1", "units": entries})
    return entries[unit_id]


def unit_of_run(plan, run_key) -> str | None:
    design = design_of(plan)
    for unit_id, entry in (design.get("units") or {}).items():
        if entry.get("kind") != "run":
            continue
        phase = next((p for p in plan.phases if p.key == entry["key"]), None)
        if phase is None:
            continue
        for run in phase.runs:
            if run.arm == entry["arm"] and run.seed == entry["seed"] and run.run_key == run_key:
                return unit_id
    return None


def released_run_keys(plan, root) -> set:
    requested = release_requests(root)
    out = set()
    for unit_id in requested:
        entry = (design_of(plan).get("units") or {}).get(unit_id)
        if not entry or entry.get("kind") != "run":
            continue
        phase = next((p for p in plan.phases if p.key == entry["key"]), None)
        for run in (phase.runs if phase else ()):
            if run.arm == entry["arm"] and run.seed == entry["seed"]:
                out.add(run.run_key)
    return out


def released_champions(plan, root, requests=None) -> set:
    """(arm, seed, stage key) of re-evaluation and robustness units released before their stage."""
    out = set()
    units = design_of(plan).get("units") or {}
    for unit_id in (release_requests(root) if requests is None else requests):
        entry = units.get(unit_id)
        if entry and entry.get("kind") in CHAMPION_KINDS:
            out.add((entry["arm"], entry["seed"], entry["key"]))
    return out


def later_cutoff_pending(manifest: dict, now: float) -> bool:
    """F8b (S12): does a DRAINED v2 campaign still hold a unit whose own cutoff is later than ``now``?

    The lab drains at the 12-18 cutoff and may still start E4 (12-19). Standard library only (ctl uses it)."""
    plan = manifest.get("unresolved_plan") or manifest.get("plan") or {}
    design = (plan.get("amendment3") or {}).get("design") or {}
    if design.get("format_version") != 2:
        return False
    from . import amend3
    phase_status = manifest.get("phase_status") or {}
    for key, text in (design.get("unit_cutoffs") or {}).items():
        if phase_status.get(key, {}).get("status") in ("complete", "skipped", "released"):
            continue
        try:
            if amend3.parse_instant(text).timestamp() > now:
                return True
        except (TypeError, ValueError):
            continue
    return False


# --- projections ----------------------------------------------------------------------------------------

def _journal_throughput(scheduler, task, grid):
    """Median and SD of local completed PPO training seconds per million steps."""
    budgets, imported = {}, {}
    for phase in scheduler.plan.phases:
        if phase.task != task:
            continue
        for run in phase.runs:
            if (run.config.get("grid_size") or 5) != grid:
                continue
            budgets[run.run_key] = phase.ppo_timesteps
            move = _read_json(Path(scheduler.root) / "runs" / run.run_key / "moved.json", {})
            if move and len(move["segments"]) >= 2:
                # Export copies rows below the sender's checkpoint evaluation count.
                imported[run.run_key] = move["segments"][-2]["evaluations_used"]
    samples = []
    for (run_key, eval_index, _k), row in scheduler.journal.indexed().items():
        if run_key not in budgets or eval_index < imported.get(run_key, 0):
            continue
        result = row["result"]
        elapsed = result.get("wall_clock_s")
        if result.get("completed") and isinstance(elapsed, (int, float)) and math.isfinite(elapsed) and elapsed > 0:
            samples.append(elapsed * 1e6 / budgets[run_key])
    if len(samples) < 6:
        return None
    return {"mean": statistics.median(samples), "sd": statistics.stdev(samples), "samples": len(samples)}


def projection_skip(scheduler, unit, key, now):
    """The measured-throughput rule returns a start, skip, missing, or inapplicable decision."""
    from .plan import PhasePlan
    from evodevo.extension.a3_derive import _band
    design = design_of(scheduler.plan)
    # Amendment 3.2 (c): a tiered unit starts by its tier's date; its unit_cutoffs entry is the dispatch stop.
    cutoff_text = ((design.get("unit_start_by") or {}).get(key) or (design.get("unit_cutoffs") or {}).get(key)
                   or scheduler.plan.amendment3.get("stop_dispatch_at"))
    if cutoff_text is None or scheduler.plan.amendment3.get("block_start_rule") is None:
        return None, None
    from . import amend3
    cutoff = amend3.parse_instant(cutoff_text).timestamp()
    throughput = scheduler.throughput or {}
    released = released_run_keys(scheduler.plan, scheduler.root)
    measured = None
    if isinstance(unit, PhasePlan):
        runs = [r for r in unit.runs if r.run_key not in released]
        if not runs:
            return None, None
        grid = runs[0].config.get("grid_size") or 5
        count = sum(int(r.config["eval_budget"]) for r in runs) * int(unit.ppo_seeds)
        budget, task = int(unit.ppo_timesteps), unit.task
    elif any("source_campaign" in s for s in unit.sources):
        # Amendment 3.3 (b): champions of another campaign, as locked; measured on that campaign's journal.
        from . import post_run
        skipped = released_champions(scheduler.plan, scheduler.root)
        locked = post_run.locked_champions(scheduler.root)
        champions = [(arm, int(seed)) for s in unit.sources for arm in s["arms"] for seed in s["seeds"]
                     if (arm, int(seed), key) not in skipped and (locked.get((arm, int(seed))) or {}).get("trained", True)]
        if not champions:
            return None, None
        grid = unit.sources[0].get("grid") or 5
        count = int(unit.n) * len(champions)
        budget, task = int(unit.budget), unit.task
        measured = post_run.source_throughput(post_run.source_of(scheduler.plan))
    else:
        phases = {p.key: p for p in scheduler.plan.phases}
        skipped = released_champions(scheduler.plan, scheduler.root)
        champions = [(r.arm, r.seed) for s in unit.sources for r in phases[s["phase"]].runs
                     if r.run_key not in released and (r.arm, r.seed, key) not in skipped]
        if not champions:
            return None, None
        grid = phases[unit.sources[0]["phase"]].runs[0].config.get("grid_size") or 5
        count = int(unit.n) * len(champions)
        budget, task = int(unit.budget), unit.task
    bench = throughput.get("seconds_per_million_steps", {}).get(f"{task}|{grid}")
    measured = measured or _journal_throughput(scheduler, task, grid)
    cell, source = start_gate_cell(measured, throughput, task, grid)
    if cell is None:
        return "missing", {"block": key, "rule": "p95_finish_before_cutoff", "task": task, "grid": grid,
                           "problem": f"campaign.local.yaml has no measured throughput for {task}|{grid}"}
    seconds = float(cell["mean"]) * budget / 1e6
    sd = float(cell.get("sd", 0.0)) * budget / 1e6
    if throughput.get("effective_workers"):
        workers, workers_source = float(throughput["effective_workers"]), "throughput.effective_workers"
    else:
        # F8b (S6): the workers the governor actually lets run (day/night counts, rest breaks), not the
        # pool size: a laptop runs 2 workers for 14 h a day by default.
        workers, workers_source = governed_workers(scheduler, now, cutoff)
    utilization = float(throughput.get("utilization", 1.0))
    band = _band(count, seconds, sd, max(1, workers), utilization * min(1, workers),
                 float(throughput.get("relative_error", 0.1)))
    projected = now + band["p95"] * 3600.0
    details = {"block": key, "rule": "p95_finish_before_cutoff", "p95_h": band["p95"],
               "trainings_upper_bound": count, "seconds_per_training": seconds, "workers": workers,
               "workers_source": workers_source, "projected_at": amend3._iso(now),
               "available_worker_hours": workers * max(0, cutoff - now) / 3600,
               "projected_p95_finish": amend3._iso(projected), "cutoff": cutoff_text,
               "throughput_source": source,
               "throughput_sha256": getattr(scheduler, "throughput_hash", None) or throughput_sha256(throughput)}
    if measured:
        details["throughput_samples"] = measured["samples"]
    if bench and any(p["id"] == key and p.get("from_screen") for p in design.get("phases", ())):
        from evodevo.extension.a3_headroom import cpu_headroom
        cpu_s, ratio = cpu_headroom(bench, budget, unit.timeout_s)
        if ratio is not None:
            details["cpu_headroom"] = {"cpu_s": cpu_s, "cpu_limit_s": unit.timeout_s, "ratio": ratio}
    return ("skip", details) if projected > cutoff else ("start", details)


def start_gate_cell(measured, throughput, task, grid) -> tuple:
    """(cell, source) of the start gate, in this order (OPS): this campaign's journal (at least 6 samples)
    -> "measured"; the imported journal of campaign.local.yaml -> "journal"; its bench x
    measure.BENCH_REAL_FACTOR -> "bench x 1.45". (None, None) without any."""
    if measured:
        return measured, "measured"
    cell, source = measure.prior_cell(throughput, task, grid)
    return cell, None if cell is None else "journal" if source == "prior: imported journal" \
        else source.removeprefix("prior: ")


def throughput_sha256(throughput) -> str:
    """sha256 of the ``throughput:`` block that a projection used (F8b S6: auditable, it is not hash-locked)."""
    import hashlib
    return hashlib.sha256(json.dumps(throughput, sort_keys=True, default=str).encode("utf-8")).hexdigest()


def governed_workers(scheduler, start=None, end=None) -> tuple:
    """Effective workers in the interval to cutoff, or over a full day when no interval is supplied.

    Day hours run ``workers_day``, the rest ``workers_night`` (each capped by the pool), and rest breaks
    take ``rest_minutes`` of every ``rest_every_minutes + rest_minutes``. Heat, battery and RAM limits are
    not predictable and are left to ``throughput.utilization``. Without a governor: the pool size."""
    pool = int(scheduler.affinity_plan.n_workers)
    governor = getattr(scheduler, "governor", None)
    if governor is None:
        return float(pool), "pool size (no governor)"
    from .governor import _minutes
    s = governor.settings
    start_min, end_min = _minutes(s["day_start"]), _minutes(s["day_end"])
    day_share = ((end_min - start_min) % 1440 or 1440) / 1440
    if start is not None and end > start and start_min != end_min:
        zone = governor.zone
        date = dt.datetime.fromtimestamp(start, zone).date() - dt.timedelta(days=1)
        last = dt.datetime.fromtimestamp(end, zone).date()
        daylight = 0.0
        while date <= last:
            midnight = dt.datetime.combine(date, dt.time(), tzinfo=zone)
            left = (midnight + dt.timedelta(minutes=start_min)).timestamp()
            right = (midnight + dt.timedelta(minutes=end_min + (1440 if start_min > end_min else 0))).timestamp()
            daylight += max(0.0, min(end, right) - max(start, left))
            date += dt.timedelta(days=1)
        day_share = daylight / (end - start)
    day, night = min(int(s["workers_day"]), pool), min(int(governor.night_workers), pool)
    average = day * day_share + night * (1 - day_share)
    every, rest = float(s.get("rest_every_minutes") or 0), float(s.get("rest_minutes") or 0)
    if every > 0 and rest > 0:
        average *= every / (every + rest)
    return average, (f"governor: {day} day / {night} night workers ({s['day_start']}-{s['day_end']}), "
                               f"rest {rest:g} of every {every + rest:g} min")


# --- screens --------------------------------------------------------------------------------------------

def _complete(row) -> bool:
    return bool(row.get("completed")) and row.get("fitness") is not None and math.isfinite(row["fitness"])


def _rows(path):
    from evodevo.extension import preflight
    return preflight._rows(Path(path))


def _append(path, row):
    from evodevo.extension import preflight
    preflight._append(Path(path), row)


def surrogate_rows(task, items, stage, outcomes=None):
    """Deterministic synthetic measurements, judged by the real rules (surrogate mode and F7
    rehearsal plans only; ``outcomes`` is a rehearsal plan's ``screen_outcomes``)."""
    outcome = (SURROGATE_OUTCOMES if outcomes is None else outcomes).get(task, "pass")
    finals = (-1,) * 6 if outcome == "floor" else (10, 8, 6, 4, 2, 1)
    rows = []
    for index, (key, meta, spec) in enumerate(items):
        if stage == "curves":
            final = finals[index % 6]
            curve = [[t, final * min(t / 500_000, 1)] for t in range(100_000, 2_000_001, 100_000)]
            rows.append({"key": key, **meta, "seed": spec["seed"], "timesteps": spec["timesteps"],
                         "fitness": final, "completed": True, "reason": None, "curve": curve,
                         "wall_clock_s": 1.0, "worker_slot": None, "worker_pid": None, "cpu_ids": []})
        elif stage == "noise":
            rows.append({"key": key, **meta, "seed": spec["seed"], "timesteps": spec["timesteps"],
                         "fitness": finals[int(meta["body"][1:]) % 6] if meta["body"][1:].isdigit() else finals[0],
                         "completed": True, "reason": None, "curve": None, "wall_clock_s": 1.0 + 0.1 * (index % 3),
                         "worker_slot": None, "worker_pid": None, "cpu_ids": []})
        else:
            rows.append({"key": key, **meta, "seed": spec["seed"], "timesteps": spec["timesteps"],
                         "fitness": 9.0 if outcome == "ceiling" else 0.5, "completed": True, "reason": None,
                         "curve": None, "wall_clock_s": 1.0, "worker_slot": None, "worker_pid": None, "cpu_ids": []})
    return rows


def _surrogate_bodies(out):
    bodies = {f"b{i}": {"body": [[1] * 5 for _ in range(5)]} for i in range(6)}
    value = {"bodies": bodies, "surrogate": True}
    _write_json(out / "bodies.json", value)
    random_bodies = {f"r{i}": {"arm": arm, "body": [[1] * 5 for _ in range(5)]}
                     for i, arm in enumerate(["rule_based"] * 4 + ["nca"] * 4 + ["direct_v"] * 4)}
    _write_json(out / "random_bodies.json", random_bodies)
    return value, random_bodies


def training_seconds(noise) -> dict:
    """Mean and sd of the screen's noise trainings at the chosen budget (the E3 timeout's input).

    F8b (S1): CPU seconds when every complete row has them. Wall-clock seconds include time the
    worker was frozen (owner freeze, governor, sleep), so pausing a screen would change the derived
    timeout and the resolved plan hash; CPU seconds do not."""
    rows = [r for r in noise if _complete(r)]
    cpu = [r.get("cpu_s") for r in rows]
    if rows and all(isinstance(v, (int, float)) and v > 0 for v in cpu):
        seconds, source = [float(v) for v in cpu], "CPU seconds of the noise trainings at the chosen budget on this machine"
    else:
        seconds = [r["wall_clock_s"] for r in rows if r.get("wall_clock_s")]
        source = ("wall-clock seconds of the noise trainings at the chosen budget on this machine "
                  "(no CPU seconds recorded: an upper bound)")
    return {"n": len(seconds), "mean": statistics.fmean(seconds) if seconds else None,
            "sd": statistics.stdev(seconds) if len(seconds) > 1 else 0.0, "source": source}


class ScreenRunner:
    """One screen unit inside a running scheduler."""

    def __init__(self, scheduler, screen, pool):
        self.s, self.screen, self.pool = scheduler, screen, pool
        self.out = screen_dir(scheduler.root, screen.key)
        # F7: a REHEARSAL plan (design.rehearsal) screens synthetic measurements under its own
        # outcomes with the registered rules, on a real pool; nothing else changes for other plans.
        self.rehearsal = design_of(scheduler.plan).get("rehearsal")
        self.surrogate = pool is None or self.rehearsal is not None

    # Items are (key, meta, spec) where spec holds the PPO task parameters.
    def _items(self, task, kind, bodies, budget=None):
        from evodevo.extension import spec as ext_spec
        from evodevo.evaluation.ppo_runner import ppo_seed
        if kind == "curves":
            return [(f"curve|{task}|{label}", {"task": task, "body": label},
                     {"task": task, "body": b["body"], "seed": ext_spec.CURVE_SEED, "timesteps": 2_000_000,
                      "interval": 100_000}) for label, b in bodies.items()]
        if kind == "noise":
            return [(f"noise|{task}|{label}|{rep}", {"task": task, "body": label, "rep": rep},
                     {"task": task, "body": b["body"], "seed": ppo_seed(ext_spec.NOISE_SEED_BASE, rep),
                      "timesteps": budget, "interval": None})
                    for rep in range(4) for label, b in bodies.items()]
        return [(f"random|{task}|{label}|{budget}", {"task": task, "body": label, "arm": b["arm"]},
                 {"task": task, "body": b["body"], "seed": 20261127, "timesteps": budget, "interval": None})
                for label, b in bodies.items()]

    def _measure(self, items, name, kind):
        """Rows for every item (resumable, failures retried once); None when stopped."""
        path = self.out / name
        for _attempt in range(2):
            previous = {r["key"]: r for r in _rows(path)}
            todo = [(key, meta, spec) for key, meta, spec in items
                    if not (key in previous and _complete(previous[key])
                            and previous[key].get("timesteps") == spec["timesteps"]
                            and previous[key].get("seed") == spec["seed"])]
            if not todo:
                break
            if self.surrogate:
                if not self.s._gate(0) or self.s._cutoff_reached() or self.s.stop_requested:
                    return None
                outcomes = None if self.rehearsal is None else self.rehearsal.get("screen_outcomes", {})
                for row in surrogate_rows(items[0][2]["task"], todo, kind, outcomes):
                    _append(path, row)
                    self.s._event("training_finished")
                continue
            if self._dispatch(todo, path) is None:
                return None
        latest = {r["key"]: r for r in _rows(path)}
        return [latest[key] for key, _meta, _spec in items if key in latest]

    def _dispatch(self, todo, path):
        from evodevo.extension import preflight, spec as ext_spec
        s = self.s
        pending, inflight, meta = deque(todo), 0, {key: m for key, m, _ in todo}
        limit = s.affinity_plan.n_workers + s.prefetch
        while pending or inflight:
            while (pending and inflight < limit and not s.stop_requested and not s._cutoff_reached()
                   and s._gate(inflight)):
                key, _m, spec = pending.popleft()
                task = preflight._ppo_task(key, spec["task"], spec["body"], spec["seed"], spec["timesteps"],
                                           spec["interval"])
                self.pool.submit_ppo_task(task, timeout_s=ext_spec.CURVE_TIMEOUT_S)
                inflight += 1
                s._dispatch_status(inflight, len(pending), self.screen.key)  # OPS: counts the one just sent
            if inflight == 0:
                if s.stop_requested or s._owner_halt() or s._cutoff_reached():
                    return None
                time.sleep(1.0)  # frozen: wait for the thaw
                continue
            completed = self.pool.next_ppo_result(should_stop=lambda: s.stop_requested, grace_s=s.grace_s,
                                                  **s._abort_kwargs())
            if completed is None:
                return None
            inflight -= 1
            task, result = completed
            if s._stop_on_cpu_timeout(task, result):
                self.pool.abort_ppo()
                return None
            _append(path, {"key": task.run_key, **meta[task.run_key], "seed": task.seed,
                           "timesteps": task.timesteps, "fitness": result.fitness, "completed": result.completed,
                           "reason": result.reason, "curve": result.curve, "wall_clock_s": result.wall_clock_s,
                           "worker_slot": result.worker_slot, "worker_pid": result.worker_pid,
                           "cpu_ids": result.cpu_ids,
                           # F8b (S1): CPU seconds (A3 pools); the E3 timeout is derived from these.
                           "cpu_s": getattr(result, "cpu_seconds", None),
                           # OPS: when it ran and its CPU-time limit (utilization, ETA, throughput).
                           "started_at": result.started_at, "finished_at": result.finished_at,
                           "cpu_limit_s": getattr(result, "cpu_limit_s", None) or ext_spec.CURVE_TIMEOUT_S})
            s._dispatch_status(inflight, len(pending), self.screen.key)
            s._event("training_finished", result.wall_clock_s)
        return True

    def _bodies(self):
        self.out.mkdir(parents=True, exist_ok=True)
        if self.surrogate:
            existing = _read_json(self.out / "bodies.json")
            if existing is not None:
                return existing["bodies"], _read_json(self.out / "random_bodies.json")
            bodies, random_bodies = _surrogate_bodies(self.out)
            return bodies["bodies"], random_bodies
        from evodevo.extension import a3_measure
        bodies = a3_measure.fixed_proxies(self.out)
        random_path = self.out / "random_bodies.json"
        if not random_path.exists():
            _write_json(random_path, a3_measure.random_screen_bodies())
        return bodies["bodies"], _read_json(random_path)

    def run(self):
        """("decided", record, path) | ("stopped", None, None) | ("incomplete", task, None)."""
        from evodevo.extension import a3_measure, rules
        bodies, random_bodies = self._bodies()
        measured, selected = {}, {}
        for task in (self.screen.primary, self.screen.fallback):
            curves = self._measure(self._items(task, "curves", bodies), "curves.jsonl", "curves")
            if curves is None:
                return "stopped", None, None
            budget = rules.decide_budget(task, {r["body"]: r["curve"] for r in curves if _complete(r)}).ppo_timesteps
            noise = self._measure(self._items(task, "noise", bodies, budget), "noise.jsonl", "noise")
            if noise is None:
                return "stopped", None, None
            random = self._measure(self._items(task, "random", random_bodies, budget), "random.jsonl", "random")
            if random is None:
                return "stopped", None, None
            decision = a3_measure.screen_decision(task, curves, noise, random)
            decision["training_seconds"] = training_seconds(noise)
            measured[task] = decision
            if not decision["measurements_complete"]:
                return "incomplete", task, None
            if decision["passed"]:
                selected[self.screen.primary] = task
                break
        record = self._record(measured, selected)
        path = self.out / DECISIONS
        _write_json(path, record)
        return "decided", record, path

    def _record(self, measured, selected):
        from evodevo.extension.a3_measure import input_provenance, measurement_sources
        from evodevo.extension.replay_check import machine_info
        design = design_of(self.s.plan)
        record = {"format": SCREEN_FORMAT, "status": "FINAL",
                  "label": ("REHEARSAL" if self.rehearsal is not None else "SURROGATE") if self.surrogate
                  else "PRODUCTION",
                  "screen_id": self.screen.key, "slot": self.screen.slot, "primary": self.screen.primary,
                  "fallback": self.screen.fallback, "selected": selected, "tasks": measured,
                  "machine": {"name": design.get("machine"), **({} if self.surrogate else machine_info())},
                  "campaign_id": self.s.campaign_id,
                  "rules": ["D6 registered knee/85%-ordering fallback, cap 1.5M", "D16 unbiased max-of-2, four repeats",
                            "FLOOR non_learning", "CEILING best_random_at_chosen_budget >= 0.9*best_proxy_at_chosen_budget",
                            "Fallback only after primary fails a gate",
                            "Applied automatically by the scheduler (F6) and fixed for every machine (3.1 change 8)"]}
        if not self.surrogate:
            record["campaign_started_at"] = getattr(self.s, "started_at", None)
            names = ["bodies.json", "random_bodies.json", *MEASUREMENTS]
            record["provenance"] = input_provenance([self.out / n for n in names if (self.out / n).is_file()] +
                                                    measurement_sources(_read_json(self.out / "bodies.json")))
        return record


def decision_lines(record) -> tuple:
    """(text, lines) for the screen notification: the decisions, never a fitness value."""
    from .screen_events import decision_text
    selected = (record.get("selected") or {}).get(record["primary"])
    lines = []
    for task, decision in record["tasks"].items():
        _text, task_lines = decision_text(task, decision)
        lines += task_lines[:-1]
    if selected:
        text = f"{record['screen_id']}: {selected} holds the {record['slot']} slot; continuing"
    else:
        text = f"{record['screen_id']}: no candidate passed; the {record['slot']} slot cannot run"
    lines.append("fitness values are in the decisions file only")
    return text, lines


def run_screen_unit(scheduler, unit, pool, phase_status) -> bool:
    """Execute one screen unit; False stops the campaign (stopped, drained or no task passed)."""
    key = unit.key
    s = scheduler
    locked = locked_records(s.root)
    if key in locked:
        record = locked[key]
    else:
        status, record, path = ScreenRunner(s, unit, pool).run()
        if status == "stopped":
            if s.drained and not s.stop_requested:
                return s._drain(key, phase_status, started=True)
            s.unit_halt = True
            s._manifest(status="stopped", stopped_at=time.time())
            return False
        if status == "incomplete":
            details = {"unit": key, "task": record, "reason": "incomplete or failed screen measurements"}
            phase_status[key] = {**phase_status.get(key, {}), "status": "failed", **details}
            s.unit_halt = True
            s._manifest(status="stopped", stopped_at=time.time(), phase_status=phase_status)
            s._control_event("screen_failed", f"{key}: screen measurements incomplete ({record}); stopped",
                             ["failed trainings were retried once", "resume retries the missing measurements"],
                             notify=True, priority="high", details=details)
            return False
        resolved = resolved_plan(s.config_plan, {**locked, key: record})
        lock(s.root, s.config_plan, key, path, resolved)
        s._set_plan(resolved)
        text, lines = decision_lines(record)
        selected = (record.get("selected") or {}).get(record["primary"])
        s._control_event("screen_decision", text, lines, notify=True, priority="default" if selected else "high",
                         details={"screen": key, "selected": selected,
                                  "decisions": {t: {k: d.get(k) for k in ("ppo_timesteps", "ppo_seeds", "FLOOR",
                                                                         "CEILING", "passed")}
                                                for t, d in record["tasks"].items()}})
        if not selected:
            phase_status[key] = {**phase_status.get(key, {}), "status": "complete", "selected": None,
                                 "ended_at": time.time()}
            s.unit_halt = True
            s._manifest(status="stopped", stopped_at=time.time(), phase_status=phase_status,
                        screen_failed={"screen": key, "at": time.time()})
            s._control_event("screen_failed", f"{key}: primary and fallback both failed their gates; stopped",
                             [f"slot {record['slot']}: neither {record['primary']} nor {record['fallback']} passed",
                              "resume to continue with the units that do not need this slot"],
                             notify=True, priority="high", details={"screen": key})
            return False
    selected = (record.get("selected") or {}).get(record["primary"])
    started = phase_status.get(key, {}).get("started_at", time.time())
    phase_status[key] = {**phase_status.get(key, {}), "status": "complete", "selected": selected,
                         "ended_at": phase_status.get(key, {}).get("ended_at", time.time())}
    s._manifest(status="running", phase=key, phase_status=phase_status)
    s._event("unit_end", key, "screen", unit.task, duration_s=time.time() - started)
    return True
