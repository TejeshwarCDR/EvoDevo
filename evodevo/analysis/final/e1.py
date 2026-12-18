"""E1 (a2-production, pooled with the original campaign's seeds 0-4 as Amendment 2 (d)/(j) registers)."""

from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np
import pandas as pd

from . import stats as S
from .load import best_curve, e1_sources, load_run, load_stage_rows

FN = "evodevo/analysis/final/e1.py"
TASKS = ("Walker-v0", "UpStepper-v0", "ObstacleTraverser-v1")
ARMS = ("direct", "nca", "rule_based")
TIER = {"Walker-v0": "easy", "UpStepper-v0": "medium", "ObstacleTraverser-v1": "hard"}
WALKER_TARGET = 10.0


class E1:
    """E1 analysis over the original and Amendment 2 campaigns: loading, primary endpoint, contrast and reliability."""

    def __init__(self, prov, campaigns, repo):
        self.P = prov
        self.repo = Path(repo)
        self.campaigns = campaigns
        self.a2_dir = campaigns["a2-production"][0]
        self.manifest_path = self.a2_dir / "manifest.json"
        self.manifest = json.loads(self.manifest_path.read_text())
        self.sources, self.contrast_sources, self.original_dir = e1_sources(self.manifest, self.a2_dir, campaigns)
        self.original_manifest_path = Path(self.original_dir) / "manifest.json"
        self.runs = {}  # (task, arm, seed) -> dict(frame, dir, label, log)
        self.mono = {}  # (task, arm, seed) -> same, contrast runs (seeds 0-4)
        self.out = {"tables": {}, "figures": {}}

    # ------------------------------------------------------------------ loading
    def load(self):
        """Load every E1 and monotone-contrast run frame from the campaign sources."""
        for task, entries in self.sources.items():
            for arm, seed, run_dir, label in entries:
                frame = load_run(run_dir)
                self.runs[(task, arm, seed)] = {
                    "frame": frame,
                    "dir": Path(run_dir),
                    "label": label,
                    "log": Path(run_dir) / "run_log.jsonl",
                }
        for task, entries in self.contrast_sources.items():
            for arm, seed, run_dir, label in entries:
                key = (task, arm, seed)
                if arm == "rule_based" and key in self.runs:
                    self.mono[key] = self.runs[key]
                    continue
                frame = load_run(run_dir)
                self.mono[key] = {
                    "frame": frame,
                    "dir": Path(run_dir),
                    "label": label,
                    "log": Path(run_dir) / "run_log.jsonl",
                }
        return self

    def seeds(self, task, arm, pool=None):
        """Return the sorted seeds available for one task and arm in a run pool."""
        pool = self.runs if pool is None else pool
        return sorted(s for (t, a, s) in pool if t == task and a == arm)

    # ------------------------------------------------------------------ primary endpoint
    def primary(self):
        """Compute the registered primary endpoint (best fitness at 300 evaluations) and its tests."""
        P = self.P
        rows, pair_rows, omni_rows = [], [], []
        finals_all = {}
        for task in TASKS:
            finals = {}
            for arm in ARMS:
                vals = []
                for seed in self.seeds(task, arm):
                    run = self.runs[(task, arm, seed)]
                    curve = best_curve(run["frame"])
                    value = float(curve.iloc[-1])
                    vf = best_curve(run["frame"], valid_first=True).iloc[-1]
                    pid = f"E1/{task}/primary/{arm}/s{seed}"
                    P.put(
                        pid,
                        value,
                        files=[run["log"]],
                        field="max(fitness) over eval_index 0..299 "
                        "(best_fitness_curve(valid_first=False).iloc[-1], aggregate.per_seed_finals)",
                        fn=f"{FN}:E1.primary",
                    )
                    P.put(
                        f"E1/{task}/primary_validfirst/{arm}/s{seed}",
                        None if pd.isna(vf) else float(vf),
                        files=[run["log"]],
                        field="best valid fitness (Amendment 3 ranking: invalid below valid)",
                        fn=f"{FN}:E1.primary",
                    )
                    vals.append(value)
                    rows.append(
                        {
                            "task": task,
                            "tier": TIER[task],
                            "arm": arm,
                            "seed": seed,
                            "provenance": run["label"],
                            "best_at_300": value,
                            "best_valid": None if pd.isna(vf) else float(vf),
                            "evaluations": len(run["frame"]),
                            "id": pid,
                        }
                    )
                finals[arm] = vals
                d = S.describe(vals)
                for k, v in d.items():
                    P.put(
                        f"E1/{task}/primary/{arm}/{k}",
                        v,
                        files=[self.runs[(task, arm, s)]["log"] for s in self.seeds(task, arm)],
                        field="per-run best at evaluation 300",
                        fn=f"{FN}:E1.primary -> stats.describe",
                        derived=[f"E1/{task}/primary/{arm}/s{s}" for s in self.seeds(task, arm)],
                    )
            finals_all[task] = finals
            omnibus, pairwise = S.registered_stats(finals)
            files = [self.runs[k]["log"] for k in self.runs if k[0] == task]
            P.put(
                f"E1/{task}/kw/H",
                omnibus["statistic"],
                files=files,
                field="Kruskal-Wallis H over 3 arms",
                fn="evodevo.campaign.milestone._stats (registered) via " + FN,
            )
            P.put(
                f"E1/{task}/kw/p",
                omnibus["p"],
                files=files,
                field="Kruskal-Wallis p (chi2, df 2)",
                fn="evodevo.campaign.milestone._stats (registered) via " + FN,
            )
            sk = S.scipy_kruskal([finals[a] for a in sorted(finals)])
            if sk:
                P.put(
                    f"E1/{task}/kw/scipy_p",
                    sk["p"],
                    files=files,
                    field="scipy.stats.kruskal p",
                    fn=f"{FN}:E1.primary -> scipy",
                )
            omni_rows.append(
                {
                    "task": task,
                    "H": omnibus["statistic"],
                    "p": omnibus["p"],
                    "scipy_H": sk and sk["H"],
                    "scipy_p": sk and sk["p"],
                }
            )
            for row in pairwise:
                a, b = row["arm_a"], row["arm_b"]
                base = f"E1/{task}/pair/{a}-vs-{b}"
                u_ex, p_ex = S.exact_mann_whitney(finals[a], finals[b])
                u_pr, p_pr = S.mw_protocol(finals[a], finals[b])
                _, _, method = S.mw_registered(finals[a], finals[b])
                sc = S.scipy_mw(finals[a], finals[b]) or {}
                lo90, hi90 = S.a12_ci(finals[a], finals[b], level=0.90)
                for key, val, fld in (
                    ("U", row["u"], "Mann-Whitney U (rank sum - n(n+1)/2), arm_a"),
                    ("p_registered", row["p_raw"], f"milestone._mann_whitney p ({method})"),
                    ("p_holm_task", row["p_holm"], "Holm over the task's 3 pairs (registered primary family)"),
                    ("p_exact", p_ex, "exact permutation p with ties (DP enumeration)"),
                    ("p_protocol_normal", p_pr, "analysis/statistics.mann_whitney_u normal approx"),
                    ("a12", row["a12"], "Vargha-Delaney A12 = P(arm_a > arm_b) + 0.5 P(tie)"),
                    ("a12_ci95_lo", row["a12_ci_low"], "bootstrap 95% (seed 0, 4000) lower"),
                    ("a12_ci95_hi", row["a12_ci_high"], "bootstrap 95% (seed 0, 4000) upper"),
                    ("a12_ci90_lo", lo90, "bootstrap 90% (seed 0, 4000) lower"),
                    ("a12_ci90_hi", hi90, "bootstrap 90% (seed 0, 4000) upper"),
                ):
                    P.put(
                        f"{base}/{key}",
                        val,
                        files=files,
                        field=fld,
                        fn=(
                            "evodevo.campaign.milestone._stats (registered) via "
                            if key in ("U", "p_registered", "p_holm_task", "a12", "a12_ci95_lo", "a12_ci95_hi")
                            else ""
                        )
                        + FN,
                        derived=[f"E1/{task}/primary/{x}/s{s}" for x in (a, b) for s in self.seeds(task, x)],
                    )
                for key, val in sc.items():
                    P.put(f"{base}/scipy_{key}", val, files=files, field=f"scipy {key}", fn=f"{FN}:E1.primary -> scipy")
                pair_rows.append(
                    {
                        "task": task,
                        "arm_a": a,
                        "arm_b": b,
                        "n_a": len(finals[a]),
                        "n_b": len(finals[b]),
                        "U": row["u"],
                        "p_registered": row["p_raw"],
                        "p_method_registered": method,
                        "p_holm_task": row["p_holm"],
                        "p_exact": p_ex,
                        "p_protocol_normal": p_pr,
                        "scipy_asymptotic_no_cc": sc.get("asymptotic_no_cc_p"),
                        "scipy_exact": sc.get("exact_p"),
                        "scipy_permutation": sc.get("permutation_exact_p"),
                        "a12": row["a12"],
                        "a12_ci95": [row["a12_ci_low"], row["a12_ci_high"]],
                        "a12_ci90": [lo90, hi90],
                        "id": base,
                    }
                )
        # ---- reversed A12 (developmental arm over direct) for prose, and scipy agreement
        for r in pair_rows:
            if r["arm_a"] == "direct":
                P.put(
                    f"E1/{r['task']}/a12_over_direct/{r['arm_b']}",
                    1 - r["a12"],
                    files=[self.runs[k]["log"] for k in self.runs if k[0] == r["task"]],
                    field=f"1 - A12(direct vs {r['arm_b']}) = P({r['arm_b']} > direct) + 0.5 P(tie)",
                    fn=FN + ":E1.primary",
                    derived=[f"{r['id']}/a12"],
                )
        sc_rows = [r for r in pair_rows if r["scipy_asymptotic_no_cc"] is not None]
        if sc_rows:
            P.put(
                "E1/scipy/max_abs_diff_registered_vs_asymptotic",
                max(abs(r["p_registered"] - r["scipy_asymptotic_no_cc"]) for r in sc_rows),
                files=[self.runs[k]["log"] for k in self.runs],
                field="max |p_registered - scipy asymptotic (no cc)|",
                fn=FN + ":E1.primary",
            )
            P.put(
                "E1/scipy/max_abs_diff_exact_vs_permutation",
                max(abs(r["p_exact"] - r["scipy_permutation"]) for r in sc_rows if r["scipy_permutation"] is not None),
                files=[self.runs[k]["log"] for k in self.runs],
                field="max |p_exact - scipy permutation_test exact|",
                fn=FN + ":E1.primary",
            )
            P.put(
                "E1/scipy/pairs_without_ties",
                sum(1 for r in sc_rows if r["scipy_exact"] is not None),
                files=[self.runs[k]["log"] for k in self.runs],
                field="pairs whose pooled values have no ties",
                fn=FN,
            )
            ex = [r for r in sc_rows if r["scipy_exact"] is not None]
            if ex:
                P.put(
                    "E1/scipy/max_abs_diff_exact_vs_scipy_exact",
                    max(abs(r["p_exact"] - r["scipy_exact"]) for r in ex),
                    files=[self.runs[k]["log"] for k in self.runs],
                    field="max |p_exact - scipy exact|",
                    fn=FN,
                )
        P.put("E1/scipy/pairs", len(pair_rows), files=[self.runs[k]["log"] for k in self.runs], field="pairs", fn=FN)
        # ---- Holm family sensitivity
        fam_rows = []
        by_method = {"registered": "p_registered", "exact": "p_exact"}
        mono = self.monotone(record=False)
        for method, key in by_method.items():
            all9 = [r for r in pair_rows]
            adj9 = S.holm([r[key] for r in all9])
            with_mono = all9 + [m for m in mono]
            adj11 = S.holm([r[key] for r in with_mono])
            for i, r in enumerate(all9):
                per_task = [x for x in all9 if x["task"] == r["task"]]
                adj3 = S.holm([x[key] for x in per_task])[per_task.index(r)]
                ids = {}
                for fam, val in (("task3", adj3), ("all9", adj9[i]), ("all11", adj11[i])):
                    ids[fam] = P.put(
                        f"{r['id']}/holm_{method}_{fam}",
                        val,
                        files=[self.runs[k]["log"] for k in self.runs],
                        field=f"Holm-adjusted p, family {fam} ({method} p-values)",
                        fn=f"{FN}:E1.primary (Holm family sensitivity)",
                        derived=[f"{r['id']}/{key}"],
                    )
                fam_rows.append(
                    {
                        "task": r["task"],
                        "pair": f"{r['arm_a']} vs {r['arm_b']}",
                        "p_method": method,
                        "p_raw": r[key],
                        "holm_task_m3": adj3,
                        "holm_alltasks_m9": adj9[i],
                        "holm_protocol_m11": adj11[i],
                        "id": r["id"],
                    }
                )
            for j, m in enumerate(mono):
                fam_rows.append(
                    {
                        "task": m["task"],
                        "pair": "rule_based vs rule_based_monotone (s0-4)",
                        "p_method": method,
                        "p_raw": m[key],
                        "holm_task_m3": None,
                        "holm_alltasks_m9": None,
                        "holm_protocol_m11": adj11[len(all9) + j],
                        "id": m["id"],
                    }
                )
                P.put(
                    f"{m['id']}/holm_{method}_all11",
                    adj11[len(all9) + j],
                    files=[self.runs[k]["log"] for k in self.runs],
                    field="Holm in the 11-comparison protocol family",
                    fn=f"{FN}:E1.primary (Holm family sensitivity)",
                )
        self.out["tables"]["e1_primary_per_run"] = rows
        self.out["tables"]["e1_primary_pairwise"] = pair_rows
        self.out["tables"]["e1_primary_omnibus"] = omni_rows
        self.out["tables"]["e1_holm_family_sensitivity"] = fam_rows
        self.finals = finals_all
        return self

    # ------------------------------------------------------------------ registered secondary pieces
    def mean_of_k(self):
        """Registered sensitivity: mean-of-K aggregation for tasks with K = 2 (UpStepper-v0)."""
        P = self.P
        rows = []
        for task in TASKS:
            if not any(r[0] == task for r in self.runs):
                continue
            k = max(
                (
                    len(f)
                    for (t, a, s), r in self.runs.items()
                    if t == task
                    for f in r["frame"]["per_seed_fitness"]
                    if isinstance(f, list)
                ),
                default=1,
            )
            if k < 2:
                continue
            finals = {}
            for arm in ARMS:
                vals = []
                for seed in self.seeds(task, arm):
                    fr = self.runs[(task, arm, seed)]["frame"].copy()
                    fr["fitness"] = [
                        float(np.mean([v for v in p if v is not None]))
                        if isinstance(p, list) and any(v is not None for v in p)
                        else f
                        for p, f in zip(fr["per_seed_fitness"], fr["fitness"], strict=True)
                    ]
                    vals.append(float(fr["fitness"].cummax().iloc[-1]))
                finals[arm] = vals
            omnibus, pairwise = S.registered_stats(finals)
            for row in pairwise:
                base = f"E1/{task}/meanofK/{row['arm_a']}-vs-{row['arm_b']}"
                files = [self.runs[x]["log"] for x in self.runs if x[0] == task]
                for key in ("p_raw", "p_holm", "a12", "a12_ci_low", "a12_ci_high"):
                    P.put(
                        f"{base}/{key}",
                        row[key],
                        files=files,
                        field=f"mean-of-{k} sensitivity {key}",
                        fn="evodevo.campaign.milestone._stats via " + FN + ":E1.mean_of_k",
                    )
                rows.append(
                    {
                        "task": task,
                        "K": k,
                        **{
                            x: row[x]
                            for x in ("arm_a", "arm_b", "u", "p_raw", "p_holm", "a12", "a12_ci_low", "a12_ci_high")
                        },
                        "id": base,
                    }
                )
            for arm in ARMS:
                P.put(
                    f"E1/{task}/meanofK/{arm}/median",
                    float(np.median(finals[arm])),
                    files=[self.runs[(task, arm, s)]["log"] for s in self.seeds(task, arm)],
                    field="median best-so-far under mean-of-K",
                    fn=FN + ":E1.mean_of_k",
                )
            P.put(
                f"E1/{task}/meanofK/kw/p",
                omnibus["p"],
                files=[self.runs[x]["log"] for x in self.runs if x[0] == task],
                field="Kruskal-Wallis p under mean-of-K",
                fn="evodevo.campaign.milestone._stats via " + FN,
            )
        self.out["tables"]["e1_mean_of_k_sensitivity"] = rows
        return self

    def floor_check(self):
        """Registered floor-effect check (PREREGISTRATION_EXT 7.4) on ObstacleTraverser-v1."""
        from evodevo.campaign.milestone import floor_effect_rows

        P = self.P
        task = "ObstacleTraverser-v1"
        frames = []
        for arm in ARMS:
            for seed in self.seeds(task, arm):
                fr = self.runs[(task, arm, seed)]["frame"].copy()
                fr["encoder"], fr["seed"] = arm, seed
                frames.append(fr)
        data = pd.concat(frames, ignore_index=True)
        rows = floor_effect_rows(data, self.finals[task], task)
        files = [self.runs[x]["log"] for x in self.runs if x[0] == task]
        for r in rows:
            P.put(
                f"E1/{task}/floor/{r['arm']}/median_final_best",
                r["median_final_best"],
                files=files,
                field="median final best",
                fn="evodevo.campaign.milestone.floor_effect_rows via " + FN,
            )
        P.put(
            f"E1/{task}/floor/q75_generation0_valid",
            rows[0]["q75_generation0_valid"],
            files=files,
            field="Q75 of valid generation-0 fitness, pooled",
            fn="evodevo.campaign.milestone.floor_effect_rows",
        )
        P.put(
            f"E1/{task}/floor/n_generation0_valid",
            rows[0]["n_generation0_valid"],
            files=files,
            field="valid generation-0 evaluations",
            fn="evodevo.campaign.milestone.floor_effect_rows",
        )
        P.put(
            f"E1/{task}/floor/task_floor_limited",
            rows[0]["task_floor_limited"],
            files=files,
            field="every arm median <= Q75",
            fn="evodevo.campaign.milestone.floor_effect_rows",
        )
        self.out["tables"]["e1_floor_effect_check"] = rows
        return self

    # ------------------------------------------------------------------ monotone contrast (registered, separate)
    def monotone(self, record=True):
        """Compute the within-encoding ``rule_based`` versus ``rule_based_monotone`` contrast."""
        P = self.P
        out = []
        for task in sorted({t for (t, a, s) in self.mono}):
            finals = {}
            for arm in ("rule_based", "rule_based_monotone"):
                vals = []
                for seed in self.seeds(task, arm, self.mono):
                    run = self.mono[(task, arm, seed)]
                    v = float(best_curve(run["frame"]).iloc[-1])
                    vals.append(v)
                    if record:
                        P.put(
                            f"E1m/{task}/primary/{arm}/s{seed}",
                            v,
                            files=[run["log"]],
                            field="best at evaluation 300 (original campaign)",
                            fn=FN + ":E1.monotone",
                        )
                finals[arm] = vals
            _, pairwise = S.registered_stats(finals)
            row = pairwise[0]
            files = [self.mono[k]["log"] for k in self.mono if k[0] == task]
            u_ex, p_ex = S.exact_mann_whitney(finals["rule_based"], finals["rule_based_monotone"])
            base = f"E1m/{task}/rule_based-vs-rule_based_monotone"
            entry = {
                "task": task,
                "arm_a": row["arm_a"],
                "arm_b": row["arm_b"],
                "n_a": len(finals["rule_based"]),
                "n_b": len(finals["rule_based_monotone"]),
                "U": row["u"],
                "p_registered": row["p_raw"],
                "p_exact": p_ex,
                "a12": row["a12"],
                "a12_ci95": [row["a12_ci_low"], row["a12_ci_high"]],
                "id": base,
                "medians": {a: float(np.median(v)) for a, v in finals.items()},
                "values": finals,
            }
            if record:
                for key, val in (
                    ("U", row["u"]),
                    ("p_registered", row["p_raw"]),
                    ("p_exact", p_ex),
                    ("a12", row["a12"]),
                    ("a12_ci95_lo", row["a12_ci_low"]),
                    ("a12_ci95_hi", row["a12_ci_high"]),
                ):
                    P.put(
                        f"{base}/{key}",
                        val,
                        files=files,
                        field=key,
                        fn="evodevo.campaign.milestone._stats (registered) via " + FN + ":E1.monotone",
                    )
                for arm, vals in finals.items():
                    for k, v in S.describe(vals).items():
                        P.put(
                            f"E1m/{task}/primary/{arm}/{k}",
                            v,
                            files=files,
                            field="seeds 0-4 best at 300",
                            fn=FN + ":E1.monotone",
                        )
            out.append(entry)
        if record:
            self.out["tables"]["e1_monotone_contrast"] = out
        return out

    # ------------------------------------------------------------------ reliability
    def reliability(self):
        """Analyse champion re-evaluation and descriptive 2x robustness per task and arm."""
        from evodevo.campaign import a2_report

        P = self.P
        reeval_rows, reeval_path = load_stage_rows(self.a2_dir, "reeval")
        robust_rows, robust_path = load_stage_rows(self.a2_dir, "robustness")
        self.reeval_path, self.robust_path = reeval_path, robust_path
        per_run, per_arm, pair_out, rank_rows, champ_check = [], [], [], [], []
        for task in TASKS:
            rr = [r for r in reeval_rows if r["task"] == task]
            br = [r for r in robust_rows if r["task"] == task]
            champs = a2_report.per_champion(rr)
            champs2 = a2_report.per_champion(br)
            by_key2 = {(c["arm"], c["seed"]): c for c in champs2}
            for c in champs:
                key = (task, c["arm"], c["seed"])
                run = self.runs[key]
                fr = run["frame"]
                # our champion (milestone definition) vs the stage's champion
                best_idx = int(fr.loc[fr["fitness"].idxmax(), "eval_index"])
                body_hash = fr.loc[fr["fitness"].idxmax(), "body_hash"]
                stage_hash = next((r["body_hash"] for r in rr if r["arm"] == c["arm"] and r["seed"] == c["seed"]), None)
                champ_check.append(
                    {
                        "task": task,
                        "arm": c["arm"],
                        "seed": c["seed"],
                        "stage_champion_eval_index": c["champion_eval_index"],
                        "runlog_champion_eval_index": best_idx,
                        "eval_index_match": best_idx == c["champion_eval_index"],
                        "body_hash_match": body_hash == stage_hash,
                        "recorded_fitness_match": math.isclose(
                            float(fr["fitness"].max()), float(c["champion_recorded_fitness"]), rel_tol=0, abs_tol=0
                        ),
                    }
                )
                c2 = by_key2.get((c["arm"], c["seed"]))
                base = f"E1/{task}/reliability/{c['arm']}/s{c['seed']}"
                gap = float(c["champion_recorded_fitness"]) - float(c["mean"])
                vals = {
                    "recorded": float(c["champion_recorded_fitness"]),
                    "reeval_mean": float(c["mean"]),
                    "reeval_sd": c["sd"],
                    "reeval_n": c["n_trainings"],
                    "gap": gap,
                    "robust_mean": c2 and float(c2["mean"]),
                    "robust_sd": c2 and c2["sd"],
                    "robust_n": c2 and c2["n_trainings"],
                }
                for k, v in vals.items():
                    P.put(
                        f"{base}/{k}",
                        v,
                        files=[reeval_path, robust_path, run["log"]],
                        field={
                            "recorded": "champion_fitness (max recorded fitness, lowest eval index)",
                            "reeval_mean": "mean of 10 re-trainings at the task budget (ppo_seed(20261101,k))",
                            "reeval_sd": "sd (ddof 1) of the 10 re-trainings",
                            "reeval_n": "settled re-evaluation rows",
                            "gap": "recorded - re-evaluated mean",
                            "robust_mean": "mean of 3 re-trainings at 2x budget (ppo_seed(20261201,k))",
                            "robust_sd": "sd of the 3 2x trainings",
                            "robust_n": "settled 2x rows",
                        }[k],
                        fn="evodevo.campaign.a2_report.per_champion via " + FN + ":E1.reliability",
                    )
                per_run.append(
                    {
                        "task": task,
                        "arm": c["arm"],
                        "seed": c["seed"],
                        "provenance": c["provenance"],
                        "champion_eval_index": c["champion_eval_index"],
                        **vals,
                        "invalid_champion": str(
                            next(
                                (r.get("reason") or "" for r in rr if r["arm"] == c["arm"] and r["seed"] == c["seed"]),
                                "",
                            )
                        ).startswith("invalid_champion"),
                        "id": base,
                    }
                )
            # per arm and registered tests on champion means
            omnibus, pairwise = a2_report._stats_of(champs)
            arms_tab = a2_report.per_arm(champs)
            for a in arms_tab:
                for k in (
                    "n_champions",
                    "mean_of_champion_means",
                    "sd_between_champions",
                    "median_of_champion_means",
                    "mean_within_champion_sd",
                    "mean_recorded_champion_fitness",
                    "mean_shrinkage_vs_recorded",
                ):
                    P.put(
                        f"E1/{task}/reliability/{a['arm']}/{k}",
                        a[k],
                        files=[reeval_path],
                        field=f"a2_report.per_arm {k}",
                        fn="evodevo.campaign.a2_report.per_arm via " + FN,
                    )
                per_arm.append({"task": task, **a})
            P.put(
                f"E1/{task}/reeval/kw/p",
                omnibus["p"],
                files=[reeval_path],
                field="Kruskal-Wallis p on champion means",
                fn="evodevo.campaign.a2_report._stats_of (registered) via " + FN,
            )
            for row in pairwise:
                base = f"E1/{task}/reeval/pair/{row['arm_a']}-vs-{row['arm_b']}"
                a_vals = [c["mean"] for c in champs if c["arm"] == row["arm_a"]]
                b_vals = [c["mean"] for c in champs if c["arm"] == row["arm_b"]]
                _, p_ex = S.exact_mann_whitney(a_vals, b_vals)
                for key in ("p_raw", "p_holm", "a12", "a12_ci_low", "a12_ci_high"):
                    P.put(
                        f"{base}/{key}",
                        row[key],
                        files=[reeval_path],
                        field=f"re-evaluated champion means: {key}",
                        fn="evodevo.campaign.a2_report._stats_of (registered) via " + FN,
                    )
                P.put(f"{base}/p_exact", p_ex, files=[reeval_path], field="exact permutation p", fn=FN)
                pair_out.append(
                    {
                        "task": task,
                        "stage": "reeval (task budget)",
                        **{
                            k: row[k]
                            for k in ("arm_a", "arm_b", "u", "p_raw", "p_holm", "a12", "a12_ci_low", "a12_ci_high")
                        },
                        "p_exact": p_ex,
                        "id": base,
                    }
                )
        # registered ranking tables (task budget vs 2x)
        rankings, a12_rows, _ = a2_report.ranking_tables(reeval_rows, robust_rows, list(TASKS))
        for r in rankings:
            P.put(
                f"E1/{r['task']}/rank/{r['budget_label']}/{r['arm']}",
                r["rank"],
                files=[reeval_path, robust_path],
                field="rank by mean of champion means",
                fn="evodevo.campaign.a2_report.ranking_tables via " + FN,
            )
            P.put(
                f"E1/{r['task']}/rankvalue/{r['budget_label']}/{r['arm']}",
                r["mean_of_champion_means"],
                files=[reeval_path, robust_path],
                field="mean of champion means",
                fn="evodevo.campaign.a2_report.ranking_tables via " + FN,
            )
        for r in a12_rows:
            base = f"E1/{r['task']}/robust_a12/{r['arm_a']}-vs-{r['arm_b']}"
            for k, v in r.items():
                if k.startswith("a12"):
                    P.put(
                        f"{base}/{k}",
                        v,
                        files=[reeval_path, robust_path],
                        field=k,
                        fn="evodevo.campaign.a2_report.ranking_tables via " + FN,
                    )
        # search -> reeval -> 2x ranking agreement
        for task in TASKS:
            search_mean = {arm: float(np.mean(self.finals[task][arm])) for arm in ARMS}
            search_median = {arm: float(np.median(self.finals[task][arm])) for arm in ARMS}
            order_mean = sorted(ARMS, key=lambda a: -search_mean[a])
            order_median = sorted(ARMS, key=lambda a: -search_median[a])
            for arm in ARMS:
                P.put(
                    f"E1/{task}/rank/search_mean/{arm}",
                    order_mean.index(arm) + 1,
                    files=[self.runs[(task, arm, s)]["log"] for s in self.seeds(task, arm)],
                    field="rank of the arm by mean best-at-300",
                    fn=FN + ":E1.reliability",
                )
                P.put(
                    f"E1/{task}/rank/search_median/{arm}",
                    order_median.index(arm) + 1,
                    files=[self.runs[(task, arm, s)]["log"] for s in self.seeds(task, arm)],
                    field="rank of the arm by median best-at-300",
                    fn=FN + ":E1.reliability",
                )
                P.put(
                    f"E1/{task}/rankvalue/search_mean/{arm}",
                    search_mean[arm],
                    files=[self.runs[(task, arm, s)]["log"] for s in self.seeds(task, arm)],
                    field="mean best-at-300",
                    fn=FN + ":E1.reliability",
                )
            for r in rankings:
                if r["task"] == task:
                    pass
            per = [x for x in per_run if x["task"] == task]
            search_vals = [self.finals[task][x["arm"]][self.seeds(task, x["arm"]).index(x["seed"])] for x in per]
            re_vals = [x["reeval_mean"] for x in per]
            ro_vals = [x["robust_mean"] for x in per]
            taus = {
                "search_vs_reeval": S.kendall_tau_b(search_vals, re_vals),
                "reeval_vs_2x": S.kendall_tau_b(re_vals, ro_vals),
                "search_vs_2x": S.kendall_tau_b(search_vals, ro_vals),
            }
            for k, v in taus.items():
                P.put(
                    f"E1/{task}/tau/{k}",
                    v,
                    files=[reeval_path, robust_path],
                    field="Kendall tau-b over the 30 runs (EXPLORATORY)",
                    fn=FN + ":stats.kendall_tau_b",
                )
            rank_rows.append(
                {
                    "task": task,
                    "search_mean_order": " > ".join(order_mean),
                    "search_median_order": " > ".join(order_median),
                    "reeval_order": " > ".join(
                        r["arm"]
                        for r in sorted(
                            [x for x in rankings if x["task"] == task and x["budget_label"] == "task_budget"],
                            key=lambda x: x["rank"],
                        )
                    ),
                    "x2_order": " > ".join(
                        r["arm"]
                        for r in sorted(
                            [x for x in rankings if x["task"] == task and x["budget_label"] == "2x_budget"],
                            key=lambda x: x["rank"],
                        )
                    ),
                    **{f"tau_{k}": v for k, v in taus.items()},
                }
            )
        # per-arm winner's curse summary
        gap_rows = []
        for task in TASKS:
            for arm in ARMS:
                gaps = [
                    x["gap"] for x in per_run if x["task"] == task and x["arm"] == arm and not x["invalid_champion"]
                ]
                d = S.describe(gaps)
                for k, v in d.items():
                    P.put(
                        f"E1/{task}/gap/{arm}/{k}",
                        v,
                        files=[reeval_path],
                        field="winner's-curse gap over valid champions",
                        fn=FN + ":E1.reliability",
                    )
                n_inv = sum(1 for x in per_run if x["task"] == task and x["arm"] == arm and x["invalid_champion"])
                P.put(
                    f"E1/{task}/gap/{arm}/n_invalid_champions",
                    n_inv,
                    files=[reeval_path],
                    field="champions with reason invalid_champion",
                    fn=FN,
                )
                gap_rows.append({"task": task, "arm": arm, **d, "n_invalid_champions": n_inv})
        self.out["tables"]["e1_reliability_per_run"] = per_run
        self.out["tables"]["e1_reliability_per_arm"] = per_arm
        self.out["tables"]["e1_reliability_gap"] = gap_rows
        self.out["tables"]["e1_reeval_pairwise"] = pair_out
        self.out["tables"]["e1_rankings"] = rankings
        self.out["tables"]["e1_robustness_a12"] = a12_rows
        self.out["tables"]["e1_rank_agreement"] = rank_rows
        self.out["tables"]["e1_champion_consistency"] = champ_check
        P.put("E1/champion_consistency/total", len(champ_check), files=[reeval_path], field="champions checked", fn=FN)
        P.put(
            "E1/champion_consistency/all_match",
            sum(
                1 for c in champ_check if c["eval_index_match"] and c["body_hash_match"] and c["recorded_fitness_match"]
            ),
            files=[reeval_path],
            field="champions whose eval index, body hash and recorded fitness match the run log",
            fn=FN,
        )
        return self
