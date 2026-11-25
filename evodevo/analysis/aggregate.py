"""Load one or many run directories into a tidy per-evaluation DataFrame.

Works identically for every registered encoder, including Rule-Based: each
run_log.jsonl record only ever contains body-level data (fitness, validity,
body_hash, body_metrics()) and never a raw genome, so the Rule-Based arm's
variable-length, non-numeric genome (a DevelopmentalRuleGenome) never
reaches this loader in the first place -- there is nothing encoder-specific
here to crash on.
"""
from __future__ import annotations

import json
import os
from typing import Iterable

import numpy as np
import pandas as pd


def _safe_nanmean(values) -> float:
    """np.nanmean, but returns nan (quietly) instead of warning when every
    value is nan -- an arm that never reached a fitness threshold within
    its eval budget is an expected, reportable outcome, not a numerics bug."""
    values = np.asarray(values, dtype=float)
    if np.all(np.isnan(values)):
        return float("nan")
    return float(np.nanmean(values))


def _load_single_run(run_dir: str) -> pd.DataFrame:
    log_path = os.path.join(run_dir, "run_log.jsonl")
    meta_path = os.path.join(run_dir, "run_meta.json")

    with open(meta_path, "r") as f:
        meta = json.load(f)
    config = meta["config"]

    records = []
    with open(log_path, "r") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            records.append(json.loads(line))

    df = pd.DataFrame.from_records(records)
    # "encoder" carries arm identity (arm_id), not the bare registry class
    # name -- this is what disambiguates two arms sharing a registry class
    # (e.g. "rule_based" PRIMARY vs "rule_based_monotone") in every groupby
    # in this module and its downstream consumers (budget_curves.py,
    # plots.py, random_search_decomposition.py, report.py). Falls back to
    # the registry encoder name for run_meta.json logs written before the
    # arm_id field existed (arm_id == encoder for every such log, since only
    # single-variant arms existed then). The true registry class name is
    # still available separately as "registry_encoder", for any consumer
    # that specifically needs the encoder class rather than arm identity.
    df["encoder"] = config.get("arm_id", config["encoder"])
    df["registry_encoder"] = config["encoder"]
    df["task"] = config["task"]
    df["seed"] = config["seed"]
    # Defaults to "ea" for run logs predating the P7 strategy axis (random
    # search control) -- every such log was, in fact, an EA run.
    df["strategy"] = config.get("strategy", "ea")
    df["run_dir"] = run_dir
    return df


def load_runs(run_dirs: Iterable[str]) -> pd.DataFrame:
    """Load a collection of run directories (each containing run_log.jsonl and
    run_meta.json) into a single tidy DataFrame, one row per evaluation."""
    frames = [_load_single_run(d) for d in run_dirs]
    if not frames:
        return pd.DataFrame()
    return pd.concat(frames, ignore_index=True)


def discover_runs(root_dir: str) -> list:
    """Find every completed run (a directory containing run_meta.json) under root_dir."""
    run_dirs = []
    for dirpath, _dirnames, filenames in os.walk(root_dir):
        if "run_meta.json" in filenames:
            run_dirs.append(dirpath)
    return sorted(run_dirs)


def load_all_runs(root_dir: str) -> pd.DataFrame:
    return load_runs(discover_runs(root_dir))


def best_fitness_curve(run, *, valid_first=False):
    """Cumulative fitness in evaluation order. A3 leaves pre-valid points missing."""
    fitness = run["fitness"]
    if not valid_first:
        return fitness.cummax()
    return fitness.where(run["valid"].astype(bool)).cummax().ffill()


def per_seed_finals(df: pd.DataFrame, *, valid_first=False) -> dict:
    """{encoder: [final best-so-far fitness per seed, ...]}. Shared by
    three_way_table() and evodevo.analysis.statistics's pairwise
    comparisons, so both operate on exactly the same per-seed final-fitness
    definition."""
    result: dict = {}
    if df.empty:
        return result
    for encoder, enc_df in df.groupby("encoder"):
        finals = []
        for _seed, g in enc_df.groupby("seed"):
            g = g.sort_values("eval_index")
            best = best_fitness_curve(g, valid_first=valid_first).iloc[-1]
            # The no-valid marker participates in ranks below every valid return.
            finals.append(None if valid_first and pd.isna(best) else float(best))
        result[encoder] = finals
    return result


def three_way_table(df: pd.DataFrame, *, valid_first=False) -> pd.DataFrame:
    """Per-encoder summary for an N-way (not just two-way) comparison:
    final best fitness (mean +/- std across seeds), evaluations to reach
    50%/90% of the BEST ARM's final fitness (not a single hardcoded
    reference encoder -- there is no a priori "baseline" among N>=2 arms),
    validity rate, unique bodies explored, cache hit rate, and mean
    wall-clock per evaluation.
    """
    if df.empty:
        return pd.DataFrame()

    finals_by_encoder = per_seed_finals(df, valid_first=valid_first)
    numeric = {arm: [v for v in values if v is not None] for arm, values in finals_by_encoder.items()}
    best_arm_final = max((float(np.mean(values)) for values in numeric.values() if values), default=np.nan)

    rows = []
    for encoder, enc_df in df.groupby("encoder"):
        finals = numeric[encoder]
        evals_to_50, evals_to_90 = [], []

        for _seed, g in enc_df.groupby("seed"):
            g = g.sort_values("eval_index")
            best_so_far = best_fitness_curve(g, valid_first=valid_first)

            for threshold, bucket in ((0.5 * best_arm_final, evals_to_50), (0.9 * best_arm_final, evals_to_90)):
                hit = g.loc[(best_so_far >= threshold).values, "eval_index"]
                bucket.append(float(hit.iloc[0] + 1) if len(hit) else np.nan)

        rows.append(
            {
                "encoder": encoder,
                "n_seeds": int(enc_df["seed"].nunique()),
                **({"n_no_valid": len(finals_by_encoder[encoder]) - len(finals)} if valid_first else {}),
                "final_best_fitness_mean": float(np.mean(finals)) if finals else np.nan,
                "final_best_fitness_std": float(np.std(finals)) if finals else np.nan,
                "evaluations_to_50pct_of_best_arm_mean": _safe_nanmean(evals_to_50),
                "evaluations_to_90pct_of_best_arm_mean": _safe_nanmean(evals_to_90),
                "validity_rate": float(enc_df["valid"].mean()),
                "unique_bodies_explored": int(enc_df["body_hash"].nunique()),
                "cache_hit_rate": float(enc_df["cache_hit"].mean()) if "cache_hit" in enc_df.columns else float("nan"),
                "mean_wall_clock_s_per_eval": float(enc_df["wall_clock_s"].mean()),
            }
        )

    return pd.DataFrame(rows).sort_values("encoder").reset_index(drop=True)


def comparison_table(df: pd.DataFrame, reference_encoder: str = "direct") -> pd.DataFrame:
    """Per-encoder summary for the head-to-head comparison.

    "Evaluations to 50%/90% of the direct arm's final best" assumes the
    reference arm's final best fitness is positive (walking, not
    sentinel-dominated); if it is not, the 50%/90% thresholds are reported
    as-is but their "closer to the goal" interpretation no longer holds and
    this should be called out rather than read at face value.
    """
    if df.empty:
        return pd.DataFrame()

    reference_finals = []
    for _seed, g in df[df["encoder"] == reference_encoder].groupby("seed"):
        g = g.sort_values("eval_index")
        reference_finals.append(g["fitness"].cummax().iloc[-1])
    reference_best = float(np.mean(reference_finals)) if reference_finals else float("nan")

    rows = []
    for encoder, enc_df in df.groupby("encoder"):
        final_bests = []
        evals_to_50 = []
        evals_to_90 = []

        for _seed, g in enc_df.groupby("seed"):
            g = g.sort_values("eval_index")
            best_so_far = g["fitness"].cummax()
            final_bests.append(best_so_far.iloc[-1])

            for threshold, bucket in ((0.5 * reference_best, evals_to_50), (0.9 * reference_best, evals_to_90)):
                hit = g.loc[(best_so_far >= threshold).values, "eval_index"]
                bucket.append(float(hit.iloc[0] + 1) if len(hit) else np.nan)

        rows.append(
            {
                "encoder": encoder,
                "n_seeds": int(enc_df["seed"].nunique()),
                "final_best_fitness_mean": float(np.mean(final_bests)),
                "final_best_fitness_std": float(np.std(final_bests)),
                "evaluations_to_50pct_of_reference_mean": _safe_nanmean(evals_to_50),
                "evaluations_to_90pct_of_reference_mean": _safe_nanmean(evals_to_90),
                "validity_rate": float(enc_df["valid"].mean()),
                "cache_hit_rate": float(enc_df["cache_hit"].mean()) if "cache_hit" in enc_df.columns else float("nan"),
                "unique_bodies_explored": int(enc_df["body_hash"].nunique()),
                "mean_wall_clock_s_per_eval": float(enc_df["wall_clock_s"].mean()),
            }
        )

    return pd.DataFrame(rows).sort_values("encoder").reset_index(drop=True)


# --- run completeness (Amendment 3 section 4: complete runs only) ------------

RUN_FINAL = "run_final.json"  # written per run by the Amendment 3 scheduler


def _campaign_eval_budgets(campaign_root: str) -> dict:
    """{run_dir: eval_budget} from a campaign manifest's plan."""
    with open(os.path.join(campaign_root, "manifest.json"), "r") as f:
        manifest = json.load(f)
    budgets = {}
    for phase in manifest.get("plan", {}).get("phases", []):
        for run in phase.get("runs", []):
            # Grid-qualified for explicit grids (Amendment 3), arm/task/seed_N otherwise.
            from evodevo.campaign.progress import run_key
            run_dir = os.path.join(campaign_root, "runs", run_key(run, phase.get("task")))
            budgets[run_dir] = int(run["config"]["eval_budget"])
    return budgets


def run_completeness(run_dir: str, eval_budget=None) -> dict:
    """Whether a run used its full evaluation budget.

    An Amendment 3 run carries the answer in its final record
    (``run_final.json``, ``complete``). For any other run it is computed from
    the log: the number of distinct evaluation indices in ``run_log.jsonl``
    against ``eval_budget`` (given, or read from ``run_meta.json``)."""
    final_path = os.path.join(run_dir, RUN_FINAL)
    if os.path.isfile(final_path):
        with open(final_path, "r") as f:
            final = json.load(f)
        return {"run_dir": run_dir, "complete": bool(final["complete"]),
                "evaluations_used": int(final["evaluations_used"]),
                "eval_budget": int(final["eval_budget"]), "source": RUN_FINAL}
    if eval_budget is None:
        meta_path = os.path.join(run_dir, "run_meta.json")
        if os.path.isfile(meta_path):
            with open(meta_path, "r") as f:
                eval_budget = json.load(f)["config"].get("eval_budget")
    indices = set()
    log_path = os.path.join(run_dir, "run_log.jsonl")
    if os.path.isfile(log_path):
        with open(log_path, "r") as f:
            for line in f:
                if line.strip():
                    indices.add(json.loads(line)["eval_index"])
    used = len(indices)
    return {"run_dir": run_dir, "complete": eval_budget is not None and used >= int(eval_budget),
            "evaluations_used": used, "eval_budget": None if eval_budget is None else int(eval_budget),
            "source": "run_log"}


def complete_runs(source) -> list:
    """The run directories that used their full evaluation budget.

    ``source`` is a campaign directory (one holding ``manifest.json``; its
    plan gives each run's budget), a root directory to search with
    discover_runs(), or an iterable of run directories. A run with no
    determinable budget is never counted as complete."""
    if isinstance(source, (str, os.PathLike)):
        source = str(source)
        if os.path.isfile(os.path.join(source, "manifest.json")):
            budgets = _campaign_eval_budgets(source)
            return sorted(d for d, budget in budgets.items()
                          if os.path.isdir(d) and run_completeness(d, budget)["complete"])
        run_dirs = discover_runs(source)
    else:
        run_dirs = list(source)
    return [d for d in run_dirs if run_completeness(d)["complete"]]
