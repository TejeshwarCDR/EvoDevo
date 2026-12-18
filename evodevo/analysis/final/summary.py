"""metadata/results_summary.json: experiment -> task -> arm -> seed -> {status, metrics}, PENDING slots included."""

from __future__ import annotations

SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "title": "EvoDevo results summary",
    "type": "object",
    "required": ["format", "experiments", "slots", "mutation_step"],
    "properties": {
        "format": {"const": "evodevo-results-summary-v1"},
        "stamp": {"type": ["string", "null"]},
        "slots": {
            "type": "object",
            "additionalProperties": {
                "type": "object",
                "required": ["status", "campaigns", "registered_rule"],
                "properties": {
                    "status": {"enum": ["PENDING", "COMPLETE"]},
                    "campaigns": {"type": "array", "minItems": 1, "items": {"type": "string"}},
                    "registered_rule": {"type": "string", "minLength": 1},
                },
            },
        },
        "mutation_step": {"type": "object", "required": ["status"]},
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
                                        "status": {
                                            "enum": [
                                                "COMPLETE",
                                                "PENDING",
                                                "PRESENT_INCOMPLETE",
                                                "INCOMPLETE",
                                                "MISSING",
                                                "RUNNING_OR_STOPPED",
                                                "WITHDRAWN",
                                                "NOT RUN",
                                                "EXCLUDED",
                                            ]
                                        },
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


SLOT_RULES = {
    "E2": (
        ("a3-lab",),
        "Amendment 3 §6 and 3.1 §1: per-task exact MWU and Holm over three pairs "
        "against direct_v. Best at budget, and Walker-v0 best at 200 and evaluations to 10.0.",
    ),
    "E2_Walker_secondary": (
        ("a3-lab", "a3-lab-wx"),
        "Amendment 3.3(a): Walker-v0 direct_v seeds 0–9 "
        "with its own Holm family. The primary seeds 0–4 analysis governs.",
    ),
    "E2_post_run": (
        ("a3-lab", "a3-lab-wx"),
        "Amendments 3.2 and 3.3(a): UpStepper-v0 champion "
        "means at the task budget are registered. 2× and Walker-v0 post-run are EXPLORATORY.",
    ),
    "E3": (
        ("a3-lab2",),
        "Amendment 3 §6 and 3.2(a,d): secondary Pusher endpoint at the locked "
        "budget. Kruskal–Wallis and exact MWU over six pairs, with Holm.",
    ),
    "E3_post_run": (
        ("a3-lab2-post",),
        "Amendment 3.3(b): evaluate the locked champions from the "
        "complete E3 source campaign at the task and 2× budgets. EXPLORATORY.",
    ),
    "H1": (
        ("a3-lab", "a3-lab2"),
        "Amendment 3 §7: V1 where structure matters and V2/V0 elsewhere "
        "supports the conditional form. V2 throughout refutes the mechanism. V3 weighs against H1.",
    ),
    "P3": (
        ("a3-lab",),
        "Final decisions D1: assess whether the total-evaluation advantage shrinks or "
        "vanishes when counted in valid evaluations. D1 specifies a qualitative rule.",
    ),
    "P3'": (
        ("a3-lab",),
        "Amendments 3 and 3.1, with A3.3a: Walker-v0 threshold for total and valid "
        "counts within 200. Runs that do not reach 10.0 tie for worst. A12 above 0.5 means faster.",
    ),
    "P6": (
        ("a3-lab2",),
        "Amendment 3 §§5–6: use the nca vs direct_v pair in the E3 Holm family. "
        "Rule out very large effects only when the 90% A12 interval is inside [0.25, 0.75].",
    ),
    "V-rules": (
        ("a3-lab", "a3-lab2"),
        "Amendment 3 §7: assign V1, V2, V3 or V0 to each "
        "developmental arm within each available task, using the registered A12 and Holm rules.",
    ),
}


def build_slots(pending):
    """Return the status of each registered future result slot from the pending checks."""
    slots = {}
    for name, (campaigns, rule) in SLOT_RULES.items():
        required = (*campaigns, "a3-lab2") if name == "E3_post_run" else campaigns
        slots[name] = {
            "status": ("COMPLETE" if all(pending[cid]["status"] == "COMPLETE" for cid in required) else "PENDING"),
            "campaigns": list(campaigns),
            "registered_rule": rule,
        }
    for task, campaign in (("Walker-v0", "a3-lab"), ("UpStepper-v0", "a3-lab"), ("Pusher-v0", "a3-lab2")):
        for arm in ("nca", "rule_based"):
            slots[f"V-rule {task} {arm}"] = {
                "status": "COMPLETE" if pending[campaign]["status"] == "COMPLETE" else "PENDING",
                "campaigns": [campaign],
                "registered_rule": SLOT_RULES["V-rules"][1],
            }
    return slots


def _m(P, ids):
    return {k: P.get(v) for k, v in ids.items() if P.has(v)}, {k: v for k, v in ids.items() if P.has(v)}


def build(ctx):
    """Build ``results_summary.json`` from the analysis context."""
    P, e1 = ctx["P"], ctx["e1"]
    exps = {}
    slots = build_slots(ctx["pending"])
    tasks = {}
    for (task, arm, seed), run in sorted(e1.runs.items()):
        ids = {
            "best_at_300": f"E1/{task}/primary/{arm}/s{seed}",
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
            "best_at_200": f"E1/{task}/dyn/{arm}/s{seed}/best_at_200",
        }
        metrics, prov = _m(P, ids)
        tasks.setdefault(task, {}).setdefault(arm, {})[f"s{seed}"] = {
            "status": "COMPLETE" if len(run["frame"]) == 300 else "INCOMPLETE",
            "source": run["label"],
            "metrics": metrics,
            "provenance_ids": prov,
        }
    exps["E1"] = {
        "label": "CONFIRMATORY primary endpoint (registered); other metrics as labelled in the reports",
        "status": "COMPLETE",
        "tasks": tasks,
    }
    mono = {}
    for (task, arm, seed), run in sorted(e1.mono.items()):
        metrics, prov = _m(P, {"best_at_300": f"E1m/{task}/primary/{arm}/s{seed}"})
        mono.setdefault(task, {}).setdefault(arm, {})[f"s{seed}"] = {
            "status": "COMPLETE",
            "source": run["label"],
            "metrics": metrics,
            "provenance_ids": prov,
        }
    exps["E1_monotone_contrast"] = {
        "label": "registered mechanistic contrast, original seeds 0-4",
        "status": "COMPLETE",
        "tasks": mono,
    }
    for exp, cids in (("E2", ("a3-lab", "a3-lab-wx")), ("E3", ("a3-lab2",))):
        t = {}
        for cid in cids:
            inv = ctx["pending"][cid]
            for r in inv["runs"]:
                st = r["state"] if inv["status"] == "COMPLETE" else "PENDING"
                if (
                    st
                    not in SCHEMA["properties"]["experiments"]["additionalProperties"]["properties"]["tasks"][
                        "additionalProperties"
                    ]["additionalProperties"]["additionalProperties"]["properties"]["status"]["enum"]
                ):
                    st = "INCOMPLETE"
                t.setdefault(r["task"], {}).setdefault(r["arm"], {})[f"s{r['seed']}"] = {
                    "status": st,
                    "source": cid,
                    "metrics": None,
                    "provenance_ids": None,
                }
        exps[exp] = {"label": "Registered search analysis", "status": slots[exp]["status"], "tasks": t}
    for exp, cid in (("E2_post_run", "a3-lab"), ("E2_post_run_wx", "a3-lab-wx"), ("E3_post_run", "a3-lab2-post")):
        inv = ctx["pending"][cid]
        t = {}
        for tr in inv.get("trainings", []):
            t.setdefault(tr["task"], {}).setdefault("stage", {})[tr["stage"]] = {
                "status": (tr["state"] if inv["status"] == "COMPLETE" else "PENDING"),
                "source": cid,
                "metrics": {
                    "expected_trainings": tr["trainings"],
                    "settled": tr["settled"],
                    "exploratory": tr["exploratory"],
                },
                "provenance_ids": None,
            }
        status = slots[exp]["status"] if exp in slots else ("COMPLETE" if inv["status"] == "COMPLETE" else "PENDING")
        exps[exp] = {"label": "post-run stages", "status": status, "tasks": t}
    exps["E3_carrying_slot"] = {
        "label": "Carrier-v0 and fallback BeamToppler-v0 failed the CEILING gate (Amendment 3.2 a)",
        "status": "NOT RUN",
        "tasks": {},
    }
    exps["E4"] = {"label": "Walker-v0 7x7 withdrawn (Amendment 3.2 e)", "status": "WITHDRAWN", "tasks": {}}
    if ctx["e5"]:
        t = {}
        for r in ctx["e5"]["rows"]:
            ids = {
                k: f"E5/g{r['grid']}/{r['arm']}/{k}"
                for k in (
                    "validity",
                    "distinct_valid_bodies",
                    "mut_mean",
                    "mut_neutral_share",
                    "walk_distinct_valid_mean",
                    "gen0_draws_per_valid",
                    "genome_bits_mean",
                )
            }
            metrics, prov = _m(P, ids)
            t.setdefault(f"grid_{r['grid']}", {}).setdefault(r["arm"], {})["seed_0"] = {
                "status": "COMPLETE",
                "source": "results/a3/grid_study",
                "metrics": metrics,
                "provenance_ids": prov,
            }
        exps["E5"] = {"label": "PPO-free encoding study", "status": "COMPLETE", "tasks": t}
    return {
        "format": "evodevo-results-summary-v1",
        "stamp": ctx["stamp"],
        "experiments": exps,
        "slots": slots,
        "mutation_step": ctx["mutation"],
        "a3_results": ctx["a3"],
        "verdicts": {row["id"]: {"status": row["status"], "verdict": row["verdict"]} for row in ctx["verdicts"]},
    }


def validate(obj):
    """Validate the summary against its JSON schema; return None if jsonschema is absent."""
    try:
        import jsonschema
    except ImportError:
        return None
    jsonschema.validate(obj, SCHEMA)
    return True
