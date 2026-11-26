"""Campaign progress read from a campaign directory, standard library only.

One implementation for the scheduler's progress events and the watchdog's
daily summary (including ``--legacy`` a2 directories). Every file is opened
read-only; a missing or half-written file reads as empty.

"Planned trainings" is the plan's upper bound: every evaluation slot times its
PPO seeds, plus every planned re-training of the re-evaluation and robustness
stages. A settled evaluation slot counts as its PPO seeds whether it trained,
was invalid (no training) or was a cache hit, so progress reaches 100% exactly
when the plan is done.
"""
from __future__ import annotations

import json
import os
import time
from collections import defaultdict

from . import units as unit_keys

RETRAIN_FILES = ("reeval.jsonl", "robustness.jsonl")


def read_json(path, default=None):
    try:
        with open(path, encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return default


def iter_jsonl(path):
    """Complete JSON lines of ``path``; a torn or corrupt line is skipped."""
    try:
        with open(path, encoding="utf-8") as handle:
            for line in handle:
                if not line.endswith("\n") or not line.strip():
                    continue
                try:
                    yield json.loads(line)
                except ValueError:
                    continue
    except OSError:
        return


def run_log_counts(path, budget: int, include_fitness: bool = False) -> dict:
    """{"done", "valid", "best"} for one run's run_log.jsonl (capped at the budget)."""
    done = valid = 0
    best = None
    for row in iter_jsonl(path):
        if done >= budget:
            break
        done += 1
        if row.get("valid"):
            valid += 1
            fitness = row.get("fitness")
            if include_fitness and isinstance(fitness, (int, float)):
                best = fitness if best is None else max(best, fitness)
    return {"done": done, "valid": valid, "best": best}


def _stage_rows(root, stage_id):
    """Settled rows of one stage (the latest row per training; infra failures are retried)."""
    kind = stage_id.split(":", 1)[0]
    name = {"reeval": "reeval.jsonl", "robustness": "robustness.jsonl"}.get(kind)
    if name is None:
        return 0
    latest = {}
    for row in iter_jsonl(os.path.join(root, name)):
        try:
            latest[(row["stage"], row["run_key"], row["champion_eval_index"], row["k"])] = row
        except KeyError:
            continue
    return sum(1 for key, row in latest.items() if key[0] == stage_id and
               (row.get("completed") or not str(row.get("reason") or "").startswith("infra_failure")))


def _stage_planned(stage: dict, plan: dict) -> int:
    phases = {unit_keys.phase_key(p): p for p in plan.get("phases", [])}
    champions = 0
    for source in stage.get("sources", []):
        if "phase" in source:
            champions += len(phases.get(source["phase"], {}).get("runs", []))
        else:
            champions += len(source.get("arms", [])) * len(source.get("seeds", []))
    return int(stage.get("n", 0)) * champions


def run_key(run: dict, task: str) -> str:
    """``plan.RunPlan.run_key`` without importing plan (this module stays
    stdlib-only for the watchdog): grid-qualified for explicit grids (A3),
    ``arm/task/seed_N`` otherwise. A run without its own task takes ``task``."""
    grid = (run.get("config") or {}).get("grid_size")
    base = f"{run['arm']}/{run.get('task', task)}"
    return f"{base}/grid_{grid}/seed_{run['seed']}" if grid is not None else f"{base}/seed_{run['seed']}"


def compute(root, now: float | None = None, *, include_journal: bool = False,
            include_fitness: bool = False) -> dict:
    """Progress of the campaign in ``root``. ``include_journal`` adds the
    journal-derived figures (trainings in the last 24 h, infra failures),
    which read the whole journal and so are left out of frequent calls."""
    now = time.time() if now is None else now
    root = str(root)
    manifest = read_json(os.path.join(root, "manifest.json"), {}) or {}
    plan = manifest.get("plan", {}) or {}
    status = manifest.get("phase_status", {}) or {}
    try:
        units = unit_keys.plan_units(plan) if (plan.get("phases") or plan.get("stages")) else []
    except (KeyError, ValueError):
        units = []
    arm_done = defaultdict(int)
    arm_valid = defaultdict(int)
    arm_best = {}
    out_units = []
    planned = trained = 0
    runs_total = runs_complete = evals_total = evals_done = 0
    for unit in units:
        key = unit["key"]
        state = status.get(key, {}) or {}
        entry = {"key": key, "kind": unit["kind"], "task": unit["task"], "status": state.get("status", "pending"),
                 "started_at": state.get("started_at"), "ended_at": state.get("ended_at")}
        if unit["kind"] == unit_keys.PHASE:
            phase = unit["phase"]
            u_runs = u_complete = u_done = u_total = 0
            for run in phase.get("runs", []):
                config = run.get("config", {})
                budget = int(config.get("eval_budget", 0))
                seeds = int(config.get("ppo_seeds", 1) or 1)
                directory = os.path.join(root, "runs", run_key(run, phase["task"]))
                counts = run_log_counts(os.path.join(directory, "run_log.jsonl"), budget, include_fitness)
                u_runs += 1
                u_total += budget
                u_done += counts["done"]
                if counts["done"] >= budget:
                    u_complete += 1
                arm_done[run["arm"]] += counts["done"]
                arm_valid[run["arm"]] += counts["valid"]
                if counts["best"] is not None:
                    arm_best[run["arm"]] = max(arm_best.get(run["arm"], counts["best"]), counts["best"])
                planned += budget * seeds
                trained += counts["done"] * seeds
            entry.update({"runs_total": u_runs, "runs_complete": u_complete,
                          "evaluations_total": u_total, "evaluations_done": u_done})
            runs_total += u_runs
            runs_complete += u_complete
            evals_total += u_total
            evals_done += u_done
        elif unit["kind"] in (unit_keys.SCREEN, unit_keys.PENDING):
            # F6: a screen's trainings and a pending phase's size are not planned work yet.
            entry.update({"trainings_total": 0, "trainings_done": 0})
        else:
            stage_planned = _stage_planned(unit["stage"], plan)
            stage_done = min(stage_planned, _stage_rows(root, key)) if stage_planned else _stage_rows(root, key)
            entry.update({"trainings_total": stage_planned, "trainings_done": stage_done})
            planned += stage_planned
            trained += stage_done
        out_units.append(entry)
    dispatch = read_json(os.path.join(root, "dispatch_status.json"), {}) or {}
    workers = len((manifest.get("worker_slots") or {}).get("slots", []) or [])
    result = {
        "campaign_id": manifest.get("campaign_id", os.path.basename(root.rstrip(os.sep))),
        "status": manifest.get("status"),
        "phase": manifest.get("phase"),
        "started_at": manifest.get("started_at"),
        "config_hash": manifest.get("config_hash"),
        "git_commit": manifest.get("git_commit"),
        "stop_dispatch_at": (plan.get("amendment3") or {}).get("stop_dispatch_at"),
        "units": out_units,
        "runs_total": runs_total, "runs_complete": runs_complete,
        "evaluations_total": evals_total, "evaluations_done": evals_done,
        "trainings_planned": planned, "trainings_done": trained,
        "progress_pct": (100.0 * trained / planned) if planned else 0.0,
        "valid_share": {arm: (arm_valid[arm] / arm_done[arm]) if arm_done[arm] else None
                        for arm in sorted(arm_done)},
        "workers": workers,
        "workers_busy": min(int(dispatch.get("tasks_running", 0) or 0), workers) if workers else
        int(dispatch.get("tasks_running", 0) or 0),
        "dispatch_updated_at": dispatch.get("updated_at"),
        "as_of": now,
    }
    if include_fitness:
        result["best_fitness"] = dict(sorted(arm_best.items()))
    if include_journal:
        result.update(journal_figures(root, now))
    return result


def journal_figures(root, now: float) -> dict:
    """Trainings finished in the last 24 h, infra failures, last finish time, recent durations."""
    finished_24h = failures = 0
    last_finish = None
    durations = []
    rows = list(iter_jsonl(os.path.join(root, "journal.jsonl")))
    for name in RETRAIN_FILES:
        for row in iter_jsonl(os.path.join(root, name)):
            rows.append({"completed_at": row.get("completed_at"),
                         "result": {"finished_at": row.get("finished_at"), "wall_clock_s": row.get("wall_time_s"),
                                    "reason": row.get("reason")}})
    for row in rows:
        result = row.get("result", {}) or {}
        finished = result.get("finished_at") or row.get("completed_at")
        if isinstance(finished, (int, float)):
            if finished >= now - 86400:
                finished_24h += 1
            last_finish = finished if last_finish is None else max(last_finish, finished)
        if str(result.get("reason") or "").startswith("infra_failure:"):
            failures += 1
        duration = result.get("wall_clock_s")
        if isinstance(duration, (int, float)) and duration > 0:
            durations.append(float(duration))
    return {"trainings_finished_24h": finished_24h, "infra_failures": failures,
            "last_training_finished_at": last_finish, "trainings_journaled": len(rows),
            "recent_training_s": durations[-200:]}


def next_milestone(progress: dict, step_pct: float = 10.0) -> str:
    """The next unit to finish, and the next progress mark."""
    parts = []
    current = next((u for u in progress.get("units", []) if u.get("status") not in ("complete", "skipped")), None)
    if current is not None:
        if "evaluations_total" in current:
            parts.append(f"{current['key']} ends ({current['evaluations_done']}/{current['evaluations_total']} "
                         f"evaluations, {current['runs_complete']}/{current['runs_total']} runs)")
        else:
            parts.append(f"{current['key']} ends ({current['trainings_done']}/{current['trainings_total']} "
                         "re-trainings)")
    planned, done = progress.get("trainings_planned") or 0, progress.get("trainings_done") or 0
    if planned and done < planned:
        mark = (int(100.0 * done / planned // step_pct) + 1) * step_pct
        mark = min(mark, 100.0)
        needed = max(0, int(-(-mark * planned // 100)) - done)
        parts.append(f"{mark:.0f}% of planned trainings ({needed} to go)")
    return "; ".join(parts) or "none (campaign finished)"
