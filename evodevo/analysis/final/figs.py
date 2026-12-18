"""Figures: PNG + PDF, no titles inside figures (captions live in the reports), one fixed colour and marker
per arm across every figure. Palette validated with the dataviz validator (light surface): all checks pass;
rule_based vs rule_based_monotone sits in the 6-8 CVD band, so markers/dashes are the required secondary
encoding; direct_v is reserved for the pending E2/E3 figures."""

from __future__ import annotations

from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

COLOR = {
    "direct": "#D55E00",
    "nca": "#0072B2",
    "rule_based": "#009E73",
    "rule_based_monotone": "#CC79A7",
    "direct_v": "#E69F00",
}
MARKER = {"direct": "s", "nca": "o", "rule_based": "^", "rule_based_monotone": "v", "direct_v": "D"}
DASH = {"rule_based_monotone": (0, (4, 2))}
MATERIAL_COLOR = {0: "#FFFFFF", 1: "#4D4D4D", 2: "#BDBDBD", 3: "#E69F00", 4: "#56B4E9"}
TASK_ORDER = ("Walker-v0", "UpStepper-v0", "ObstacleTraverser-v1")

plt.rcParams.update(
    {
        "font.size": 9,
        "axes.spines.top": False,
        "axes.spines.right": False,
        "axes.grid": True,
        "grid.color": "#E6E6E6",
        "grid.linewidth": 0.6,
        "axes.edgecolor": "#8C8C8C",
        "svg.hashsalt": "evodevo",
        "pdf.fonttype": 42,
        "lines.linewidth": 2.0,
    }
)


def save(fig, out, name):
    """Save a figure as PDF and PNG with fixed metadata, so reruns are byte-identical."""
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    fig.savefig(out / f"{name}.png", dpi=200, bbox_inches="tight", metadata={"Software": None})
    fig.savefig(
        out / f"{name}.pdf",
        bbox_inches="tight",
        metadata={"CreationDate": None, "ModDate": None, "Producer": None, "Creator": None},
    )
    plt.close(fig)
    return [f"figures/{name}.png", f"figures/{name}.pdf"]


def curves(rows, out):
    """Plot best-so-far fitness curves by task and arm (figure 1)."""
    fig, axes = plt.subplots(1, 3, figsize=(11, 3.4))
    for ax, task in zip(axes, TASK_ORDER, strict=True):
        for arm in ("direct", "nca", "rule_based"):
            r = [x for x in rows if x["task"] == task and x["arm"] == arm]
            x = np.array([v["evaluation"] for v in r])
            ax.plot(x, [v["median"] for v in r], color=COLOR[arm], label=arm)
            ax.fill_between(x, [v["q25"] for v in r], [v["q75"] for v in r], color=COLOR[arm], alpha=0.18, lw=0)
            ax.plot(x[-1], r[-1]["median"], marker=MARKER[arm], color=COLOR[arm], ms=7, mec="white", mew=1.5)
        ax.set_xlabel(f"evaluations (genomes)\n{task}")
    axes[0].set_ylabel("best-so-far fitness (median, IQR band)")
    axes[0].legend(frameon=False, loc="lower right")
    return save(fig, out, "fig01_best_so_far_curves")


def primary_dots(
    per_run, out, key="best_at_300", name="fig02_primary_endpoint", ylabel="best fitness at evaluation 300"
):
    """Plot per-run values of the primary endpoint by task and arm."""
    fig, axes = plt.subplots(1, 3, figsize=(11, 3.4))
    for ax, task in zip(axes, TASK_ORDER, strict=True):
        for i, arm in enumerate(("direct", "nca", "rule_based")):
            v = [x[key] for x in per_run if x["task"] == task and x["arm"] == arm and x.get(key) is not None]
            jitter = np.linspace(-0.15, 0.15, len(v)) if len(v) > 1 else [0]
            ax.scatter(
                np.full(len(v), i) + jitter,
                v,
                color=COLOR[arm],
                marker=MARKER[arm],
                s=28,
                edgecolor="white",
                linewidth=0.8,
                zorder=3,
            )
            if v:
                ax.hlines(np.median(v), i - 0.28, i + 0.28, color="#333333", lw=1.5, zorder=4)
        ax.set_xticks(range(3), ["direct", "nca", "rule_based"])
        ax.set_xlabel(task)
    axes[0].set_ylabel(ylabel + " (bar = median)")
    return save(fig, out, name)


def reliability(per_run, out):
    """Plot recorded champion fitness against the re-evaluated mean (figure 3)."""
    fig, axes = plt.subplots(1, 3, figsize=(11, 3.6))
    for ax, task in zip(axes, TASK_ORDER, strict=True):
        rows = [x for x in per_run if x["task"] == task and not x["invalid_champion"]]
        lo = min(min(x["recorded"], x["reeval_mean"]) for x in rows)
        hi = max(max(x["recorded"], x["reeval_mean"]) for x in rows)
        ax.plot([lo, hi], [lo, hi], color="#8C8C8C", lw=1, ls=(0, (3, 3)))
        for arm in ("direct", "nca", "rule_based"):
            r = [x for x in rows if x["arm"] == arm]
            ax.scatter(
                [x["recorded"] for x in r],
                [x["reeval_mean"] for x in r],
                color=COLOR[arm],
                marker=MARKER[arm],
                s=30,
                edgecolor="white",
                linewidth=0.8,
                label=arm,
                zorder=3,
            )
        ax.set_xlabel(f"recorded champion fitness (search)\n{task}")
    axes[0].set_ylabel("mean of 10 re-trainings")
    axes[0].legend(frameon=False, loc="lower right")
    return save(fig, out, "fig03_recorded_vs_reevaluated")


def rank_slopes(prov, out):
    """Plot arm rank values across search, re-evaluation and 2x budget (figure 4)."""
    fig, axes = plt.subplots(1, 3, figsize=(11, 3.4))
    stages = [("search_mean", "search"), ("task_budget", "re-eval ×1"), ("2x_budget", "2× budget")]
    for ax, task in zip(axes, TASK_ORDER, strict=True):
        for arm in ("direct", "nca", "rule_based"):
            ys = [prov.get(f"E1/{task}/rankvalue/{s}/{arm}") for s, _ in stages]
            ax.plot(range(3), ys, color=COLOR[arm], marker=MARKER[arm], ms=6, label=arm)
            ax.annotate(
                arm, (2, ys[-1]), xytext=(4, 0), textcoords="offset points", va="center", fontsize=8, color="#333333"
            )
        ax.set_xticks(range(3), [lab for _, lab in stages])
        ax.set_xlim(-0.2, 2.6)
        ax.set_xlabel(task)
    axes[0].set_ylabel("arm mean (search best / champion means)")
    return save(fig, out, "fig04_rank_stability")


def validity_by_generation(rows, out):
    """Plot the valid-body fraction by generation (figure 5)."""
    fig, axes = plt.subplots(1, 3, figsize=(11, 3.2), sharey=True)
    for ax, task in zip(axes, TASK_ORDER, strict=True):
        for arm in ("direct", "nca", "rule_based"):
            r = [x for x in rows if x["task"] == task and x["arm"] == arm]
            g = [x["generation"] for x in r]
            ax.plot(g, [x["validity_median"] for x in r], color=COLOR[arm], marker=MARKER[arm], ms=4, label=arm)
            ax.fill_between(
                g, [x["validity_q25"] for x in r], [x["validity_q75"] for x in r], color=COLOR[arm], alpha=0.15, lw=0
            )
        ax.set_xlabel(f"generation\n{task}")
    axes[0].set_ylabel("valid share of the generation (median, IQR)")
    axes[0].legend(frameon=False, loc="center right")
    return save(fig, out, "fig05_validity_by_generation")


def distinct_vs_best(per_run, out):
    """Plot distinct valid bodies against best fitness per run (figure 6)."""
    fig, axes = plt.subplots(1, 3, figsize=(11, 3.4))
    for ax, task in zip(axes, TASK_ORDER, strict=True):
        for arm in ("direct", "nca", "rule_based"):
            r = [x for x in per_run if x["task"] == task and x["arm"] == arm]
            ax.scatter(
                [x["distinct_valid_bodies"] for x in r],
                [x["best_at_300"] for x in r],
                color=COLOR[arm],
                marker=MARKER[arm],
                s=30,
                edgecolor="white",
                linewidth=0.8,
                label=arm,
                zorder=3,
            )
        ax.set_xlabel(f"distinct valid bodies trained (of 300 evaluations)\n{task}")
    axes[0].set_ylabel("best fitness at evaluation 300")
    axes[0].legend(frameon=False, loc="lower right")
    return save(fig, out, "fig06_distinct_bodies_vs_best")


def matched_valid(e1, out):
    """Plot EXPLORATORY matched-valid best-so-far curves (figure 7)."""
    fig, axes = plt.subplots(1, 3, figsize=(11, 3.4))
    for ax, task in zip(axes, TASK_ORDER, strict=True):
        for arm in ("direct", "nca", "rule_based"):
            mats = []
            for s in e1.seeds(task, arm):
                fr = e1.runs[(task, arm, s)]["frame"]
                v = fr.loc[fr["valid"], "fitness"].astype(float).cummax().to_numpy()
                if len(v):
                    mats.append(v)
            # median over the runs that reached x valid evaluations, drawn while >= 5 runs contribute
            n = max(len(v) for v in mats)
            full = np.full((len(mats), n), np.nan)
            for i, v in enumerate(mats):
                full[i, : len(v)] = v
            count = np.sum(~np.isnan(full), axis=0)
            keep = count >= 5
            x = np.arange(1, n + 1)[keep]
            med = np.nanmedian(full[:, keep], axis=0)
            ax.plot(x, med, color=COLOR[arm], label=arm)
            ax.fill_between(x, *np.nanquantile(full[:, keep], [0.25, 0.75], axis=0), color=COLOR[arm], alpha=0.15, lw=0)
            ax.plot(x[-1], med[-1], marker=MARKER[arm], color=COLOR[arm], ms=7, mec="white", mew=1.5)
        ax.set_xlabel(f"valid evaluations (trained bodies)\n{task}")
    axes[0].set_ylabel("best-so-far over valid evaluations")
    axes[0].legend(frameon=False, loc="lower right")
    fig.suptitle("APPENDIX · EXPLORATORY")
    return save(fig, out, "fig07_matched_valid_curves")


def champions(rows, out, task, name):
    """Draw the champion bodies of one task as voxel grids (figure 8)."""
    arms = [
        a
        for a in ("direct", "nca", "rule_based", "rule_based_monotone")
        if any(r["arm"] == a and r["task"] == task for r in rows)
    ]
    seeds = sorted({r["seed"] for r in rows if r["task"] == task})
    fig, axes = plt.subplots(len(arms), len(seeds), figsize=(1.05 * len(seeds), 1.2 * len(arms)))
    axes = np.atleast_2d(axes)
    for i, arm in enumerate(arms):
        for j, seed in enumerate(seeds):
            ax = axes[i, j]
            ax.set_xticks([]), ax.set_yticks([])
            ax.grid(False)
            for sp in ax.spines.values():
                sp.set_visible(False)
            r = next((x for x in rows if x["task"] == task and x["arm"] == arm and x["seed"] == seed), None)
            if r is None:
                continue
            body = [[".RSHV".index(c) for c in line] for line in r["ascii"].split("\n")]
            for y, line in enumerate(body):
                for x, m in enumerate(line):
                    ax.add_patch(
                        plt.Rectangle(
                            (x, 4 - y),
                            1,
                            1,
                            facecolor=MATERIAL_COLOR[m],
                            edgecolor="#FFFFFF" if m == 0 else "#FFFFFF",
                            lw=1,
                        )
                    )
            ax.set_xlim(0, 5), ax.set_ylim(0, 5), ax.set_aspect("equal")
            ax.set_title(f"s{seed}", fontsize=7, pad=2)
        axes[i, 0].set_ylabel(arm, rotation=0, ha="right", va="center", fontsize=8)
    handles = [plt.Rectangle((0, 0), 1, 1, facecolor=MATERIAL_COLOR[m], edgecolor="#8C8C8C") for m in (1, 2, 3, 4)]
    fig.legend(
        handles,
        ["rigid", "soft", "horizontal actuator", "vertical actuator"],
        loc="lower center",
        ncol=4,
        frameon=False,
        bbox_to_anchor=(0.5, -0.04),
    )
    return save(fig, out, name)


def composition(comp, out):
    """Plot the champion material composition by task and arm (figure 9)."""
    fig, axes = plt.subplots(1, 3, figsize=(11, 3.2), sharey=True)
    mats = [
        ("n_rigid", 1, "rigid"),
        ("n_soft", 2, "soft"),
        ("n_h_act", 3, "h. actuator"),
        ("n_v_act", 4, "v. actuator"),
    ]
    for ax, task in zip(axes, TASK_ORDER, strict=True):
        bottom = np.zeros(3)
        for key, mid, lab in mats:
            vals = np.array(
                [
                    next(c["mean"] for c in comp if c["task"] == task and c["arm"] == arm and c["descriptor"] == key)
                    for arm in ("direct", "nca", "rule_based")
                ]
            )
            ax.bar(range(3), vals, bottom=bottom, color=MATERIAL_COLOR[mid], edgecolor="white", linewidth=2, label=lab)
            bottom += vals
        ax.set_xticks(range(3), ["direct", "nca", "rule_based"])
        ax.set_xlabel(task)
    axes[0].set_ylabel("mean voxels per champion (of 25)")
    axes[-1].legend(frameon=False, loc="upper right", fontsize=7)
    return save(fig, out, "fig09_champion_material_composition")


def e5_panels(rows, out):
    """Plot the E5 encoding properties against grid size (figure 10)."""
    fig, axes = plt.subplots(1, 4, figsize=(13, 3.2))
    sizes = (5, 7, 9, 11)
    for arm in ("direct", "direct_v", "nca", "rule_based"):
        r = {x["grid"]: x for x in rows if x["arm"] == arm}
        g = [s for s in sizes if s in r]
        kw = dict(color=COLOR[arm], marker=MARKER[arm], ms=6, label=arm)
        axes[0].plot(g, [r[s]["validity"] for s in g], **kw)
        axes[1].plot(g, [r[s]["distinct_valid_bodies"] for s in g], **kw)
        axes[2].plot(
            g, [r[s]["mut_neutral_share"] if r[s]["mut_neutral_share"] is not None else np.nan for s in g], **kw
        )
        diag = [s for s in g if r[s]["settings_status"] == "UNCALIBRATED_DIAGNOSTIC_ONLY"]
        axes[2].plot(
            diag,
            [r[s]["mut_neutral_share"] for s in diag],
            linestyle="none",
            marker=MARKER[arm],
            ms=9,
            mfc="white",
            mec=COLOR[arm],
            mew=2,
            zorder=5,
        )
        if arm == "direct_v":
            dv = [(s, r[s]["gen0_draws_per_valid"], r[s]["gen0_draws"], r[s]["gen0_right_censored"]) for s in g]
            xs = [s for s, d, _, c in dv if d is not None]
            axes[3].plot(xs, [d for s, d, _, c in dv if d is not None], **kw)
            for s, _d, draws, c in dv:
                if c:
                    axes[3].plot([s], [draws], marker="^", color=COLOR[arm], ms=8, mfc="white")
                    axes[3].annotate(
                        "censored (lower bound)",
                        (s, draws),
                        xytext=(-118, -16),
                        textcoords="offset points",
                        fontsize=7,
                        color="#333333",
                    )
    axes[0].set_ylabel("valid share of 10,000 random genomes")
    axes[1].set_ylabel("distinct valid bodies (of 10,000)")
    axes[2].set_ylabel("neutral share of one-mutation children\n(hollow = uncalibrated, diagnostic only)")
    axes[3].set_ylabel("direct_v draws per valid genome")
    axes[3].set_yscale("log")
    for ax in axes:
        ax.set_xticks(sizes, [f"{s}×{s}" for s in sizes])
        ax.set_xlabel("grid")
    axes[0].legend(frameon=False, fontsize=7)
    fig.tight_layout()
    return save(fig, out, "fig10_e5_encoding_vs_grid")


def monotone(rows, out):
    """Plot the rule_based versus rule_based_monotone contrast (figure 11)."""
    fig, axes = plt.subplots(1, 2, figsize=(6.5, 3.2))
    # Partial data may have fewer tasks than axes; the spare axis stays empty.
    for ax, r in zip(axes, rows, strict=False):
        for i, arm in enumerate(("rule_based", "rule_based_monotone")):
            v = r["values"][arm]
            ax.scatter(
                np.full(len(v), i) + np.linspace(-0.12, 0.12, len(v)),
                v,
                color=COLOR[arm],
                marker=MARKER[arm],
                s=30,
                edgecolor="white",
                linewidth=0.8,
                zorder=3,
            )
            ax.hlines(np.median(v), i - 0.25, i + 0.25, color="#333333", lw=1.5, zorder=4)
        ax.set_xticks([0, 1], ["rule_based", "monotone"])
        ax.set_xlabel(r["task"])
    axes[0].set_ylabel("best fitness at 300 (seeds 0-4; bar = median)")
    return save(fig, out, "fig11_monotone_contrast")
