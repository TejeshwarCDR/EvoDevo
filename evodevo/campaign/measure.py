"""What a campaign has really done, how busy it was, and when it will finish (OPS). Standard library only.

One implementation for the daily summary, the event stream and the status
view. It only reads the campaign directory.

- **Real trainings** are PPO trainings that ran: distinct settled journal rows
  of a phase, the trained rows of a re-evaluation or robustness stage, the
  completed rows of a screen. A phase's evaluation slots that never trained
  (structurally invalid bodies, cache hits) and a stage's slots whose champion
  has no valid body (``invalid_champion``) are *not* trainings and are counted
  apart. ``real_expected`` is done + what is left, where the remaining slots
  of a phase count with the trained share its runs have shown so far.
- **Utilization** is busy worker time over a window: finished trainings, plus
  the trainings running now (each busy worker since its last finish).
- **ETA** (p50, p95 epochs) is *measured* when this campaign has at least
  MIN_SAMPLES trainings of the unit's (task, grid), scaled to the unit's PPO
  steps and divided by the workers that were really busy. A screen's ETA goes
  stage by stage (curves, noise, random) in waves of the worker count, with a
  barrier between stages. Anything else is a *prior* and is labelled:
  imported journal throughput, then bench x BENCH_REAL_FACTOR.
- After a campaign ends every clock stops at its end.
"""
from __future__ import annotations

import datetime as dt
import math
import os
import statistics
import time

from . import units as unit_keys
from .progress import iter_jsonl, read_json, run_key as plan_run_key

MIN_SAMPLES = 6                 # as the start gate (a3_units_runtime._journal_throughput)
BENCH_REAL_FACTOR = 1.45        # real cost / bench cost: S-Pusher screen report section 7 (1.33 to 1.45)
MODEL_ERROR = 0.1               # as throughput.relative_error's default
Z95 = 1.645
DAY_S = 86400.0
SCREEN_STAGES = ("curves", "noise", "random")
SCREEN_COUNTS = {"curves": 6, "noise": 24, "random": 12}
CURVE_STEPS = 2_000_000
BUDGET_CAP_STEPS = 1_500_000    # D6's cap: assumed for noise and random until the curves decide the budget
RETRAIN_FILES = {"reeval": "reeval.jsonl", "robustness": "robustness.jsonl"}
DONE = ("complete", "skipped", "released")

_LOG_CACHE: dict = {}


def quantile(values, q):
    values = sorted(values)
    if not values:
        return None
    position = (len(values) - 1) * q
    low = int(position)
    high = min(low + 1, len(values) - 1)
    return values[low] + (values[high] - values[low]) * (position - low)


def _num(value):
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) \
        and math.isfinite(value) else None


def _infra(reason) -> bool:
    return str(reason or "").startswith("infra_failure")


def _run_log(path) -> list:
    """[(eval_index, valid, cache_hit)] of a run log; unchanged files are not parsed again."""
    try:
        stat = os.stat(path)
    except OSError:
        return []
    stamp = (stat.st_mtime_ns, stat.st_size)
    cached = _LOG_CACHE.get(path)
    if cached and cached[0] == stamp:
        return cached[1]
    rows = [(r.get("eval_index", i), bool(r.get("valid")), bool(r.get("cache_hit")))
            for i, r in enumerate(iter_jsonl(path))]
    if len(_LOG_CACHE) > 512:
        _LOG_CACHE.clear()
    _LOG_CACHE[path] = (stamp, rows)
    return rows


def _training(row, result, *, unit, task, grid, steps):
    began, ended = _num(result.get("started_at")), _num(result.get("finished_at"))
    ended = ended if ended is not None else _num(row.get("completed_at"))
    wall = _num(result.get("wall_clock_s"))
    if began is None and ended is not None and wall is not None:
        began = ended - wall
    return {"unit": unit, "task": task, "grid": grid, "steps": steps, "began": began, "ended": ended, "wall": wall,
            "ok": bool(result.get("completed")), "slot": result.get("worker_slot"),
            "reason": f"{result.get('reason') or ''} {result.get('error') or ''}"}


def _read_trainings(root, units) -> dict:
    """{"trainings": [...], "failed": [...], "phase": {unit: {run_key: {(eval, k)}}}, "stages": {unit: (trained, excluded)},
    "screens": {unit: {task: {stage: [row]}}}}"""
    owner = {}
    for unit in units:
        if unit["kind"] == unit_keys.PHASE:
            phase = unit["phase"]
            for run in phase.get("runs", ()):
                config = run.get("config") or {}
                owner[plan_run_key(run, phase["task"])] = (unit["key"], phase["task"], config.get("grid_size") or 5,
                                                           config.get("ppo_timesteps") or phase.get("ppo_timesteps"))
    out = {"trainings": [], "failed": [], "phase": {}, "stages": {}, "screens": {}}
    latest = {}
    for row in iter_jsonl(os.path.join(root, "journal.jsonl")):
        latest[(row.get("run_key"), row.get("eval_index"), row.get("ppo_k"))] = row
    for (run_key, index, k), row in latest.items():
        result = row.get("result") or {}
        unit, task, grid, steps = owner.get(run_key, (None, None, 5, None))
        training = _training(row, result, unit=unit, task=task, grid=grid, steps=steps)
        if _infra(result.get("reason")):
            out["failed"].append(training)
            continue
        out["trainings"].append(training)
        out["phase"].setdefault(unit, {}).setdefault(run_key, set()).add((index, k))
    grids = {unit["key"]: ((unit["phase"].get("runs") or [{}])[0].get("config") or {}).get("grid_size") or 5
             for unit in units if unit["kind"] == unit_keys.PHASE}
    stages = {unit["key"]: unit["stage"] for unit in units if unit_keys.is_stage(unit)}
    for name in RETRAIN_FILES.values():
        latest = {}
        for row in iter_jsonl(os.path.join(root, name)):
            latest[(row.get("stage"), row.get("run_key"), row.get("champion_eval_index"), row.get("k"))] = row
        for (stage, *_rest), row in latest.items():
            result = {**row, "wall_clock_s": row.get("wall_time_s")}
            source = next((s.get("phase") for s in (stages.get(stage) or {}).get("sources", ()) if isinstance(s, dict)), None)
            training = _training(row, result, unit=stage, task=row.get("task"), grid=grids.get(source, 5),
                                 steps=row.get("budget"))
            trained, excluded = out["stages"].get(stage, (0, 0))
            if str(row.get("reason") or "").startswith("invalid_champion"):
                out["stages"][stage] = (trained, excluded + 1)
            elif _infra(row.get("reason")):
                out["failed"].append(training)
            else:
                out["stages"][stage] = (trained + 1, excluded)
                out["trainings"].append(training)
    for unit in units:
        if unit["kind"] != unit_keys.SCREEN:
            continue
        by_task = out["screens"].setdefault(unit["key"], {})
        for stage in SCREEN_STAGES:
            latest = {}
            for row in iter_jsonl(os.path.join(root, "screens", unit_keys.slug(unit["key"]), f"{stage}.jsonl")):
                latest[row.get("key")] = row
            for row in latest.values():
                training = _training(row, row, unit=unit["key"], task=row.get("task"), grid=5, steps=row.get("timesteps"))
                if not row.get("completed"):
                    out["failed"].append(training)
                    continue
                by_task.setdefault(row.get("task"), {}).setdefault(stage, []).append(training)
                # A curve training evaluates on the way: its seconds per step are not a plain training's.
                out["trainings"].append({**training, "screen_stage": stage})
    return out


def busy_seconds(trainings, start, end, *, workers=0, running=0, now=None, since=None) -> float:
    """Busy worker seconds in [start, end]; ``running`` workers are busy since their slot's last finish
    (or ``since``, when their scheduler or unit started)."""
    busy, last = 0.0, {}
    for t in trainings:
        if t["began"] is None or t["ended"] is None:
            continue
        busy += max(0.0, min(end, t["ended"]) - max(start, t["began"]))
        if t["slot"] is not None:
            last[t["slot"]] = max(last.get(t["slot"], 0.0), t["ended"])
    if running and workers and now is not None and end >= now:
        floor = start if since is None else max(start, since)
        begins = sorted((max(floor, value) for value in last.values()), reverse=False)
        begins = (begins + [floor] * workers)[:workers]
        # With fewer running than workers the longest-idle slots are the idle ones.
        for begin in sorted(begins, reverse=True)[:min(running, workers)]:
            busy += max(0.0, end - begin)
    return busy


def utilization(trainings, workers, start, end, **running) -> float | None:
    span = end - start
    if workers <= 0 or span <= 0:
        return None
    return min(1.0, busy_seconds(trainings, start, end, workers=workers, **running) / (workers * span))


def _epoch(text):
    try:
        return dt.datetime.fromisoformat(str(text)).timestamp()
    except (TypeError, ValueError):
        return None


def _cells(trainings) -> dict:
    """{(task, grid): [seconds per 1M PPO steps]} of completed full trainings."""
    cells = {}
    for t in trainings:
        if t["ok"] and t["wall"] and t["steps"] and t["task"] and t.get("screen_stage") != "curves":
            cells.setdefault((t["task"], t["grid"]), []).append(t["wall"] * 1e6 / t["steps"])
    return cells


def _released(root, plan):
    """({(unit key, arm, seed)} of runs, {(stage key, arm, seed)} of champions) that moved to another machine."""
    requests = (read_json(os.path.join(root, "released_units.json"), {}) or {}).get("units") or {}
    known = (((plan.get("amendment3") or {}).get("design") or {}).get("units") or {}) if requests else {}
    runs, champions = set(), set()
    for unit_id in requests:
        entry = known.get(unit_id) or {}
        if entry.get("kind") in ("run", "reevaluation", "robustness"):
            (runs if entry["kind"] == "run" else champions).add((entry.get("key"), entry.get("arm"), entry.get("seed")))
    return runs, champions


def _phase(unit, data, root, released=()) -> dict:
    phase = unit["phase"]
    journal = data["phase"].get(unit["key"], {})
    entry = {"runs_total": 0, "runs_done": 0, "evaluations_total": 0, "evaluations_done": 0,
             "invalid": 0, "cache_hits": 0, "excluded": 0, "real_done": sum(len(v) for v in journal.values())}
    shares, pending = {}, []
    steps = None
    for run in phase.get("runs", ()):
        config = run.get("config") or {}
        budget, seeds = int(config.get("eval_budget", 0)), int(config.get("ppo_seeds", 1) or 1)
        steps = config.get("ppo_timesteps") or phase.get("ppo_timesteps") or steps
        key = plan_run_key(run, phase["task"])
        rows = _run_log(os.path.join(root, "runs", key, "run_log.jsonl"))[:budget]
        trained_slots = {index for index, _k in journal.get(key, ())}
        logged = {index for index, _v, _c in rows}
        hits = sum(c for _i, _v, c in rows)
        trained = len(logged & trained_slots)
        if (unit["key"], run["arm"], run["seed"]) in released and len(rows) < budget:
            continue  # moved to another machine: not planned here any more
        entry["runs_total"] += 1
        entry["runs_done"] += len(rows) >= budget
        entry["evaluations_total"] += budget
        entry["evaluations_done"] += len(rows)
        entry["cache_hits"] += hits
        entry["invalid"] += max(0, len(rows) - trained - hits)
        for name in (key, ("arm", run["arm"]), "all"):
            a, b = shares.get(name, (0, 0))
            shares[name] = (a + trained, b + len(rows))
        ahead = sum(1 for index, _k in journal.get(key, ()) if index not in logged)
        pending.append((key, run["arm"], max(0, budget - len(rows)) * seeds, ahead))
    left = 0.0
    for key, arm, slots, ahead in pending:
        trained, total = next((shares[n] for n in (key, ("arm", arm), "all") if shares.get(n, (0, 0))[1] >= 15),
                              (1, 1))
        left += max(0.0, slots * (trained / total) - ahead)
    entry.update(real_left=left, steps=steps, grid=((phase.get("runs") or [{}])[0].get("config") or {}).get("grid_size") or 5)
    return entry


def _stage(unit, data, plan, released=((), ())) -> dict:
    from .progress import _stage_planned
    stage = unit["stage"]
    sources = {s.get("phase") for s in stage.get("sources", ()) if isinstance(s, dict)}
    moved = ({(arm, seed) for key, arm, seed in released[0] if key in sources}
             | {(arm, seed) for key, arm, seed in released[1] if key == unit["key"]})
    planned = max(0, _stage_planned(stage, plan) - int(stage.get("n", 0)) * len(moved))
    trained, excluded = data["stages"].get(unit["key"], (0, 0))
    source = next((s.get("phase") for s in stage.get("sources", ()) if isinstance(s, dict)), None)
    grid = next((((p.get("runs") or [{}])[0].get("config") or {}).get("grid_size") or 5
                 for p in plan.get("phases", ()) if unit_keys.phase_key(p) == source), 5)
    return {"real_done": trained, "excluded": excluded, "real_left": max(0, planned - trained - excluded),
            "slots_total": planned, "steps": stage.get("budget"), "grid": grid}


def _screen(unit, data) -> dict:
    by_task = data["screens"].get(unit["key"], {})
    screen = unit["screen"]
    order = [t for t in (screen.get("primary"), screen.get("fallback")) if t]
    started = [t for t in order if by_task.get(t)] or order[:1]
    stages, done, total = {}, 0, 0
    for task in started:
        stages[task] = {stage: {"done": len(by_task.get(task, {}).get(stage, ())), "total": SCREEN_COUNTS[stage]}
                        for stage in SCREEN_STAGES}
        done += sum(s["done"] for s in stages[task].values())
        total += sum(s["total"] for s in stages[task].values())
    return {"real_done": done, "real_left": max(0, total - done), "excluded": 0, "stages": stages,
            "current_task": started[-1], "steps": None, "grid": 5}


def _stage_seconds(left, workers, begins, now, wall) -> float:
    """Seconds until ``left`` trainings of ``wall`` seconds are done on ``workers``, of which the first
    ``len(begins)`` are running since ``begins`` (list scheduling, as the pool does)."""
    running = [max(0.05 * wall, wall - (now - begin)) for begin in begins[:min(left, workers)]]
    free = sorted(running + [0.0] * (workers - len(running)))
    finish = max(running, default=0.0)
    for _ in range(left - len(running)):
        done = free.pop(0) + wall
        finish = max(finish, done)
        free.append(done)
        free.sort()
    return finish


def _screen_eta(entry, rows_by_stage, workers, now, started_at):
    """(p50, p95) seconds left in the current task's stages, or None before the first completed training.

    Curves, noise repeats and random bodies follow each other with a barrier in between. A stage without
    its own walls yet borrows another stage's, scaled by the PPO steps."""
    stages = entry["stages"][entry["current_task"]]
    walls = {stage: [t["wall"] for t in rows_by_stage.get(stage, ()) if t["wall"]] for stage in SCREEN_STAGES}
    if not any(walls.values()) or workers <= 0:
        return None
    steps = {stage: next((t["steps"] for t in rows_by_stage.get(stage, ()) if t["steps"]), None) for stage in SCREEN_STAGES}
    steps["curves"] = steps["curves"] or CURVE_STEPS
    budget = steps["noise"] or steps["random"] or BUDGET_CAP_STEPS
    steps["noise"], steps["random"] = steps["noise"] or budget, steps["random"] or budget
    p50 = p95 = 0.0
    stage_began = started_at or now
    first = True
    for stage in SCREEN_STAGES:
        ends = {}
        for t in rows_by_stage.get(stage, ()):
            if t["ended"]:
                slot = t["slot"] if t["slot"] is not None else len(ends)
                ends[slot] = max(ends.get(slot, 0.0), t["ended"])
        left = stages[stage]["total"] - stages[stage]["done"]
        if left <= 0:
            stage_began = max([stage_began, *ends.values()])
            continue
        known = walls[stage] or next([w * steps[stage] / steps[other] for w in walls[other]]
                                     for other in ("noise", "random", "curves") if walls[other])
        median, high = statistics.median(known), quantile(known, 0.95)
        high = max(high, median * 1.05) * (1.0 if len(known) >= 4 and walls[stage] else 1.15)
        begins = []
        if first:
            # Every worker went on at its last finish in this stage (or with the stage); once nothing is
            # left to start, the ones that finished last are the idle ones.
            begins = sorted((list(ends.values()) + [stage_began] * workers)[:max(workers, len(ends))])[:min(left, workers)]
            begins = [begin for begin in begins if begin <= now]
            first = False
        p50 += _stage_seconds(left, workers, begins, now, median)
        p95 += _stage_seconds(left, workers, begins, now, high)
    return p50, p95


def _band(left, mean, sd, n, workers, p95_wall):
    """(p50, p95) seconds to finish ``left`` trainings of ``mean`` +- ``sd`` seconds on ``workers``."""
    if left <= 0:
        return 0.0, 0.0
    p50 = max(left * mean / workers, 0.5 * mean)
    cv = sd / mean if mean else 0.0
    error = math.sqrt(MODEL_ERROR ** 2 + cv ** 2 * (1 / max(1, n) + 1 / max(1.0, left)))
    return p50, p50 * (1 + Z95 * error) + max(0.0, p95_wall - mean)


def ended_at(manifest) -> float | None:
    """When a finished campaign ended (complete or drained), else None."""
    if manifest.get("status") == "complete":
        return _num(manifest.get("ended_at"))
    if manifest.get("status") == "DRAINED":
        return _num(manifest.get("drained_at"))
    return None


def campaign(root, now=None, *, zone=None, throughput=None) -> dict:
    """The measured state of the campaign in ``root`` (see the module docstring).

    ``throughput``: localcfg.throughput_settings, for the labelled priors of units not yet measured."""
    root = str(root)
    wall_now = time.time() if now is None else float(now)
    manifest = read_json(os.path.join(root, "manifest.json"), {}) or {}
    plan = manifest.get("plan") or {}
    status = manifest.get("phase_status") or {}
    end = ended_at(manifest)
    now = wall_now if end is None else min(wall_now, end)
    try:
        units = unit_keys.plan_units(plan) if any(plan.get(k) for k in ("phases", "stages")) or (
            (plan.get("amendment3") or {}).get("design") or {}).get("sequence") else []
    except (KeyError, ValueError):
        units = []
    data = _read_trainings(root, units)
    trainings = data["trainings"]
    workers = len((manifest.get("worker_slots") or {}).get("slots") or ()) or int(
        (manifest.get("worker_slots") or {}).get("n_workers") or 0)
    dispatch = read_json(os.path.join(root, "dispatch_status.json"), {}) or {}
    beat = read_json(os.path.join(root, "heartbeat.json"), {}) or {}
    started = _num(manifest.get("started_at"))
    live = manifest.get("status") == "running" and end is None
    running = min(int(dispatch.get("tasks_running") or 0), workers) if live else 0
    since = _num(beat.get("started_at")) or started
    in_flight = {"running": running, "now": now, "since": since}

    def window(seconds):
        return now - seconds if started is None else max(started, now - seconds)
    util_1h = utilization(trainings, workers, window(3600), now, **in_flight)
    util_24h = utilization(trainings, workers, window(DAY_S), now, **in_flight)
    # The workers that were really busy since the scheduler (re)started, at most the last 24 h.
    begin = max(window(DAY_S), since or 0.0)
    effective = busy_seconds(trainings, begin, now, workers=workers, **in_flight) / max(1.0, now - begin)
    if now - begin < 3600 or effective <= 0:
        effective = (util_24h or 1.0) * workers
    effective = min(max(effective, 0.25), workers or 1)

    cells = _cells(trainings)
    amendment3 = plan.get("amendment3") or {}
    design = amendment3.get("design") or {}
    # Amendment 3.2: a tiered unit's margin is to its tier's date, not to the later dispatch stop.
    cutoffs = {**(design.get("unit_cutoffs") or {}), **(design.get("unit_start_by") or {})}
    default_cutoff = amendment3.get("stop_dispatch_at")
    midnight = dt.datetime.fromtimestamp(now, zone or dt.timezone.utc).replace(hour=0, minute=0, second=0,
                                                                              microsecond=0).timestamp()
    released = _released(root, plan)
    out_units = []
    cursor50 = cursor95 = now
    unknown = False
    sources = []
    current = None
    for unit in units:
        key = unit["key"]
        state = status.get(key) or {}
        entry = {"key": key, "kind": unit["kind"], "task": unit["task"], "status": state.get("status", "pending"),
                 "started_at": _num(state.get("started_at")), "ended_at": _num(state.get("ended_at"))}
        if unit["kind"] == unit_keys.PHASE:
            entry.update(_phase(unit, data, root, released[0]))
        elif unit["kind"] == unit_keys.SCREEN:
            entry.update(_screen(unit, data))
        elif unit["kind"] == unit_keys.PENDING:
            entry.update(real_done=0, real_left=None, excluded=0, steps=None, grid=5)
        else:
            entry.update(_stage(unit, data, plan, released))
        finished = entry["status"] in DONE
        if finished:
            entry["real_left"] = 0
        left = entry.pop("real_left")
        entry["real_expected"] = None if left is None else entry["real_done"] + int(round(left))
        mine = [t for t in trainings if t["unit"] == key]
        entry["real_24h"] = sum(1 for t in mine if t["ended"] and now - DAY_S <= t["ended"] <= now)
        entry["real_today"] = sum(1 for t in mine if t["ended"] and midnight <= t["ended"] <= now)
        walls = [t["wall"] for t in mine if t["ok"] and t["wall"]]
        entry["wall_p50_s"], entry["wall_p95_s"] = quantile(walls, 0.5), quantile(walls, 0.95)
        projection = state.get("projection") or {}
        if projection.get("seconds_per_training") and projection.get("workers"):
            entry["planned_per_day"] = DAY_S * float(projection["workers"]) / float(projection["seconds_per_training"])
        gate = projection or (state if state.get("throughput_source") else {})  # a skipped unit keeps it in its status
        entry["start_gate"] = ({"source": gate["throughput_source"], "p95_finish": gate.get("projected_p95_finish")}
                               if gate.get("throughput_source") else None)
        cutoff = _epoch(cutoffs.get(key) or default_cutoff)
        entry.update(cutoff=cutoff, eta_p50=None, eta_p95=None, eta_source=None, margin_s=None)
        if current is None and not finished and entry["status"] != "drained":
            current = key
        if not finished and end is None:
            band = source = None
            if unit["kind"] == unit_keys.SCREEN:
                band = _screen_eta(entry, data["screens"].get(key, {}).get(entry["current_task"], {}), workers, now,
                                   entry["started_at"])
                source = "measured" if band else None
            elif left is not None and entry["steps"]:
                samples = cells.get((unit["task"], entry["grid"]), [])
                scale = float(entry["steps"]) / 1e6
                if len(samples) >= MIN_SAMPLES:
                    band = _band(left, statistics.fmean(samples) * scale, statistics.stdev(samples) * scale,
                                 len(samples), effective, quantile(samples, 0.95) * scale)
                    source = "measured"
                else:
                    cell, source = prior_cell(throughput, unit["task"], entry["grid"])
                    if cell:
                        pool = float((throughput or {}).get("effective_workers") or effective)
                        band = _band(left, cell["mean"] * scale, cell["sd"] * scale, MIN_SAMPLES, pool,
                                     (cell["mean"] + Z95 * cell["sd"]) * scale)
            if band is None:
                unknown = True
            elif not unknown:
                cursor50, cursor95 = cursor50 + band[0], cursor95 + band[1]
                entry.update(eta_p50=cursor50, eta_p95=cursor95, eta_source=source)
                if cutoff is not None:
                    entry["margin_s"] = cutoff - cursor95
                sources.append(source)
        out_units.append(entry)

    failed = data["failed"]
    expected = [u["real_expected"] for u in out_units]
    known = [u for u in out_units if u["eta_p50"] is not None]
    eta = {"p50": None, "p95": None, "source": None, "margin_s": None}
    if known and end is None:
        eta = {"p50": known[-1]["eta_p50"], "p95": known[-1]["eta_p95"],
               "source": "measured" if set(sources) == {"measured"} else "+".join(dict.fromkeys(sources)),
               "margin_s": known[-1]["margin_s"]}
        if unknown:  # later units without any throughput: this is when the known ones end, not the campaign
            eta["partial"] = known[-1]["key"]
    recent = [t for t in trainings if t["ended"] and now - DAY_S <= t["ended"] <= now]
    current_entry = next((u for u in out_units if u["key"] == current), None)
    done = sum(u["real_done"] for u in out_units)
    return {
        "campaign_id": manifest.get("campaign_id", os.path.basename(root.rstrip(os.sep))),
        "status": manifest.get("status"), "started_at": started, "ended_at": end, "as_of": now,
        "elapsed_s": max(0.0, now - started) if started is not None else None,
        "units": out_units, "current": current,
        "real_done": done, "real_expected": None if any(e is None for e in expected) else sum(expected),
        "real_pct": (100.0 * done / sum(e for e in expected if e) if any(expected) else
                     (100.0 if end is not None else 0.0)),
        "real_24h": len(recent), "real_today": sum(u["real_today"] for u in out_units),
        "planned_per_day": (current_entry or {}).get("planned_per_day"),
        "invalid": sum(u.get("invalid", 0) for u in out_units), "cache_hits": sum(u.get("cache_hits", 0) for u in out_units),
        "excluded": sum(u.get("excluded", 0) for u in out_units),
        "failures": len(failed), "failures_24h": sum(1 for t in failed if t["ended"] and t["ended"] >= now - DAY_S),
        "timeouts_24h": sum(1 for t in failed if t["ended"] and t["ended"] >= now - DAY_S and
                            ("CPU-time limit" in t["reason"] or "timeout" in t["reason"].lower())),
        "workers": workers, "workers_effective": effective, "running": running,
        "utilization_1h": util_1h, "utilization_24h": util_24h,
        "last_training_at": max((t["ended"] for t in trainings if t["ended"]), default=None),
        "eta": eta,
    }


def prior_cell(throughput, task, grid):
    """({"mean", "sd"} per 1M steps, source) of a campaign.local.yaml throughput cell: the imported journal's
    as it is, a bench's x BENCH_REAL_FACTOR. (None, None) without one."""
    cell = ((throughput or {}).get("seconds_per_million_steps") or {}).get(f"{task}|{grid}")
    if not cell:
        return None, None
    if cell.get("source") == "journal":
        return {"mean": float(cell["mean"]), "sd": float(cell.get("sd", 0.0))}, "prior: imported journal"
    return ({"mean": float(cell["mean"]) * BENCH_REAL_FACTOR, "sd": float(cell.get("sd", 0.0)) * BENCH_REAL_FACTOR},
            f"prior: bench x {BENCH_REAL_FACTOR:g}")
