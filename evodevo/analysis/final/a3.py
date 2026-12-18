"""E2 and E3 analyses (Amendment 3, 3.1, 3.2, 3.3). Activated per campaign only when its inventory is COMPLETE.

Registered (AMENDMENT_3 section 6, unchanged by 3.1-3.3):
  unit = run; exact Mann-Whitney U, unequal n allowed; A12 with bootstrap 95% CI (reported) and 90% CI
  (used for wording); wording: "very large effect ruled out" only if the 90% CI lies inside [0.25, 0.75],
  otherwise "no detectable difference at this sample size".
  E2 family per task: {nca, rule_based, direct} vs direct_v, Holm within the family.
  E3: Kruskal-Wallis over 4 arms, then 6 pairs with Holm.  Ranking: valid above invalid; a run with no
  valid body takes the worst rank (None -> -inf in the rank tests).
Verdicts (section 7): V1 / V2 / V3 / V0 per task for X in {nca, rule_based}.
"""

from __future__ import annotations

import itertools
import json
from pathlib import Path

from . import stats as S
from .load import load_run, load_stage_rows

FN = "evodevo/analysis/final/a3.py"
INF = float("inf")


def _val(v, lower_is_better=False):
    """Assign a common worst rank for missing endpoints, per ANALYSIS_NOTE_A3_3a.md.

    At the Walker threshold, all runs that fail to reach it tie behind all
    finishers. The caller reverses count order so A12 > 0.5 means faster.
    """
    if v is None:
        return INF if lower_is_better else -INF
    return float(v)


def a3_runs(campaign_dir, task, arm, seeds, grid=5):
    """Load the complete Amendment 3 runs of one arm and task, keyed by seed (incomplete runs are skipped)."""
    out = {}
    for seed in seeds:
        rdir = Path(campaign_dir) / "runs" / arm / task / f"grid_{grid}" / f"seed_{seed}"
        final = rdir / "run_final.json"
        if not final.is_file() or not json.loads(final.read_text()).get("complete"):
            continue  # complete runs only (Amendment 3 section 4)
        out[seed] = {"frame": load_run(rdir), "log": rdir / "run_log.jsonl", "final": final, "dir": rdir}
    return out


def endpoints(frame, read_at, target=None):
    """Keep hits inside the window for both counters (ANALYSIS_NOTE_A3_3a.md, P3′)."""
    sub = frame[frame["eval_index"] < read_at]
    valid = sub[sub["valid"]]
    best = float(valid["fitness"].max()) if len(valid) else None
    out = {"best": best}
    if target is not None:
        hit = valid[valid["fitness"].astype(float) >= target]
        out["evals_to_target_total"] = int(hit.iloc[0]["evals_spent"]) if len(hit) else None
        out["evals_to_target_valid"] = int(hit.iloc[0]["evals_valid_cumulative"]) if len(hit) else None
    return out


def family(P, prefix, groups, pairs, files, lower_is_better=False, omnibus=False):
    """Exact MWU + Holm over ``pairs`` (list of (X, Y)); A12 is P(X better than Y)."""
    rows = []
    vals = {a: [_val(v, lower_is_better) for v in vs] for a, vs in groups.items()}
    sign = -1.0 if lower_is_better else 1.0
    for x, y in pairs:
        a = [sign * v for v in vals[x]]
        b = [sign * v for v in vals[y]]
        if not a or not b:
            rows.append(
                {
                    "x": x,
                    "y": y,
                    "n_x": len(a),
                    "n_y": len(b),
                    "U": None,
                    "p_exact": None,
                    "a12": None,
                    "ci95": [None, None],
                    "ci90": [None, None],
                    "skipped": "NOT AVAILABLE - empty group",
                }
            )
            continue
        u, p = S.exact_mann_whitney(a, b)
        a12 = S.a12(a, b)
        lo95, hi95 = S.a12_ci(a, b, 0.95)
        lo90, hi90 = S.a12_ci(a, b, 0.90)
        rows.append(
            {
                "x": x,
                "y": y,
                "n_x": len(a),
                "n_y": len(b),
                "U": u,
                "p_exact": p,
                "a12": a12,
                "ci95": [lo95, hi95],
                "ci90": [lo90, hi90],
            }
        )
    done = [r for r in rows if r["p_exact"] is not None]
    adj = S.holm([r["p_exact"] for r in done])
    for r in rows:
        if r["p_exact"] is None:
            r["p_holm"], r["wording"], r["id"] = None, r["skipped"], f"{prefix}/pair/{r['x']}-vs-{r['y']}"
    for r, h in zip(done, adj, strict=True):
        r["p_holm"] = h
        if h < 0.05:
            r["wording"] = "detectable difference (Holm p < 0.05)"
        elif 0.25 <= r["ci90"][0] and r["ci90"][1] <= 0.75:
            r["wording"] = "no detectable difference at this sample size. Very large effect ruled out"
        else:
            r["wording"] = "no detectable difference at this sample size"
        base = f"{prefix}/pair/{r['x']}-vs-{r['y']}"
        for k in ("U", "p_exact", "p_holm", "a12"):
            P.put(f"{base}/{k}", r[k], files=files, field=k, fn=FN + ":family")
        for k, (lo, hi) in (("ci95", r["ci95"]), ("ci90", r["ci90"])):
            P.put(f"{base}/{k}_lo", lo, files=files, field=k, fn=FN + ":family")
            P.put(f"{base}/{k}_hi", hi, files=files, field=k, fn=FN + ":family")
        r["id"] = base
    om = None
    if omnibus and all(vals[a] for a in vals):
        from evodevo.campaign.milestone import _kruskal

        ordered = [[sign * v for v in vals[a]] for a in sorted(vals)]
        h, p = _kruskal(ordered) if len({v for group in ordered for v in group}) > 1 else (0.0, 1.0)
        om = {"H": h, "p": p}
        P.put(f"{prefix}/kw/H", h, files=files, field="Kruskal-Wallis H", fn="milestone._kruskal via " + FN)
        P.put(f"{prefix}/kw/p", p, files=files, field="Kruskal-Wallis p", fn="milestone._kruskal via " + FN)
    return rows, om


def verdict(task, x, row_vs_v, a12_vs_direct, reeval_a12=None):
    """Amendment 3 section 7 for X in {nca, rule_based}; row_vs_v is X vs direct_v."""
    a = row_vs_v["a12"]
    p = row_vs_v["p_holm"]
    if a is None or p is None:
        return "NOT AVAILABLE (empty group)"
    if a >= 0.71 and p < 0.05 and (task != "UpStepper-v0" or (reeval_a12 is not None and reeval_a12 >= 0.64)):
        return "V1 prior beyond validity"
    if (1 - a) >= 0.71 and p < 0.05:
        return "V3 prior hurts"
    if a12_vs_direct is not None and a12_vs_direct >= 0.64 and 0.36 <= a <= 0.64:
        return "V2 validity only"
    return "V0 inconclusive at this sample size"


def run(e1, pending, P, out_tables):
    """Returns a dict of E2/E3 results; empty sections for campaigns that are not COMPLETE."""
    res = {"E2_UpStepper": None, "E2_Walker": None, "E3_Pusher": None, "post": []}
    lab = pending.get("a3-lab")
    if lab and lab["status"] == "COMPLETE":
        cdir = lab["directory"]
        # ---------- UpStepper-v0: direct_v s0-9 at 300 vs E1 s0-9 at 300
        dv = a3_runs(cdir, "UpStepper-v0", "direct_v", range(10))
        groups = {"direct_v": [endpoints(r["frame"], 300)["best"] for _s, r in sorted(dv.items())]}
        for arm in ("nca", "rule_based", "direct"):
            groups[arm] = [
                endpoints(e1.runs[("UpStepper-v0", arm, s)]["frame"], 300)["best"]
                for s in e1.seeds("UpStepper-v0", arm)
            ]
        files = [r["log"] for r in dv.values()] + [e1.runs[k]["log"] for k in e1.runs if k[0] == "UpStepper-v0"]
        rows, _ = family(
            P,
            "E2/UpStepper-v0/primary",
            groups,
            [("nca", "direct_v"), ("rule_based", "direct_v"), ("direct", "direct_v")],
            files,
        )
        # secondary: re-evaluated champion means (E1 a2 re-evaluation vs direct_v R units)
        from evodevo.campaign import a2_report

        dv_rows, dv_path = load_stage_rows(cdir, "reeval")
        dv_ch = [
            c for c in a2_report.per_champion([r for r in dv_rows if r["task"] == "UpStepper-v0"], valid_first=True)
        ]
        e1_rows, e1_path = load_stage_rows(e1.a2_dir, "reeval")
        e1_ch = a2_report.per_champion([r for r in e1_rows if r["task"] == "UpStepper-v0"], valid_first=True)
        rg = {"direct_v": [c["mean"] if c.get("has_valid", True) else None for c in dv_ch]}
        for arm in ("nca", "rule_based", "direct"):
            rg[arm] = [c["mean"] if c["has_valid"] else None for c in e1_ch if c["arm"] == arm]
        rrows, _ = family(
            P,
            "E2/UpStepper-v0/reeval",
            rg,
            [("nca", "direct_v"), ("rule_based", "direct_v"), ("direct", "direct_v")],
            [dv_path, e1_path],
        )
        e1_pair = {
            (r["arm_a"], r["arm_b"]): r for r in e1.out["tables"]["e1_primary_pairwise"] if r["task"] == "UpStepper-v0"
        }
        verdicts = {}
        for x in ("nca", "rule_based"):
            vs_v = next(r for r in rows if r["x"] == x)
            vs_d = e1_pair.get(tuple(sorted((x, "direct"))))
            a12_d = None if vs_d is None else (vs_d["a12"] if vs_d["arm_a"] == x else 1 - vs_d["a12"])
            re_a12 = next(r for r in rrows if r["x"] == x)["a12"]
            verdicts[x] = verdict("UpStepper-v0", x, vs_v, a12_d, re_a12)
            P.put(
                f"E2/UpStepper-v0/verdict/{x}",
                verdicts[x],
                files=files,
                field="Amendment 3 section 7",
                fn=FN + ":verdict",
            )
        out_tables["e2_upstepper_primary"] = rows
        out_tables["e2_upstepper_reeval"] = rrows
        res["E2_UpStepper"] = {"n_direct_v": len(dv), "primary": rows, "reeval": rrows, "verdicts": verdicts}
        # ---------- Walker-v0 primary: direct_v s0-4 (200) vs E1 s0-9 read at 200
        dvw = a3_runs(cdir, "Walker-v0", "direct_v", range(5))
        res["E2_Walker"] = walker(e1, P, dvw, "primary", [r["log"] for r in dvw.values()])
        wx = pending.get("a3-lab-wx")
        if wx and wx["status"] == "COMPLETE":
            more = a3_runs(wx["directory"], "Walker-v0", "direct_v", range(5, 10))
            if len(more) == 5:
                both = {**dvw, **more}
                res["E2_Walker_secondary"] = walker(e1, P, both, "secondary", [r["log"] for r in both.values()])
            else:
                res["E2_Walker_secondary"] = "not run (seeds 5-9 did not all complete; Amendment 3.3 a)"
        else:
            res["E2_Walker_secondary"] = "PENDING (a3-lab-wx)"
        for key, name in (("E2_Walker", "primary"), ("E2_Walker_secondary", "secondary")):
            result = res[key]
            if isinstance(result, dict):
                out_tables[f"e2_walker_{name}"] = [
                    {"endpoint": endpoint, **row}
                    for endpoint in ("best200", "evals_to_10_total", "evals_to_10_valid")
                    for row in result[endpoint]
                ]
    lab2 = pending.get("a3-lab2")
    if lab2 and lab2["status"] == "COMPLETE":
        cdir = lab2["directory"]
        task = next((r["task"] for r in lab2["runs"] if r["state"] == "COMPLETE"), "Pusher-v0")
        groups, files, budgets = {}, [], set()
        for arm in ("direct", "direct_v", "nca", "rule_based"):
            runs = a3_runs(cdir, task, arm, range(5))
            budgets |= {int(json.loads(r["final"].read_text())["eval_budget"]) for r in runs.values()}
            groups[arm] = [endpoints(r["frame"], 10**9)["best"] for _s, r in sorted(runs.items())]
            files += [r["log"] for r in runs.values()]
        rows, om = family(
            P,
            f"E3/{task}/primary",
            groups,
            list(itertools.combinations(("direct", "direct_v", "nca", "rule_based"), 2)),
            files,
            omnibus=True,
        )
        verdicts = {}
        for x in ("nca", "rule_based"):
            r = next(r for r in rows if {r["x"], r["y"]} == {x, "direct_v"})
            vs_v = dict(r)
            if r["x"] != x and r["a12"] is not None:
                vs_v["a12"] = 1 - r["a12"]
            d = next(r for r in rows if {r["x"], r["y"]} == {x, "direct"})
            a12_d = None if d["a12"] is None else (d["a12"] if d["x"] == x else 1 - d["a12"])
            verdicts[x] = verdict(task, x, vs_v, a12_d)
        p6 = next(r for r in rows if {r["x"], r["y"]} == {"direct_v", "nca"})
        for arm, value in verdicts.items():
            P.put(f"E3/{task}/verdict/{arm}", value, files=files, field="Amendment 3 section 7", fn=FN)
        out_tables["e3_pusher_primary"] = rows
        res["E3_Pusher"] = {
            "task": task,
            "eval_budget": sorted(budgets),
            "primary": rows,
            "kw": om,
            "verdicts": verdicts,
            "P6_wording": p6["wording"],
            "P6_row": p6["id"],
        }
    post = post_run_results(pending, P)
    if post:
        out_tables["a3_exploratory_post_run"] = post
    res["post"] = post
    return res


def post_run_results(pending, prov):
    """Descriptive means for the separately registered exploratory post-run stages."""
    from evodevo.campaign.a2_report import per_champion

    results = []
    for cid, inventory in pending.items():
        if inventory["status"] != "COMPLETE":
            continue
        if cid == "a3-lab2-post" and pending["a3-lab2"]["status"] != "COMPLETE":
            continue
        stages = {row["stage"] for row in inventory["trainings"] if row["exploratory"]}
        for kind in ("reeval", "robustness"):
            if not any(stage.startswith(kind) for stage in stages):
                continue
            rows, path = load_stage_rows(inventory["directory"], kind)
            for stage in sorted(stages):
                stage_rows = [row for row in rows if row["stage"] == stage]
                for champion in per_champion(stage_rows, valid_first=True):
                    arm, seed = champion["arm"], champion["seed"]
                    mean = champion["mean"] if champion["has_valid"] else None
                    prefix = f"A3/post/{cid}/{stage}/{arm}/s{seed}"
                    ids = {
                        key: prov.put(f"{prefix}/{key}", value, files=[path], field=key, fn=FN)
                        for key, value in (("mean", mean), ("trainings", champion["n_trainings"]))
                    }
                    results.append(
                        {
                            "label": "EXPLORATORY",
                            "campaign": cid,
                            "stage": stage,
                            "arm": arm,
                            "seed": seed,
                            "mean": mean,
                            "trainings": champion["n_trainings"],
                            "provenance_ids": ids,
                        }
                    )
    return results


def walker(e1, P, dv_runs, label, dv_files):
    """Compute the registered E2 Walker-v0 endpoints for ``direct_v`` against the E1 arms."""
    groups_best, groups_tot, groups_val = {"direct_v": []}, {"direct_v": []}, {"direct_v": []}
    for _s, r in sorted(dv_runs.items()):
        e = endpoints(r["frame"], 200, target=10.0)
        groups_best["direct_v"].append(e["best"])
        groups_tot["direct_v"].append(e["evals_to_target_total"])
        groups_val["direct_v"].append(e["evals_to_target_valid"])
    for arm in ("nca", "rule_based", "direct"):
        for s in e1.seeds("Walker-v0", arm):
            e = endpoints(e1.runs[("Walker-v0", arm, s)]["frame"], 200, target=10.0)
            groups_best.setdefault(arm, []).append(e["best"])
            groups_tot.setdefault(arm, []).append(e["evals_to_target_total"])
            groups_val.setdefault(arm, []).append(e["evals_to_target_valid"])
    files = dv_files + [e1.runs[k]["log"] for k in e1.runs if k[0] == "Walker-v0"]
    pairs = [("nca", "direct_v"), ("rule_based", "direct_v"), ("direct", "direct_v")]
    best, _ = family(P, f"E2/Walker-v0/{label}/best200", groups_best, pairs, files)
    tot, _ = family(P, f"E2/Walker-v0/{label}/evals_to_10_total", groups_tot, pairs, files, lower_is_better=True)
    val, _ = family(P, f"E2/Walker-v0/{label}/evals_to_10_valid", groups_val, pairs, files, lower_is_better=True)
    e1_200 = {}
    for arm in ("nca", "rule_based", "direct"):
        e1_200[arm] = groups_best[arm]
    verdicts = {}
    for x in ("nca", "rule_based"):
        a12_d = S.a12([_val(v) for v in e1_200[x]], [_val(v) for v in e1_200["direct"]])
        verdicts[x] = verdict("Walker-v0", x, next(r for r in best if r["x"] == x), a12_d)
        P.put(f"E2/Walker-v0/{label}/verdict/{x}", verdicts[x], files=files, field="Amendment 3 section 7", fn=FN)
    p3 = [
        f"{counter} count, {r['x']} vs direct_v: {r['wording']}"
        for counter, rows in (("total", tot), ("valid", val))
        for r in rows
        if r["x"] in ("nca", "rule_based")
    ]
    return {
        "label": label,
        "n_direct_v": len(dv_runs),
        "best200": best,
        "evals_to_10_total": tot,
        "evals_to_10_valid": val,
        "verdicts": verdicts,
        "P3prime": "; ".join(p3),
    }
