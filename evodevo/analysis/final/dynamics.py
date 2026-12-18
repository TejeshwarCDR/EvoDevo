"""E1 search dynamics and mechanism (registered secondary endpoints + labelled EXPLORATORY follow-ups)."""

from __future__ import annotations

import numpy as np
import pandas as pd

from . import stats as S
from .e1 import ARMS, TASKS, WALKER_TARGET
from .load import best_curve

FN = "evodevo/analysis/final/dynamics.py"


def run(e1):
    """Build the search-dynamics tables (curves, validity by generation, matched and parent-child analyses)."""
    P = e1.P
    T = e1.out["tables"]
    curves, per_run, by_gen, parent_child, matched = [], [], [], [], []
    walker_rows = []
    for task in TASKS:
        matrices = {}
        # A3.3a matched-valid: direct sets the common positive count.
        totals = {key: int(r["frame"]["valid"].sum()) for key, r in e1.runs.items() if key[0] == task}
        # runs without any valid body are excluded from the minimum and take the worst rank in tests
        m_valid = min(v for (_, arm, _), v in totals.items() if arm == "direct" and v > 0)
        m_distinct = min(
            int(r["frame"].loc[r["frame"]["valid"], "body_hash"].nunique())
            for key, r in e1.runs.items()
            if key[0] == task and totals[key] > 0
        )
        P.put(
            f"E1/{task}/matched/runs_without_valid",
            sum(1 for v in totals.values() if v == 0),
            files=[r["log"] for k, r in e1.runs.items() if k[0] == task],
            field="runs with zero valid evaluations in 300",
            fn=FN + ":run",
        )
        P.put(
            f"E1/{task}/matched/m_valid",
            m_valid,
            files=[r["log"] for k, r in e1.runs.items() if k[0] == task],
            field="minimum positive total of valid evaluations over the task's direct runs",
            fn=FN + ":run",
        )
        P.put(
            f"E1/{task}/matched/m_distinct",
            m_distinct,
            files=[r["log"] for k, r in e1.runs.items() if k[0] == task],
            field="min over the task's runs of distinct valid bodies",
            fn=FN + ":run",
        )
        for arm in ARMS:
            mats = []
            arm_rows = []
            for seed in e1.seeds(task, arm):
                r = e1.runs[(task, arm, seed)]
                fr = r["frame"]
                curve = best_curve(fr).to_numpy(float)
                mats.append(curve)
                valid = fr["valid"].to_numpy(bool)
                gen0 = fr[fr["generation"] == 0]
                n_valid = int(valid.sum())
                distinct = int(fr.loc[valid, "body_hash"].nunique())
                repeat_rate = 1 - distinct / n_valid if n_valid else None
                k = max((len(p) for p in fr["per_seed_fitness"] if isinstance(p, list)), default=1)
                # registered: evaluations to 90% of the arm's final median
                med = float(np.median(e1.finals[task][arm]))
                thr = 0.9 * med
                hit = np.nonzero(curve >= thr)[0]
                to90 = int(hit[0]) + 1 if len(hit) else None
                # matched-valid best (EXPLORATORY): best over the first m_valid valid evaluations
                vfit = fr.loc[valid, "fitness"].astype(float).to_numpy()
                best_mv = float(vfit[:m_valid].max()) if len(vfit) else None
                # matched-distinct best: best over the first m_distinct distinct valid bodies
                seen, best_md = set(), None
                for h, f in zip(fr.loc[valid, "body_hash"], vfit, strict=True):
                    if h not in seen:
                        seen.add(h)
                        best_md = f if best_md is None else max(best_md, f)
                    if len(seen) >= m_distinct:
                        break
                row = {
                    "task": task,
                    "arm": arm,
                    "seed": seed,
                    "validity_gen0": float(gen0["valid"].mean()),
                    "validity_run": float(valid.mean()),
                    "valid_evaluations": n_valid,
                    "invalid_evaluations": int((~valid).sum()),
                    "distinct_valid_bodies": distinct,
                    "repeat_rate": repeat_rate,
                    "ppo_trainings": n_valid * k,
                    "K": k,
                    "best_at_300": float(curve[-1]),
                    "evals_to_90pct_arm_median": to90,
                    "arm_final_median": med,
                    "best_matched_valid": best_mv,
                    "best_matched_distinct": best_md,
                }
                if task == "Walker-v0":
                    hit = fr[(fr["valid"]) & (fr["fitness"].astype(float) >= WALKER_TARGET)]
                    first = hit.iloc[0] if len(hit) else None
                    row.update(
                        {
                            "evals_to_10_total": int(first["eval_index"]) + 1 if first is not None else None,
                            "evals_to_10_valid": int(first["evals_valid_cumulative"]) if first is not None else None,
                            "best_at_200": float(curve[199]),
                            "best_valid_at_200": float(fr.loc[(fr["eval_index"] < 200) & fr["valid"], "fitness"].max())
                            if ((fr["eval_index"] < 200) & fr["valid"]).any()
                            else None,
                        }
                    )
                base = f"E1/{task}/dyn/{arm}/s{seed}"
                for kk, v in row.items():
                    if kk in ("task", "arm", "seed"):
                        continue
                    P.put(f"{base}/{kk}", v, files=[r["log"]], field=kk, fn=FN + ":run")
                row["id"] = base
                arm_rows.append(row)
                # parent-child (EXPLORATORY): valid child with a valid parent in the same run
                fit_by_gid = dict(zip(fr["genome_id"], fr["fitness"].astype(float), strict=True))
                valid_by_gid = dict(zip(fr["genome_id"], fr["valid"], strict=True))
                for _gid, pid, f, v in zip(
                    fr["genome_id"], fr["parent_id"], fr["fitness"].astype(float), fr["valid"], strict=True
                ):
                    if pid is None or pd.isna(pid) or not v:
                        continue
                    pid = int(pid)
                    if pid in fit_by_gid and valid_by_gid.get(pid):
                        parent_child.append(
                            {"task": task, "arm": arm, "seed": seed, "parent": fit_by_gid[pid], "child": f}
                        )
            matrices[arm] = np.stack(mats)
            per_run += arm_rows
            # arm summaries
            for kk in (
                "validity_gen0",
                "validity_run",
                "distinct_valid_bodies",
                "repeat_rate",
                "valid_evaluations",
                "evals_to_90pct_arm_median",
                "best_matched_valid",
                "best_matched_distinct",
                "ppo_trainings",
            ):
                vals = [x[kk] for x in arm_rows if x[kk] is not None]
                d = S.describe(vals)
                d["n_missing"] = len(arm_rows) - len(vals)
                for k2, v in d.items():
                    P.put(
                        f"E1/{task}/dyn/{arm}/{kk}/{k2}",
                        v,
                        files=[e1.runs[(task, arm, s)]["log"] for s in e1.seeds(task, arm)],
                        field=kk,
                        fn=FN + ":run",
                        derived=[x["id"] + "/" + kk for x in arm_rows],
                    )
            if task == "Walker-v0":
                for kk in ("evals_to_10_total", "evals_to_10_valid", "best_at_200"):
                    vals = [x[kk] for x in arm_rows if x[kk] is not None]
                    d = S.describe(vals)
                    d["n_reached"] = len(vals)
                    for k2, v in d.items():
                        P.put(
                            f"E1/{task}/dyn/{arm}/{kk}/{k2}",
                            v,
                            files=[e1.runs[(task, arm, s)]["log"] for s in e1.seeds(task, arm)],
                            field=kk,
                            fn=FN + ":run",
                        )
                walker_rows += arm_rows
            # validity by generation (registered secondary endpoint): median over seeds
            for g in range(20):
                vals = []
                uniq = []
                for seed in e1.seeds(task, arm):
                    fr = e1.runs[(task, arm, seed)]["frame"]
                    gfr = fr[fr["generation"] == g]
                    if len(gfr):
                        vals.append(float(gfr["valid"].mean()))
                        uniq.append(int(gfr.loc[gfr["valid"], "body_hash"].nunique()))
                if vals:
                    by_gen.append(
                        {
                            "task": task,
                            "arm": arm,
                            "generation": g,
                            "n_runs": len(vals),
                            "validity_median": float(np.median(vals)),
                            "validity_q25": float(np.quantile(vals, 0.25)),
                            "validity_q75": float(np.quantile(vals, 0.75)),
                            "unique_valid_median": float(np.median(uniq)),
                        }
                    )
        # curves (median + IQR, registered convention)
        for arm, mat in matrices.items():
            med = np.median(mat, axis=0)
            q25, q75 = np.quantile(mat, [0.25, 0.75], axis=0)
            for i in range(mat.shape[1]):
                curves.append(
                    {
                        "task": task,
                        "arm": arm,
                        "evaluation": i + 1,
                        "median": float(med[i]),
                        "q25": float(q25[i]),
                        "q75": float(q75[i]),
                        "n_runs": mat.shape[0],
                    }
                )
        # matched-valid exploratory pairwise
        mv = {arm: [x["best_matched_valid"] for x in per_run if x["task"] == task and x["arm"] == arm] for arm in ARMS}
        md = {
            arm: [x["best_matched_distinct"] for x in per_run if x["task"] == task and x["arm"] == arm] for arm in ARMS
        }
        for label, data in (("matched_valid", mv), ("matched_distinct", md)):
            _, pw = S.registered_stats(data)
            for row in pw:
                base = f"E1/{task}/{label}/pair/{row['arm_a']}-vs-{row['arm_b']}"
                for kk in ("p_raw", "p_holm", "a12", "a12_ci_low", "a12_ci_high"):
                    P.put(
                        f"{base}/{kk}",
                        row[kk],
                        files=[e1.runs[x]["log"] for x in e1.runs if x[0] == task],
                        field=f"{label} (EXPLORATORY) {kk}",
                        fn="milestone._stats via " + FN,
                    )
                matched.append(
                    {
                        "task": task,
                        "endpoint": label,
                        **{
                            k: row[k] for k in ("arm_a", "arm_b", "p_raw", "p_holm", "a12", "a12_ci_low", "a12_ci_high")
                        },
                        "id": base,
                    }
                )
            for arm in ARMS:
                P.put(
                    f"E1/{task}/{label}/{arm}/median",
                    float(np.median([v for v in data[arm] if v is not None])),
                    files=[e1.runs[(task, arm, s)]["log"] for s in e1.seeds(task, arm)],
                    field=f"median {label} best (EXPLORATORY)",
                    fn=FN,
                )
        # fitness vs distinct valid trainings (EXPLORATORY), pooled over the task's runs
        xs = [x["distinct_valid_bodies"] for x in per_run if x["task"] == task]
        ys = [x["best_at_300"] for x in per_run if x["task"] == task]
        P.put(
            f"E1/{task}/distinct_vs_best/spearman",
            S.spearman(xs, ys),
            files=[r["log"] for k, r in e1.runs.items() if k[0] == task],
            field="Spearman(distinct valid bodies, best at 300) over all runs of the task (EXPLORATORY)",
            fn=FN,
        )
        for arm in ARMS:
            xa = [x["distinct_valid_bodies"] for x in per_run if x["task"] == task and x["arm"] == arm]
            ya = [x["best_at_300"] for x in per_run if x["task"] == task and x["arm"] == arm]
            P.put(
                f"E1/{task}/distinct_vs_best/{arm}/spearman",
                S.spearman(xa, ya),
                files=[e1.runs[(task, arm, s)]["log"] for s in e1.seeds(task, arm)],
                field="within-arm Spearman (EXPLORATORY)",
                fn=FN,
            )
    # parent-child correlation summary
    pc_rows = []
    pc = pd.DataFrame(parent_child)
    for (task, arm), g in pc.groupby(["task", "arm"]):
        rho = S.spearman(g["parent"].tolist(), g["child"].tolist())
        per_seed = [S.spearman(h["parent"].tolist(), h["child"].tolist()) for _, h in g.groupby("seed") if len(h) > 3]
        row = {
            "task": task,
            "arm": arm,
            "pairs": len(g),
            "spearman_pooled": rho,
            "spearman_per_run_median": float(np.nanmedian(per_seed)) if per_seed else None,
            "runs_with_pairs": len(per_seed),
        }
        for kk, v in row.items():
            if kk in ("task", "arm"):
                continue
            P.put(
                f"E1/{task}/parent_child/{arm}/{kk}",
                v,
                files=[e1.runs[(task, arm, s)]["log"] for s in e1.seeds(task, arm)],
                field="valid child vs valid parent fitness (EXPLORATORY)",
                fn=FN,
            )
        pc_rows.append(row)
    # A3.1 consistency: the Walker seeds 0-4 'evaluations to reach 10.0' table it quotes
    T["e1_curves"] = curves
    T["e1_dynamics_per_run"] = per_run
    T["e1_validity_by_generation"] = by_gen
    T["e1_parent_child"] = pc_rows
    T["e1_matched_pairwise"] = matched
    e1.curve_mats = {}
    return e1
