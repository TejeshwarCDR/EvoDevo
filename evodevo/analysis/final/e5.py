"""E5: PPO-free encoding study across grid sizes (results/a3/grid_study)."""

from __future__ import annotations

import gc
import json
from pathlib import Path

from .common import sha256_file

FN = "evodevo/analysis/final/e5.py"
SIZES = (5, 7, 9, 11)
ARMS = ("direct", "direct_v", "nca", "rule_based")


def _strip(stats):
    return {k: v for k, v in (stats or {}).items() if k not in ("raw", "histogram")}


def run(prov, grid_dir, decisions_path):
    """Summarize the E5 grid-study records per grid size and arm, with provenance."""
    P = prov
    grid_dir = Path(grid_dir)
    decisions = json.loads(Path(decisions_path).read_text())
    expected_sha = decisions["provenance"].get("raw_sha256", {})
    if any(not (grid_dir / f"grid_{size}.json").is_file() for size in SIZES):
        return None
    rows, checks, metrics_rows = [], [], []
    status_by_size = {}
    for size in SIZES:
        path = grid_dir / f"grid_{size}.json"
        digest = sha256_file(path)
        ok = expected_sha.get(path.name) == digest
        if not ok:
            raise ValueError(f"E5 grid {size} checksum differs from the decision record")
        checks.append(
            {
                "grid": size,
                "present": True,
                "sha256": digest,
                "matches_decision_record": ok,
                "bytes": path.stat().st_size,
            }
        )
        P.put(
            f"E5/g{size}/raw_sha256_matches_record",
            ok,
            files=[path, decisions_path],
            field="sha256(grid_N.json) == A3_GRID_DECISIONS.json provenance.raw_sha256",
            fn=FN + ":run",
        )
        with path.open("r", encoding="utf-8") as handle:
            data = json.load(handle)
        status = data.get("status")
        status_by_size[size] = status
        P.put(f"E5/g{size}/dev_steps", data.get("dev_steps"), files=[path], field="dev_steps (shared T)", fn=FN)
        for arm in ARMS:
            a = data.get("arms", {}).get(arm)
            if a is None:
                raise ValueError(f"E5 grid {size} is missing a registered arm")
            rnd = a["random"]
            mut = a.get("mutation_displacement") or {}
            walks = a.get("walks") or {}
            gen0 = a.get("gen0_cost") or {}
            acc = a.get("accepted_mutation_displacement") or {}
            calib = a.get("calibration") or {}
            row = {
                "grid": size,
                "arm": arm,
                "random_n": rnd["n"],
                "random_valid": rnd["valid"],
                "validity": rnd["validity"],
                "distinct_valid_bodies": rnd["distinct_valid_bodies"],
                "fail_disconnected": rnd["failure_counts_nonexclusive"].get("disconnected"),
                "fail_no_actuator": rnd["failure_counts_nonexclusive"].get("no_actuator"),
                "fail_too_few_voxels": rnd["failure_counts_nonexclusive"].get("too_few_voxels"),
                "parents_requested": a["parent_sampling"]["requested"],
                "parents_collected": a["parent_sampling"]["collected"],
                "parent_draws": a["parent_sampling"]["draws"],
                "mutation_param": json.dumps(a.get("measurement_mutation"), sort_keys=True),
                "settings_status": a.get("measurement_settings_status", "DEPLOYED_5x5" if size == 5 else None),
                "calibration_status": calib.get("status") if size != 5 else "n/a (deployed 5x5 calibration)",
                "mut_mean": mut.get("mean"),
                "mut_median": mut.get("median"),
                "mut_sd": mut.get("std"),
                "mut_n": mut.get("n"),
                "mut_neutral_share": mut.get("neutral_share"),
                "accepted_mut_mean": acc.get("mean"),
                "accepted_mut_neutral_share": acc.get("neutral_share"),
                "accepted_rejected_draws": acc.get("rejected_draws"),
                "walk_distinct_valid_mean": (walks.get("distinct_valid_bodies") or {}).get("mean"),
                "walk_distinct_valid_median": (walks.get("distinct_valid_bodies") or {}).get("median"),
                "walks": walks.get("requested_walks"),
                "walk_steps": walks.get("steps"),
                "gen0_draws": gen0.get("draws"),
                "gen0_collected": gen0.get("collected"),
                "gen0_draws_per_valid": gen0.get("draws_per_valid"),
                "gen0_right_censored": gen0.get("right_censored"),
                "gen0_sampler": gen0.get("gen0_sampler"),
                "genome_bits_mean": (rnd.get("genome_bits") or {}).get("mean"),
                "genome_bits_median": (rnd.get("genome_bits") or {}).get("median"),
                "genome_storage_bits": (rnd.get("genome_bits") or {}).get("storage_bits"),
            }
            for k, v in row.items():
                if k in ("grid", "arm"):
                    continue
                P.put(f"E5/g{size}/{arm}/{k}", v, files=[path], field=k, fn=FN + ":run")
            row["grid_status"] = status
            rows.append(row)
            for metric, st in (rnd.get("prior_structure") or {}).items():
                st = _strip(st)
                metrics_rows.append({"grid": size, "arm": arm, "metric": metric, **st})
                for k in ("mean", "median"):
                    if k in st:
                        P.put(
                            f"E5/g{size}/{arm}/prior/{metric}/{k}",
                            st[k],
                            files=[path],
                            field=f"random valid bodies: {metric} {k}",
                            fn=FN,
                        )
        del data
        gc.collect()
    return {
        "rows": rows,
        "checks": checks,
        "prior_metrics": metrics_rows,
        "status": status_by_size,
        "decision_status": {int(k): v["provenance"]["status"] for k, v in decisions["grids"].items()},
    }
