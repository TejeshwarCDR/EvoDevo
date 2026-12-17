"""metadata/results_summary.json: experiment -> task -> arm -> seed -> {status, metrics}, PENDING slots included."""
from __future__ import annotations

SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "title": "EvoDevo results summary",
    "type": "object",
    "required": ["format", "experiments"],
    "properties": {
        "format": {"const": "evodevo-results-summary-v1"},
        "stamp": {"type": ["string", "null"]},
        "experiments": {
            "type": "object",
            "additionalProperties": {
                "type": "object",
                "properties": {
                    "label": {"type": "string"},
                    "status": {"type": "string"},
                    "tasks": {
                        "type": "object",
                        "additionalProperties": {
                            "type": "object",
                            "additionalProperties": {
                                "type": "object",
                                "additionalProperties": {
                                    "type": "object",
                                    "required": ["status"],
                                    "properties": {
                                        "status": {"enum": ["COMPLETE", "PENDING", "PRESENT_INCOMPLETE", "INCOMPLETE",
                                                           "MISSING", "RUNNING_OR_STOPPED", "WITHDRAWN", "NOT RUN",
                                                           "EXCLUDED"]},
                                        "source": {"type": ["string", "null"]},
                                        "metrics": {"type": ["object", "null"]},
                                        "provenance_ids": {"type": ["object", "null"]},
                                    },
                                },
                            },
                        },
                    },
                },
            },
        },
    },
}


def _m(P, ids):
    return {k: P.get(v) for k, v in ids.items() if P.has(v)}, {k: v for k, v in ids.items() if P.has(v)}


def build(ctx):
    P, e1 = ctx["P"], ctx["e1"]
    exps = {}
    tasks = {}
    for (task, arm, seed), run in sorted(e1.runs.items()):
        ids = {"best_at_300": f"E1/{task}/primary/{arm}/s{seed}",
               "best_valid": f"E1/{task}/primary_validfirst/{arm}/s{seed}",
               "champion_eval_index": f"E1/{task}/morph/{arm}/s{seed}/champion_eval_index",
               "reeval_mean": f"E1/{task}/reliability/{arm}/s{seed}/reeval_mean",
               "reeval_sd": f"E1/{task}/reliability/{arm}/s{seed}/reeval_sd",
               "robust_2x_mean": f"E1/{task}/reliability/{arm}/s{seed}/robust_mean",
               "winners_curse_gap": f"E1/{task}/reliability/{arm}/s{seed}/gap",
               "validity_run": f"E1/{task}/dyn/{arm}/s{seed}/validity_run",
               "validity_gen0": f"E1/{task}/dyn/{arm}/s{seed}/validity_gen0",
               "distinct_valid_bodies": f"E1/{task}/dyn/{arm}/s{seed}/distinct_valid_bodies",
               "repeat_rate": f"E1/{task}/dyn/{arm}/s{seed}/repeat_rate",
               "evals_to_90pct_arm_median": f"E1/{task}/dyn/{arm}/s{seed}/evals_to_90pct_arm_median",
               "best_matched_valid": f"E1/{task}/dyn/{arm}/s{seed}/best_matched_valid",
               "evals_to_10_total": f"E1/{task}/dyn/{arm}/s{seed}/evals_to_10_total",
               "evals_to_10_valid": f"E1/{task}/dyn/{arm}/s{seed}/evals_to_10_valid",
               "best_at_200": f"E1/{task}/dyn/{arm}/s{seed}/best_at_200"}
        metrics, prov = _m(P, ids)
        tasks.setdefault(task, {}).setdefault(arm, {})[f"s{seed}"] = {
            "status": "COMPLETE" if len(run["frame"]) == 300 else "INCOMPLETE", "source": run["label"],
            "metrics": metrics, "provenance_ids": prov}
    exps["E1"] = {"label": "CONFIRMATORY primary endpoint (registered); other metrics as labelled in the reports",
                  "status": "COMPLETE", "tasks": tasks}
    mono = {}
    for (task, arm, seed), run in sorted(e1.mono.items()):
        metrics, prov = _m(P, {"best_at_300": f"E1m/{task}/primary/{arm}/s{seed}"})
        mono.setdefault(task, {}).setdefault(arm, {})[f"s{seed}"] = {"status": "COMPLETE", "source": run["label"],
                                                                     "metrics": metrics, "provenance_ids": prov}
    exps["E1_monotone_contrast"] = {"label": "registered mechanistic contrast, original seeds 0-4",
                                    "status": "COMPLETE", "tasks": mono}
    for exp, cids in (("E2", ("a3-lab", "a3-lab-wx")), ("E3", ("a3-lab2",))):
        t = {}
        status = []
        for cid in cids:
            inv = ctx["pending"][cid]
            status.append(inv["status"])
            for r in inv["runs"]:
                st = r["state"] if inv["present"] else "PENDING"
                if st not in SCHEMA["properties"]["experiments"]["additionalProperties"]["properties"]["tasks"][
                        "additionalProperties"]["additionalProperties"]["additionalProperties"]["properties"]["status"]["enum"]:
                    st = "INCOMPLETE"
                t.setdefault(r["task"], {}).setdefault(r["arm"], {})[f"s{r['seed']}"] = {
                    "status": st, "source": cid, "metrics": None, "provenance_ids": None}
        exps[exp] = {"label": "PENDING until the campaign passes every arrival check" if "COMPLETE" not in status
                     else "analysed (see reports)", "status": ",".join(sorted(set(status))), "tasks": t}
    for exp, cid in (("E2_post_run", "a3-lab"), ("E2_post_run_wx", "a3-lab-wx"), ("E3_post_run", "a3-lab2-post")):
        inv = ctx["pending"][cid]
        t = {}
        for tr in inv.get("trainings", []):
            t.setdefault(tr["task"], {}).setdefault("stage", {})[tr["stage"]] = {
                "status": (tr["state"] if inv["present"] else "PENDING"), "source": cid,
                "metrics": {"expected_trainings": tr["trainings"], "settled": tr["settled"],
                            "exploratory": tr["exploratory"]}, "provenance_ids": None}
        exps[exp] = {"label": "post-run stages", "status": inv["status"], "tasks": t}
    exps["E3_carrying_slot"] = {"label": "Carrier-v0 and fallback BeamToppler-v0 failed the CEILING gate (Amendment 3.2 a)",
                                "status": "NOT RUN", "tasks": {}}
    exps["E4"] = {"label": "Walker-v0 7x7 withdrawn (Amendment 3.2 e)", "status": "WITHDRAWN", "tasks": {}}
    if ctx["e5"]:
        t = {}
        for r in ctx["e5"]["rows"]:
            ids = {k: f"E5/g{r['grid']}/{r['arm']}/{k}" for k in ("validity", "distinct_valid_bodies", "mut_mean",
                                                                  "mut_neutral_share", "walk_distinct_valid_mean",
                                                                  "gen0_draws_per_valid", "genome_bits_mean")}
            metrics, prov = _m(P, ids)
            t.setdefault(f"grid_{r['grid']}", {}).setdefault(r["arm"], {})["seed_0"] = {
                "status": "COMPLETE", "source": "results/a3/grid_study", "metrics": metrics, "provenance_ids": prov}
        exps["E5"] = {"label": "PPO-free encoding study", "status": "COMPLETE", "tasks": t}
    return {"format": "evodevo-results-summary-v1", "stamp": ctx["stamp"], "experiments": exps}


def validate(obj):
    try:
        import jsonschema
    except Exception:
        return None
    jsonschema.validate(obj, SCHEMA)
    return True
