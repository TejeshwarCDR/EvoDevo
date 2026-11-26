"""Amendment 3.1 work units (AMENDMENT_3_1.md change 7): the fixed unit list.

``amend3 units`` writes ``docs/campaign_prep/a3/A3_UNITS.json`` from the
registration (``a3_registration.json``: the 3.0 record plus its "3.1"
section). Every run and every re-evaluation, and each E3 screen, is one unit
with a stable ID:

- ``U-<Task>-<arm>-s<seed>``  an evolutionary run (``U-UpStepper-direct_v-s3``);
  E3 runs use the slot name (``U-Carrier-nca-s0``), so the ID does not depend
  on whether the primary or the fallback task holds the slot; E4 runs are
  ``U-Walker7x7-<arm>-s<seed>``;
- ``R-<Task>-<arm>-s<seed>``  the champion re-evaluation of that run;
- ``S-Carrier``, ``S-Pusher``  the E3 screens.

Moving a unit changes only where it runs (3.1 change 7), so nothing here
names a machine. The file carries no timestamp: generating it twice gives the
same bytes, and ``amend3 check --units`` refuses any hand edit.
"""
from __future__ import annotations

import json
from pathlib import Path

from .a3_io import ROOT, posix, sha256, write_json

FORMAT = "evodevo-a3-units-v1"
DOCS = ROOT / "docs/campaign_prep/a3"
UNITS_PATH = DOCS / "A3_UNITS.json"
REGISTRATION = DOCS / "a3_registration.json"

# Executors of 3.1 change 4. The Mac is listed only so that a move to it can
# be refused by name: it no longer runs experiments.
MACHINES = {
    "lab": {"architecture": "x86_64", "os": "Linux", "executor": True},
    "msi": {"architecture": "x86_64", "os": "Windows", "executor": True},
    "acer": {"architecture": "x86_64", "os": "Windows", "executor": True},
    "lenovo": {"architecture": "x86_64", "os": "Windows", "executor": True},
    "mac": {"architecture": "arm64", "os": "macOS", "executor": False},
}
EXECUTORS = tuple(name for name, value in MACHINES.items() if value["executor"])
SLOT_LABELS = {"carrying": "Carrier", "pushing": "Pusher"}
# D6 cap (rules.BUDGET_CAP) and D16's largest K: the bounds of a "from screen" unit.
SCREEN_BUDGET_CAP = 1_500_000
SCREEN_K_MAX = 2
SCREEN_CURVE_STEPS = 2_000_000
SCREEN_CURVES, SCREEN_NOISE, SCREEN_RANDOM = 6, 24, 12


class UnitsError(ValueError):
    """The units file is missing, edited by hand, or inconsistent with the registration."""


def short_task(task: str) -> str:
    """``UpStepper-v0`` -> ``UpStepper`` (the version suffix is not part of an ID)."""
    return task.rsplit("-v", 1)[0]


def _cost(trainings: int, steps: int, basis: str) -> dict:
    return {"trainings_upper_bound": int(trainings), "ppo_steps_upper_bound": int(trainings) * int(steps),
            "basis": basis}


def _registration(path=REGISTRATION) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def generate(registration_path=REGISTRATION) -> dict:
    """The unit list, from the registration alone (no clock, no machine)."""
    reg = _registration(registration_path)
    changes = {c["id"]: c for c in reg["3.1"]["changes"]}
    cutoffs = changes[3]["cutoffs"]
    other_cutoff, e4_cutoff = cutoffs["everything_else"], cutoffs["E4"]
    priorities = changes[2]["priority_highest_first"]

    def priority(label):
        return {"rank": priorities.index(label) + 1, "label": label}

    arch = {"x86_64": "pooled", "arm64": "whole_task_only"}
    units = []
    # E2 UpStepper-v0: unchanged from 3.0 (seeds 0-9, 300 evaluations, re-evaluation).
    up = reg["experiments"]["E2"]["runs"][0]
    reeval = up["champion_reevaluation"]
    for seed in up["seeds"]:
        run_id = f"U-{short_task(up['task'])}-{up['arm']}-s{seed}"
        units.append({
            "id": run_id, "kind": "run", "experiment": "E2", "task": up["task"], "grid": 5, "arm": up["arm"],
            "seed": seed, "evaluation_budget": up["evaluations"],
            "ppo": {"timesteps": up["ppo_timesteps"], "K": up["K"], "aggregation": up["aggregation"]},
            "priority": priority("E2 UpStepper-v0"), "block": None, "cutoff": other_cutoff,
            "estimated_cost": _cost(up["evaluations"] * up["K"], up["ppo_timesteps"],
                                    "evaluations x K (every evaluation a distinct valid training)"),
            "allowed_architectures": arch, "pool": f"E2|{up['task']}|g5", "requires": []})
        units.append({
            "id": f"R-{short_task(up['task'])}-{up['arm']}-s{seed}", "kind": "reevaluation", "experiment": "E2",
            "task": up["task"], "grid": 5, "arm": up["arm"], "seed": seed, "evaluation_budget": None,
            "ppo": {"timesteps": reeval["ppo_timesteps"], "trainings": reeval["trainings_per_champion"],
                    "seed_base": reeval["seed_base"]},
            "priority": priority("E2 UpStepper-v0"), "block": None, "cutoff": other_cutoff,
            "estimated_cost": _cost(reeval["trainings_per_champion"], reeval["ppo_timesteps"],
                                    "trainings per champion"),
            "allowed_architectures": arch, "pool": f"E2|{up['task']}|g5|reevaluation", "requires": [run_id]})
    # E2 Walker-v0: seeds 0-4 (3.1 change 1), no re-evaluation.
    walker = changes[1]["rule"]
    for seed in walker["seeds"]:
        units.append({
            "id": f"U-{short_task(walker['task'])}-{walker['arm']}-s{seed}", "kind": "run", "experiment": "E2",
            "task": walker["task"], "grid": 5, "arm": walker["arm"], "seed": seed,
            "evaluation_budget": walker["evaluations"],
            "ppo": {"timesteps": walker["ppo_timesteps"], "K": walker["K"], "aggregation": "max"},
            "priority": priority("E2 Walker-v0"), "block": None, "cutoff": other_cutoff,
            "estimated_cost": _cost(walker["evaluations"] * walker["K"], walker["ppo_timesteps"],
                                    "evaluations x K (every evaluation a distinct valid training)"),
            "allowed_architectures": arch, "pool": f"E2|{walker['task']}|g5", "requires": []})
    # E3: both slots, screened, then block 1 (s0-2) and block 2 (s3-4) (3.1 change 2).
    e3 = changes[2]
    for slot in e3["tasks"]:
        label = SLOT_LABELS[slot["slot"]]
        screen_id = f"S-{label}"
        per_task = (SCREEN_CURVES * SCREEN_CURVE_STEPS + (SCREEN_NOISE + SCREEN_RANDOM) * SCREEN_BUDGET_CAP)
        units.append({
            "id": screen_id, "kind": "screen", "experiment": "E3", "slot": slot["slot"],
            "task": slot["primary"], "fallback": slot["fallback"], "grid": 5, "arm": None, "seed": None,
            "evaluation_budget": None,
            "ppo": {"curves_to": SCREEN_CURVE_STEPS, "noise_repeats": 4, "random_bodies": 12,
                    "rules": "D6-ext budget (cap 1.5M), D16-ext K, FLOOR, CEILING, minimum valid return"},
            "priority": priority(f"{label} block 1"), "block": None, "cutoff": other_cutoff,
            "estimated_cost": {"trainings_upper_bound": 2 * (SCREEN_CURVES + SCREEN_NOISE + SCREEN_RANDOM),
                               "ppo_steps_upper_bound": 2 * per_task,
                               "basis": "6 curves to 2M + 24 noise + 12 random at <= 1.5M, primary and fallback"},
            "allowed_architectures": arch, "pool": f"E3|{label}|screen", "requires": []})
        for block_name, seeds in e3["blocks"].items():
            number = block_name.split("_")[1]
            for arm in e3["arms"]:
                for seed in seeds:
                    units.append({
                        "id": f"U-{label}-{arm}-s{seed}", "kind": "run", "experiment": "E3", "slot": slot["slot"],
                        "task": f"from screen {screen_id}", "candidates": [slot["primary"], slot["fallback"]],
                        "grid": 5, "arm": arm, "seed": seed, "evaluation_budget": e3["evaluations"],
                        "ppo": f"from screen {screen_id}",
                        "priority": priority(f"{label} block {number}"), "block": block_name,
                        "cutoff": other_cutoff,
                        "estimated_cost": _cost(e3["evaluations"] * SCREEN_K_MAX, SCREEN_BUDGET_CAP,
                                                "evaluations x K<=2 at the D6 cap (budget and K from screen)"),
                        "allowed_architectures": arch, "pool": f"E3|{label}|g5", "requires": [screen_id]})
    # E4: Walker-v0 at 7x7, seeds 0-2 as one block, evaluations by B18 (3.1 change 3).
    e4 = changes[3]["E4"]
    for arm in e4["arms"]:
        for seed in e4["seeds"]:
            units.append({
                "id": f"U-{short_task(e4['task'])}7x7-{arm}-s{seed}", "kind": "run", "experiment": "E4",
                "task": e4["task"], "grid": e4["grid"][0], "arm": arm, "seed": seed,
                "evaluation_budget": "from B18 (300 if the 7x7/5x5 multiplier <= 1.8, else 200)",
                "ppo": {"timesteps": e4["ppo_timesteps"], "K": e4["K"], "aggregation": "max"},
                "priority": priority("E4"), "block": "E4", "cutoff": e4_cutoff,
                "start_gate": "all three seeds projected (p95) to finish by the E4 cutoff",
                "estimated_cost": _cost(300 * e4["K"], e4["ppo_timesteps"], "B18 upper band (300) x K"),
                "allowed_architectures": arch, "pool": f"E4|{e4['task']}|g7", "requires": []})
    ids = [u["id"] for u in units]
    if len(set(ids)) != len(ids):
        raise UnitsError("duplicate unit IDs")
    return {"format": FORMAT, "generated_by": "amend3 units", "note": "GENERATED; do not edit by hand.",
            "registration": {"path": posix(Path(registration_path).resolve().relative_to(ROOT))
                             if Path(registration_path).resolve().is_relative_to(ROOT) else posix(registration_path),
                             "sha256": sha256(registration_path)},
            "machines": MACHINES, "units": units}


def dump(value) -> str:
    return json.dumps(value, indent=2, sort_keys=True, allow_nan=False) + "\n"


def write(path=UNITS_PATH, registration_path=REGISTRATION) -> dict:
    value = generate(registration_path)
    write_json(path, value)
    return value


def check(path=UNITS_PATH, registration_path=REGISTRATION) -> list:
    """[] when the file is exactly what ``amend3 units`` writes; else the problems."""
    path = Path(path)
    if not path.is_file():
        return [f"{path}: missing; run amend3 units"]
    expected = dump(generate(registration_path))
    if path.read_text(encoding="utf-8") != expected:
        return [f"{path}: differs byte-for-byte from amend3 units (hand edit, or the registration changed)"]
    return []


def load(path=UNITS_PATH, registration_path=REGISTRATION) -> dict:
    """The verified units file (refused when it differs from a fresh generation)."""
    problems = check(path, registration_path)
    if problems:
        raise UnitsError("; ".join(problems))
    return json.loads(Path(path).read_text(encoding="utf-8"))


def by_id(units: dict) -> dict:
    return {u["id"]: u for u in units["units"]}
