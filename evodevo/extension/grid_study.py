"""Amendment 3 E5: deterministic encoding measurements, never physics.

Full design (--n >= 10000): 2000 valid random parents, 10 calibration
points plus <=6 secant probes and a fresh verification seed; 50 walks of
1000 steps; 2000 random genomes for the original horizon criterion.
Smaller n scales these counts and writes non-deployable SMOKE decisions.
Timing is deliberately kept in timing.json, outside reproducible JSON.

direct_v's random-genome prior and one-draw mutation are direct's. Report
that prior (before rejection), plus accepted-child displacement separately.
Calibration retains the original one-mutation-per-valid-parent estimand.
"""
from __future__ import annotations

from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from functools import lru_cache
import json
import math
import multiprocessing
from pathlib import Path
import time

import numpy as np

from evodevo.analysis.mutation_calibration import (
    PARAM_GRIDS, PARAM_NAME, _interpolate_param_for_target,
)
from evodevo.analysis.readout_policy_selection import select_t_primary_and_window
from evodevo.analysis.rule_based_readout_policy import select_smallest_stable_w
from evodevo.analysis.windowed_readout import windowed_body_at
from evodevo.core.factors import extract_factors
from evodevo.encoders.registry import get_encoder
from evodevo.experiments.benchmark import BenchmarkConfig, _resolved_arm_kwargs
from evodevo.experiments.grid_settings import GRID_DECISIONS_FORMAT
from evodevo.extension.a3_io import ROOT, provenance, sha256, write_json
from evodevo.platform import files as platform_files
from evodevo.morphology.metrics import body_metrics
from evodevo.morphology.validate import validate_body

ARMS = ("direct", "direct_v", "rule_based", "nca")
WINDOWS = {"rule_based": 6, "nca": 50}
SHIFTS = (-5, -1, 1, 5)
GEN0_CAP = 10_000_000


def design(n):
    if n < 1:
        raise ValueError("n must be positive")
    full = n >= 10000
    return {"n": n, "full": full, "parents": 2000 if full else max(2, n // 20),
            "horizon_n": 2000 if full else max(2, n // 20),
            "walks": 50 if full else max(1, n // 200),
            "walk_steps": 1000 if full else min(n, 50),
            "grid_points": 10, "gen0_valid_target": 15 if full else 2,
            "max_consecutive_rejections": GEN0_CAP if full else max(200, n * 10)}


def rng_for(seed, size, arm, stage, replicate=0):
    # Integer domain tags, stable across workers and requested size order.
    return np.random.default_rng([seed, size, ARMS.index(arm), stage, replicate])


@lru_cache(maxsize=1)
def deployed_kwargs():
    bench = BenchmarkConfig.from_yaml(str(ROOT / "evodevo/experiments/configs/benchmark.yaml"))
    return {s.arm_id: _resolved_arm_kwargs(bench, s) for s in bench.resolved_arms()
            if s.arm_id in {"direct", "nca", "rule_based"}}


def make_encoder(arm, size, horizon=100, param=None):
    base = "direct" if arm == "direct_v" else arm
    kwargs = dict(deployed_kwargs()[base])
    kwargs.update(dev_steps=horizon, grid_shape=(size, size))
    if base == "rule_based":
        kwargs["extended_horizon"] = True
    if param is not None:
        kwargs[PARAM_NAME[base]] = param
    factors, kwargs = extract_factors(kwargs, seed=0)
    return get_encoder(base, factors=factors, **kwargs)


def _key(body):
    # Material identities, absolute positions and full grid shape retained.
    return np.asarray(body, dtype=np.uint8).tobytes()


def stats(values):
    if not values:
        return {"n": 0, "mean": None, "median": None}
    arr = np.asarray(values, dtype=float)
    return {"n": len(values), "mean": float(arr.mean()), "median": float(np.median(arr)),
            "q25": float(np.percentile(arr, 25)), "q75": float(np.percentile(arr, 75)),
            "std": float(arr.std()), "min": float(arr.min()), "max": float(arr.max())}


def displacement_stats(distances, size):
    return {**stats(distances), "neutral_share": distances.count(0) / len(distances) if distances else None,
            "histogram": np.bincount(distances, minlength=size * size + 1).tolist(), "raw": distances}


def prior_metrics(body):
    metrics = body_metrics(body)
    occupied = body != 0
    coords = np.argwhere(occupied)
    height, width = (coords.max(0) - coords.min(0) + 1).tolist()
    counts = np.bincount(body[occupied], minlength=5)[1:]
    probabilities = counts[counts > 0] / counts.sum()
    return {"fill": float(occupied.mean()),
            "compactness": float(occupied.sum() / (height * width)),
            "left_right_symmetry": metrics["horizontal_symmetry_score"],
            "top_bottom_symmetry": metrics["vertical_symmetry_score"],
            "material_entropy": float(-np.sum(probabilities * np.log2(probabilities))),
            "actuator_fraction": metrics["actuator_fraction"],
            "actuator_fraction_occupied": float(np.isin(body, [3, 4]).sum() / occupied.sum()),
            "outer_ring": bool(occupied[0].any() or occupied[-1].any() or occupied[:, 0].any() or occupied[:, -1].any()),
            "bbox_height": height, "bbox_width": width, "bbox_area": height * width}


@lru_cache(maxsize=1)
def _rule_bits():
    from evodevo.analysis.rule_based_capacity_study import description_length_report
    return description_length_report()["bits_per_rule"]


def genome_bits(encoder, genome):
    if encoder.name == "direct":
        return encoder.genome_length() * math.log2(5)
    if encoder.name == "nca":
        return encoder.genome_length() * 32  # D3's stated effective precision assumption
    from evodevo.encoders.rule_based._rules.genome import MIN_RULES, MAX_RULES
    return math.log2(MAX_RULES - MIN_RULES + 1) + len(genome.rules) * _rule_bits()


def random_sample(encoder, arm, size, n, seed):
    rng = rng_for(seed, size, arm, 1)
    failures = Counter({"disconnected": 0, "no_actuator": 0, "too_few_voxels": 0})
    rows, bodies, bits = [], set(), []
    for index in range(n):
        genome = encoder.random_genome(rng)
        body = encoder.decode(genome)
        validation = validate_body(body, grid_shape=encoder.grid_shape)
        for reason in validation.reasons:
            category = ("disconnected" if "connected" in reason else
                        "no_actuator" if "actuator" in reason else "too_few_voxels")
            failures[category] += 1
        bits.append(genome_bits(encoder, genome))
        row = {"index": index, "genome": encoder.serialize_genome(genome), "body": body.tolist(),
               "valid": validation.valid, "reasons": validation.reasons}
        if arm in WINDOWS:
            occupied = body != 0
            coords = np.argwhere(occupied)
            height, width = (coords.max(0) - coords.min(0) + 1).tolist() if len(coords) else (0, 0)
            row["growth"] = {"outer_ring": bool(occupied[0].any() or occupied[-1].any() or
                                                  occupied[:, 0].any() or occupied[:, -1].any()),
                             "bbox_height": height, "bbox_width": width, "bbox_area": height * width}
        if validation.valid:
            bodies.add(_key(body))
            row["metrics"] = prior_metrics(body)
        rows.append(row)
    valid = [r for r in rows if r["valid"]]
    metrics = {key: stats([row["metrics"][key] for row in valid]) for key in prior_metrics(np.ones((size, size), dtype=int))}
    return {"n": n, "valid": len(valid), "validity": len(valid) / n,
            "failure_counts_nonexclusive": dict(failures), "distinct_valid_bodies": len(bodies),
            "prior_structure": metrics,
            "growth_reach": {"all_random": {key: stats([r["growth"][key] for r in rows])
                                            for key in ("outer_ring", "bbox_height", "bbox_width", "bbox_area")},
                             "valid_outer_ring_share": metrics["outer_ring"]["mean"],
                             "bbox_height": metrics["bbox_height"], "bbox_width": metrics["bbox_width"],
                             "bbox_area": metrics["bbox_area"]} if arm in WINDOWS else None,
            "genome_bits": {**stats(bits), "raw": bits,
                            "method": "D3 combinatorial description length; NCA assumes 32 effective bits/parameter",
                            "storage_bits": encoder.genome_length() * 64 if encoder.name in {"direct", "nca"} else None},
            "raw": rows}


def horizon_study(arm, size, count, seed):
    window = WINDOWS[arm]
    candidates = list(range(int(math.ceil(window / 10)) * 10, 401, 10))
    encoder = make_encoder(arm, size, 405)
    rng = rng_for(seed, size, arm, 2)
    changed = {t: {s: 0 for s in SHIFTS} for t in candidates}
    equivalence = {f"{t}|{window}": {"n_settled": 0, "n_mismatch": 0} for t in candidates}
    genome_rows = []
    for index in range(count):
        genome = encoder.random_genome(rng)
        trajectory = encoder.develop_trajectory(genome)
        assert len(trajectory) == 406  # no clipping at T=400,+5
        readouts = {}
        for t in sorted({t + s for t in candidates for s in (0, *SHIFTS)}):
            readouts[t] = windowed_body_at(trajectory, t, window, validity_aware=arm == "rule_based",
                                         grid_shape=(size, size))
        per_genome = {}
        for t in candidates:
            shifts = {s: not np.array_equal(readouts[t], readouts[t + s]) for s in SHIFTS}
            for s, value in shifts.items():
                changed[t][s] += int(value)
            per_genome[str(t)] = {str(s): bool(v) for s, v in shifts.items()}
            tail = trajectory[t - window + 1:t + 1]
            if all(np.array_equal(tail[0], b) for b in tail[1:]):
                eq = equivalence[f"{t}|{window}"]
                eq["n_settled"] += 1
                eq["n_mismatch"] += int(not np.array_equal(readouts[t], trajectory[t]))
        genome_rows.append({"index": index, "genome": encoder.serialize_genome(genome), "changed": per_genome})
    table = {window: {t: {s: value / count for s, value in row.items()} for t, row in changed.items()}}
    result = {"t_primary_candidates": candidates, "window_sizes": [window], "windowed_table": table,
              "equivalence_table": equivalence, "n": count, "raw": genome_rows}
    selection = select_t_primary_and_window(result) if arm == "nca" else select_smallest_stable_w(result)
    if selection is None:
        result["selection"] = {"dev_steps": None, "status": "NO_HORIZON_PASSES"}
    else:
        t, w, threshold, extra = selection
        result["selection"] = {"dev_steps": t, "readout_window": w, "threshold": threshold,
                               "recommended_2pct_met": bool(extra) if arm == "nca" else None,
                               "status": "PASS"}
    return result


def _direct_valid_mask(bodies):
    """Batch flood fill, identical to validate_body's three structural gates.

    Batched direct rejection makes a capped 1e7-draw cost probe feasible.
    Sampling and acceptance remain the original P(EMPTY)=0.6 prior.
    """
    occupied = bodies != 0
    count = occupied.sum(axis=(1, 2))
    reached = np.zeros_like(occupied)
    flat = reached.reshape(len(bodies), -1)
    flat[np.arange(len(bodies)), occupied.reshape(len(bodies), -1).argmax(axis=1)] = count > 0
    while True:
        expanded = reached.copy()
        expanded[:, 1:] |= reached[:, :-1]
        expanded[:, :-1] |= reached[:, 1:]
        expanded[:, :, 1:] |= reached[:, :, :-1]
        expanded[:, :, :-1] |= reached[:, :, 1:]
        expanded &= occupied
        if np.array_equal(expanded, reached):
            break
        reached = expanded
    return (count >= 3) & ((bodies >= 3).any(axis=(1, 2))) & (reached.sum(axis=(1, 2)) == count)


def valid_parents(encoder, arm, size, count, seed, stage, cap):
    rng = rng_for(seed, size, arm, stage)
    parents, draws, since_valid = [], 0, 0
    # Stop at a run of cap failures; never substitute an EvoGym prior for
    # the original calibration's valid random-parent prior.
    while len(parents) < count and since_valid < cap:
        if encoder.name == "direct":
            batch = min(4096, cap - since_valid)
            genomes = rng.choice(5, size=(batch, size * size), p=encoder._material_probs).astype(int)
            bodies = genomes.reshape(batch, size, size)
            accepted = np.flatnonzero(_direct_valid_mask(bodies))
            needed = count - len(parents)
            selected = accepted[:needed]
            for idx in selected:
                parents.append((genomes[idx].copy(), bodies[idx].copy()))
            consumed = int(selected[-1]) + 1 if len(selected) == needed else batch
            draws += consumed
            since_valid = batch - int(accepted[-1]) - 1 if len(accepted) else since_valid + batch
        else:
            genome = encoder.random_genome(rng)
            body = encoder.decode(genome)
            draws += 1
            since_valid += 1
            if validate_body(body, grid_shape=(size, size)).valid:
                parents.append((genome, body))
                since_valid = 0
    return parents, {"requested": count, "collected": len(parents), "draws": draws,
                     "complete": len(parents) == count, "consecutive_rejection_cap": cap}


def displacements(encoder, parents, rng, filtered=False):
    values = []
    rejected = 0
    for genome, body in parents:
        for _ in range(10000 if filtered else 1):
            child = encoder.mutate(genome, rng)
            child_body = encoder.decode(child)
            if not filtered or validate_body(child_body, grid_shape=encoder.grid_shape).valid:
                values.append(int(np.count_nonzero(body != child_body)))
                break
            rejected += 1
        else:
            raise RuntimeError("direct_v mutation exceeded 10000 failures for one valid parent")
    return values, rejected


def calibrate_arm(arm, size, horizon, settings, seed):
    base = "direct" if arm == "direct_v" else arm
    encoder = make_encoder(arm, size, horizon)
    parents, sampling = valid_parents(encoder, arm, size, settings["parents"], seed, 4,
                                     settings["max_consecutive_rejections"])
    raw_parents = [{"genome": encoder.serialize_genome(g), "body": b.tolist()} for g, b in parents]
    result = {"parent_sampling": sampling, "parents": raw_parents, "param_name": PARAM_NAME[base],
              "target": 2.5, "tolerance": 0.5}
    if not sampling["complete"]:
        return {**result, "status": "INSUFFICIENT_VALID_PARENTS", "param_value": None}
    grid = np.linspace(*PARAM_GRIDS[base], settings["grid_points"])
    rows = []

    def measure(param):
        e = make_encoder(arm, size, horizon, param)
        distances, _ = displacements(e, parents, rng_for(seed, size, arm, 5))
        return {"param": float(param), **displacement_stats(distances, size)}

    for param in grid:
        rows.append(measure(param))
    # A fixed cell-count target on a larger grid can require a parameter
    # below the original 5x5 grid floor. Keep the same ten-point sweep and
    # fitting procedure, extending its range downward by decades until it
    # brackets 2.5 (at most sixteen extensions, reaching below float64
    # precision for the continuous genome). Never move the target instead.
    lower, upper = PARAM_GRIDS[base]
    extensions = []
    for _ in range(16):
        if min(r["mean"] for r in rows) <= 2.5:
            break
        extension = np.linspace(lower / 10, lower, settings["grid_points"])
        extension_rows = [measure(param) for param in extension]
        extensions.append({"grid": extension.tolist(), "rows": extension_rows})
        rows.extend(extension_rows)
        lower /= 10
    result["sweep"] = {"initial_grid": grid.tolist(), "grid": [r["param"] for r in rows], "rows": rows}
    result["range_extensions"] = extensions
    result["parameter_bounds"] = [lower, upper]
    result["achievable_range"] = [min(r["mean"] for r in rows), max(r["mean"] for r in rows)]
    if not result["achievable_range"][0] <= 2.5 <= result["achievable_range"][1]:
        return {**result, "status": "TARGET_UNACHIEVABLE", "param_value": None}
    param = _interpolate_param_for_target(result["sweep"], 2.5)
    history, probes = list(rows), []
    for _ in range(6):
        row = measure(param)
        probes.append(row)
        history.append(row)
        if abs(row["mean"] - 2.5) <= 0.5:
            break
        below = max((r for r in history if r["mean"] <= 2.5), key=lambda r: r["mean"])
        above = min((r for r in history if r["mean"] >= 2.5), key=lambda r: r["mean"])
        param = below["param"] + (2.5 - below["mean"]) * (above["param"] - below["param"]) / (above["mean"] - below["mean"])
        param = float(np.clip(param, lower, upper))
    best = min(probes, key=lambda r: abs(r["mean"] - 2.5))
    verify_encoder = make_encoder(arm, size, horizon, best["param"])
    fresh, fresh_sampling = valid_parents(verify_encoder, arm, size, settings["parents"], seed + 10000, 4,
                                         settings["max_consecutive_rejections"])
    distances, _ = displacements(verify_encoder, fresh, rng_for(seed + 10000, size, arm, 5))
    verified = displacement_stats(distances, size)
    return {**result, "probes": probes, "param_value": best["param"], "verify_stats": verified,
            "verify_parent_sampling": fresh_sampling,
            "verify_parents": [{"genome": encoder.serialize_genome(g), "body": b.tolist()} for g, b in fresh],
            "status": "PASS" if fresh_sampling["complete"] and abs(verified["mean"] - 2.5) <= 0.5 else "VERIFY_FAILED"}


def random_walks(encoder, arm, size, parents, settings, seed):
    rows = []
    for walk in range(settings["walks"]):
        if not parents:
            break
        genome, body = parents[walk % len(parents)]
        rng = rng_for(seed, size, arm, 7, walk)
        visited = {_key(body)}
        coverage, valid_steps, rejected = [1], 0, 0
        # Unfiltered arms move even through invalid genotypes. direct_v
        # retries from the same parent, exactly as its proposal filter.
        for _step in range(settings["walk_steps"]):
            for _ in range(10000 if arm == "direct_v" else 1):
                child = encoder.mutate(genome, rng)
                child_body = encoder.decode(child)
                valid = validate_body(child_body, grid_shape=(size, size)).valid
                if valid or arm != "direct_v":
                    break
                rejected += 1
            else:
                raise RuntimeError("direct_v random walk exceeded child rejection cap")
            genome = child
            if valid:
                visited.add(_key(child_body))
                valid_steps += 1
            coverage.append(len(visited))
        rows.append({"walk": walk, "distinct_valid_bodies": len(visited), "coverage": coverage,
                     "valid_steps": valid_steps, "rejected_draws": rejected})
    return {"requested_walks": settings["walks"], "steps": settings["walk_steps"],
            "distinct_valid_bodies": stats([r["distinct_valid_bodies"] for r in rows]), "raw": rows}


def study_size(size, settings, seed):
    timing = {}
    print(f"grid-study: N={size} start ({'full' if settings['full'] else 'SMOKE'})", flush=True)
    horizons = {arm: horizon_study(arm, size, settings["horizon_n"], seed) for arm in WINDOWS} if size != 5 else {}
    selected = [h["selection"]["dev_steps"] for h in horizons.values()]
    horizon = 100 if size == 5 else (max(selected) if all(t is not None for t in selected) else None)
    result = {"size": size, "horizon_study": horizons, "dev_steps": horizon, "arms": {}}
    if horizon is None:
        result["status"] = "NO_HORIZON_PASSES"
        return result, timing
    mutation = {}
    for arm in ARMS:
        start = time.perf_counter()
        if size == 5:
            calibration = None
        elif arm == "direct_v":
            # Section 2 requires identical encoder mutation parameters.
            # Their one-draw calibration is the SAME operator and prior;
            # fit it once, retain the record for both arms, then audit
            # direct_v independently (including its accepted children).
            calibration = {**result["arms"]["direct"]["calibration"], "shared_with": "direct"}
        else:
            calibration = calibrate_arm(arm, size, horizon, settings, seed)
        chosen_param = calibration["param_value"] if calibration and calibration["status"] == "PASS" else None
        encoder = make_encoder(arm, size, horizon, chosen_param)
        prior = random_sample(encoder, arm, size, settings["n"], seed)
        parents, sampling = valid_parents(encoder, arm, size, settings["parents"], seed, 3,
                                         settings["max_consecutive_rejections"])
        distances, _ = displacements(encoder, parents, rng_for(seed, size, arm, 6))
        row = {"random": prior, "parent_sampling": sampling,
               "mutation_displacement": displacement_stats(distances, size),
               "mutation_parents": [{"genome": encoder.serialize_genome(g), "body": b.tolist()} for g, b in parents],
               "walks": random_walks(encoder, arm, size, parents, settings, seed)}
        base = "direct" if arm == "direct_v" else arm
        param = getattr(encoder, PARAM_NAME[base])
        row["measurement_mutation"] = {PARAM_NAME[base]: param}
        if arm == "direct_v":
            accepted_distances, rejects = displacements(encoder, parents, rng_for(seed, size, arm, 8), filtered=True)
            row["accepted_mutation_displacement"] = {**displacement_stats(accepted_distances, size), "rejected_draws": rejects}
            cost_start = time.perf_counter()
            gen0, cost = valid_parents(encoder, arm, size, settings["gen0_valid_target"], seed, 9,
                                      settings["max_consecutive_rejections"])
            elapsed = time.perf_counter() - cost_start
            cost["draws_per_valid"] = cost["draws"] / len(gen0) if gen0 else None
            cost["right_censored"] = not cost["complete"]
            cost["draws_per_valid_lower_bound"] = cost["draws"] if not gen0 else None
            # A censored full 1e7-failure waiting time triggers the disclosed
            # EvoGym fallback. Smoke censorship cannot make that decision.
            cost["gen0_sampler"] = ("rejection" if gen0 and cost["draws_per_valid"] <= GEN0_CAP
                                    else "evogym" if settings["full"] else None)
            row["gen0_cost"] = cost
            timing["direct_v_gen0"] = {"seconds": elapsed, "accepted": len(gen0), "draws": cost["draws"],
                                       "seconds_per_valid": elapsed / len(gen0) if gen0 else None}
        if size != 5:
            row["calibration"] = calibration
            row["measurement_settings_status"] = "CALIBRATED" if calibration["status"] == "PASS" else "UNCALIBRATED_DIAGNOSTIC_ONLY"
            if calibration["status"] == "PASS":
                mutation[arm] = {calibration["param_name"]: calibration["param_value"]}
        else:
            mutation[arm] = {PARAM_NAME[base]: param}
        timing[arm] = {"seconds": time.perf_counter() - start}
        result["arms"][arm] = row
        print(f"grid-study: N={size} {arm}: {prior['valid']}/{settings['n']} random valid; "
              f"{sampling['collected']}/{settings['parents']} parents", flush=True)
    result["mutation"] = mutation
    result["status"] = ("SMOKE_PENDING_M1" if not settings["full"] and size != 5 else
                        "PASS" if len(mutation) == 4 else "CALIBRATION_FAILED")
    return result, timing


def decision_entry(result):
    entry = {"dev_steps": result["dev_steps"], "readout_window": WINDOWS,
             "mutation": result.get("mutation", {}),
             "provenance": {"status": result["status"],
                            "gen0_sampler": result.get("arms", {}).get("direct_v", {}).get("gen0_cost", {}).get("gen0_sampler"),
                            "horizon_selection": {arm: h["selection"] for arm, h in result["horizon_study"].items()}}}
    if result["size"] == 5:
        current = deployed_kwargs()
        assert entry["dev_steps"] == 100
        for arm in ("direct", "nca", "rule_based"):
            assert current[arm]["dev_steps"] == entry["dev_steps"]
            if arm in WINDOWS:
                assert current[arm].get("readout_window", make_encoder(arm, 5).readout_window) == WINDOWS[arm]
            assert entry["mutation"][arm][PARAM_NAME[arm]] == current[arm][PARAM_NAME[arm]]
        assert entry["mutation"]["direct_v"] == entry["mutation"]["direct"]
        entry["provenance"]["gen0_sampler"] = "rejection"
        entry["provenance"]["status"] = "PASS"
        entry["provenance"]["note"] = "Frozen deployed settings; displacement audited, never recalibrated."
    return entry


def render_decisions(record):
    lines = ["# Amendment 3 grid decisions", "", "GENERATED by amend3 grid-study; do not edit by hand.", "",
             f"Commit: `{record['provenance']['commit']}`. Full study: **{record['provenance']['design']['full']}**.", "",
             "Smoke entries for N other than 5 are refused by the campaign settings loader; M1 must replace them.", "",
             "| N | status | shared T | direct_v gen0 | mutation parameters |",
             "|---|---|---|---|---|"]
    for size, entry in record["grids"].items():
        lines.append(f"| {size} | {entry['provenance']['status']} | {entry['dev_steps']} | "
                     f"{entry['provenance']['gen0_sampler']} | `{json.dumps(entry['mutation'], sort_keys=True)}` |")
    lines += ["", "NCA uses its original <2% criterion, falling back to the measured minimum when unreachable. "
              "Rule-based uses its original smallest-T minimum-sensitivity criterion. W is fixed to the deployed "
              "50 and 6; T is searched in steps of 10 through 400 with all ±1/±5 shifts retained and "
              "clean-settling equivalence checked. Shared T is the maximum of the per-arm selections.", "",
              "Mutation uses the original ten-point parameter grids, interpolation, up to six secant probes, "
              "and independent verification at seed+10000. Target remains exactly 2.5±0.5 cells; "
              "when the original 5×5 parameter floor is too high, ten-point decade extensions downward "
              "(at most sixteen, through float64 precision) are recorded before fitting. "
              "unachievable targets, insufficient valid parents and verification failures never produce settings. "
              "Direct and direct_v share the calibration of their identical one-draw encoder operator, preserving "
              "section 2's identical-parameter requirement; direct_v is also measured independently.", "",
              "The prior is the encoder's random-genome distribution before filtering, including for direct_v. "
              "Mutation is one draw per valid random parent; direct_v accepted-child displacement is also reported. "
              "Walks move through invalid genotypes except direct_v, which retries the same parent. Coverage "
              "includes the valid initial state, uses absolute grid positions, and counts each valid body once.", "",
              "Fill and actuator fraction use total grid area; a second actuator fraction uses occupied area. "
              "Compactness is occupied/bounding-box area; symmetry compares material IDs including empties; "
              "entropy is in bits over nonempty material IDs. Failure counts overlap. "
              "Growth reach reports both all random genomes and valid random bodies. "
              "Genome bits follow D3 (32 effective bits for NCA; 64-bit storage also recorded).", "",
              "Raw data and figures are under the output directory. Measured seconds are in timing.json only; "
              "all other JSON is deterministic for the same source hashes, design and seed.", "", "Input sha256:", ""]
    lines.extend(f"- `{name}`: `{digest}`" for name, digest in record["provenance"]["inputs"].items())
    return "\n".join(lines) + "\n"


def plots(results, out):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    figures = out / "figures"
    figures.mkdir(exist_ok=True)
    for result in results:
        if not result["arms"]:
            continue
        size = result["size"]
        fig, axes = plt.subplots(2, 2, figsize=(11, 8))
        for arm, row in result["arms"].items():
            hist = row["mutation_displacement"]["histogram"]
            axes[0, 0].plot(range(len(hist)), hist, label=arm)
            for walk in row["walks"]["raw"]:
                axes[0, 1].plot(walk["coverage"], alpha=0.6, label=arm if walk["walk"] == 0 else None)
            metrics = row["random"]["prior_structure"]
            axes[1, 0].scatter(metrics["fill"]["mean"], metrics["compactness"]["mean"], label=arm)
        axes[0, 0].set(xlabel="Changed cells", ylabel="Parent count", title="One-draw mutation displacement")
        axes[0, 1].set(xlabel="Mutation steps", ylabel="Distinct valid bodies", title="Walk coverage")
        axes[1, 0].set(xlabel="Mean fill", ylabel="Mean compactness", title="Random valid-body structure")
        axes[1, 1].bar(list(result["arms"]), [r["random"]["validity"] for r in result["arms"].values()])
        axes[1, 1].set(ylabel="Valid fraction", ylim=(0, 1), title="Random-genome validity (before filtering)")
        for ax in axes.flat:
            if ax is not axes[1, 1]:
                ax.legend()
        fig.suptitle(f"N={size}; T={result['dev_steps']}; {result['status']}")
        fig.tight_layout()
        fig.savefig(figures / f"grid_{size}.png", dpi=150)
        plt.close(fig)


def run_study(sizes, n, seed, out, decisions, workers=1):
    if not sizes or len(set(sizes)) != len(sizes) or any(s not in (5, 7, 9, 11) for s in sizes):
        raise ValueError("sizes must be distinct members of 5,7,9,11")
    if seed < 0 or workers < 1:
        raise ValueError("seed must be nonnegative and workers positive")
    sizes = sorted(sizes)
    settings = design(n)
    out, decisions = Path(out), Path(decisions)
    out.mkdir(parents=True, exist_ok=True)
    # No timestamps, absolute output paths, PID, machine information or
    # elapsed measurements in the deterministic scientific record.
    inputs = [ROOT / "results/mutation/mutation_calibration_raw.json",
              ROOT / "evodevo/experiments/configs/benchmark.yaml",
              ROOT / "docs/campaign_prep/a3/AMENDMENT_3.md"]
    inputs += list((ROOT / "evodevo/encoders").rglob("*.py"))
    inputs += [Path(__file__), ROOT / "evodevo/extension/a3_io.py",
               ROOT / "evodevo/analysis/t_primary_unified.py", ROOT / "evodevo/analysis/mutation_calibration.py",
               ROOT / "evodevo/analysis/readout_policy_selection.py", ROOT / "evodevo/analysis/rule_based_readout_policy.py",
               ROOT / "evodevo/analysis/windowed_readout.py", ROOT / "evodevo/morphology/validate.py"]
    inputs += list((ROOT / "evodevo/morphology").glob("*.py"))
    inputs += [ROOT / p for p in ("evodevo/core/factors.py", "evodevo/core/initial_conditions.py",
                                  "evodevo/core/materials.py", "evodevo/experiments/benchmark.py",
                                  "evodevo/experiments/grid_settings.py", "evodevo/analysis/rule_based_capacity_study.py")]
    prov = {**provenance(set(inputs)), "design": settings, "seed": seed}
    if workers == 1:
        measured = [study_size(size, settings, seed) for size in sizes]
    else:
        with ProcessPoolExecutor(max_workers=workers, mp_context=multiprocessing.get_context("spawn")) as pool:
            futures = [pool.submit(study_size, size, settings, seed) for size in sizes]
            measured = [future.result() for future in futures]
    results = [result for result, _ in measured]
    for result in results:
        write_json(out / f"grid_{result['size']}.json", result)
    write_json(out / "study.json", {"format": "evodevo-a3-grid-study-v1", "provenance": prov,
                                    "grids": {str(r["size"]): r for r in results}})
    write_json(out / "timing.json", {str(result["size"]): timing for result, timing in measured})
    record = {"format": GRID_DECISIONS_FORMAT, "provenance": prov,
              "grids": {str(result["size"]): decision_entry(result) for result in results}}
    # Link every decision to the deterministic raw input, excluding timing.
    record["provenance"]["raw_sha256"] = {
        f"grid_{r['size']}.json": sha256(out / f"grid_{r['size']}.json") for r in results}
    write_json(decisions, record)
    platform_files.atomic_write_text(decisions.with_suffix(".md"), render_decisions(record))
    plots(results, out)
    print(f"grid-study: wrote {decisions}; full={settings['full']}", flush=True)
    return record
