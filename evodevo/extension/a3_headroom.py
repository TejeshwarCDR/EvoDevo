"""F10: measured throughput and CPU-time headroom for an Amendment 3.1 machine.

- :func:`throughput_block` turns a bench result (``amend3 bench``) into the
  ``throughput:`` block of campaign.local.yaml (localcfg.throughput_settings),
  keeping cells measured earlier that this bench did not measure again;
  :func:`write_local_throughput` puts it into the untracked campaign.local.yaml,
  changing nothing else in that file.
- :func:`journal_cells` (OPS) measures the same block from a campaign's own
  journal (``source: journal``), which the start gate prefers to a bench.
- :func:`plan_limits` lists what a derived plan trains, per unit: task, grid,
  PPO steps per training and the CPU-time limit of one training.
- :func:`headroom` compares those limits with the CPU seconds one training
  takes on this machine: ratio = limit / expected CPU seconds. Under 2 the
  F8b fail-stop rule (a CPU timeout stops the campaign) is a real risk, so the
  bench prints it and the Windows dry run warns.

Nothing here changes what a training computes; it only reads the plan and the
bench, and writes the machine's own git-ignored file.
"""
from __future__ import annotations

import datetime as dt
import math
import statistics
from pathlib import Path

from evodevo.campaign import localcfg

HEADROOM_WARN_BELOW = 2.0
MILLION = 1_000_000


def bench_cells(bench: dict) -> dict:
    """{"task|grid": {mean, sd, cpu_mean?}} per 1M PPO steps from an evodevo-a3-bench-v1 record."""
    cells = {}
    for cell, value in sorted((bench.get("cells") or {}).items()):
        scale = MILLION / value["measured_timesteps"]
        sd = value.get("measured_seconds_sd")
        if sd is None:  # Older bench records store the SD at the protocol budget only.
            sd_per_million = value.get("protocol_seconds_sd", 0.0) * MILLION / value["protocol_timesteps"]
        else:
            sd_per_million = sd * scale
        entry = {"mean": round(value["measured_seconds_mean"] * scale, 1), "sd": round(sd_per_million, 1)}
        if value.get("measured_cpu_seconds_mean") is not None:
            entry["cpu_mean"] = round(value["measured_cpu_seconds_mean"] * scale, 1)
        cells[cell] = entry
    return cells


JOURNAL_STAGES = ("main", "reeval", "robustness")
MIN_JOURNAL_TRAININGS = 6           # as the start gate's own-journal rule
STEADY_FROM, STEADY_TO = 0.05, 0.90  # of each block's makespan, as the scheduler's phase_metrics.json


def _local_journal_rows(root: Path, unit: dict):
    """Completed, timed trainings of one block, without rows that came with a moved run."""
    from evodevo.campaign.progress import iter_jsonl, read_json, run_key
    phase = unit["phase"]
    grids, imported = {}, {}
    for run in phase.get("runs", ()):
        key = run_key(run, phase["task"])
        grids[key] = int((run.get("config") or {}).get("grid_size") or 5)
        segments = read_json(root / "runs" / key / "moved.json", {}).get("segments") or ()
        if len(segments) >= 2:
            imported[key] = segments[-2]["evaluations_used"]
    latest = {}
    for row in iter_jsonl(root / "journal.jsonl"):
        key = row.get("run_key")
        if key in grids and row["eval_index"] >= imported.get(key, 0):
            latest[(key, row["eval_index"], row["ppo_k"])] = row
    for (key, _index, _k), row in latest.items():
        yield grids[key], row.get("cpu_s"), row.get("result") or {}


def _stage_rows(root: Path, unit: dict, grid: int):
    from evodevo.campaign.progress import iter_jsonl
    latest = {}
    for row in iter_jsonl(root / f"{unit['kind']}.jsonl"):
        if row.get("stage") == unit["key"]:
            latest[(row.get("source_campaign"), row.get("run_key"), row.get("champion_eval_index"), row.get("k"))] = row
    for row in latest.values():
        yield grid, row.get("cpu_s"), row


def journal_cells(campaign_dir, task: str, stage: str, workers: int) -> dict:
    """OPS: {"task|grid": cell} measured from the journal of ``campaign_dir`` (only read).

    ``mean`` is the mean elapsed time of a training, per 1M steps: with every worker busy,
    workers / mean is the steady rate, whatever the mix of P- and E-cores (a median is not: on
    a2-production it is the P-cores' time alone). ``sd`` is the spread within a core class, so
    that two kinds of core do not count as uncertainty; the classes themselves are kept in
    ``p_core`` and ``e_core``. ``cpu_mean`` only if the journal has CPU seconds: wall time is
    never put in its place."""
    from evodevo.campaign import measure, units as unit_keys
    from evodevo.campaign.progress import read_json
    root = Path(campaign_dir)
    manifest = read_json(root / "manifest.json", {})
    plan = manifest.get("plan")
    if not plan:
        raise localcfg.LocalConfigError(f"{root} is not a campaign directory (no manifest.json with a plan)")
    if stage not in JOURNAL_STAGES:
        raise localcfg.LocalConfigError(f"--stage must be one of {list(JOURNAL_STAGES)}, got {stage!r}")
    slots = len((manifest.get("worker_slots") or {}).get("slots") or ())
    if slots and slots != workers:
        raise localcfg.LocalConfigError(f"{root.name} ran {slots} workers, not {workers}: its timings do not hold for "
                                        f"another worker count (give --workers {slots})")
    core_kind = {core["logical_id"]: core.get("kind") for core in (manifest.get("topology") or {}).get("cores", ())}
    metrics = read_json(root / "phase_metrics.json", {})
    units = [u for u in unit_keys.plan_units(plan) if u["task"] == task
             and u["kind"] == (unit_keys.PHASE if stage == "main" else stage)]
    grid_of = {u["key"]: int((u["phase"]["runs"][0].get("config") or {}).get("grid_size") or 5)
               for u in unit_keys.plan_units(plan) if u["kind"] == unit_keys.PHASE and u["phase"].get("runs")}
    found = {}
    for unit in units:
        if stage == "main":
            budget = int(unit["phase"]["ppo_timesteps"])
            rows = _local_journal_rows(root, unit)
        else:
            budget = int(unit["stage"]["budget"])
            rows = _stage_rows(root, unit, next((grid_of[s["phase"]] for s in unit["stage"].get("sources", ())
                                                 if s.get("phase") in grid_of), 5))
        by_grid = {}
        for grid, cpu_s, result in rows:
            began, ended = result.get("started_at"), result.get("finished_at")
            wall = result.get("wall_clock_s") or result.get("wall_time_s")
            if wall is None and began and ended:
                wall = ended - began
            if not result.get("completed") or not isinstance(wall, (int, float)) or wall <= 0:
                continue
            ids = result.get("cpu_ids") or ()
            kinds = {core_kind.get(cpu) for cpu in ids}
            by_grid.setdefault(grid, []).append({
                "wall": float(wall), "cpu": cpu_s, "began": began, "ended": ended,
                "kind": kinds.pop() if len(kinds) == 1 else None})
        for grid, trainings in by_grid.items():
            entry = found.setdefault(grid, {"trainings": [], "steps": set(), "count": 0, "span": 0.0})
            entry["trainings"] += [{**t, "budget": budget} for t in trainings]
            entry["steps"].add(budget)
            timed = [t for t in trainings if t["began"] and t["ended"]]
            if not timed:
                continue
            times = metrics.get(unit["key"]) or {}
            left = times.get("started_at") or min(t["began"] for t in timed)
            right = times.get("ended_at") or max(t["ended"] for t in timed)
            # LAB2-W2: a single wave (no training began after another had ended), such as a calibration, has no
            # steady state; like a re-evaluation, its whole makespan is its rate. A multi-wave block never meets this.
            single_wave = max(t["began"] for t in timed) < min(t["ended"] for t in timed)
            if stage == "main" and not single_wave:  # a re-evaluation is a few waves: its whole makespan is its rate
                window = times.get("steady_state_window") or {}
                span = right - left
                left, right = (window.get("start", left + STEADY_FROM * span),
                               window.get("end", left + STEADY_TO * span))
            entry["count"] += sum(left <= t["ended"] <= right for t in timed)
            entry["span"] += right - left
    cells = {}
    for grid, entry in sorted(found.items()):
        trainings = entry["trainings"]
        if len(trainings) < MIN_JOURNAL_TRAININGS or entry["span"] <= 0 or not entry["count"]:
            continue
        per_million = [t["wall"] * MILLION / t["budget"] for t in trainings]
        classes = {}
        for t, value in zip(trainings, per_million):
            classes.setdefault(t["kind"], []).append(value)
        free = sum(len(v) - 1 for v in classes.values())
        spread = sum((len(v) - 1) * statistics.variance(v) for v in classes.values() if len(v) > 1)
        walls = [t["wall"] for t in trainings]
        cell = {"mean": round(statistics.mean(per_million), 1), "sd": round(math.sqrt(spread / free), 1) if free else 0.0}
        cpu = [t["cpu"] * MILLION / t["budget"] for t in trainings if isinstance(t["cpu"], (int, float)) and t["cpu"] > 0]
        if len(cpu) >= MIN_JOURNAL_TRAININGS:
            cell["cpu_mean"] = round(statistics.mean(cpu), 1)
        cell.update(source="journal", stage=stage, workers=int(workers), trainings=len(trainings),
                    trainings_per_day=round(entry["count"] / entry["span"] * 86400, 1))
        if len(entry["steps"]) == 1:
            cell["steps"] = next(iter(entry["steps"]))
        for name, q in (("p50", 0.5), ("p90", 0.9), ("p95", 0.95), ("max", 1.0)):
            cell[f"wall_{name}_s"] = round(measure.quantile(walls, q), 1)
        for kind, name in (("P", "p_core"), ("E", "e_core")):
            own = [t["wall"] for t in trainings if t["kind"] == kind]
            if own:
                cell[name] = {"trainings": len(own), "wall_mean_s": round(statistics.mean(own), 1),
                              "wall_p50_s": round(measure.quantile(own, 0.5), 1),
                              "wall_p95_s": round(measure.quantile(own, 0.95), 1)}
        cells[f"{task}|{grid}"] = cell
    if not cells:
        raise localcfg.LocalConfigError(f"{root.name} has fewer than {MIN_JOURNAL_TRAININGS} completed, timed "
                                        f"{stage} trainings of {task}")
    return cells


def _number(value) -> str:
    return f"{float(value):.1f}"


def _merged(existing: dict, new: dict) -> dict:
    """``new`` cells over ``existing`` ones. A bench never replaces a journal measurement: it only adds the
    CPU seconds a journal without them lacks."""
    cells = dict(existing)
    for key, value in new.items():
        old = cells.get(key)
        if old and old.get("source") == "journal" and value.get("source") != "journal":
            if value.get("cpu_mean") is not None:
                cells[key] = {"cpu_mean": value["cpu_mean"], **old}
            continue
        cells[key] = value
    return cells


def _flow(value: dict) -> str:
    parts = [f"mean: {_number(value['mean'])}", f"sd: {_number(value.get('sd', 0.0))}"]
    if value.get("cpu_mean") is not None:
        parts.append(f"cpu_mean: {_number(value['cpu_mean'])}")
    if value.get("source") == "journal":
        for name in ("source", "stage", *localcfg.JOURNAL_CELL_NUMBERS):
            if value.get(name) is not None:
                parts.append(f"{name}: {value[name]}")
        for name in ("p_core", "e_core"):
            if value.get(name):
                parts.append(f"{name}: {{{', '.join(f'{k}: {v}' for k, v in value[name].items())}}}")
    return "{" + ", ".join(parts) + "}"


def throughput_block(bench: dict, existing: dict | None = None, measured: str | None = None, cells=None) -> str:
    """The ``throughput:`` YAML block: this bench's cells (or ``cells``, as :func:`journal_cells` returns them)
    over the cells of ``existing`` (validated)."""
    existing = existing or {}
    cells = _merged(existing.get("seconds_per_million_steps") or {}, bench_cells(bench) if cells is None else cells)
    lines = ["throughput:",
             f"  measured: \"{measured or 'amend3 bench'}\"",
             f"  utilization: {float(existing.get('utilization', 1.0)):g}",
             f"  relative_error: {float(existing.get('relative_error', 0.1)):g}"]
    if existing.get("effective_workers"):
        lines.append(f"  effective_workers: {int(existing['effective_workers'])}")
    lines.append("  seconds_per_million_steps:")
    for cell, value in sorted(cells.items()):
        lines.append(f"    \"{cell}\": {_flow(value)}")
    return "\n".join(lines) + "\n"


def write_local_throughput(bench: dict, path, *, source: str = "amend3 bench", now=None, cells=None) -> dict:
    """Replace (or add) the ``throughput:`` block of the campaign.local.yaml at ``path``; returns the
    validated block. The file must exist; every other key must read back unchanged."""
    path = Path(path)
    if not path.is_file():
        raise localcfg.LocalConfigError(f"{path} does not exist: put this machine's campaign.local.yaml in place "
                                        "first (campaign.local.yaml.example is the template)")
    text = path.read_text(encoding="utf-8")
    before = localcfg.parse_yaml_subset(text, str(path))
    existing = localcfg.throughput_settings(before)
    stamp = (now or dt.datetime.now().astimezone()).strftime("%Y-%m-%d %H:%M")
    block = throughput_block(bench, existing, f"{source}, {stamp}", cells)
    new_text = localcfg.replace_top_level_block(text, localcfg.THROUGHPUT_KEY, block)
    after = localcfg.parse_yaml_subset(new_text, str(path))
    others = [k for k in set(before) | set(after) if k != localcfg.THROUGHPUT_KEY and before.get(k) != after.get(k)]
    if others:
        raise localcfg.LocalConfigError(f"refusing to write {path}: keys {sorted(others)} would change")
    settings = localcfg.throughput_settings(after)
    localcfg.normalize(after)  # the whole file must still be valid
    from evodevo.platform.files import atomic_write_text
    atomic_write_text(path, new_text)
    return settings


def plan_limits(plan) -> list:
    """[{unit, kind, task, grid, steps, cpu_limit_s}] of what ``plan`` trains; screened (pending) blocks
    have task None and the slot's candidates under ``candidates``."""
    from evodevo.campaign.a3_units_runtime import design_of
    rows = []
    grid_of = {}
    for phase in plan.phases:
        grid = int(phase.runs[0].config.get("grid_size") or 5) if phase.runs else 5
        grid_of[phase.key] = grid
        rows.append({"unit": phase.key, "kind": "block", "task": phase.task, "grid": grid,
                     "steps": int(phase.ppo_timesteps), "cpu_limit_s": phase.timeout_s})
    for stage in plan.stages or ():
        sources = [s.get("phase") for s in (stage.sources or ()) if isinstance(s, dict)]
        grid = next((grid_of[s] for s in sources if s in grid_of), 5)
        rows.append({"unit": stage.stage_id, "kind": "re-evaluation", "task": stage.task, "grid": grid,
                     "steps": int(stage.budget), "cpu_limit_s": stage.timeout_s})
    for pending in design_of(plan).get("pending_phases") or ():
        if pending.get("capacity"):  # Amendment 3.2 (d): task and budget known, limit set by amend3 capacity
            rows.append({"unit": pending["id"], "kind": "block", "task": pending["primary"],
                         "grid": int(pending["grid"]), "steps": int(pending["ppo_timesteps"]), "cpu_limit_s": None})
            continue
        rows.append({"unit": pending["id"], "kind": "screened block", "task": None, "grid": int(pending.get("grid", 5)),
                     "steps": None, "cpu_limit_s": None, "screen": pending.get("screen"),
                     "candidates": [pending.get("primary"), pending.get("fallback")]})
    return rows


def cpu_headroom(cell: dict, steps: int, limit: float | None) -> tuple:
    """CPU seconds for one training at this budget, and the limit divided by those seconds."""
    cpu = cell.get("cpu_mean")
    expected = cpu * steps / MILLION if cpu else None
    return expected, limit / expected if expected and limit else None


def headroom(limits: list, cells: dict) -> list:
    """Each known unit with its expected CPU seconds per training and limit/expected (None: unknown)."""
    out = []
    for row in limits:
        if row["task"] is None:
            out.append({**row, "cell": None, "cpu_s": None, "ratio": None})
            continue
        cell_key = f"{row['task']}|{row['grid']}"
        cell = cells.get(cell_key) or {}
        expected, ratio = cpu_headroom(cell, row["steps"], row.get("cpu_limit_s"))
        out.append({**row, "cell": cell_key, "has_cell": bool(cell), "cpu_s": expected, "ratio": ratio})
    return out


def headroom_lines(rows: list) -> list:
    lines = []
    for row in rows:
        if row["task"] is None:
            lines.append(f"  {row['unit']}: after screen {row.get('screen')} ({' or '.join(filter(None, row['candidates']))}); "
                         "CPU headroom uses the selected budget and limit once the screen is locked")
            continue
        limit = row.get("cpu_limit_s")
        cpu = row.get("cpu_s")
        ratio = row.get("ratio")
        cpu_text = f"{cpu:,.0f} s" if cpu else "n/a"
        limit_text = f"{limit:,.0f} s" if limit else "none"
        ratio_text = f"{ratio:.2f}" if ratio else "n/a"
        text = (f"  {row['unit']} ({row['task']} {row['grid']}x{row['grid']}, {row['steps']:,} steps): "
                f"CPU {cpu_text} per training, limit {limit_text}, ratio {ratio_text}")
        if not row.get("has_cell"):
            text += "  <-- no measured throughput for " + row["cell"]
        if row.get("ratio") is not None and row["ratio"] < HEADROOM_WARN_BELOW:
            text += f"  <-- below {HEADROOM_WARN_BELOW:g}: a CPU timeout would stop the campaign (F8b)"
        lines.append(text)
    return lines


def machine_config(machine: str, root=None):
    """The latest derived config of an F6 machine (campaign_a3_<m>[_rN].yaml), or None."""
    from .a3_alloc import existing_revisions, paths
    from .a3_io import ROOT
    revisions = existing_revisions(machine, root or ROOT)
    if not revisions:
        return None
    return paths(machine, max(revisions), root or ROOT)[0]
