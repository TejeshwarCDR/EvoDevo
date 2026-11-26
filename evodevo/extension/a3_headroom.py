"""F10: measured throughput and CPU-time headroom for an Amendment 3.1 machine.

- :func:`throughput_block` turns a bench result (``amend3 bench``) into the
  ``throughput:`` block of campaign.local.yaml (localcfg.throughput_settings),
  keeping cells measured earlier that this bench did not measure again;
  :func:`write_local_throughput` puts it into the untracked campaign.local.yaml,
  changing nothing else in that file.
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


def _number(value) -> str:
    return f"{float(value):.1f}"


def throughput_block(bench: dict, existing: dict | None = None, measured: str | None = None) -> str:
    """The ``throughput:`` YAML block: this bench's cells over the cells of ``existing`` (validated)."""
    existing = existing or {}
    cells = dict(existing.get("seconds_per_million_steps") or {})
    cells.update(bench_cells(bench))
    lines = ["throughput:",
             f"  measured: \"{measured or 'amend3 bench'}\"",
             f"  utilization: {float(existing.get('utilization', 1.0)):g}",
             f"  relative_error: {float(existing.get('relative_error', 0.1)):g}"]
    if existing.get("effective_workers"):
        lines.append(f"  effective_workers: {int(existing['effective_workers'])}")
    lines.append("  seconds_per_million_steps:")
    for cell, value in sorted(cells.items()):
        parts = [f"mean: {_number(value['mean'])}", f"sd: {_number(value.get('sd', 0.0))}"]
        if value.get("cpu_mean") is not None:
            parts.append(f"cpu_mean: {_number(value['cpu_mean'])}")
        lines.append(f"    \"{cell}\": {{{', '.join(parts)}}}")
    return "\n".join(lines) + "\n"


def write_local_throughput(bench: dict, path, *, source: str = "amend3 bench", now=None) -> dict:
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
    block = throughput_block(bench, existing, f"{source}, {stamp}")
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
