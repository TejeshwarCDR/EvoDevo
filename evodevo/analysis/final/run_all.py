"""Regenerate results and provenance from the campaign and E5 data roots."""

from __future__ import annotations

from pathlib import Path

from . import a3, audit, dynamics, e5, figs, index, load, morph, mutation, regconst, reports, slots, summary
from . import e1 as E1mod
from .common import Prov, Roots, write_csv, write_json, write_text

REPO = Path(__file__).resolve().parents[3]
E1_CAMPAIGNS = ("20260930T044002Z", "a2-production")


def generate(data, out, repo=REPO):
    """Write the deterministic analysis to an empty staging directory."""
    roots = Roots(data, repo)
    P = Prov(roots)
    campaigns = load.find_campaigns(data)
    missing = [cid for cid in E1_CAMPAIGNS if cid not in campaigns]
    if missing:
        raise ValueError("Missing E1 campaign data for " + ", ".join(missing))
    inventory = {cid: audit.campaign_inventory(P, cid, campaigns[cid][0]) for cid in E1_CAMPAIGNS}
    for cid, record in inventory.items():
        mirror = record["mirror"]
        if mirror.get("missing") or mirror.get("mismatched"):
            raise ValueError(f"E1 mirror checksum check failed for {cid}")

    # ---------------------------------------------------------------- E1
    e1 = E1mod.E1(P, campaigns, repo).load()
    if any(len(run["frame"]) != 300 for run in (*e1.runs.values(), *e1.mono.values())):
        raise ValueError("E1 data contain a run that did not use its full evaluation budget")
    e1.primary().mean_of_k().floor_check()
    e1.monotone()
    e1.reliability()
    dynamics.run(e1)
    morph.run(e1)
    mono_pool = {k: v for k, v in e1.mono.items()}
    morph.run(e1, pool=mono_pool, prefix="E1m")
    registered_merge = load.registered_sources_check(e1.a2_dir, e1.manifest, e1.original_manifest_path.parent)
    ours = {t: sorted(Path(d).resolve() for _a, _s, d, _l in v) for t, v in e1.sources.items()}
    merge_ok = all(registered_merge.get(t) == ours[t] for t in ours)
    P.put(
        "E1/merge_matches_registered_resolver",
        merge_ok,
        files=[e1.manifest_path],
        field="our seed merge == evodevo.campaign.a2_report.phase_sources",
        fn="evodevo/analysis/final/run_all.py",
    )
    audit_rows, audit_tot = audit.run_audit(e1, P)

    # ---------------------------------------------------------------- E5
    grid_dir = load.find_grid_study(data)
    e5res = e5.run(P, grid_dir, repo / "docs/campaign_prep/a3/A3_GRID_DECISIONS.json") if grid_dir else None

    mutation_result = mutation.analyze(P, repo, grid_dir if e5res else None)

    # ---------------------------------------------------------------- pending campaigns
    pending = {}
    for cid in slots.RECORDS:
        pending[cid] = slots.inventory(cid, campaigns.get(cid, []), repo, P)
    a3res = a3.run(e1, pending, P, e1.out["tables"])
    completeness = slots.completeness(e1, pending, e5res)

    # ---------------------------------------------------------------- figures
    T = e1.out["tables"]
    fig_dir = out / "figures"
    figures = {}
    figures["fig01"] = figs.curves(T["e1_curves"], fig_dir)
    figures["fig02"] = figs.primary_dots(T["e1_primary_per_run"], fig_dir)
    figures["fig03"] = figs.reliability(T["e1_reliability_per_run"], fig_dir)
    figures["fig04"] = figs.rank_slopes(P, fig_dir)
    figures["fig05"] = figs.validity_by_generation(T["e1_validity_by_generation"], fig_dir)
    figures["fig06"] = figs.distinct_vs_best(T["e1_dynamics_per_run"], fig_dir)
    figures["fig07"] = figs.matched_valid(e1, fig_dir)
    for i, task in enumerate(E1mod.TASKS):
        figures[f"fig08{'abc'[i]}"] = figs.champions(
            T["e1_champions"], fig_dir, task, f"fig08{'abc'[i]}_champions_{task}"
        )
    figures["fig09"] = figs.composition(T["e1_morphology_summary"], fig_dir)
    if e5res:
        figures["fig10"] = figs.e5_panels(e5res["rows"], fig_dir)
    figures["fig11"] = figs.monotone(T["e1_monotone_contrast"], fig_dir)
    figures["fig12"] = figs.primary_dots(
        [r for r in T["e1_dynamics_per_run"] if r["task"] == "Walker-v0"],
        fig_dir,
        key="evals_to_10_total",
        name="fig12_walker_evals_to_10",
        ylabel="evaluations to first valid fitness >= 10.0",
    )

    # ---------------------------------------------------------------- tables
    tdir = out / "tables"
    for name, rows in sorted(T.items()):
        if rows:
            write_csv(tdir / f"{name}.csv", rows)
    write_csv(tdir / "integrity_run_audit.csv", audit_rows)
    write_csv(tdir / "completeness_matrix.csv", completeness)
    if e5res:
        write_csv(tdir / "e5_by_grid_arm.csv", e5res["rows"])
        write_csv(tdir / "e5_prior_structure.csv", e5res["prior_metrics"])
        write_csv(tdir / "e5_raw_file_checks.csv", e5res["checks"])
    for cid, inv in pending.items():
        write_csv(tdir / f"pending_{cid}_runs.csv", inv["runs"])
        if inv.get("trainings"):
            write_csv(tdir / f"pending_{cid}_stages.csv", inv["trainings"])

    # ---------------------------------------------------------------- verdicts, reports, metadata
    regconst.register(P, repo, e1.manifest_path)
    regconst.a31_walker_table(P, repo, e1)
    verdicts = reports.verdicts(P, e1, a3res, pending, e5res)
    write_csv(tdir / "verdicts.csv", verdicts)
    ctx = dict(
        P=P,
        e1=e1,
        inventory=inventory,
        audit_rows=audit_rows,
        audit_tot=audit_tot,
        e5=e5res,
        pending=pending,
        a3=a3res,
        completeness=completeness,
        verdicts=verdicts,
        figures=figures,
        repo=repo,
        stamp=None,
        merge_ok=merge_ok,
    )
    reports.write_all(out, ctx)
    write_text(out / "mutation_step.md", mutation.render(P, mutation_result))
    ctx["mutation"] = mutation_result
    summ = summary.build(ctx)
    index.write_index(out, summ)
    write_json(out / "results_summary.json", summ)
    write_json(out / "results_summary.schema.json", summary.SCHEMA)
    summary.validate(summ)
    write_json(out / "provenance.json", P.dump())
    sources = {
        "format": "evodevo-analysis-data-sources-v1",
        "roots": roots.describe(),
        "inputs": {label: meta for label, meta in sorted(P.files.items())},
        "campaigns_found": {
            cid: [roots.label(d) for d in campaigns[cid]] for cid in (*E1_CAMPAIGNS, *slots.RECORDS) if cid in campaigns
        },
        "grid_study": roots.label(grid_dir) if grid_dir else None,
    }
    write_json(out / "data_sources.json", sources)
    reports.check_citations(out, P)
    return summ
