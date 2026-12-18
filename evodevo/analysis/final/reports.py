"""Report generators for 02-11. Every number is printed by ``C`` (prose: value [P:id]) or ``V`` (table cell,
with the row's ID column naming the prefix). ``check_citations`` verifies every cited ID exists."""

from __future__ import annotations

import re

from .common import fmt, md_table, write_text

CITED = set()
_P = None
ARMS = ("direct", "nca", "rule_based")
TASKS = ("Walker-v0", "UpStepper-v0", "ObstacleTraverser-v1")
TIER = {"Walker-v0": "easy", "UpStepper-v0": "medium", "ObstacleTraverser-v1": "hard"}


def C(pid, digits=4, unit=""):
    """Return a provenance value formatted with its ``[P:id]`` citation, and mark it cited."""
    CITED.add(pid)
    value = _P.get(pid)
    text = str(value) if pid.endswith("seed_base") else fmt(value, digits)
    return f"{text}{unit} [P:{pid}]"


def V(pid, digits=4):
    """Return a provenance value formatted without a citation, and mark it cited."""
    CITED.add(pid)
    return fmt(_P.get(pid), digits)


def G(pid):
    """Return a raw provenance value and mark it cited."""
    CITED.add(pid)
    return _P.get(pid)


def banner(ctx):
    """Return the optional stamp banner placed at the top of each report."""
    return f"> **{ctx['stamp']}**\n\n" if ctx.get("stamp") else ""


def reading(p_holm, a12, a, b):
    """Return the registered wording for one pairwise comparison."""
    if p_holm is None:
        return "NOT AVAILABLE"
    if p_holm < 0.05:
        return f"detectable difference: {a if a12 > 0.5 else b} higher"
    return "no detectable difference at this sample size"


def pair_id(task, a, b):
    """Return the provenance ID prefix of a pairwise E1 comparison."""
    return f"E1/{task}/pair/{a}-vs-{b}"


# =============================================================================== verdicts
def verdicts(P, e1, a3res, pending, e5res):
    """Derive the registered hypothesis verdicts from the analysis results."""
    global _P
    _P = P
    CITED.clear()
    rows = []

    def add(**kw):
        rows.append(kw)

    w_n = C("E1/Walker-v0/a12_over_direct/nca", 3)
    w_r = C("E1/Walker-v0/a12_over_direct/rule_based", 3)
    u_n = C("E1/UpStepper-v0/a12_over_direct/nca", 3)
    u_r = C("E1/UpStepper-v0/a12_over_direct/rule_based", 3)
    o_n = C("E1/ObstacleTraverser-v1/a12_over_direct/nca", 3)
    o_r = C("E1/ObstacleTraverser-v1/a12_over_direct/rule_based", 3)
    num = {
        k: G(f"E1/{t}/a12_over_direct/{x}")
        for k, t, x in (
            ("w_n", "Walker-v0", "nca"),
            ("w_r", "Walker-v0", "rule_based"),
            ("u_n", "UpStepper-v0", "nca"),
            ("u_r", "UpStepper-v0", "rule_based"),
            ("o_n", "ObstacleTraverser-v1", "nca"),
            ("o_r", "ObstacleTraverser-v1", "rule_based"),
        )
    }
    hw = {x: C(f"{pair_id('Walker-v0', 'direct', x)}/p_holm_task") for x in ("nca", "rule_based")}
    hu = {x: C(f"{pair_id('UpStepper-v0', 'direct', x)}/p_holm_task") for x in ("nca", "rule_based")}
    ids_w = [f"{pair_id('Walker-v0', 'direct', x)}/{k}" for x in ("nca", "rule_based") for k in ("a12", "p_holm_task")]
    ids_u = [
        f"{pair_id('UpStepper-v0', 'direct', x)}/{k}" for x in ("nca", "rule_based") for k in ("a12", "p_holm_task")
    ]
    ids_o = [
        f"{pair_id('ObstacleTraverser-v1', 'direct', x)}/{k}"
        for x in ("nca", "rule_based")
        for k in ("a12", "p_holm_task")
    ]
    add(
        id="P1",
        source="final_decisions.md D1",
        label="CONFIRMATORY (registered per-task test); rule qualitative",
        statement="On Walker-v0 the advantage of developmental over direct encoding is small or absent.",
        decision_rule="Not quantified in D1. Registered test: per-task pairwise Mann-Whitney U, Holm over 3 pairs (Amendment 2 (j)); "
        "use the registered wording for non-significant results.",
        data="E1 Walker-v0 best at evaluation 300, seeds 0-9 per arm",
        status="VERDICT",
        verdict=(
            "no detectable difference at this sample size for either developmental arm against direct (Holm p "
            f"{hw['nca']} nca, {hw['rule_based']} rule_based); A12 of the developmental arm over direct "
            f"{w_n} (nca), {w_r} (rule_based): consistent with 'small or absent' at the registered test, "
            "but the point estimates are not small, so absence is not shown"
        ),
        ids=";".join(ids_w),
    )
    larger = [
        x for x, wu in (("nca", (num["u_n"], num["w_n"])), ("rule_based", (num["u_r"], num["w_r"]))) if wu[0] > wu[1]
    ]
    add(
        id="P2",
        source="final_decisions.md D1",
        label="descriptive (no registered between-task test)",
        statement="On UpStepper-v0 the advantage is larger than on Walker-v0.",
        decision_rule="Not quantified; read as A12(developmental vs direct) on UpStepper-v0 > on Walker-v0 at the primary "
        "endpoint, with the registered per-task tests reported. No pooled or between-task test is registered.",
        data="E1 Walker-v0 and UpStepper-v0 best at 300, seeds 0-9",
        status="VERDICT",
        verdict=(
            f"{'mixed' if len(larger) == 1 else ('larger for both arms' if len(larger) == 2 else 'not larger for either arm')}: "
            f"A12 vs direct UpStepper / Walker = {u_n} / {w_n} for nca "
            f"(UpStepper Holm p {hu['nca']}) and {u_r} / {w_r} for rule_based (UpStepper Holm p "
            f"{hu['rule_based']}); larger on UpStepper for: {', '.join(larger) or 'neither arm'}. "
            "At UpStepper-v0 champion re-evaluation there is no detectable difference at this sample size (see reliability.md)"
        ),
        ids=";".join(ids_w + ids_u),
    )
    e2w = (a3res or {}).get("E2_Walker")
    p3_reading = "PENDING"
    if e2w:
        total = {row["x"]: row for row in e2w["evals_to_10_total"]}
        valid = {row["x"]: row for row in e2w["evals_to_10_valid"]}
        p3_reading = "Walker-v0 A12 against direct_v, total → valid: " + "; ".join(
            f"{arm} {C(total[arm]['id'] + '/a12')} → {C(valid[arm]['id'] + '/a12')}" for arm in ("nca", "rule_based")
        )
    add(
        id="P3",
        source="final_decisions.md D1",
        label="Registered qualitative prediction",
        statement="The advantage shrinks or vanishes when measured against valid evaluations.",
        decision_rule="D1 specifies a qualitative rule. Read the total and valid counts alongside the "
        "repaired-direct comparison and the P3′ test.",
        data="Walker-v0 primary (a3-lab)",
        status="VERDICT" if e2w else "PENDING",
        verdict=p3_reading,
        ids="",
    )
    add(
        id="P3'",
        source="AMENDMENT_3 section 5; 3.1 section 1; 3.3 a",
        label="CONFIRMATORY (E2)",
        statement="direct_v reaches fitness 10.0 on Walker-v0 in about as few evaluations as nca and rule_based.",
        decision_rule="Exact Mann-Whitney on evaluations to reach 10.0 (total and valid) and best at evaluation 200, "
        "family {nca, rule_based, direct} vs direct_v, Holm; wording by the 90% A12 CI. Primary: direct_v "
        "s0-4 vs E1 s0-9; secondary (3.3 a): s0-9; the primary governs.",
        data="a3-lab (Walker-v0 direct_v s0-4); a3-lab-wx (s5-9)",
        status="VERDICT" if e2w else "PENDING (a3-lab; secondary a3-lab-wx)",
        verdict=e2w["P3prime"] if e2w else "PENDING",
        ids="",
    )
    add(
        id="P4",
        source="PREREGISTRATION_EXT section 7.6",
        label="EXPLORATORY (registered as exploratory)",
        statement="The developmental arms' A12 against direct is at least as large on the medium and hard extension tasks "
        "as on Walker-v0.",
        decision_rule="A12(arm vs direct) on each extension task >= A12 on Walker-v0. Under Amendment 2 the only extension "
        "task run is ObstacleTraverser-v1 (hard); Climber-v0 and CaveCrawler-v0 were excluded.",
        data="E1 Walker-v0 and ObstacleTraverser-v1 best at 300",
        status="VERDICT (EXPLORATORY)",
        verdict=(
            f"nca {o_n} vs {w_n}; rule_based {o_r} vs {w_r} (ObstacleTraverser-v1 vs Walker-v0): "
            + (
                "holds for both arms"
                if num["o_n"] >= num["w_n"] and num["o_r"] >= num["w_r"]
                else "holds for "
                + (
                    ", ".join(
                        x
                        for x, ok in (("nca", num["o_n"] >= num["w_n"]), ("rule_based", num["o_r"] >= num["w_r"]))
                        if ok
                    )
                    or "neither arm"
                )
            )
            + "; no medium extension task exists"
        ),
        ids=";".join(ids_w + ids_o),
    )
    add(
        id="P5",
        source="AMENDMENT_3 section 5",
        label="-",
        statement="Carrier-v0: nca >= direct_v; rule_based lowest.",
        decision_rule="E3 family on Carrier-v0 (or fallback BeamToppler-v0)",
        data="E3 carrying slot",
        status="NOT TESTED",
        verdict="NOT TESTED: Carrier-v0 and BeamToppler-v0 both failed the CEILING gate (Amendment 3.2 a)",
        ids="",
    )
    e3 = (a3res or {}).get("E3_Pusher")
    add(
        id="P6",
        source="AMENDMENT_3 section 5",
        label="secondary (E3, n = 5)",
        statement="Pusher-v0: nca ~ direct_v (little structure needed).",
        decision_rule=(
            "E3 family (Kruskal-Wallis over 4 arms, 6 pairs, Holm, exact MWU); 'very large effect ruled out' only "
            f"if the {C('REG/A3/ci_wording')} A12 CI lies inside [{C('REG/A3/wording/lo')}, {C('REG/A3/wording/hi')}]."
        ),
        data="a3-lab2 (Pusher-v0, 4 arms x s0-4)",
        status="VERDICT" if e3 else "PENDING (a3-lab2)",
        verdict=e3["P6_wording"] if e3 else "PENDING",
        ids=e3["P6_row"] if e3 else "",
    )
    add(
        id="P7",
        source="AMENDMENT_3 section 5",
        label="-",
        statement="The nca-vs-direct_v gap grows from 5x5 to 7x7.",
        decision_rule="E4 7x7 physics runs",
        data="E4",
        status="NOT TESTED",
        verdict="NOT TESTED: E4 (7x7) withdrawn (Amendment 3.2 e); scaling reported from E5 only",
        ids="",
    )
    for task, key in (("UpStepper-v0", "E2_UpStepper"), ("Walker-v0", "E2_Walker")):
        r = (a3res or {}).get(key)
        for x in ("nca", "rule_based"):
            add(
                id=f"V-rule {task} {x}",
                source="AMENDMENT_3 section 7",
                label="CONFIRMATORY (E2)",
                statement=f"{x} vs direct_v verdict on {task}: V1 prior beyond validity / V2 validity only / V3 prior hurts / V0",
                decision_rule=(
                    f"V1: A12(X vs direct_v) >= {C('REG/A3/V1/a12_min')} with Holm p < {C('REG/A3/V1/holm_p_max')} "
                    f"(UpStepper also re-evaluated A12 >= {C('REG/A3/V1/upstepper_reeval_a12_min')}); "
                    f"V2: A12(X vs direct) >= {C('REG/A3/V2/vs_direct_a12_min')} and A12(X vs direct_v) in "
                    f"[{C('REG/A3/V2/range_lo')}, {C('REG/A3/V2/range_hi')}]; V3: A12(direct_v vs X) >= "
                    f"{C('REG/A3/V3/a12_min')} with Holm p < {C('REG/A3/V1/holm_p_max')}; V0 otherwise"
                ),
                data="a3-lab",
                status="VERDICT" if r else "PENDING (a3-lab)",
                verdict=r["verdicts"][x] if r else "PENDING",
                ids="",
            )
    for arm in ("nca", "rule_based"):
        add(
            id=f"V-rule Pusher-v0 {arm}",
            source="AMENDMENT_3 section 7",
            label="Secondary (E3)",
            statement=f"{arm} vs direct_v on Pusher-v0",
            decision_rule="Apply the registered V1, V2, V3 and V0 rules at the primary endpoint.",
            data="a3-lab2",
            status="VERDICT" if e3 else "PENDING",
            verdict=e3["verdicts"][arm] if e3 else "PENDING",
            ids=f"E3/{e3['task']}/verdict/{arm}" if e3 else "",
        )

    up = (a3res or {}).get("E2_UpStepper")
    h1 = "PENDING"
    if up and e2w and e3:
        judgments = []
        for arm in ("nca", "rule_based"):
            pattern = [result["verdicts"][arm].split()[0] for result in (up, e2w, e3)]
            if "V3" in pattern:
                stance = "evidence against H1"
            elif all(value == "V2" for value in pattern):
                stance = "evidence against the registered mechanism"
            elif pattern[0] == "V1" and all(value in ("V2", "V0") for value in pattern[1:]):
                stance = "supports the conditional form on the available tasks"
            else:
                stance = "inconclusive under the registered stance rules"
            judgments.append(f"{arm}: {stance}")
        h1 = "; ".join(judgments) + ". Carrier-v0 was not tested."
    add(
        id="H1",
        source="final_decisions.md D1; AMENDMENT_3 section 7 (stance)",
        label="CONFIRMATORY (pattern across tasks)",
        statement="Developmental encodings impose a structural prior that improves search efficiency under a fixed budget "
        "where task performance depends on structured morphology.",
        decision_rule="Stance (3.0 section 7): V1 where structure matters (UpStepper; Carrier not tested) with V2 or V0 "
        "elsewhere supports the conditional form; V2 everywhere refutes its mechanism; V3 anywhere is evidence "
        "against H1. D1 disconfirmation also lists 'an advantage that disappears under valid-evaluation "
        "normalisation and under the repaired-direct baseline'.",
        data="E2 V-rules (a3-lab), E3 (a3-lab2); E1 gives the direct-baseline pattern",
        status="PENDING" if h1 == "PENDING" else "VERDICT",
        verdict=h1,
        ids="",
    )
    floor = G("E1/ObstacleTraverser-v1/floor/task_floor_limited")
    add(
        id="Floor check",
        source="PREREGISTRATION_EXT 7.4; Amendment 2 (j)",
        label="registered check",
        statement="ObstacleTraverser-v1 is floor-limited if every arm's median final best <= Q75 of valid generation-0 fitness.",
        decision_rule="as stated",
        data="E1 ObstacleTraverser-v1",
        status="VERDICT",
        verdict=("FLOOR-LIMITED" if floor else "not floor-limited: every arm's median exceeds Q75"),
        ids="E1/ObstacleTraverser-v1/floor/task_floor_limited;E1/ObstacleTraverser-v1/floor/q75_generation0_valid",
    )
    return rows


def write_all(out, ctx):
    """Render and write every Markdown report into ``out``."""
    global _P
    _P = ctx["P"]
    reports = {
        "e1_main.md": lambda: r04(ctx) + "\n" + r03(ctx),
        "reliability.md": lambda: r05(ctx),
        "dynamics.md": lambda: r06(ctx),
        "morphology.md": lambda: r07(ctx),
        "e5_encoding.md": lambda: r08(ctx),
        "hypotheses.md": lambda: r09(ctx),
        "pending.md": lambda: r10(ctx),
        "paper_facts.md": lambda: r11(ctx),
    }
    for name, render in reports.items():
        write_text(out / name, render())


def check_citations(out, P):
    """Raise RuntimeError if any cited provenance ID is unresolved."""
    cited = set(CITED)
    for md in out.glob("*.md"):
        cited.update(pid for pid in re.findall(r"\[P:([^\]]+)\]", md.read_text()) if "<" not in pid)
    missing = sorted(cited - P.entries.keys())
    if missing:
        raise RuntimeError(f"unresolved provenance IDs: {missing[:20]}")


def r03(ctx):
    """Return the E1 data-integrity section of ``e1_main.md``."""
    inv = ctx["inventory"]
    s = [
        banner(ctx),
        "## Integrity audit\n",
        "Scope: the 90 E1 runs (3 tasks x 3 arms x seeds 0-9) plus the 10 `rule_based_monotone` runs, all re-read from "
        "their `run_log.jsonl`, checkpoints and the campaign manifests. Implementation: `evoan/audit.py`, "
        "`evoan/integrity.py`.\n",
        "## Checksums\n",
    ]
    for cid, campaign in inv.items():
        if campaign["mirror"]["present"]:
            pid = f"INV/{cid}/mirror"
            s.append(
                f"- `{cid}` at `{campaign['path']}`: {C(f'{pid}/matched')} of {C(f'{pid}/entries')} "
                f"entries match the shipped `mirror_checksums.json`. Missing {C(f'{pid}/missing')}. "
                f"Mismatched {C(f'{pid}/mismatched')}. Unlisted files {C(f'{pid}/extra_local')}."
            )
        else:
            s.append(f"- `{cid}`: no mirror_checksums.json shipped.")
    s.append(
        f"- E1 seed merge equals the registered resolver `a2_report.phase_sources`: {C('E1/merge_matches_registered_resolver')}.\n"
    )
    s.append("## Budget consumption and sentinels\n")
    s.append(
        f"- Runs audited: {C('AUD/total/runs')}; complete (300 contiguous evaluation indices): {C('AUD/total/runs_complete')}; "
        f"last checkpoint agrees with the run log (evaluations used, valid count): {C('AUD/total/runs_checkpoint_agrees')}."
    )
    s.append(
        f"- Evaluations: {C('AUD/total/evaluations')} = valid {C('AUD/total/valid')} + invalid {C('AUD/total/invalid')}. "
        f"Rows at the sentinel −10: {C('AUD/total/sentinel_fitness_rows')}; invalid rows not at the sentinel: "
        f"{C('AUD/total/invalid_not_at_sentinel')}."
    )
    s.append(
        f"- **Valid fitness below −10: {C('AUD/total/valid_below_minus10')}** (expected 0; Amendment 3 section 4 "
        f"precondition holds, so the valid-above-invalid ranking rule is a no-op on E1). Valid fitness at or below −10: "
        f"{C('AUD/total/valid_at_or_below_sentinel')}."
    )
    s.append(
        f"- Partial K completions (one of K=2 trainings failed): {C('AUD/total/partial_k_completions')}; "
        f"run-log infra failures: {C('AUD/total/infra_failure_count_sum')}; cache hits: {C('AUD/total/cache_hits')} "
        "(cache disabled in E1). Timeouts and retries: none recorded (journal: 0 errors, 0 duplicate keys; 02)."
    )
    s.append(
        f"- Runs with **no valid body in 300 evaluations**: {C('AUD/total/runs_without_valid')}, all `direct` seed 6 "
        f"(Walker-v0 {C('AUD/Walker-v0/direct/runs_without_valid')}, UpStepper-v0 {C('AUD/UpStepper-v0/direct/runs_without_valid')}, "
        f"ObstacleTraverser-v1 {C('AUD/ObstacleTraverser-v1/direct/runs_without_valid')}). They stay in every test at the "
        "sentinel (analysis protocol section 6)."
    )
    s.append(
        f"- Walker-v0/UpStepper-v0 seeds 5-9 configs differ from the original seed-0 config in fields other than seed and "
        f"output_dir: {C('AUD/total/a2_seed59_runs_config_differs')} runs (Amendment 2 (d): only the seed may differ).\n"
    )
    s.append("### Invalid share of evaluations per arm\n")
    s.append(
        md_table(
            ["task"] + list(ARMS) + ["direct, seeds 0-4 only"],
            [
                [t2]
                + [V(f"AUD/{t2}/{a}/invalid_share", 3) for a in ARMS]
                + [V(f"AUD/{t2}/direct/invalid_share_s0_4", 3)]
                for t2 in TASKS
            ],
        )
    )
    s.append(
        "\nAmendment 3 (section 1) quoted 'about "
        + C("DOC/A3.0/direct_invalid_percent_s0_4")
        + "%' of direct's budget invalid in seeds 0-4; the seeds 0-4 column above is the check of that statement against the run logs."
    )
    s.append(
        "\nCell ID: `AUD/<task>/<arm>/invalid_share`. Per-run budget rows: `tables/integrity_run_audit.csv` "
        "(IDs `AUD/<task>/<arm>/s<seed>/<field>`).\n"
    )
    s.append("## Independence\n")
    s.append(
        f"- **Generation 0 is shared across tasks.** For every arm, the generation-0 body sequence of seed s is identical "
        f"on all three tasks: direct {C('AUD/gen0_identical_across_tasks/direct')}/10, nca "
        f"{C('AUD/gen0_identical_across_tasks/nca')}/10, rule_based {C('AUD/gen0_identical_across_tasks/rule_based')}/10 seeds. "
        "The EA's random stream is seeded by the run seed only, so runs with the same arm and seed on different tasks are "
        "not independent (they start from the same population). Within a task every run has its own seed, so the per-task "
        "tests are unaffected; any cross-task statement must not treat tasks as independent replicates."
    )
    s.append(
        f"- Full 300-evaluation body sequences identical on all three tasks: {C('AUD/identical_full_trajectories_across_tasks')} "
        "(an all-invalid run never meets fitness, so its trajectory cannot diverge)."
    )
    s.append(
        f"- **Repeated bodies return identical fitness.** {C('AUD/repeat_evaluations')} valid evaluations re-trained a body "
        f"already evaluated in the same run; {C('AUD/repeat_evaluations_with_different_fitness')} of them gave a different "
        "fitness. The PPO seed depends only on (run seed, k) (CODE_MAP d), so a repeat is a deterministic duplicate that "
        "consumes a budget slot and PPO compute without new information (cache disabled)."
    )
    dup = ctx["e1"].out["tables"].get("e1_duplicate_champions", [])
    dupm = ctx["e1"].out["tables"].get("e1m_duplicate_champions", [])
    s.append(
        "- **Identical champion bodies across seeds:** "
        + ("; ".join(f"{d['task']}: {d['runs']}" for d in dup + dupm) or "none")
        + ". Per task: "
        + ", ".join(f"{t2} {C(f'E1/{t2}/morph/duplicate_champion_groups')} shared-body group(s)" for t2 in TASKS)
        + ". Different seeds reaching the same body is convergence, not shared data; the runs remain separate units.\n"
    )
    s.append("## Exclusions\n")
    s.append(
        "No E1 run is excluded: every run used its full budget (Amendment 3's complete-runs rule is therefore a no-op on "
        "E1). Excluded *campaign directories* (not data of any registered experiment): `bounded-postfix-lifecycle`, "
        "`bounded-postfix-lifecycle-repeat`, `20260930T034016Z`, `results/a3/rehearsal/*` (REHEARSAL, tiny budgets).\n"
    )
    return "\n".join(s) + "\n"


# ------------------------------------------------------------------------------- 04
def r04(ctx):
    """Return the E1 main-results section of ``e1_main.md``."""
    e1 = ctx["e1"]
    s = [
        banner(ctx),
        "# E1 main results (a2-production)\n",
        "**CONFIRMATORY**: the registered primary endpoint (best-so-far fitness at evaluation 300, one value per run) with "
        "the registered per-task test: Kruskal-Wallis over 3 arms, pairwise two-sided Mann-Whitney U, Holm over the task's "
        "3 pairs, A12 with a bootstrap 95% CI (seed "
        + C("REG/milestone/bootstrap_seed")
        + ", "
        + C("REG/milestone/bootstrap_n")
        + " resamples) — PREREGISTRATION_EXT section 7.2 and Amendment 2 (j). "
        "Walker-v0 and UpStepper-v0 pool original-campaign seeds 0-4 with a2-production seeds 5-9 (Amendment 2 (d)); "
        "tasks are never pooled. Values come from the registered implementation (`evodevo.campaign.milestone._stats`) and "
        "reproduce the campaign's own milestone packages.\n",
        "A3.3a specifies the registered normal approximation as primary at 10 versus 10. "
        "The exact permutation p-value is reported alongside it. The registered implementation uses a normal "
        "approximation without tie or continuity correction when the number of permutations ("
        + C("MATH/comb_20_10")
        + ") exceeds its enumeration limit ("
        + C("REG/milestone/exact_enumeration_limit")
        + ").\n",
    ]
    for task in TASKS:
        s.append(f"## {task} ({TIER[task]})\n")
        rows = []
        for a in ARMS:
            b = f"E1/{task}/primary/{a}"
            seeds = e1.seeds(task, a)
            rows.append(
                [
                    a,
                    V(f"{b}/n"),
                    f"{V(f'{b}/median')} [{V(f'{b}/q25')}, {V(f'{b}/q75')}]",
                    f"{V(f'{b}/mean')} ± {V(f'{b}/sd')}",
                    " ".join(V(f"{b}/s{x}", 4) for x in seeds),
                    b,
                ]
            )
        s.append(md_table(["arm", "n", "median [IQR]", "mean ± sd", "per-seed values (s0…s9)", "ID"], rows))
        scipy_pid = f"E1/{task}/kw/scipy_p"
        scipy_p = C(scipy_pid) if _P.has(scipy_pid) else "not run"
        s.append(
            f"\nCells: `<ID>/n|median|q25|q75|mean|sd|s<seed>`. Kruskal-Wallis H = {C(f'E1/{task}/kw/H')}, "
            f"p = {C(f'E1/{task}/kw/p')} (SciPy: {scipy_p}).\n"
        )
        rows = []
        for a, b in (("direct", "nca"), ("direct", "rule_based"), ("nca", "rule_based")):
            pid = pair_id(task, a, b)
            rows.append(
                [
                    f"{a} vs {b}",
                    V(f"{pid}/U"),
                    V(f"{pid}/p_registered"),
                    V(f"{pid}/p_holm_task"),
                    V(f"{pid}/p_exact"),
                    f"{V(f'{pid}/a12', 3)} [{V(f'{pid}/a12_ci95_lo', 3)}, {V(f'{pid}/a12_ci95_hi', 3)}]",
                    f"[{V(f'{pid}/a12_ci90_lo', 3)}, {V(f'{pid}/a12_ci90_hi', 3)}]",
                    reading(G(f"{pid}/p_holm_task"), G(f"{pid}/a12"), a, b),
                    pid,
                ]
            )
        s.append(
            md_table(
                [
                    "pair (A12 = P(first > second))",
                    "U",
                    "p (registered, normal approx.)",
                    "Holm p (task, m=3)",
                    "p exact",
                    "A12 [95% CI]",
                    "90% CI",
                    "reading",
                    "ID",
                ],
                rows,
            )
        )
        s.append(
            "\nCells: `<ID>/U|p_registered|p_holm_task|p_exact|a12|a12_ci95_lo|a12_ci95_hi|a12_ci90_lo|a12_ci90_hi`.\n"
        )
    s.append("## SciPy cross-checks\n")
    if _P.has("E1/scipy/max_abs_diff_registered_vs_asymptotic"):
        s.append(
            "Maximum absolute differences across " + C("E1/scipy/pairs") + " pairs. "
            "Registered versus SciPy asymptotic without continuity correction: "
            + C("E1/scipy/max_abs_diff_registered_vs_asymptotic")
            + ". Exact permutation: "
            + C("E1/scipy/max_abs_diff_exact_vs_permutation")
            + ". SciPy exact Mann–Whitney for the "
            + C("E1/scipy/pairs_without_ties")
            + " pairs without ties: "
            + C("E1/scipy/max_abs_diff_exact_vs_scipy_exact")
            + ". Per-pair IDs use `<ID>/scipy_*`.\n"
        )
    else:
        s.append("SciPy cross-checks: not run (SciPy unavailable).\n")
    s.append("## Sensitivity to the Holm family (flagged in earlier analysis)\n")
    s.append(
        "Three families exist in the files: (i) **per task, 3 pairs** — registered primary (PREREGISTRATION_EXT 7.2, "
        "Amendment 2 (j)); (ii) one correction over all 9 cross-arm pairs of the three tasks; (iii) the "
        "`stats_protocol` family over every planned comparison (9 cross-arm + 2 rule_based vs monotone ablations), which "
        "7.2 keeps 'only as a secondary, more conservative view'.\n"
    )
    rows = []
    for r in e1.out["tables"]["e1_holm_family_sensitivity"]:
        if r["holm_task_m3"] is None:
            continue
        pid = r["id"]
        m = r["p_method"]
        rows.append(
            [
                r["task"],
                r["pair"],
                m,
                V(f"{pid}/holm_{m}_task3"),
                V(f"{pid}/holm_{m}_all9"),
                V(f"{pid}/holm_{m}_all11"),
                pid,
            ]
        )
    s.append(md_table(["task", "pair", "p-values", "Holm m=3 (primary)", "Holm m=9", "Holm m=11", "ID"], rows))
    s.append("\nCells: `<ID>/holm_<registered|exact>_<task3|all9|all11>`.\n")
    changed = []
    for r in e1.out["tables"]["e1_holm_family_sensitivity"]:
        if r["holm_task_m3"] is None:
            continue
        flags = [r["holm_task_m3"] < 0.05, r["holm_alltasks_m9"] < 0.05, r["holm_protocol_m11"] < 0.05]
        if len(set(flags)) > 1:
            changed.append(
                f"{r['task']} {r['pair']} ({r['p_method']} p): significant at 0.05 under m=3/m=9/m=11 = "
                + "/".join("yes" if f else "no" for f in flags)
            )
    s.append(
        "**Pairs whose 0.05 decision depends on the family or p-method:**\n\n"
        + ("\n".join(f"- {c}" for c in changed) or "- none")
        + "\n"
    )
    s.append(
        "The registered primary family (m=3 per task) governs; the others are reported so a reader can see the dependence.\n"
    )
    s.append("## Registered sensitivity: mean-of-K (UpStepper-v0, K = 2)\n")
    rows = []
    for r in e1.out["tables"]["e1_mean_of_k_sensitivity"]:
        pid = r["id"]
        rows.append(
            [
                f"{r['arm_a']} vs {r['arm_b']}",
                V(f"{pid}/p_raw"),
                V(f"{pid}/p_holm"),
                f"{V(f'{pid}/a12', 3)} [{V(f'{pid}/a12_ci_low', 3)}, {V(f'{pid}/a12_ci_high', 3)}]",
                reading(G(f"{pid}/p_holm"), G(f"{pid}/a12"), r["arm_a"], r["arm_b"]),
                pid,
            ]
        )
    s.append(md_table(["pair", "p (registered)", "Holm p", "A12 [95% CI]", "reading", "ID"], rows))
    s.append(
        f"\nKruskal-Wallis p under mean-of-2: {C('E1/UpStepper-v0/meanofK/kw/p')}. Cells: `<ID>/p_raw|p_holm|a12|a12_ci_low|a12_ci_high`.\n"
    )
    s.append("## Registered floor-effect check (ObstacleTraverser-v1)\n")
    s.append(
        f"Q75 of valid generation-0 fitness (pooled, n = {C('E1/ObstacleTraverser-v1/floor/n_generation0_valid')}) = "
        f"{C('E1/ObstacleTraverser-v1/floor/q75_generation0_valid')}; arm medians: "
        + ", ".join(f"{a} {C(f'E1/ObstacleTraverser-v1/floor/{a}/median_final_best')}" for a in ARMS)
        + f". Floor-limited: {C('E1/ObstacleTraverser-v1/floor/task_floor_limited')}. Because generation 0 is shared "
        "across tasks (e1_main.md), the pooled generation-0 sample has 10 distinct seeds per arm, not 30.\n"
    )
    s.append("## The rule_based_monotone ablation (registered, separate; original seeds 0-4)\n")
    rows = []
    for r in e1.out["tables"]["e1_monotone_contrast"]:
        pid = r["id"]
        tk = r["task"]
        rows.append(
            [
                tk,
                f"{V(f'E1m/{tk}/primary/rule_based/median')} / {V(f'E1m/{tk}/primary/rule_based_monotone/median')}",
                V(f"{pid}/U"),
                V(f"{pid}/p_registered"),
                V(f"{pid}/p_exact"),
                f"{V(f'{pid}/a12', 3)} [{V(f'{pid}/a12_ci95_lo', 3)}, {V(f'{pid}/a12_ci95_hi', 3)}]",
                reading(G(f"{pid}/p_registered"), G(f"{pid}/a12"), "rule_based", "monotone"),
                pid,
            ]
        )
    s.append(
        md_table(
            [
                "task",
                "median rule_based / monotone",
                "U",
                "p (registered = exact, 5 v 5)",
                "p exact",
                "A12 rule_based > monotone [95% CI]",
                "reading",
                "ID",
            ],
            rows,
        )
    )
    s.append(
        "\nThe contrast is one comparison per task, not part of the 3-pair family (Amendment 2 (j)); at 5 v 5 the "
        "registered p is an exact enumeration (C(10,5) = "
        + C("MATH/comb_10_5")
        + "). Medians: `E1m/<task>/primary/<arm>/median`.\n"
    )
    s.append("## Figures\n")
    s.append(
        "- `figures/fig01_best_so_far_curves.png|pdf` — best-so-far fitness vs evaluations, median line and IQR band "
        "across 10 seeds per arm, one panel per task (registered primary figure). Marker at evaluation 300."
    )
    s.append(
        "- `figures/fig02_primary_endpoint.png|pdf` — the primary endpoint per run (dots) with the arm median (bar)."
    )
    s.append("- `figures/fig11_monotone_contrast.png|pdf` — rule_based vs rule_based_monotone, seeds 0-4.\n")
    return "\n".join(s) + "\n"


# ------------------------------------------------------------------------------- 05
def r05(ctx):
    """Return ``reliability.md``: champion re-evaluation and 2x robustness."""
    s = [
        banner(ctx),
        "# Reliability: re-evaluated champions and 2x robustness\n",
        "Registered (Amendment 2 (g),(h)): each run's champion (maximum recorded fitness, ties to the lowest evaluation "
        "index) re-trained "
        + C("REG/A2/reeval_n")
        + " times at the task budget (`ppo_seed("
        + C("REG/A2/reeval_seed_base")
        + ", k)`), and "
        + C("REG/A2/robust_n")
        + " times at 2x budget "
        "(`ppo_seed("
        + C("REG/A2/robust_seed_base")
        + ", k)`). The re-evaluated champion mean is a **secondary endpoint**; the robustness comparison "
        "is descriptive ('arm rankings and A12 at the task budget and at 2x'). The unit is the champion (one per run); an "
        "invalid champion is not trained and keeps the sentinel (registered behaviour). Champions in the stage records that "
        "match the champion recomputed from the run log (evaluation index, body hash, recorded fitness): "
        + C("E1/champion_consistency/all_match")
        + " of "
        + C("E1/champion_consistency/total")
        + " (`tables/e1_champion_consistency.csv`).\n",
    ]
    for task in TASKS:
        s.append(f"## {task}\n")
        rows = []
        for a in ARMS:
            b = f"E1/{task}/reliability/{a}"
            g = f"E1/{task}/gap/{a}"
            rows.append(
                [
                    a,
                    V(f"{b}/n_champions"),
                    V(f"{b}/mean_recorded_champion_fitness"),
                    V(f"{b}/mean_of_champion_means"),
                    V(f"{b}/median_of_champion_means"),
                    V(f"{b}/mean_within_champion_sd"),
                    f"{V(f'{g}/mean')} / {V(f'{g}/median')} [{V(f'{g}/min')}, {V(f'{g}/max')}]",
                    V(f"{g}/n_invalid_champions"),
                    b,
                ]
            )
        s.append(
            md_table(
                [
                    "arm",
                    "champions",
                    "mean recorded (search)",
                    "mean of re-eval means",
                    "median of re-eval means",
                    "mean within-champion sd",
                    "winner's-curse gap mean / median [min, max] (valid champions)",
                    "invalid champions",
                    "ID",
                ],
                rows,
            )
        )
        s.append(
            "\nCells: `<ID>/<column key>`; gap cells `E1/<task>/gap/<arm>/mean|median|min|max`. Gap = recorded − re-evaluated "
            "mean, per run (`tables/e1_reliability_per_run.csv`, IDs `E1/<task>/reliability/<arm>/s<seed>/gap`). "
            "'Mean of re-eval means' includes the invalid champion at −10 (registered); the gap excludes it.\n"
        )
        rows = []
        for a, b in (("direct", "nca"), ("direct", "rule_based"), ("nca", "rule_based")):
            pid = f"E1/{task}/reeval/pair/{a}-vs-{b}"
            spid = pair_id(task, a, b)
            rows.append(
                [
                    f"{a} vs {b}",
                    f"{V(f'{spid}/a12', 3)} / {V(f'{spid}/p_holm_task')}",
                    f"{V(f'{pid}/a12', 3)} [{V(f'{pid}/a12_ci_low', 3)}, {V(f'{pid}/a12_ci_high', 3)}]",
                    V(f"{pid}/p_raw"),
                    V(f"{pid}/p_holm"),
                    V(f"{pid}/p_exact"),
                    reading(G(f"{pid}/p_holm"), G(f"{pid}/a12"), a, b),
                    pid,
                ]
            )
        s.append(
            md_table(
                [
                    "pair",
                    "search A12 / Holm p",
                    "re-eval A12 [95% CI]",
                    "re-eval p (registered)",
                    "re-eval Holm p",
                    "re-eval p exact",
                    "re-eval reading",
                    "ID",
                ],
                rows,
            )
        )
        s.append(
            f"\nKruskal-Wallis on champion means: p = {C(f'E1/{task}/reeval/kw/p')}. Cells: `<ID>/a12|a12_ci_low|a12_ci_high|p_raw|p_holm|p_exact`.\n"
        )
    s.append("## Descriptive 2× ranking by task\n")
    s.append(
        "Arms are ordered by the mean of their champion means at double the task budget. "
        "The registration specifies descriptive results at 2×.\n"
    )
    for task in TASKS:
        order = sorted(ARMS, key=lambda arm: G(f"E1/{task}/rank/2x_budget/{arm}"))
        s.append(
            f"- **{task}** · " + " → ".join(f"{arm} ({C(f'E1/{task}/rankvalue/2x_budget/{arm}')})" for arm in order)
        )
    s.append("\n## Rank agreement across stages\n")
    s.append(
        "Search ranks use the mean of per-run best fitness. Re-evaluation ranks use the "
        "mean of champion means. Kendall tau-b across the stages is **EXPLORATORY**.\n"
    )
    rows = []
    for task in TASKS:
        for stage, lab in (("search_mean", "search (mean of run bests)"), ("task_budget", "re-eval x1")):
            order = sorted(ARMS, key=lambda a: G(f"E1/{task}/rank/{stage}/{a}"))
            rows.append(
                [
                    task,
                    lab,
                    " > ".join(f"{a} ({V(f'E1/{task}/rankvalue/{stage}/{a}', 3)})" for a in order),
                    f"E1/{task}/rank/{stage}/<arm>",
                ]
            )
    s.append(md_table(["task", "stage", "order (value)", "ID"], rows))
    s.append("\nValues: `E1/<task>/rankvalue/<stage>/<arm>`.\n")
    rows = []
    for task in TASKS:
        rows.append([task] + [V(f"E1/{task}/tau/{k}", 3) for k in ("search_vs_reeval", "reeval_vs_2x", "search_vs_2x")])
    s.append(md_table(["task", "tau search vs re-eval", "tau re-eval vs 2x", "tau search vs 2x"], rows))
    s.append("\nCell ID: `E1/<task>/tau/<column>` (EXPLORATORY).\n")
    rows = []
    for task in TASKS:
        for a, b in (("direct", "nca"), ("direct", "rule_based"), ("nca", "rule_based")):
            pid = f"E1/{task}/robust_a12/{a}-vs-{b}"
            rows.append(
                [
                    task,
                    f"{a} vs {b}",
                    f"{V(f'{pid}/a12_task_budget', 3)} [{V(f'{pid}/a12_task_budget_ci_low', 3)}, {V(f'{pid}/a12_task_budget_ci_high', 3)}]",
                    f"{V(f'{pid}/a12_2x_budget', 3)} [{V(f'{pid}/a12_2x_budget_ci_low', 3)}, {V(f'{pid}/a12_2x_budget_ci_high', 3)}]",
                    pid,
                ]
            )
    s.append(md_table(["task", "pair", "A12 x1 [95% CI]", "A12 2x [95% CI]", "ID"], rows))
    s.append("\nRegistered robustness table (descriptive; no test is registered at 2x).\n")
    s.append(
        "## Figures\n- `figures/fig03_recorded_vs_reevaluated.png|pdf` — recorded champion fitness vs the mean of its 10 "
        "re-trainings, per run; dashed line y = x (points below it = winner's curse). Invalid champions omitted.\n"
        "- `figures/fig04_rank_stability.png|pdf` — arm means at search, re-evaluation and 2x budget.\n"
    )
    return "\n".join(s) + "\n"


# ------------------------------------------------------------------------------- 06
def r06(ctx):
    """Return ``dynamics.md``: search dynamics and mechanism."""
    s = [
        banner(ctx),
        "# Search dynamics and mechanism\n",
        "Labels: **registered secondary** = listed in the 2026-09-27 plan / PREREGISTRATION_EXT 7.3 (validity by "
        "generation, evaluations to 90% of the arm's final median); **Amendment 3 endpoint** = registered for E2 and "
        "computed here for its E1 comparators; everything else is **EXPLORATORY** (Amendment 3 section 3 E5 lists "
        "matched-valid and matched-distinct curves and parent-child correlation as exploratory "
        "follow-ups; Amendment 3.3 c: analysis only).\n",
    ]
    s.append("## Validity, distinct bodies and repeats (per arm, median over 10 runs)\n")
    rows = []
    for task in TASKS:
        for a in ARMS:
            b = f"E1/{task}/dyn/{a}"
            rows.append(
                [
                    task,
                    a,
                    V(f"{b}/validity_gen0/median", 3),
                    V(f"{b}/validity_run/median", 3),
                    V(f"{b}/valid_evaluations/median"),
                    V(f"{b}/distinct_valid_bodies/median"),
                    V(f"{b}/repeat_rate/median", 3),
                    V(f"{b}/ppo_trainings/median"),
                    b,
                ]
            )
    s.append(
        md_table(
            [
                "task",
                "arm",
                "validity gen 0 (prior)",
                "validity in run",
                "valid evaluations",
                "distinct valid bodies",
                "repeat rate",
                "PPO trainings",
                "ID",
            ],
            rows,
        )
    )
    s.append(
        f"\nCells: `<ID>/<metric>/median` (registered secondary for validity; others EXPLORATORY). Repeats return identical "
        f"fitness ({C('AUD/repeat_evaluations_with_different_fitness')} of {C('AUD/repeat_evaluations')} differ), so the "
        "distinct-body count is the number of genuinely different trainings. Validity by generation: "
        "`tables/e1_validity_by_generation.csv`, figure fig05.\n"
    )
    s.append("## Evaluations to the registered thresholds\n")
    rows = []
    for task in TASKS:
        for a in ARMS:
            b = f"E1/{task}/dyn/{a}/evals_to_90pct_arm_median"
            rows.append(
                [task, a, f"{V(f'{b}/median')} [{V(f'{b}/q25')}, {V(f'{b}/q75')}]", V(f"{b}/n"), V(f"{b}/n_missing"), b]
            )
    s.append(
        md_table(
            [
                "task",
                "arm",
                "evaluations to 90% of arm's final median: median [IQR] over runs that reached it",
                "runs reaching",
                "runs not reaching",
                "ID",
            ],
            rows,
        )
    )
    s.append(
        "\nRegistered secondary endpoint (milestone definition). The threshold differs per arm (90% of *that arm's* "
        "median), so it measures speed relative to the arm's own end point, not a common target.\n"
    )
    s.append("### Walker-v0: E1 full-run threshold and best at evaluation 200\n")
    rows = []
    for a in ARMS:
        b = "E1/Walker-v0/dyn/" + a
        rows.append(
            [
                a,
                f"{V(f'{b}/evals_to_10_total/median')} [{V(f'{b}/evals_to_10_total/q25')}, {V(f'{b}/evals_to_10_total/q75')}]",
                V(f"{b}/evals_to_10_total/n_reached"),
                f"{V(f'{b}/evals_to_10_valid/median')} [{V(f'{b}/evals_to_10_valid/q25')}, {V(f'{b}/evals_to_10_valid/q75')}]",
                f"{V(f'{b}/best_at_200/median')} [{V(f'{b}/best_at_200/q25')}, {V(f'{b}/best_at_200/q75')}]",
                b,
            ]
        )
    s.append(
        md_table(
            [
                "arm",
                "evals to 10.0, total: median [IQR] of runs reaching",
                "runs reaching (of 10, within 300)",
                "evals to 10.0, valid",
                "best at evaluation 200",
                "ID",
            ],
            rows,
        )
    )
    s.append(
        "\nDefinition as Amendment 3.1 section 1: `evals_spent` of the first valid evaluation with fitness >= 10.0. "
        "For seeds 0-4, Amendment 3.1's quoted table (parsed from AMENDMENT_3_1.md) is reproduced exactly: "
        + C("DOC/A3.1/walker_evals_to_10_table_reproduced")
        + " (per-run IDs "
        "`E1/Walker-v0/dyn/<arm>/s<seed>/evals_to_10_total`). The threshold summaries describe E1 "
        "over its full run. P3′ compares both counters within the first 200 evaluations and ties "
        "unreached runs at the worst rank, per A3.3a. See [hypotheses.md](hypotheses.md) for E2 status.\n"
    )
    s.append("## Fitness vs number of distinct valid trainings (EXPLORATORY)\n")
    rows = [
        [task, V(f"E1/{task}/distinct_vs_best/spearman", 3)]
        + [V(f"E1/{task}/distinct_vs_best/{a}/spearman", 3) for a in ARMS]
        for task in TASKS
    ]
    s.append(md_table(["task", "Spearman, all 30 runs", "within direct", "within nca", "within rule_based"], rows))
    s.append(
        "\nCell IDs `E1/<task>/distinct_vs_best/[<arm>/]spearman`. The pooled correlation mixes arms, so it partly "
        "restates the arm difference; the within-arm values are the cleaner check. Figure fig06.\n"
    )
    s.append("## Parent-child fitness correlation (EXPLORATORY)\n")
    rows = []
    for task in TASKS:
        for a in ARMS:
            b = f"E1/{task}/parent_child/{a}"
            rows.append(
                [task, a, V(f"{b}/pairs"), V(f"{b}/spearman_pooled", 3), V(f"{b}/spearman_per_run_median", 3), b]
            )
    s.append(
        md_table(["task", "arm", "valid parent-child pairs", "Spearman pooled", "median per-run Spearman", "ID"], rows)
    )
    s.append(
        "\nRepeat evaluations of an identical child count as pairs, which inflates rule_based's correlation (its children "
        "are often copies of the parent body; see the repeat rate above).\n"
    )
    s.append(
        "## Figures\n- fig05 validity by generation (median and IQR)\n"
        "- fig06 distinct valid bodies versus best at 300 (EXPLORATORY)\n"
        "- fig12 Walker-v0 evaluations to 10.0 over the full E1 run\n"
    )
    s.append("## APPENDIX · EXPLORATORY — Matched valid evaluations and distinct bodies\n")
    for task in TASKS:
        s.append(
            f"- {task}: matched count m = {C(f'E1/{task}/matched/m_valid')} valid evaluations / "
            f"{C(f'E1/{task}/matched/m_distinct')} distinct bodies. Runs without a valid body tie for worst ("
            f"{C(f'E1/{task}/matched/runs_without_valid')} runs)."
        )
    rows = []
    for r in ctx["e1"].out["tables"]["e1_matched_pairwise"]:
        pid = r["id"]
        rows.append(
            [
                r["task"],
                r["endpoint"],
                f"{r['arm_a']} vs {r['arm_b']}",
                f"{V(f'{pid}/a12', 3)} [{V(f'{pid}/a12_ci_low', 3)}, {V(f'{pid}/a12_ci_high', 3)}]",
                V(f"{pid}/p_holm"),
                pid,
            ]
        )
    s.append("\n" + md_table(["task", "endpoint", "pair", "A12 [95% CI]", "Holm p (m=3, descriptive)", "ID"], rows))
    s.append(
        "\nA3.3a sets the common count using the direct run with the fewest positive valid evaluations, so these comparisons mostly measure the first "
        "handful of valid bodies; they are not a substitute for E2's direct_v arm. fig07 shows the full matched-valid "
        "curves (median over the runs that reached each count, drawn while >= 5 runs contribute).\n"
    )
    return "\n".join(s) + "\n"


# ------------------------------------------------------------------------------- 07
def r07(ctx):
    """Return ``morphology.md``: champion morphology."""
    e1 = ctx["e1"]
    s = [
        banner(ctx),
        "# Morphology of the champions\n",
        "Champion = milestone definition (maximum recorded fitness, lowest evaluation index). Descriptors from "
        "`evodevo.morphology.metrics.body_metrics` (registered secondary endpoint: occupied voxels, actuator fraction, "
        "symmetry, distinct materials) plus compactness = occupied / bounding-box area (EXPLORATORY). Glyphs: `.` empty, "
        "`R` rigid, `S` soft, `H` horizontal actuator, `V` vertical actuator. Rows are top to bottom as stored.\n",
    ]
    s.append("## Descriptors per arm (mean over 10 champions)\n")
    rows = []
    keys = (
        "occupied",
        "actuator_fraction",
        "horizontal_symmetry",
        "vertical_symmetry",
        "distinct_materials",
        "compactness",
        "n_rigid",
        "n_soft",
        "n_h_act",
        "n_v_act",
    )
    for task in TASKS:
        for a in ARMS:
            b = f"E1/{task}/morph/{a}"
            rows.append([task, a] + [V(f"{b}/{k}/mean", 3) for k in keys] + [b])
    s.append(md_table(["task", "arm"] + list(keys) + ["ID"], rows))
    s.append(
        "\nCells: `<ID>/<descriptor>/mean` (median, IQR etc. in `tables/e1_morphology_summary.csv`). The direct seed-6 "
        "champion on every task is the invalid generation-0 body of an all-invalid run (e1_main.md).\n"
    )
    for task in TASKS:
        s.append(f"## Champion bodies, {task}\n")
        for a in ARMS:
            champs = [r for r in e1.out["tables"]["e1_champions"] if r["task"] == task and r["arm"] == a]
            blocks = [r["ascii"].split("\n") for r in champs]
            head = "  ".join(f"s{r['seed']:<4}" for r in champs)
            fitness_ids = [f"E1/{task}/morph/{a}/s{r['seed']}/champion_fitness" for r in champs]
            fit = "  ".join(f"{fmt(G(pid), 3):<5}"[:5] for pid in fitness_ids)
            lines = ["  ".join(b[i] for b in blocks) for i in range(5)]
            s.append(
                f"**{a}** (fitness IDs `E1/{task}/morph/{a}/s<seed>/champion_fitness`)\n\n```\n{head}\n"
                + "\n".join(lines)
                + f"\n{fit}\n```\n"
            )
    s.append("## Monotone ablation champions (original seeds 0-4)\n")
    for task in ("Walker-v0", "UpStepper-v0"):
        for a in ("rule_based", "rule_based_monotone"):
            champs = [r for r in e1.out["tables"]["e1m_champions"] if r["task"] == task and r["arm"] == a]
            blocks = [r["ascii"].split("\n") for r in champs]
            lines = ["  ".join(b[i] for b in blocks) for i in range(5)]
            s.append(
                f"**{task} {a}**\n\n```\n"
                + "  ".join(f"s{r['seed']:<4}" for r in champs)
                + "\n"
                + "\n".join(lines)
                + "\n```\n"
            )
    s.append(
        "## Figures\n- fig08a/b/c: champion bodies per task (rows = arms, columns = seeds; colours: dark grey rigid, "
        "light grey soft, orange horizontal actuator, light blue vertical actuator).\n- fig09: mean material composition "
        "of champions per arm.\n"
    )
    return "\n".join(s) + "\n"


# ------------------------------------------------------------------------------- 08
def r08(ctx):
    """Return ``e5_encoding.md``: the E5 encoding study."""
    e5 = ctx["e5"]
    if not e5:
        return banner(ctx) + "# E5 encoding study\n\nNOT AVAILABLE — grid study not found under the data roots.\n"
    s = [
        banner(ctx),
        "# E5: encoding study without physics (grids 5, 7, 9, 11)\n",
        "Source: `results/a3/grid_study/grid_<N>.json` (each verified against the sha256 recorded in "
        "`A3_GRID_DECISIONS.json`; 02). Amendment 3 section 3 E5 lists the measures; the study is descriptive (no tests "
        "are registered for E5). "
        + C("REG/E5/design/n")
        + " random genomes per arm and grid; "
        + C("REG/E5/design/parents")
        + " valid parents for mutation; "
        + C("REG/E5/design/walks")
        + " random walks "
        "of "
        + C("REG/E5/design/walk_steps")
        + " steps. At 5x5 the deployed (calibrated) mutation settings are measured; at N > 5 the grid-study "
        "calibration's settings where it passed, else the measurement is diagnostic only (status column).\n",
    ]
    rows = []
    for r in sorted(e5["rows"], key=lambda r: (r["grid"], r["arm"])):
        b = f"E5/g{r['grid']}/{r['arm']}"
        rows.append(
            [
                f"{r['grid']}x{r['grid']}",
                r["arm"],
                V(f"{b}/validity", 4),
                V(f"{b}/distinct_valid_bodies"),
                f"{V(f'{b}/fail_disconnected')}/{V(f'{b}/fail_no_actuator')}/{V(f'{b}/fail_too_few_voxels')}",
                V(f"{b}/mut_mean", 3),
                V(f"{b}/mut_median", 3),
                V(f"{b}/mut_neutral_share", 3),
                V(f"{b}/walk_distinct_valid_mean", 4),
                V(f"{b}/genome_bits_mean", 4),
                r["settings_status"] or "-",
                b,
            ]
        )
    s.append(
        md_table(
            [
                "grid",
                "arm",
                "validity (random)",
                "distinct valid bodies",
                "fail: disconnected / no actuator / too few",
                "mutation: mean cells changed",
                "median",
                "neutral share",
                "walk: distinct valid bodies (mean of 50)",
                "genome bits (mean)",
                "settings status",
                "ID",
            ],
            rows,
        )
    )
    s.append(
        "\nCells: `<ID>/<column key>` (keys in `tables/e5_by_grid_arm.csv`). Failure counts overlap (one body can fail "
        "several ways).\n"
    )
    s.append("## direct_v generation-0 draw cost\n")
    rows = []
    for r in sorted(e5["rows"], key=lambda r: r["grid"]):
        if r["arm"] != "direct_v":
            continue
        b = f"E5/g{r['grid']}/direct_v"
        rows.append(
            [
                f"{r['grid']}x{r['grid']}",
                V(f"{b}/gen0_draws"),
                V(f"{b}/gen0_collected"),
                V(f"{b}/gen0_draws_per_valid"),
                V(f"{b}/gen0_right_censored"),
                r["gen0_sampler"] or "-",
                f"{V(f'{b}/accepted_mut_mean', 3)} / {V(f'{b}/accepted_mut_neutral_share', 3)}",
                b,
            ]
        )
    s.append(
        md_table(
            [
                "grid",
                "draws",
                "valid collected (target 15)",
                "draws per valid",
                "right-censored",
                "gen-0 sampler decided",
                "accepted-child displacement mean / neutral share",
                "ID",
            ],
            rows,
        )
    )
    s.append(
        "\nA censored run stopped at the "
        + C("REG/E5/design/max_consecutive_rejections")
        + "-draw cap with fewer than "
        + C("REG/E5/design/gen0_valid_target")
        + " valid genomes; its draws-per-valid is a "
        "lower bound, which is why 11x11 falls back to EvoGym's sampler (disclosed in the record).\n"
    )
    s.append("## Grid-level status\n")
    s.append(
        md_table(
            ["grid", "shared T (dev_steps)", "record status"],
            [[f"{g}x{g}", V(f"E5/g{g}/dev_steps"), st] for g, st in sorted(e5["decision_status"].items())],
        )
    )
    s.append(
        "\n`CALIBRATION_FAILED` (9x9, 11x11): at least one arm could not reach the 2.5 +/- 0.5 changed-cells target, so "
        "those grids have no registered mutation settings for every arm; E4 (7x7 physics) was withdrawn (Amendment 3.2 e) "
        "because NCA at 7x7 leaves most children unchanged at its calibrated sigma (see the 7x7 nca neutral share).\n"
    )
    s.append(
        "Figure: `figures/fig10_e5_encoding_vs_grid.png|pdf` — validity, distinct valid bodies, mutation neutral share and "
        "direct_v draws per valid genome (log scale; open triangle = censored lower bound) vs grid size. Hollow markers in the "
        "neutral-share panel are grids where that arm's calibration did not pass, so its mutation was measured at "
        "uncalibrated settings (diagnostic only); the nca zigzag reflects which sigma was measured, not a trend.\n"
    )
    return "\n".join(s) + "\n"


# ------------------------------------------------------------------------------- 09
def r09(ctx):
    """Return ``hypotheses.md``: hypotheses, predictions and verdicts."""
    s = [
        banner(ctx),
        "# Hypotheses, predictions and verdicts\n",
        "CONFIRMATORY = a registered test of a registered prediction; everything else is labelled. Non-significant results "
        "use 'no detectable difference at this sample size'. Source documents: `docs/final_decisions.md` (D1), "
        "`docs/decisions.md` (2026-09-27 plan), `PREREGISTRATION_EXT.md` (Amendments 1-2), `AMENDMENT_3*.md`, "
        "`a3_registration.json`.\n",
    ]
    rows = [
        [
            v["id"],
            v["label"],
            v["statement"],
            v["decision_rule"],
            v["data"],
            v["status"],
            v["verdict"],
            v["ids"].replace(";", "; ") or "-",
        ]
        for v in ctx["verdicts"]
    ]
    s.append(
        md_table(["prediction", "label", "statement", "decision rule", "data needed", "status", "verdict", "IDs"], rows)
    )
    s.append("\nNumbers in the verdict column are printed from the cited IDs (`tables/verdicts.csv`).\n")
    s.append(e2e3_section(ctx))
    s.append("## Reading of E1 for H1 (descriptive, not the registered H1 test)\n")
    s.append(
        "H1's registered stance needs E2's direct_v verdicts (V0-V3) per task; until a3-lab and a3-lab2 arrive, E1 can "
        "only say how the developmental arms compare with the *unfiltered* direct arm, whose budget is mostly invalid "
        "(direct invalid share: "
        + ", ".join(f"{t} {C(f'AUD/{t}/direct/invalid_share', 3)}" for t in TASKS)
        + "; 03). On that comparison: "
        + "; ".join(
            f"{t} — nca vs direct {reading(G(pair_id(t, 'direct', 'nca') + '/p_holm_task'), G(pair_id(t, 'direct', 'nca') + '/a12'), 'direct', 'nca')}, "
            f"rule_based vs direct {reading(G(pair_id(t, 'direct', 'rule_based') + '/p_holm_task'), G(pair_id(t, 'direct', 'rule_based') + '/a12'), 'direct', 'rule_based')}"
            for t in TASKS
        )
        + " (registered per-task family, 04). After champion re-evaluation: "
        + "; ".join(
            f"{t} — nca vs direct {reading(G(f'E1/{t}/reeval/pair/direct-vs-nca/p_holm'), G(f'E1/{t}/reeval/pair/direct-vs-nca/a12'), 'direct', 'nca')}, "
            f"rule_based vs direct {reading(G(f'E1/{t}/reeval/pair/direct-vs-rule_based/p_holm'), G(f'E1/{t}/reeval/pair/direct-vs-rule_based/a12'), 'direct', 'rule_based')}"
            for t in TASKS
        )
        + " (reliability.md).\n"
    )
    return "\n".join(s) + "\n"


def _a3_table(rows):
    out = []
    for r in rows:
        pid = r["id"]
        if r.get("p_exact") is None:
            out.append([f"{r['x']} vs {r['y']}", r["n_x"], r["n_y"]] + ["NOT AVAILABLE"] * 5 + [r.get("wording"), pid])
            continue
        out.append(
            [
                f"{r['x']} vs {r['y']}",
                r["n_x"],
                r["n_y"],
                V(f"{pid}/U"),
                V(f"{pid}/p_exact"),
                V(f"{pid}/p_holm"),
                f"{V(f'{pid}/a12', 3)} [{V(f'{pid}/ci95_lo', 3)}, {V(f'{pid}/ci95_hi', 3)}]",
                f"[{V(f'{pid}/ci90_lo', 3)}, {V(f'{pid}/ci90_hi', 3)}]",
                r["wording"],
                pid,
            ]
        )
    return md_table(
        [
            "pair (A12 = P(first better))",
            "n first",
            "n second",
            "U",
            "p exact",
            "Holm p",
            "A12 [95% CI]",
            "90% CI",
            "registered wording",
            "ID",
        ],
        out,
    )


def e2e3_section(ctx):
    """Return the E2 and E3 status section used by ``pending.md``."""
    a3r = ctx.get("a3") or {}
    s = ["## E2 and E3 results (filled automatically when the campaigns arrive)\n"]
    if not any(a3r.get(k) for k in ("E2_UpStepper", "E2_Walker", "E3_Pusher")):
        s.append("PENDING: see the campaign status in [pending.md](pending.md).\n")
        return "\n".join(s)
    u = a3r.get("E2_UpStepper")
    if u:
        s.append(f"### E2 UpStepper-v0 (direct_v n = {u['n_direct_v']} complete runs; CONFIRMATORY)\n")
        s.append("Primary endpoint, best at evaluation 300:\n\n" + _a3_table(u["primary"]))
        s.append("\nSecondary endpoint, re-evaluated champion mean:\n\n" + _a3_table(u["reeval"]))
        s.append("\nVerdicts: " + "; ".join(f"{x}: {v}" for x, v in u["verdicts"].items()) + "\n")
    w = a3r.get("E2_Walker")
    if w:
        s.append(
            f"### E2 Walker-v0 primary (direct_v s0-4, n = {w['n_direct_v']}; vs E1 s0-9 read at evaluation 200)\n"
        )
        for key, lab in (
            ("best200", "best at evaluation 200"),
            ("evals_to_10_total", "evaluations to reach 10.0 (total; lower is better)"),
            ("evals_to_10_valid", "evaluations to reach 10.0 (valid; lower is better)"),
        ):
            s.append(f"{lab}:\n\n" + _a3_table(w[key]) + "\n")
        s.append("Verdicts: " + "; ".join(f"{x}: {v}" for x, v in w["verdicts"].items()) + f". P3': {w['P3prime']}.\n")
        sec = a3r.get("E2_Walker_secondary")
        if isinstance(sec, dict):
            s.append("### E2 Walker-v0 secondary (direct_v s0-9; pre-specified, the primary governs)\n")
            for key in ("best200", "evals_to_10_total", "evals_to_10_valid"):
                s.append(f"{key}:\n\n" + _a3_table(sec[key]) + "\n")
        else:
            s.append(f"Secondary (Amendment 3.3 a): {sec}.\n")
    e3 = a3r.get("E3_Pusher")
    if e3:
        s.append(f"### E3 {e3['task']} (secondary, n = 5; evaluations per run {e3['eval_budget']})\n")
        if e3.get("kw"):
            kw = "E3/" + e3["task"] + "/primary/kw/"
            s.append("Kruskal-Wallis over 4 arms: H = " + C(kw + "H") + ", p = " + C(kw + "p") + ".\n")
        s.append(_a3_table(e3["primary"]))
        s.append(
            "\nVerdicts: "
            + "; ".join(f"{x}: {v}" for x, v in e3["verdicts"].items())
            + f". P6 wording: {e3['P6_wording']}.\n"
        )
    return "\n".join(s)


# ------------------------------------------------------------------------------- 10
def r10(ctx):
    """Return ``pending.md``: pending campaigns and arrival checks."""
    from .slots import expected_trainings, load_record

    s = [
        banner(ctx),
        "# Pending campaigns and the final update\n",
        "Status is read from each campaign's own manifest by `run_all.py`; nothing here is a result.\n",
    ]
    for cid, p in ctx["pending"].items():
        rec, path = load_record(ctx["repo"], cid)
        d = rec["campaign_spec"]["design"]
        s.append(f"## `{cid}` — {p['role']}\n")
        s.append(
            f"- Derived record `{path.name}` (commit `{rec['commit'][:7]}`, "
            f"plan hash `{rec['plan_hash'][:12]}…`, lock hash `{rec['lock_hash'][:12]}…`)."
        )
        s.append(f"- Sequence: {', '.join('`' + x + '`' for x in d['sequence'])}.")
        s.append(
            f"- Cutoff (no new trainings after): {', '.join(sorted(set(d['unit_cutoffs'].values())))}; results freeze "
            "2026-12-30 (Amendment 3.2 c). "
            + (
                f"Starts only after `{d['after_campaign']['campaign_id']}` is complete. "
                if d.get("after_campaign")
                else ""
            )
            + (
                f"Source campaign `{d['post_run_source']['campaign_id']}` must be complete with 0 failures. "
                if d.get("post_run_source")
                else ""
            )
        )
        sb = d.get("unit_start_by") or {}
        tiers = d.get("unit_tiers") or {}
        s.append(
            "- Start-by (a unit starts only if its p95 finish is before this): "
            + "; ".join(f"`{k}` {v} ({tiers.get(k, '-')})" for k, v in sorted(sb.items()))
            + "."
        )
        s.append(
            f"- Expected: {C(f'PENDING/{cid}/expected_runs')} runs, {C(f'PENDING/{cid}/expected_trainings')} post-run "
            f"trainings, {C(f'PENDING/{cid}/units')} units. Current status here: **{p['status']}**."
        )
        for check in p["checks"]:
            status = "PASS" if check["pass"] else "FAIL"
            s.append(f"- {status} · {check['check']}")
        if p["excluded"]:
            s.append("- Excluded by `TRANSFER_EXCLUDES.txt`:")
            s.extend(f"  - `{name}`" for name in p["excluded"])
        tr = expected_trainings(rec)
        if tr:
            s.append(
                "\n"
                + md_table(
                    ["stage", "champions", "trainings per champion", "PPO steps", "trainings", "label"],
                    [
                        [
                            t["stage"],
                            t["champions"],
                            t["n_per_champion"],
                            f"{t['budget']:,}",
                            t["trainings"],
                            "EXPLORATORY" if t["exploratory"] else "registered",
                        ]
                        for t in tr
                    ],
                )
            )
        runs = p["runs"]
        if runs:
            by = {}
            for r in runs:
                by.setdefault((r["task"], r["arm"], r.get("eval_budget")), []).append(r["seed"])
            s.append(
                "\n"
                + md_table(
                    ["task", "arm", "seeds", "evaluations per run"],
                    [[t, a, ",".join(map(str, sorted(v))), eb] for (t, a, eb), v in sorted(by.items(), key=str)],
                )
            )
        s.append("")
    s.append("## Files expected and where to copy them\n")
    s.append(
        "Copy each finished campaign directory **whole** (it is `results/campaign/<id>/` on its machine) to a folder "
        "outside the repository, such as `campaign_data/<id>/`, keeping its inner layout. Include "
        "`manifest.json`, `journal.jsonl`, run logs and final records, and the stage logs and locks required for "
        "that campaign. Include `mirror_checksums.json` when shipped. List any intentional exclusions in "
        "`TRANSFER_EXCLUDES.txt` beside the data.\n\n"
        "```sh\nnice -n 10 python -m evodevo.analysis.final run --data . campaign_data --out docs/results\n```\n"
    )
    s.append("## Checks the final analysis applies on arrival (all must pass before any fitness is read)\n")
    s.append(
        "1. `manifest.json` status `complete`; the plan re-hashes to the manifest's `config_hash`.\n"
        "2. Every registered run has `run_final.json` with `complete: true` (full evaluation budget; Amendment 3 section 4).\n"
        "3. Every post-run stage has all its trainings settled (an invalid champion counts once per planned training).\n"
        "4. `journal.jsonl` holds 0 failed trainings.\n"
        "5. a3-lab2: `capacity_lock.json` present (E3 evaluations per run); a3-lab2-post: `champions.lock.json` present.\n"
        "6. If `mirror_checksums.json` is shipped, every non-excluded file matches it. Report paths from `TRANSFER_EXCLUDES.txt` as excluded.\n"
        "Then: complete runs only enter; the A3 ranking rule (valid above invalid; no-valid runs ranked worst) is applied "
        "and the valid-fitness < −10 precondition is re-checked.\n"
    )
    s.append("## Registered slots\n")
    from .summary import build_slots

    slots = build_slots(ctx["pending"])
    s.append(
        md_table(
            ["Slot", "Status", "Campaigns", "Registered rule"],
            [
                [name, slot["status"], ", ".join(slot["campaigns"]), slot["registered_rule"]]
                for name, slot in slots.items()
            ],
        )
    )
    post = ctx["a3"]["post"]
    if post:
        s.append("\n## APPENDIX · EXPLORATORY — Champion post-run measurements\n")
        s.append(
            "Per-champion means and training counts are in [the exploratory CSV](tables/a3_exploratory_post_run.csv).\n"
        )
    s.append("\n## Amendment 3.3: Walker-v0 primary vs secondary\n")
    s.append(
        "- **Primary (unchanged, governs):** direct_v seeds 0-4 (a3-lab, 200 evaluations) vs E1 nca, rule_based and "
        "direct seeds 0-9, read at evaluation 200; family of 3 pairs vs direct_v; exact MWU with unequal n (5 v 10; smallest "
        "exact two-sided p = " + C("MATH/min_exact_p_5v10") + "); Holm; A12 95% and 90% CIs.\n"
        "- **Secondary (pre-specified):** direct_v seeds 0-9 (a3-lab + a3-lab-wx) vs E1 seeds 0-9, same tests and wording, "
        "Holm over the same 3 pairs corrected on its own; reported beside the primary.\n"
        "- **If they disagree, the primary governs. If seeds 5-9 do not all complete, the secondary is 'not run'.** "
        "`run_all.py` implements exactly this (`evodevo.analysis.final.a3`).\n"
    )
    return "\n".join(s) + "\n"


# ------------------------------------------------------------------------------- 11
def r11(ctx):
    """Return ``paper_facts.md``: paper facts, provenance and required disclosures."""
    s = [
        banner(ctx),
        "# Paper facts (AIR 2027)\n",
        "Every number the paper may cite, with its provenance ID and safe wording. Wording follows the registered rules: "
        "'no detectable difference at this sample size' for non-significant results. Report each task and stage separately.\n",
        "## Facts\n",
    ]
    facts = []
    for task in TASKS:
        meds = ", ".join(f"{a} {C(f'E1/{task}/primary/{a}/median')}" for a in ARMS)
        facts.append(f"**E1 {task}, primary endpoint (median best at evaluation 300, n = 10 per arm):** {meds}.")
        for a, b in (("direct", "nca"), ("direct", "rule_based"), ("nca", "rule_based")):
            pid = pair_id(task, a, b)
            facts.append(
                f"E1 {task} {a} vs {b}: A12 {C(f'{pid}/a12', 3)} (95% CI {C(f'{pid}/a12_ci95_lo', 3)}–"
                f"{C(f'{pid}/a12_ci95_hi', 3)}), Holm p {C(f'{pid}/p_holm_task')} → "
                f"{reading(G(f'{pid}/p_holm_task'), G(f'{pid}/a12'), a, b)}."
            )
    for task in TASKS:
        facts.append(
            f"E1 {task} re-evaluated champions (mean of 10 re-trainings): "
            + ", ".join(f"{a} {C(f'E1/{task}/reliability/{a}/mean_of_champion_means')}" for a in ARMS)
            + "; mean winner's-curse gap (valid champions) "
            + ", ".join(f"{a} {C(f'E1/{task}/gap/{a}/mean')}" for a in ARMS)
            + "."
        )
    facts.append(
        f"Invalid share of E1 evaluations, direct: Walker {C('AUD/Walker-v0/direct/invalid_share', 3)}, UpStepper "
        f"{C('AUD/UpStepper-v0/direct/invalid_share', 3)}, ObstacleTraverser {C('AUD/ObstacleTraverser-v1/direct/invalid_share', 3)}."
    )
    facts.append(
        "Distinct valid bodies per run (median), Walker-v0: "
        + ", ".join(f"{a} {C(f'E1/Walker-v0/dyn/{a}/distinct_valid_bodies/median')}" for a in ARMS)
        + "."
    )
    facts.append(
        f"ObstacleTraverser-v1 is not floor-limited: every arm's median exceeds Q75 of valid generation-0 fitness "
        f"({C('E1/ObstacleTraverser-v1/floor/q75_generation0_valid')})."
    )
    facts.append(f"Valid fitness below −10 in E1: {C('AUD/total/valid_below_minus10')}.")
    if ctx["e5"]:
        facts.append(
            "E5 random-genome validity, direct at 5/7/9/11: "
            + ", ".join(C(f"E5/g{g}/direct/validity", 3) for g in (5, 7, 9, 11))
            + "; nca: "
            + ", ".join(C(f"E5/g{g}/nca/validity", 3) for g in (5, 7, 9, 11))
            + "; rule_based: "
            + ", ".join(C(f"E5/g{g}/rule_based/validity", 3) for g in (5, 7, 9, 11))
            + "."
        )
    s += [f"{i}. {f}" for i, f in enumerate(facts, 1)]
    s.append("\n## Claims to avoid\n")
    s += [
        "- Report performance comparisons with their task and stage. At champion re-evaluation, UpStepper-v0 "
        "shows no detectable difference at this sample size.",
        "- Any pooled or cross-task test (not registered. Tasks also share generation 0).",
        "- 'The prior is beyond validity' or any H1 verdict before E2's direct_v (V-rules PENDING).",
        "- Mechanism claims from the matched-valid or parent-child analyses as confirmatory (EXPLORATORY; matched "
        "count set by direct's weakest run).",
        "- Statements about 7x7 physics, Carrier-v0 or P5/P7 (not tested).",
        "- 'Exact Mann-Whitney' for E1 p-values (registered E1 p-values are normal approximations at 10 v 10; exact values "
        "are reported alongside; in the primary family (m=3) they "
        + (
            "agree with the registered values on every 0.05 decision"
            if all(
                (r["holm_task_m3"] < 0.05) == (x["holm_task_m3"] < 0.05)
                for r in ctx["e1"].out["tables"]["e1_holm_family_sensitivity"]
                for x in ctx["e1"].out["tables"]["e1_holm_family_sensitivity"]
                if r["holm_task_m3"] is not None
                and r["id"] == x["id"]
                and r["p_method"] == "registered"
                and x["p_method"] == "exact"
            )
            else "DISAGREE on at least one 0.05 decision"
        )
        + " — see 04).",
        "- 'More evaluations' for rule_based as 'more search': most of its valid evaluations re-train a body it has already "
        "trained and return the identical fitness (e1_main.md, dynamics.md).",
    ]
    s.append("\n## Required disclosures\n")
    s += [
        "- **Budget counted in genomes**: one genome = one slot, whether invalid (sentinel −10, no training), repeated "
        "(re-trained, identical fitness, cache off) or trained K = 2 times (UpStepper-v0).",
        "- **Windows replay** (Amendment 3.2a): maximum absolute difference in the NCA Walker-v0 replay "
        "with the PyPI EvoGym wheel was "
        + C("DOC/A3.2/lab2_replay_max_abs_delta", 3)
        + ". All E3 arms use the same campaign.",
        "- **E4 (7x7) withdrawn** (3.2 e): NCA at 7x7 leaves "
        + C("DOC/A3.2/nca7x7_unchanged_percent")
        + "% of children unchanged at its calibrated sigma; P7 not tested.",
        "- **Carrier slot not tested** (3.2 a): Carrier-v0 and BeamToppler-v0 failed CEILING; the Carrier decision rested on one "
        "random body within one training-noise SD of the threshold.",
        "- **NCA development does not settle**; the validity proxy assumes random fitness (registered limitations).",
        "- **PPO noise**: single-training fitness is noisy (D16; Gate T notes), hence the champion re-evaluation; recorded "
        "champions overstate re-trained fitness on every task (reliability.md).",
        "- **5x5 bodies only** for physics; larger grids only in E5 (no physics).",
        "- **One task per difficulty tier** (easy Walker-v0, medium UpStepper-v0, hard ObstacleTraverser-v1); Climber-v0 "
        "(floor) and CaveCrawler-v0 (saturation) excluded with their preflight results in the appendix.",
        "- ObstacleTraverser-v1's 1.5M budget is the registered cap and fails the D6 fallback test (Amendment 2 (c)).",
        "- E1 p-values use the registered normal approximation at 10 v 10; exact values reported alongside.",
        "- Generation 0 is shared across tasks for the same arm and seed (e1_main.md).",
        "- Amendments and when they were committed (dates from the registration records):",
        "  - Pre-registered analysis plan 2026-09-27 (decisions.md); D-rules 2026-09-19 (final_decisions.md).",
        "  - Extension pre-registration and Amendment 1: 2026-10-15, before any extension preflight data.",
        "  - Amendment 2: 2026-10-25, after the extension preflight ext-20261023, before any ObstacleTraverser-v1 or seeds 5-9 data.",
        "  - Amendment 3: 2026-11-25, after interim ObstacleTraverser-v1 s5-9 values and interim direct validity had been seen (disclosed).",
        "  - Amendment 3.1: 2026-11-25, before any E2-E5 run and before the E1 seeds 5-9 analysis.",
        "  - Amendment 3.2: 2026-12-08, after E1 completed ("
        + C("DOC/A3.2/e1_completed")
        + ") without using any E1 outcome; 3.2a 2026-12-11 (logistics).",
        "  - Amendment 3.3: 2026-12-15 15:39 IST, after the E2 Walker core phase ended and before any of its results were viewed.",
    ]
    return "\n".join(s) + "\n"
