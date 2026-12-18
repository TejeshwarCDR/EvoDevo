"""Registered constants and document-quoted values, each with file + field/line provenance."""

from __future__ import annotations

import inspect
import json
import math
import re
from pathlib import Path

FN = "evodevo/analysis/final/regconst.py"


def _line(path, pattern):
    for i, line in enumerate(Path(path).read_text().splitlines(), 1):
        m = re.search(pattern, line)
        if m:
            return i, m
    raise RuntimeError(f"pattern {pattern!r} not found in {path}")


def register(P, repo, e1_manifest_path):
    """Record the registered constants and verdict inputs from the A3 registration as provenance."""
    repo = Path(repo)
    reg = repo / "docs/campaign_prep/a3/a3_registration.json"
    r = json.loads(reg.read_text())
    v = r["verdicts"]
    for pid, val, fld in (
        ("REG/A3/V1/a12_min", v["V1"]["a12_min"], "verdicts.V1.a12_min"),
        ("REG/A3/V1/holm_p_max", v["V1"]["holm_p_max_exclusive"], "verdicts.V1.holm_p_max_exclusive"),
        (
            "REG/A3/V1/upstepper_reeval_a12_min",
            v["V1"]["upstepper_reevaluated_a12_min"],
            "verdicts.V1.upstepper_reevaluated_a12_min",
        ),
        ("REG/A3/V2/vs_direct_a12_min", v["V2"]["vs_direct_a12_min"], "verdicts.V2.vs_direct_a12_min"),
        ("REG/A3/V2/range_lo", v["V2"]["vs_direct_v_a12_range"][0], "verdicts.V2.vs_direct_v_a12_range[0]"),
        ("REG/A3/V2/range_hi", v["V2"]["vs_direct_v_a12_range"][1], "verdicts.V2.vs_direct_v_a12_range[1]"),
        ("REG/A3/V3/a12_min", v["V3"]["a12_min"], "verdicts.V3.a12_min"),
        (
            "REG/A3/wording/lo",
            r["statistics"]["wording"]["very_large_effect_ruled_out_if_90ci_within"][0],
            "statistics.wording...[0]",
        ),
        (
            "REG/A3/wording/hi",
            r["statistics"]["wording"]["very_large_effect_ruled_out_if_90ci_within"][1],
            "statistics.wording...[1]",
        ),
        (
            "REG/A3/ci_reported",
            r["statistics"]["effect_size"]["bootstrap_ci_reported"],
            "statistics.effect_size.bootstrap_ci_reported",
        ),
        (
            "REG/A3/ci_wording",
            r["statistics"]["effect_size"]["bootstrap_ci_for_wording"],
            "statistics.effect_size.bootstrap_ci_for_wording",
        ),
    ):
        P.put(pid, val, files=[reg], field=fld, fn=FN + ":register")
    a2 = repo / "docs/campaign_prep/ext/A2_DECISIONS.json"
    d = json.loads(a2.read_text())
    P.put(
        "REG/A2/reeval_n", d["reevaluation"]["n_per_champion"], files=[a2], field="reevaluation.n_per_champion", fn=FN
    )
    P.put("REG/A2/reeval_seed_base", d["reevaluation"]["seed_base"], files=[a2], field="reevaluation.seed_base", fn=FN)
    P.put("REG/A2/robust_n", d["robustness"]["n_per_champion"], files=[a2], field="robustness.n_per_champion", fn=FN)
    P.put("REG/A2/robust_seed_base", d["robustness"]["seed_base"], files=[a2], field="robustness.seed_base", fn=FN)
    for task, t in d["tasks"].items():
        P.put(
            f"REG/A2/{task}/ppo_timesteps", t["ppo_timesteps"], files=[a2], field=f"tasks.{task}.ppo_timesteps", fn=FN
        )
        P.put(f"REG/A2/{task}/K", t["ppo_seeds"], files=[a2], field=f"tasks.{task}.ppo_seeds", fn=FN)
    P.put("REG/A2/eval_budget", d["shared"]["eval_budget"], files=[a2], field="shared.eval_budget", fn=FN)
    # milestone constants (registered implementation)
    from evodevo.campaign import milestone

    src = Path(inspect.getsourcefile(milestone))
    sig = inspect.signature(milestone._a12_ci)
    P.put(
        "REG/milestone/bootstrap_seed",
        sig.parameters["seed"].default,
        files=[src],
        field="_a12_ci default seed",
        fn=FN + " (inspect.signature)",
    )
    P.put(
        "REG/milestone/bootstrap_n",
        sig.parameters["n_boot"].default,
        files=[src],
        field="_a12_ci default n_boot",
        fn=FN + " (inspect.signature)",
    )
    ln, m = _line(src, r"math\.comb\(na \+ nb, na\) <= (\d+)")
    P.put("REG/milestone/exact_enumeration_limit", int(m.group(1)), files=[src], field=f"line {ln}", fn=FN)
    P.put("MATH/comb_20_10", math.comb(20, 10), files=[], field="C(20,10)", fn="math.comb")
    P.put("MATH/comb_10_5", math.comb(10, 5), files=[], field="C(10,5)", fn="math.comb")
    P.put("MATH/min_exact_p_5v10", 2 / math.comb(15, 5), files=[], field="2/C(15,5)", fn="math.comb")
    P.put("MATH/min_exact_p_5v5", 2 / math.comb(10, 5), files=[], field="2/C(10,5)", fn="math.comb")
    # Amendment 3.2 quoted values
    a32 = repo / "docs/campaign_prep/a3/AMENDMENT_3_2.md"
    ln, m = _line(a32, r"largest \|Δ\| = ([0-9.]+)")
    P.put("DOC/A3.2/lab2_replay_max_abs_delta", float(m.group(1)), files=[a32], field=f"line {ln}", fn=FN)
    ln, m = _line(a32, r"(\d+)% of children are unchanged")
    P.put("DOC/A3.2/nca7x7_unchanged_percent", int(m.group(1)), files=[a32], field=f"line {ln}", fn=FN)
    ln, m = _line(a32, r"E1 \(a2-production\) completed on (\S+) at (\S+) IST")
    P.put("DOC/A3.2/e1_completed", f"{m.group(1)} {m.group(2)} IST", files=[a32], field=f"line {ln}", fn=FN)
    a1 = repo / "docs/campaign_prep/a3/AMENDMENT_3.md"
    ln, m = _line(a1, r"direct spends about (\d+)% of its budget on invalid bodies")
    P.put("DOC/A3.0/direct_invalid_percent_s0_4", int(m.group(1)), files=[a1], field=f"line {ln}", fn=FN)
    # grid-study design
    gd = repo / "docs/campaign_prep/a3/A3_GRID_DECISIONS.json"
    g = json.loads(gd.read_text())["provenance"]["design"]
    for k in ("n", "parents", "walks", "walk_steps", "max_consecutive_rejections", "gen0_valid_target"):
        P.put(f"REG/E5/design/{k}", g[k], files=[gd], field=f"provenance.design.{k}", fn=FN)
    # manifest stage constants
    man = json.loads(Path(e1_manifest_path).read_text())
    for st in man["plan"]["stages"]:
        P.put(
            f"REG/a2plan/{st['stage_id']}/n",
            st["n"],
            files=[e1_manifest_path],
            field=f"plan.stages[{st['stage_id']}].n",
            fn=FN,
        )
        P.put(
            f"REG/a2plan/{st['stage_id']}/budget",
            st["budget"],
            files=[e1_manifest_path],
            field=f"plan.stages[{st['stage_id']}].budget",
            fn=FN,
        )


def a31_walker_table(P, repo, e1):
    """Parse Amendment 3.1's quoted Walker-v0 seeds 0-4 'evaluations to reach 10.0' table and compare."""
    path = Path(repo) / "docs/campaign_prep/a3/AMENDMENT_3_1.md"
    quoted = {}
    for i, line in enumerate(path.read_text().splitlines(), 1):
        m = re.match(r"\s*\|\s*(nca|rule_based|direct)\s*\|(.*)\|\s*$", line)
        if m and line.count("|") == 7:
            cells = [c.strip() for c in m.group(2).split("|")]
            quoted[m.group(1)] = (i, [None if c.startswith("not reached") else int(c) for c in cells])
    ok = True
    for arm, (_ln, vals) in quoted.items():
        for seed, v in enumerate(vals):
            ours = P.get(f"E1/Walker-v0/dyn/{arm}/s{seed}/evals_to_10_total")
            ok &= ours == v
    P.put(
        "DOC/A3.1/walker_evals_to_10_table_reproduced",
        bool(ok and len(quoted) == 3),
        files=[path],
        field="table lines " + ", ".join(f"{a}:{ln}" for a, (ln, _v) in sorted(quoted.items())),
        fn=FN + ":a31_walker_table",
        derived=[f"E1/Walker-v0/dyn/{a}/s{s}/evals_to_10_total" for a in quoted for s in range(5)],
    )
