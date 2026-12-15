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
- ``B-<Task>-<arm>-s<seed>``  its 2x-budget robustness stage (Amendment 3.2 f);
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
    # Amendment 3.2 b: a Windows host whose experiments run in WSL2 Ubuntu. 3.2a (logistics): lab2 runs native
    # Windows instead (no admin, WSL impossible); this registered entry (in A3_UNITS.json) is left as it was.
    "lab2": {"architecture": "x86_64", "os": "Linux", "executor": True},
    "mac": {"architecture": "arm64", "os": "macOS", "executor": False},
}
EXECUTORS = tuple(name for name, value in MACHINES.items() if value["executor"])
SLOT_LABELS = {"carrying": "Carrier", "pushing": "Pusher"}
# Units that train a finished run's champion again; each belongs to the run in its ``requires``.
CHAMPION_KINDS = ("reevaluation", "robustness")
FROM_CAPACITY = "from capacity"
# Amendment 3.2 (b); 3.2a (logistics): lab2 runs native Windows: no admin, WSL impossible.
LAUNCH_PROFILES = {"lab": "lab", "lab2": "windows"}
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


def _registration(path=None) -> dict:
    return json.loads(Path(path or REGISTRATION).read_text(encoding="utf-8"))


def amendment_3_2(registration_path=None) -> dict | None:
    """The registration's "3.2" section, or None for a registration without one."""
    return _registration(registration_path).get("3.2")


def change_3_2(section: dict, letter: str) -> dict:
    return next(c for c in section["changes"] if c["id"] == letter)


def amendment_3_3(registration_path=None) -> dict | None:
    """The registration's "3.3" section, or None for a registration without one (or without 3.2, which it builds on)."""
    registration = _registration(registration_path)
    return registration.get("3.3") if "3.2" in registration else None


def config_name(machine: str, revision: int, registration_path=None) -> str | None:
    """Amendment 3.3: the registered name of a machine config revision (``wx`` -> ``campaign_a3_lab_wx.yaml``,
    campaign ``a3-lab-wx``), or None for a numbered one (``_r2``, ``a3-lab-r2``)."""
    return (_config_change_3_3(machine, revision, registration_path).get("config") or {}).get("name")


def _config_change_3_3(machine: str, revision: int, registration_path=None) -> dict:
    section = amendment_3_3(registration_path)
    for change in (section or {}).get("changes", ()):
        config = change.get("config") or {}
        if config.get("machine") == machine and config.get("revision") == revision:
            return change
    return {}


def post_run_source_3_3(machine: str, revision: int, registration_path=None) -> dict | None:
    """Amendment 3.3 (b): the registered source campaign of a stand-alone post-run config, or None."""
    source = _config_change_3_3(machine, revision, registration_path).get("source")
    return dict(source) if source else None


def after_campaign_3_3(machine: str, revision: int, registration_path=None) -> dict | None:
    """Amendment 3.3 (a): the campaign that must be complete before this config launches, or None."""
    after = _config_change_3_3(machine, revision, registration_path).get("after_campaign")
    return {"campaign_id": after["campaign_id"], "campaign_root": after["campaign_root"]} if after else None


def recorded_screen(screen_id: str, registration_path=None) -> dict | None:
    """Amendment 3.2 (a): a screen's outcome as recorded from its report, or None."""
    return ((amendment_3_2(registration_path) or {}).get("recorded_screens") or {}).get(screen_id)


def _apply_3_2(units: list, section: dict, arch: dict) -> list:
    """Amendment 3.2: tiers, cutoffs and priority (c, i), the capacity rule (d), post-run stages (f).

    The Carrier and E4 units stay as 3.1 made them: their ledger state (not_run, withdrawn) says they do not run."""
    tiers, capacity, post_run = (change_3_2(section, x) for x in "cdf")
    priorities = change_3_2(section, "i")["priority_highest_first"]
    start_by = {"core": tiers["core_p95_finish_by"], "extension": tiers["extension_p95_finish_before"]}

    def tiered(unit, label, tier):
        unit.update(priority={"rank": priorities.index(label) + 1, "label": label}, tier=tier,
                    start_if_p95_finish_by=start_by[tier], cutoff=tiers["hard_stop_new_trainings"])
        return unit

    def e2(unit):
        if unit["task"] == "Walker-v0":
            return tiered(unit, "E2 Walker-v0 core", "core")
        tier = "core" if unit["seed"] < 5 else "extension"
        return tiered(unit, f"E2 UpStepper-v0 {tier}", tier)

    slot = SLOT_LABELS["pushing"]
    for unit in units:
        if unit["experiment"] == "E2":
            e2(unit)
        elif unit["experiment"] == "E3" and unit["kind"] == "run" and unit["id"].startswith(f"U-{slot}-"):
            decision = section["recorded_screens"][capacity["screen"]]["tasks"][capacity["task"]]
            tiered(unit, "E3 Pusher", "core")
            unit.update(task=capacity["task"], block=f"seed_{unit['seed']}", evaluation_budget=FROM_CAPACITY,
                        ppo={"timesteps": decision["ppo_timesteps"], "K": decision["ppo_seeds"],
                             "aggregation": "max"},
                        estimated_cost=_cost(capacity["maximum"] * decision["ppo_seeds"], decision["ppo_timesteps"],
                                             "capacity maximum (300) x K"))
    known = {u["id"] for u in units}
    for stage in post_run["stages"]:
        letter = {"reevaluation": "R", "robustness": "B"}[stage["stage"]]
        for seed in stage["seeds"]:
            run_id = f"U-{short_task(stage['task'])}-direct_v-s{seed}"
            unit = {"id": letter + run_id[1:], "kind": stage["stage"], "experiment": "E2", "task": stage["task"],
                    "grid": 5, "arm": "direct_v", "seed": seed, "evaluation_budget": None, "label": stage["label"],
                    "ppo": {"timesteps": stage["ppo_timesteps"], "trainings": stage["trainings"],
                            "seed_base": stage["seed_base"]},
                    "block": None, "estimated_cost": _cost(stage["trainings"], stage["ppo_timesteps"],
                                                           "trainings per champion"),
                    "allowed_architectures": arch, "pool": f"E2|{stage['task']}|g5|{stage['stage']}",
                    "requires": [run_id]}
            if run_id not in known:
                raise UnitsError(f"{unit['id']}: no run unit {run_id}")
            if unit["id"] in known:
                existing = next(u for u in units if u["id"] == unit["id"])
                if existing["ppo"] != unit["ppo"]:
                    raise UnitsError(f"{unit['id']}: Amendment 3.2 (f) differs from the registered stage")
                existing["label"] = stage["label"]
                continue
            units.append(e2(unit))
    return units


def _apply_3_3(units: list, section: dict, section_3_2: dict) -> list:
    """Amendment 3.3: E2 Walker-v0 direct_v seeds 5-9 with the post-run stages of seeds 0-4 (a), and E3
    Pusher-v0's champion re-evaluation and 2x robustness (b). Units already in the list are not changed."""
    changes = {c["id"]: c for c in section["changes"]}
    walker, pusher = changes["a"], changes["b"]
    first_rank = len(change_3_2(section_3_2, "i")["priority_highest_first"]) + 1
    priorities = section["priority_after_3_2"]
    catalog = {u["id"]: u for u in units}

    def placed(unit, change, label):
        unit.update(priority={"rank": first_rank + priorities.index(label), "label": label}, tier="3.3",
                    start_if_p95_finish_by=change["start_if_p95_finish_before"],
                    cutoff=change["hard_stop_new_trainings"])
        return unit

    # (a) the same unit as seed 0 in every setting but the seed: evaluations, PPO, K, stages, pool.
    for letter in "URB":
        template = catalog[f"{letter}-{short_task(walker['task'])}-{walker['arm']}-s{walker['same_as_seeds'][0]}"]
        for seed in walker["seeds"]:
            unit = json.loads(json.dumps(template))
            unit.update(id=f"{letter}-{short_task(walker['task'])}-{walker['arm']}-s{seed}", seed=seed)
            if letter != "U":
                unit["requires"] = [f"U-{short_task(walker['task'])}-{walker['arm']}-s{seed}"]
            units.append(placed(unit, walker, "E2 Walker-v0 s5-9"))
    # (b) every run of E3 Pusher-v0, at the task budget the screen fixed (3.2 a) and at its multiple.
    decision = section_3_2["recorded_screens"][pusher["screen"]]["tasks"][pusher["task"]]
    label = SLOT_LABELS[pusher["slot"]]
    for stage in pusher["stages"]:
        letter = {"reevaluation": "R", "robustness": "B"}[stage["stage"]]
        steps = int(stage["budget_multiple"]) * int(decision["ppo_timesteps"])
        for seed in pusher["seeds"]:
            for arm in pusher["arms"]:
                run_id = f"U-{label}-{arm}-s{seed}"
                if run_id not in catalog:
                    raise UnitsError(f"{letter}{run_id[1:]}: no run unit {run_id}")
                units.append(placed({
                    "id": f"{letter}{run_id[1:]}", "kind": stage["stage"], "experiment": "E3", "slot": pusher["slot"],
                    "task": pusher["task"], "grid": 5, "arm": arm, "seed": seed, "evaluation_budget": None,
                    "label": pusher["label"],
                    "ppo": {"timesteps": steps, "trainings": stage["trainings"], "seed_base": stage["seed_base"]},
                    "block": None, "estimated_cost": _cost(stage["trainings"], steps, "trainings per champion"),
                    "allowed_architectures": catalog[run_id]["allowed_architectures"],
                    "pool": f"E3|{label}|g5|{stage['stage']}", "requires": [run_id]}, pusher, "E3 Pusher post-run"))
    return units


def generate(registration_path=None) -> dict:
    """The unit list, from the registration alone (no clock, no machine)."""
    registration_path = registration_path or REGISTRATION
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
    machines = MACHINES
    if "3.2" in reg:
        units = _apply_3_2(units, reg["3.2"], arch)
        production = change_3_2(reg["3.2"], "b")["executors"]
        machines = {name: {**value, "production": name in production} for name, value in MACHINES.items()}
        if "3.3" in reg:
            units = _apply_3_3(units, reg["3.3"], reg["3.2"])
    ids = [u["id"] for u in units]
    if len(set(ids)) != len(ids):
        raise UnitsError("duplicate unit IDs")
    return {"format": FORMAT, "generated_by": "amend3 units", "note": "GENERATED; do not edit by hand.",
            "registration": {"path": posix(Path(registration_path).resolve().relative_to(ROOT))
                             if Path(registration_path).resolve().is_relative_to(ROOT) else posix(registration_path),
                             "sha256": sha256(registration_path)},
            "machines": machines, "units": units}


def dump(value) -> str:
    return json.dumps(value, indent=2, sort_keys=True, allow_nan=False) + "\n"


def write(path=UNITS_PATH, registration_path=None) -> dict:
    value = generate(registration_path)
    write_json(path, value)
    return value


def check(path=UNITS_PATH, registration_path=None) -> list:
    """[] when the file is exactly what ``amend3 units`` writes; else the problems."""
    path = Path(path)
    if not path.is_file():
        return [f"{path}: missing; run amend3 units"]
    expected = dump(generate(registration_path))
    if path.read_text(encoding="utf-8") != expected:
        return [f"{path}: differs byte-for-byte from amend3 units (hand edit, or the registration changed)"]
    return []


def load(path=UNITS_PATH, registration_path=None) -> dict:
    """The verified units file (refused when it differs from a fresh generation)."""
    problems = check(path, registration_path)
    if problems:
        raise UnitsError("; ".join(problems))
    return json.loads(Path(path).read_text(encoding="utf-8"))


def by_id(units: dict) -> dict:
    return {u["id"]: u for u in units["units"]}
