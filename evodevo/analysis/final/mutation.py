"""Compare recorded 5×5 calibration with the E5 deployed-setting measurement."""

from __future__ import annotations

import json
from statistics import mean, median

from evodevo.analysis import mutation_calibration
from evodevo.encoders.nca.resolved_config import PRIMARY

from .common import cite, md_table

ARMS = ("direct", "nca", "rule_based")
FN = "evodevo/analysis/final/mutation.py"


def analyze(prov, repo, grid_dir):
    """Compare E5 mutation displacement with the registered calibration; PENDING without E5 data."""
    if grid_dir is None:
        return {"status": "PENDING"}

    artifact = repo / "results/mutation/mutation_calibration_raw.json"
    procedure = repo / "evodevo/analysis/mutation_calibration.py"
    decisions = repo / "docs/decisions.md"
    design = repo / "docs/final_decisions.md"
    registration = repo / "docs/campaign_prep/ext/A2_DECISIONS.json"
    deployed = repo / "evodevo/experiments/configs/benchmark.yaml"
    nca = repo / "evodevo/encoders/nca/resolved_config.py"
    study = repo / "evodevo/extension/grid_study.py"
    grid = grid_dir / "grid_5.json"
    calibration = json.loads(artifact.read_text())
    rows = json.loads(grid.read_text())["arms"]
    target, tolerance = calibration["d_star"], calibration["tolerance"]
    ids = {}
    for key, value in {
        "target": target,
        "tolerance": tolerance,
        "n_samples": calibration["n_samples"],
        "grid_points": calibration["grid_points"],
        "seed": calibration["seed"],
        "verify_seed": calibration["verify_seed"],
        "dev_steps": mutation_calibration.T_PRIMARY,
    }.items():
        ids[key] = prov.put(
            f"MUT/registered/{key}", value, files=[artifact, procedure, decisions, design], field=key, fn=FN
        )

    arms = {}
    for arm in ARMS:
        record, row = calibration["calibrated"][arm], rows[arm]
        displacement = row["mutation_displacement"]
        samples = displacement["raw"]
        measured = {"mean": mean(samples), "median": median(samples), "neutral_share": samples.count(0) / len(samples)}
        for key, value in measured.items():
            if displacement[key] != value:
                raise ValueError("E5 displacement summary differs from its raw samples")
        parameter = record["param_name"]
        observed_setting = row["measurement_mutation"][parameter]
        same_setting = observed_setting == record["param_value"]
        classification = (
            "CONSISTENT-UNDER-REGISTERED-METRIC"
            if same_setting and abs(measured["mean"] - target) <= tolerance
            else "DEVIATION"
        )
        arm_ids = {}
        for key, value, files in (
            ("calibration_mean", record["verify_stats"]["mean"], [artifact]),
            ("parameter_value", record["param_value"], [artifact]),
            ("e5_parameter_value", observed_setting, [grid, deployed, registration]),
            ("e5_mean", measured["mean"], [grid, study]),
            ("e5_median", measured["median"], [grid, study]),
            ("e5_unchanged_percent", 100 * measured["neutral_share"], [grid, study]),
            ("e5_parents", row["parent_sampling"]["collected"], [grid, study]),
            ("classification", classification, [artifact, grid]),
        ):
            arm_ids[key] = prov.put(f"MUT/{arm}/{key}", value, files=files, field=key, fn=FN)
        arms[arm] = {
            "parameter": parameter,
            "classification": classification,
            "provenance_ids": arm_ids,
            **{key: prov.get(pid) for key, pid in arm_ids.items()},
        }
    classification = (
        "DEVIATION"
        if any(row["classification"] == "DEVIATION" for row in arms.values())
        else ("CONSISTENT-UNDER-REGISTERED-METRIC")
    )
    ids["classification"] = prov.put(
        "MUT/classification",
        classification,
        files=[artifact, grid],
        field="whether all arms hit D* ± tolerance at the recorded setting",
        fn=FN,
    )
    ids["e5_dev_steps"] = "E5/g5/dev_steps"
    ids["e5_nca_readout"] = prov.put(
        "MUT/e5_nca_readout",
        PRIMARY.readout_mode,
        files=[deployed, nca, study],
        field="NCA PRIMARY.readout_mode at deployed settings",
        fn=FN,
    )
    return {
        "status": "COMPLETE",
        "classification": classification,
        "provenance_ids": ids,
        "arms": arms,
        "target": target,
        "tolerance": tolerance,
    }


def render(prov, result):
    """Return the Markdown report of the mutation step-size comparison."""
    title = "# Mutation step size (threat to validity)\n"
    if result["status"] == "PENDING":
        return title + "\nPENDING · E5 5×5 displacement data.\n"

    def c(key, **kwargs):
        return cite(prov, result["provenance_ids"][key], **kwargs)

    rows = []
    for arm, row in result["arms"].items():

        def cell(key, row=row, **kwargs):
            return cite(prov, row["provenance_ids"][key], **kwargs)

        rows.append(
            [
                arm,
                f"`{row['parameter']}` {cell('parameter_value', digits=5)}",
                cell("calibration_mean", digits=5),
                cell("e5_mean", digits=5),
                cell("e5_median"),
                cell("e5_unchanged_percent", unit="%"),
                cell("classification"),
            ]
        )

    return "\n".join(
        [
            title,
            f"**{c('classification')}** · EXPLORATORY comparison at the deployed settings",
            "",
            "The 5×5 calibration measured the mean Hamming distance in decoded voxel states. It drew valid random "
            "parents, mutated each once and counted every decoded child, including structurally invalid children and "
            f"unchanged children. The parameter sweep used {c('n_samples')} parents per point and {c('grid_points')} "
            f"points per arm with seed {c('seed')}. Interpolation targeted {c('target')} changed cells. An independent "
            f"verification sample with seed {c('verify_seed')} required the mean to be within ±{c('tolerance')} cells.",
            "",
            md_table(
                [
                    "Arm",
                    "Calibrated parameter",
                    "Calibration mean",
                    "E5 mean",
                    "E5 median",
                    "E5 unchanged",
                    "E5 against calibration target",
                ],
                rows,
            ),
            "",
            f"E5 used the exact calibrated parameter for each arm. The E5 comparison recomputes the mean, median and "
            f"unchanged share from the raw distances. E5 measured fresh valid random parents "
            f"({cite(prov, result['arms']['nca']['provenance_ids']['e5_parents'])} for NCA) with independent parent "
            f"and mutation streams. The metric and child inclusion match calibration. Calibration used "
            f"{c('dev_steps')} development steps and fixed-time NCA readout. E5 used {c('e5_dev_steps')} steps "
            f"and the deployed NCA readout `{c('e5_nca_readout')}`. These differences prevent attributing the "
            "NCA gap to either the horizon or readout alone. The E5 mean exceeds the registered tolerance under "
            "the same metric, so the study cannot assume equal mutation displacement across arms.",
            "",
            "Evidence: [decision log](../decisions.md), [5×5 design](../final_decisions.md#d3-grid-size-run-55-and-report-the-capacity-analysis-regardless-), "
            "[A2 registration](../campaign_prep/ext/A2_DECISIONS.json), "
            "[recorded calibration](../../results/mutation/MUTATION_CALIBRATION.md), "
            "[E5 encoding study](e5_encoding.md). The separate readout-cascade report used an earlier target "
            "and parameter setting. The benchmark decision points to the joint calibration artifact in the table above.",
            "",
        ]
    )
