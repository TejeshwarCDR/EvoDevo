"""Champion morphology (registered secondary descriptors + composition) and duplicate champions."""

from __future__ import annotations

from collections import defaultdict

import numpy as np

from . import stats as S
from .e1 import TASKS

FN = "evodevo/analysis/final/morph.py"
GLYPH = {0: ".", 1: "R", 2: "S", 3: "H", 4: "V"}
NAMES = {0: "empty", 1: "rigid", 2: "soft", 3: "h_act", 4: "v_act"}


def ascii_body(body):
    """Return a body grid as text, one character per voxel material."""
    return "\n".join("".join(GLYPH[int(v)] for v in row) for row in body)


def champion(frame):
    """Return a run's champion row: maximum fitness, ties to the lowest evaluation."""
    i = frame["fitness"].astype(float).idxmax()  # first maximum in eval order = lowest eval index
    return frame.loc[i]


def descriptors(body):
    """Return the morphology descriptors (materials, size, actuators) of a body."""
    from evodevo.morphology.metrics import body_metrics

    body = np.asarray(body, int)
    m = body_metrics(body)
    occ = body != 0
    rows, cols = np.nonzero(occ)
    bbox = (rows.max() - rows.min() + 1) * (cols.max() - cols.min() + 1) if occ.any() else 0
    return {
        "occupied": int(m["occupied_count"]),
        "actuator_fraction": float(m["actuator_fraction"]),
        "horizontal_symmetry": float(m["horizontal_symmetry_score"]),
        "vertical_symmetry": float(m["vertical_symmetry_score"]),
        "distinct_materials": len(set(body.flat) - {0}),
        "compactness": float(occ.sum() / bbox) if bbox else None,
        **{f"n_{NAMES[k]}": int((body == k).sum()) for k in range(5)},
    }


def run(e1, pool=None, prefix="E1"):
    """Build the champion morphology tables and provenance for a run pool."""
    P = e1.P
    pool = e1.runs if pool is None else pool
    rows, comp, dup_rows = [], [], []
    for task in sorted({t for (t, a, s) in pool}, key=lambda t: TASKS.index(t) if t in TASKS else 9):
        arms = sorted({a for (t, a, s) in pool if t == task})
        hashes = defaultdict(list)
        for arm in arms:
            arm_desc = []
            for seed in sorted(s for (t, a, s) in pool if t == task and a == arm):
                r = pool[(task, arm, seed)]
                c = champion(r["frame"])
                body = np.asarray(c["body"], int)
                d = descriptors(body)
                base = f"{prefix}/{task}/morph/{arm}/s{seed}"
                for k, v in d.items():
                    P.put(
                        f"{base}/{k}",
                        v,
                        files=[r["log"]],
                        field=f"champion body {k}",
                        fn=FN + ":descriptors (evodevo.morphology.metrics.body_metrics)",
                    )
                P.put(
                    f"{base}/champion_eval_index",
                    int(c["eval_index"]),
                    files=[r["log"]],
                    field="champion eval_index (max fitness, lowest index)",
                    fn=FN + ":champion",
                )
                P.put(
                    f"{base}/champion_fitness",
                    float(c["fitness"]),
                    files=[r["log"]],
                    field="champion fitness",
                    fn=FN + ":champion",
                )
                hashes[c["body_hash"]].append((arm, seed))
                rows.append(
                    {
                        "task": task,
                        "arm": arm,
                        "seed": seed,
                        "champion_eval_index": int(c["eval_index"]),
                        "champion_fitness": float(c["fitness"]),
                        "valid": bool(c["valid"]),
                        "body_hash": c["body_hash"],
                        "ascii": ascii_body(body),
                        **d,
                        "id": base,
                    }
                )
                arm_desc.append(d)
            for k in arm_desc[0]:
                vals = [x[k] for x in arm_desc if x[k] is not None]
                desc = S.describe(vals)
                for k2, v in desc.items():
                    P.put(
                        f"{prefix}/{task}/morph/{arm}/{k}/{k2}",
                        v,
                        files=[
                            pool[(task, arm, s)]["log"]
                            for s in sorted(s for (t, a, s) in pool if t == task and a == arm)
                        ],
                        field=f"champion {k} across runs",
                        fn=FN + ":run",
                    )
                comp.append({"task": task, "arm": arm, "descriptor": k, **desc})
        for h, owners in hashes.items():
            if len(owners) > 1:
                dup_rows.append(
                    {
                        "task": task,
                        "body_hash": h,
                        "n_runs": len(owners),
                        "runs": "; ".join(f"{a}/s{s}" for a, s in owners),
                        "same_arm": len({a for a, _ in owners}) == 1,
                    }
                )
        n_dup_runs = sum(len(v) for v in hashes.values() if len(v) > 1)
        P.put(
            f"{prefix}/{task}/morph/duplicate_champion_groups",
            sum(1 for v in hashes.values() if len(v) > 1),
            files=[pool[k]["log"] for k in pool if k[0] == task],
            field="champion body_hash shared by >1 run",
            fn=FN + ":run",
        )
        P.put(
            f"{prefix}/{task}/morph/runs_in_duplicate_groups",
            n_dup_runs,
            files=[pool[k]["log"] for k in pool if k[0] == task],
            field="runs whose champion body is not unique",
            fn=FN + ":run",
        )
        P.put(
            f"{prefix}/{task}/morph/distinct_champion_bodies",
            len(hashes),
            files=[pool[k]["log"] for k in pool if k[0] == task],
            field="distinct champion body hashes",
            fn=FN,
        )
    e1.out["tables"][f"{prefix.lower()}_champions"] = rows
    e1.out["tables"][f"{prefix.lower()}_morphology_summary"] = comp
    e1.out["tables"][f"{prefix.lower()}_duplicate_champions"] = dup_rows
    return rows, comp, dup_rows
