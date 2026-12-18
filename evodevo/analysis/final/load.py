"""Loading campaign data (read-only)."""

from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path

import numpy as np
import pandas as pd

from .common import read_jsonl

KEEP = (
    "eval_index",
    "generation",
    "fitness",
    "valid",
    "body_hash",
    "body",
    "evals_valid_cumulative",
    "evals_spent",
    "cache_hit",
    "per_seed_fitness",
    "per_seed_completed",
    "reason_category",
    "reason",
    "parent_id",
    "genome_id",
    "infra_failure_count",
    "occupied_count",
    "actuator_fraction",
    "horizontal_symmetry_score",
    "vertical_symmetry_score",
    "rigid_count",
    "soft_count",
    "h_act_count",
    "v_act_count",
    "empty_count",
    "largest_component_size",
    "wall_clock_s",
    "best_fitness_so_far",
    "evals_invalid_cumulative",
    "evals_cache_hit_cumulative",
    "aggregation",
)


def find_campaigns(data_roots):
    """{campaign_id: [dirs]} for every manifest.json found under results/campaign of each data root,
    or directly under a root (a copied campaign folder)."""
    found = {}
    for root in data_roots:
        root = Path(root)
        candidates = []
        for base in (root / "results" / "campaign", root / "campaign", root):
            if base.is_dir():
                candidates += [p for p in sorted(base.iterdir()) if p.is_dir()]
        if (root / "manifest.json").is_file():
            candidates.append(root)
        for directory in candidates:
            manifest = directory / "manifest.json"
            if not manifest.is_file():
                continue
            try:
                cid = json.loads(manifest.read_text()).get("campaign_id", directory.name)
            except (OSError, ValueError):
                continue
            found.setdefault(cid, [])
            if directory.resolve() not in [d.resolve() for d in found[cid]]:
                found[cid].append(directory)
    return found


def find_grid_study(data_roots):
    """Return the first E5 grid-study directory found under the data roots, or None."""
    for root in data_roots:
        for base in (
            Path(root) / "results" / "a3" / "grid_study",
            Path(root) / "a3" / "grid_study",
            Path(root) / "grid_study",
        ):
            if (base / "grid_5.json").is_file():
                return base
    return None


def load_run(run_dir):
    """Load a run's per-genome log as a data frame in evaluation order."""
    rows = []
    for rec in read_jsonl(Path(run_dir) / "run_log.jsonl"):
        rows.append({k: rec.get(k) for k in KEEP})
    frame = pd.DataFrame(rows)
    if not frame.empty:
        frame = frame.sort_values("eval_index").reset_index(drop=True)
        frame["valid"] = frame["valid"].astype(bool)
    return frame


def load_generation_log(run_dir):
    """Return a run's per-generation log records as a list (empty if the log is absent)."""
    path = Path(run_dir) / "generation_log.jsonl"
    return list(read_jsonl(path)) if path.is_file() else []


def e1_sources(manifest, campaign_dir, campaigns):
    """Run directories that E1 pools per task, from the a2-production manifest's registered merge spec
    (Amendment 2 (d)/(j)): {task: [(arm, seed, run_dir, provenance_label)]} and the monotone contrast."""
    plan = manifest["plan"]
    spec = plan["amendment2"]
    original = spec["original_campaign"]
    original_dirs = campaigns.get(original["id"], [])
    if not original_dirs:
        raise FileNotFoundError(f"original campaign {original['id']} not found under the data roots")
    original_dir = original_dirs[0]
    tasks = {}
    contrast = {}
    final_phase_for_task = {}
    for item in spec["phases"]:
        if item["package"]["label"] == "FINAL":
            final_phase_for_task[item["task"]] = item
    phases = {p["phase_id"]: p for p in plan["phases"]}
    for task, item in final_phase_for_task.items():
        out = []
        for entry in item["package"]["merge"]:
            if "phase" in entry:
                phase = phases[entry["phase"]]
                for run in phase["runs"]:
                    out.append(
                        (
                            run["arm"],
                            int(run["seed"]),
                            Path(campaign_dir) / "runs" / run["arm"] / task / f"seed_{run['seed']}",
                            f"a2-production phase {entry['phase']}",
                        )
                    )
            else:
                for arm in entry["arms"]:
                    for seed in entry["seeds"]:
                        out.append(
                            (
                                arm,
                                int(seed),
                                Path(original_dir) / "runs" / arm / task / f"seed_{seed}",
                                f"original campaign {original['id']} (commit {original['git_commit'][:7]})",
                            )
                        )
                if item["package"].get("monotone_contrast"):
                    contrast[task] = [
                        (
                            arm,
                            int(seed),
                            Path(original_dir) / "runs" / arm / task / f"seed_{seed}",
                            f"original campaign {original['id']}",
                        )
                        for arm in ("rule_based", "rule_based_monotone")
                        for seed in entry["seeds"]
                    ]
        tasks[task] = sorted(out, key=lambda r: (r[0], r[1]))
    return tasks, contrast, original_dir


def registered_sources_check(campaign_dir, manifest, original_dir):
    """Compare the merge with the registered resolver using the selected original data root."""
    from evodevo.campaign import a2_report

    plan = deepcopy(manifest["plan"])
    plan["amendment2"]["original_campaign"]["path"] = str(original_dir.resolve())
    return {
        item["task"]: sorted(
            path.resolve() for path, _ in a2_report.phase_sources(campaign_dir, plan, item["id"])["runs"]
        )
        for item in plan["amendment2"]["phases"]
        if item["package"]["label"] == "FINAL"
    }


def load_stage_rows(campaign_dir, kind):
    """Settled re-training rows (latest per key), via the registered reader."""
    from evodevo.campaign.amend2 import OUTPUT_FILES, latest_rows, settled

    rows = [row for _key, row in latest_rows(Path(campaign_dir) / OUTPUT_FILES[kind]).items()]
    return [r for r in rows if settled(r)], Path(campaign_dir) / OUTPUT_FILES[kind]


def best_curve(frame, valid_first=False):
    """Return the best-so-far fitness curve of a run frame."""
    from evodevo.analysis.aggregate import best_fitness_curve

    return best_fitness_curve(frame, valid_first=valid_first)


def champion_row(frame, valid_first=False):
    """Milestone champion: max recorded fitness, ties to the lowest evaluation index
    (``idxmax`` returns the first maximum in eval order); A3 ranking: valid first."""
    from evodevo.campaign.milestone import _best_row

    ordered = frame.sort_values("eval_index")
    if valid_first:
        ordered = ordered.assign(seed=0)
    return _best_row(ordered, valid_first=valid_first)


def body_array(body):
    """Return a stored body as a NumPy integer grid."""
    return np.asarray(body, dtype=int)
