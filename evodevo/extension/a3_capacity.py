"""Amendment 3.2: E3's evaluations per run (item d), and a machine's projected calendar.

``amend3 capacity --machine M`` is run once, on the machine that will run E3, just before the launch.
From that machine's own ``throughput:`` block (campaign.local.yaml: an imported journal, else its bench x
1.45) it takes the largest multiple of 15 evaluations, at most 300, whose p95 projection finishes every
seed and arm by the core cutoff. It writes the number and the CPU-time limit of one training to
``capacity_lock.json`` in the campaign directory, which the scheduler applies (a3_units_runtime.restore).
Below the floor it refuses and writes nothing. An existing lock is printed, never recomputed. After the
fallback (item h) the same command serves ``--machine lab``.

``amend3 project --machine M`` prints, for a launch time, when each unit of a plan would start and finish,
against its tier's date. It writes nothing.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import time
from pathlib import Path
from types import SimpleNamespace

from evodevo.campaign import a3_units_runtime as runtime, amend3, localcfg, measure
from evodevo.campaign.plan import CampaignPlan, PendingPhase, PhasePlan

from . import a3_alloc, a3_units
from .a3_derive import _band
from .a3_io import ROOT

IST = dt.timezone(dt.timedelta(hours=5, minutes=30))


class CapacityError(ValueError):
    """E3's capacity cannot be computed here."""


class BelowFloor(CapacityError):
    """The floor does not fit before the core cutoff: E3 is reported from the screen only."""


def ist(epoch: float) -> str:
    return dt.datetime.fromtimestamp(epoch, IST).isoformat(timespec="seconds")


def machine_plan(machine: str, *, capacity: bool, config=None):
    """(config path, plan) of ``machine``: its latest derived config (``capacity``: the latest with an E3 part)."""
    from evodevo.experiments.benchmark import BenchmarkConfig
    if config is None:
        revisions = a3_alloc.existing_revisions(machine)
        usable = [r for r, record in revisions.items()
                  if not capacity or record["campaign_spec"]["design"].get("capacity")]
        if not usable:
            raise CapacityError(f"{machine} has no derived config" + (" with E3 units" if capacity else "")
                                + f" (amend3 derive --machine {machine})")
        config = a3_alloc.paths(machine, max(usable))[0]
    plan = CampaignPlan.from_benchmark(BenchmarkConfig.from_yaml(str(config)))
    design = plan.amendment3["design"]
    if design["machine"] != machine:
        raise CapacityError(f"{config} is {design['machine']}'s config, not {machine}'s")
    if capacity and not design.get("capacity"):
        raise CapacityError(f"{config} has no E3 units")
    return Path(config), plan


class Rate:
    """What one machine's campaign.local.yaml says about its speed."""

    def __init__(self, machine, local_config=None, workers=None, *, check_machine=True):
        from evodevo.campaign import a3_launch
        self.path = localcfg.config_path(str(local_config) if local_config else None)
        self.raw = localcfg.read_raw(self.path)
        found = self.raw.get("machine_id")
        if check_machine and found != machine:
            raise CapacityError(f"this is {found!r} ({self.path}), not {machine!r}: run it on {machine}")
        self.throughput = localcfg.throughput_settings(self.raw) or {}
        self.pool = int(workers or a3_launch.default_workers(a3_units.LAUNCH_PROFILES[machine], self.path))

    def cell(self, task, grid):
        cell, source = measure.prior_cell(self.throughput, task, grid)
        if cell is None:
            raise CapacityError(f"{self.path} has no measured throughput for {task}|{grid}: run amend3 bench "
                                f"--tasks {task} --write-local-throughput, or amend3 throughput --from-journal")
        return cell, source.removeprefix("prior: ")

    def workers(self, start, end):
        """As the start gate: effective_workers, else what the governor lets run, else the pool."""
        if self.throughput.get("effective_workers"):
            return float(self.throughput["effective_workers"]), "throughput.effective_workers"
        from evodevo.campaign.governor import Governor, resolve_zone
        settings, governor = localcfg.governor_settings(self.raw), None
        if settings["enabled"]:
            zone, _note = resolve_zone({"timezone": self.raw.get("timezone")})
            governor = Governor(settings, workers=self.pool, zone=zone)
        return runtime.governed_workers(SimpleNamespace(affinity_plan=SimpleNamespace(n_workers=self.pool),
                                                        governor=governor), start, end)

    def band(self, count, task, grid, steps, start, end):
        cell, _source = self.cell(task, grid)
        workers, _why = self.workers(start, end)
        return _band(count, cell["mean"] * steps / 1e6, cell["sd"] * steps / 1e6, max(1, workers),
                     float(self.throughput.get("utilization", 1.0)) * min(1, workers),
                     float(self.throughput.get("relative_error", 0.1)))


def _hours(rate, pendings, evaluations, start, end):
    """p95 hours of every E3 phase, one after the other (seed by seed)."""
    return sum(rate.band(evaluations * len(p["arms"]) * len(p["seeds"]) * p["ppo_seeds"], p["primary"], p["grid"],
                         p["ppo_timesteps"], start, end)["p95"] for p in pendings)


def compute(plan, rate, start: float) -> dict:
    """The capacity rule at ``start`` (epoch seconds); raises :class:`BelowFloor`."""
    design = plan.amendment3["design"]
    rule = design["capacity"]
    pendings = [p for p in design["pending_phases"] if p.get("capacity")]
    if design["sequence"][:len(pendings)] != [p["id"] for p in pendings]:
        raise CapacityError("E3 must come first in its config, so that its start is the launch")
    end = amend3.parse_instant(rule["finish_by"]).timestamp()
    table = [(n, start + 3600 * _hours(rate, pendings, n, start, end))
             for n in range(rule["maximum"], 0, -rule["step"])]
    fits = [row for row in table if row[1] <= end]
    best = fits[0][0] if fits else 0
    first = pendings[0]
    cell, source = rate.cell(first["primary"], first["grid"])
    workers, workers_source = rate.workers(start, end)
    seconds, sd = (cell[k] * first["ppo_timesteps"] / 1e6 for k in ("mean", "sd"))
    inputs = {"task": first["primary"], "seconds_per_training": seconds, "sd": sd, "throughput_source": source,
              "throughput_measured": rate.throughput.get("measured"), "workers": workers,
              "workers_source": workers_source, "utilization": float(rate.throughput.get("utilization", 1.0)),
              "relative_error": float(rate.throughput.get("relative_error", 0.1)),
              "throughput_sha256": runtime.throughput_sha256(rate.throughput), "start": ist(start),
              "finish_by": rule["finish_by"], "runs": sum(len(p["arms"]) * len(p["seeds"]) for p in pendings)}
    if best < rule["floor"]:
        at_floor = dict(table)[rule["floor"]]
        raise BelowFloor(f"{best} evaluations per run fit before {rule['finish_by']}, below the floor of "
                         f"{rule['floor']} (which would finish at {ist(at_floor)}, p95): E3 is reported from the "
                         f"screen only (AMENDMENT_3_2 d). {seconds:,.0f} s per training ({source}), {workers:g} workers")
    # CPU-time limit: the derive formula on this machine's own measured cost (AMENDMENT_3_2 g).
    return {"evaluations": best, "timeout_s": 4 * (seconds + 1.645 * sd) * a3_alloc.E_OVER_P,
            "projected_p95_finish": ist(dict(table)[best]), "inputs": inputs,
            "table": [[n, ist(finish)] for n, finish in table if n >= rule["floor"]]}


def lines(value: dict) -> list:
    i = value["inputs"]
    return [f"evaluations per run: {value['evaluations']} (the same for all {i['runs']} runs)",
            f"p95 finish {value['projected_p95_finish']}, core cutoff {i['finish_by']}, start {i['start']}",
            f"{i['seconds_per_training']:,.0f} s per training ({i['throughput_source']}), {i['workers']:g} workers "
            f"({i['workers_source']}), utilization {i['utilization']:g}",
            f"CPU-time limit per training: {value['timeout_s']:,.0f} s"]


def run(machine, *, campaign_id=None, output_root="results/campaign", local_config=None, workers=None, start=None,
        dry_run=False, config=None, now=None, out=print) -> int:
    """``amend3 capacity``: 0 locked (or already locked), 2 below the floor."""
    now = time.time() if now is None else now
    _config, plan = machine_plan(machine, capacity=True, config=config)
    expected = plan.amendment3["design"]["campaign_id"]
    if campaign_id not in (None, expected):
        raise CapacityError(f"this config is campaign {expected!r}, not {campaign_id!r}")
    root = Path(output_root)
    root = (root if root.is_absolute() else ROOT / root) / expected
    path = root / runtime.CAPACITY_LOCK
    if path.is_file() and not dry_run:
        runtime.restore(plan, root)  # refuses a lock of another config
        out(f"{expected}: capacity is already locked ({path}); it is computed once")
        out("\n".join(lines(json.loads(path.read_text(encoding="utf-8")))))
        return 0
    begin = now if start is None else amend3.parse_instant(start).timestamp()
    if not dry_run and begin < now - 60:
        raise CapacityError("--start is in the past")
    if not dry_run and (root / "manifest.json").is_file():
        raise CapacityError(f"{root} has started without a capacity lock")
    rate = Rate(machine, local_config, workers, check_machine=not dry_run)
    try:
        value = compute(plan, rate, begin)
    except BelowFloor as exc:
        out(f"refused: {exc}")
        return 2
    if not dry_run:
        resolved = runtime.capacity_plan(plan, value["evaluations"], value["timeout_s"])
        record = {"format": runtime.CAPACITY_FORMAT, "machine": machine, "campaign_id": expected,
                  "config_hash": plan.config_hash, "resolved_plan_hash": resolved.config_hash,
                  "resolved_lock_hash": resolved.amendment3["design"]["lock_hash"], "locked_at": ist(now), **value}
        root.mkdir(parents=True, exist_ok=True)
        with open(path, "x", encoding="utf-8", newline="\n") as handle:  # never overwrites a lock
            handle.write(json.dumps(record, indent=2, sort_keys=True) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
    out("\n".join(([f"{expected}: capacity locked in {path}"] if not dry_run else [f"{expected}: dry run, nothing written"])
                  + lines(value)))
    return 0


def projection(plan, rate, start: float, evaluations=None) -> list:
    """[row] per unit in execution order. p50 adds the mean durations, p95 the p95 durations (so a late row's
    p95 assumes that every unit before it took its p95). Counts are upper bounds: every evaluation trains."""
    design = plan.amendment3["design"]
    members = {}
    for unit_id, entry in design["units"].items():
        members.setdefault(entry["key"], []).append(unit_id)
    pendings = {p["id"]: p for p in design["pending_phases"]}
    phases = {p.key: p for p in plan.phases}
    rows, at50, at95 = [], start, start
    for unit in plan.units():
        if isinstance(unit, PhasePlan):
            key, task, grid = unit.key, unit.task, unit.runs[0].config.get("grid_size") or 5
            count = sum(r.config["eval_budget"] for r in unit.runs) * unit.ppo_seeds
            steps = unit.ppo_timesteps
        elif isinstance(unit, PendingPhase):
            p = pendings[unit.key]
            key, task, grid, steps = unit.key, p["primary"], p["grid"], p["ppo_timesteps"]
            count = evaluations * len(p["arms"]) * len(p["seeds"]) * p["ppo_seeds"]
        elif any("source_campaign" in s for s in unit.sources):
            # Amendment 3.3 (b): a post-run stage over another campaign's runs (every champion counted).
            key, task, steps = unit.stage_id, unit.task, unit.budget
            grid = unit.sources[0].get("grid") or 5
            count = unit.n * sum(len(s["arms"]) * len(s["seeds"]) for s in unit.sources)
        else:
            source = [phases[s["phase"]] for s in unit.sources]
            key, task, steps = unit.stage_id, unit.task, unit.budget
            grid = source[0].runs[0].config.get("grid_size") or 5
            count = unit.n * sum(len(p.runs) for p in source)
        by = (design.get("unit_start_by") or design["unit_cutoffs"])[key]
        deadline = amend3.parse_instant(by).timestamp()
        band = rate.band(count, task, grid, steps, start, deadline)
        row = {"key": key, "units": members.get(key, []), "tier": (design.get("unit_tiers") or {}).get(key),
               "trainings": count, "p50_start": at50, "p95_start": at95, "start_by": deadline}
        at50, at95 = at50 + 3600 * band["mean"], at95 + 3600 * band["p95"]
        rows.append({**row, "p50_finish": at50, "p95_finish": at95, "in_time": at95 <= deadline})
    return rows


def projection_lines(rows) -> list:
    def at(epoch):
        return dt.datetime.fromtimestamp(epoch, IST).strftime("%m-%d %H:%M")
    out = ["| Block | Tier | Trainings | p50 start | p50 finish | p95 start | p95 finish | Cutoff (IST) | Fits (p95) |",
           "|---|---|---:|---|---|---|---|---|---|"]
    for r in rows:
        out.append(f"| {r['key']} | {r['tier'] or '-'} | {r['trainings']:,} | {at(r['p50_start'])} | "
                   f"{at(r['p50_finish'])} | {at(r['p95_start'])} | {at(r['p95_finish'])} | {at(r['start_by'])} | "
                   f"{'yes' if r['in_time'] else 'NO'} |")
    return out
