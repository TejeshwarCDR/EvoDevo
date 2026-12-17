"""Amendment 3.1 machine configs derived from the ledger (F6).

``amend3 derive --machine acer|msi|lenovo|lab`` builds a machine's config from
the units assigned to it in ``A3_LEDGER.json``, in the ledger's queue order:

- consecutive run units of one (experiment, task or E3 slot, grid, block,
  evaluations, PPO settings) form one phase (``UpStepper-v0:g5:s0-3``);
- consecutive re-evaluation units form one stage whose sources are the phases
  of their run units (a re-evaluation always runs where its run runs);
- an E3 screen unit (``S-Carrier``) is a screen in the sequence. The E3 phases
  after it on the same machine are *pending*: their task, PPO budget and K are
  "from screen". The scheduler runs the screen, applies the registered rules,
  locks the decision file and resolves the pending phases with
  :func:`resolve` (the same function derive uses), then continues;
- E3 phases whose screen ran on another machine are resolved here, from that
  machine's decisions imported under ``docs/campaign_prep/a3/machines/``
  (``amend3 import-decisions``). Without them the derive is refused.

Block and cutoff rules use the machine's measured throughput, read at run time
from ``campaign.local.yaml`` (``throughput:``), so the config carries no
projection: ``design.projection`` names the rule and the source.

Revisions. A config records the ledger revision it was derived from; the
check replays the ledger to that revision, so later moves never invalidate it.
Units added to a machine after its first config go into a new revision
(``campaign_a3_acer_r2.yaml``, campaign ``a3-acer-r2``); units released from it
are drained at run time (``amend3 release``) and its config stays as it was.

Amendment 3.2. A unit with a tier carries the date its projected p95 finish must meet
(``design.unit_start_by``); ``unit_cutoffs`` stays the dispatch stop. E3 takes its task, budget
and K from the registration's recorded screens, and its evaluations and CPU-time limit "from
capacity": the phases stay pending until ``amend3 capacity`` locks both (:func:`resolve_capacity`).
A superseded campaign's config is refused.

Amendment 3.3. A revision the registration names gets that name (lab r2: ``campaign_a3_lab_wx.yaml``, campaign
``a3-lab-wx``; lab2 r2: ``campaign_a3_lab2_post.yaml``, ``a3-lab2-post``). A post-run config re-trains the champions
of an earlier revision's campaign (its registered source): its stages name that campaign, arms and seeds, and
``design.post_run_source`` makes the scheduler check the source, lock the champions and set the CPU-time limits at
launch (``evodevo.campaign.post_run``). ``design.after_campaign`` makes a config wait for another campaign to finish.

Rehearsals (F7). ``amend3 derive --machine M --rehearsal SPEC --out DIR`` with
an ``evodevo-a3-rehearsal-v2`` spec writes a REHEARSAL plan of the same shape
(same units, queue, phases, screens and blocks) under ``results/``, with tiny
budgets from the spec, one rehearsal cutoff, campaign ``rehearsal-a3-M``, and
an optional ledger copy (``--ledger``) and imported-decisions directory
(``--imported``) that are never the registered ones. The plan's
``design.rehearsal`` block makes its screens judge synthetic measurements
(``screen_outcomes``) with the registered rules, and its resolved E3 phases
train at the rehearsal budget. It launches only with ``--rehearsal``. Nothing
here changes a production derive: without a spec every path below is the F6 one.
"""
from __future__ import annotations

import hashlib
import json
import subprocess
from pathlib import Path

import yaml

from evodevo.campaign import amend3
from evodevo.campaign.plan import CampaignPlan
from evodevo.experiments.benchmark import BenchmarkConfig
from evodevo.platform import files as platform_files

from . import a3_ledger, a3_units
from .a3_derive import DEFAULT_GRID, DEFAULT_LAB, I2, _run_configs, dump, plan_lock, rel
from .a3_io import ROOT, posix_key, sha256, write_json

FORMAT = "evodevo-a3-machine-decisions-v2"
SCREEN_FORMAT = "evodevo-a3-screen-decisions-v1"
MACHINES = ("acer", "msi", "lenovo", "lab", "lab2")
IMPORTED = a3_units.DOCS / "machines"
E_OVER_P = 2.3172
# The registered E1 (a2-production) CPU-time timeouts for the same task and
# budget (docs/campaign_prep/ext/final_estimate_a2.json, a2.timeout_s).
A2_TIMEOUT_KEYS = {("UpStepper-v0", "run"): "UpStepper-v0:s5-9", ("Walker-v0", "run"): "Walker-v0:s5-9",
                   ("UpStepper-v0", "reevaluation"): "reeval:UpStepper-v0:s0-9",
                   ("Walker-v0", "reevaluation"): "reeval:Walker-v0:s0-9",
                   ("UpStepper-v0", "robustness"): "robustness:UpStepper-v0",
                   ("Walker-v0", "robustness"): "robustness:Walker-v0"}
STAGE_PREFIX = {"reevaluation": "reeval", "robustness": "robustness"}
PROJECTION = {"rule": "p95_finish_before_cutoff", "source": "campaign.local.yaml throughput (S3)",
              "formula": "trainings * seconds_per_training / (workers * utilization) + half a training; "
                         "p95 = mean * (1 + max(10%, relative_error, 1.645*sd/mean))",
              "missing": "stop with a HIGH alert; never a silent skip"}


REHEARSAL = "REHEARSAL"
REHEARSAL_FORMAT = "evodevo-a3-rehearsal-v2"
REHEARSAL_COUNTS = ("ppo_timesteps", "eval_budget", "population_size", "offspring_size", "reeval_trainings",
                    "timeout_s")
SCREEN_OUTCOMES = ("pass", "floor", "ceiling")


class AllocError(ValueError):
    """A machine config that cannot be derived from the ledger and its inputs."""


def load_rehearsal(path) -> dict:
    """An F7 rehearsal spec: the machine's registered shape with tiny budgets.

    Keys (exactly): format, label, ppo_timesteps, eval_budget, population_size,
    offspring_size, reeval_trainings, timeout_s (CPU seconds for every training),
    cutoff (one ISO instant for every unit) and screen_outcomes ({task: pass |
    floor | ceiling}, the synthetic measurements a rehearsal screen judges)."""
    spec = json.loads(resolve_path(path).read_text(encoding="utf-8"))
    if spec.get("format") != REHEARSAL_FORMAT or spec.get("label") != REHEARSAL:
        raise AllocError(f"{path}: not a {REHEARSAL_FORMAT} spec labelled {REHEARSAL}")
    expected = {"format", "label", "cutoff", "screen_outcomes", *REHEARSAL_COUNTS}
    if set(spec) != expected:
        raise AllocError(f"{path}: rehearsal spec keys must be exactly {sorted(expected)}")
    amend3.parse_instant(spec["cutoff"])
    for key in REHEARSAL_COUNTS:
        if not isinstance(spec[key], int) or isinstance(spec[key], bool) or spec[key] < 1:
            raise AllocError(f"{path}: {key} must be a positive integer")
    if spec["eval_budget"] < spec["population_size"] or \
            (spec["eval_budget"] - spec["population_size"]) % spec["offspring_size"]:
        raise AllocError(f"{path}: eval_budget must be population_size plus whole offspring generations")
    outcomes = spec["screen_outcomes"]
    if not isinstance(outcomes, dict) or any(v not in SCREEN_OUTCOMES for v in outcomes.values()):
        raise AllocError(f"{path}: screen_outcomes must map tasks to one of {list(SCREEN_OUTCOMES)}")
    return spec


def rehearsal_dir(output_root) -> Path:
    from .a3_derive import rehearsal_output_dir
    return rehearsal_output_dir(output_root)


def rehearsal_input(path, what) -> Path:
    """A rehearsal's own ledger or imported-decisions directory: never the registered one, always under results/."""
    from .a3_derive import REHEARSAL_BASE
    resolved = resolve_path(path).resolve()
    if not resolved.is_relative_to(Path(REHEARSAL_BASE).resolve()):
        raise AllocError(f"a rehearsal {what} must be under {REHEARSAL_BASE}, not {resolved}")
    return resolved


# --- paths ---------------------------------------------------------------------------------------

def paths(machine, revision=1, output_root=ROOT, rehearsal=False):
    root = Path(output_root)
    suffix = "" if revision == 1 else f"_r{revision}"
    if rehearsal:
        return (root / f"campaign_a3_{machine}{suffix}_{REHEARSAL}.yaml",
                root / f"A3_{machine.upper()}{suffix.upper()}_{REHEARSAL}_DECISIONS.json")
    if name := a3_units.config_name(machine, revision):
        suffix = f"_{name}"  # Amendment 3.3: a registered name (campaign_a3_lab_wx.yaml) instead of _r<N>
    return (root / f"evodevo/experiments/configs/campaign_a3_{machine}{suffix}.yaml",
            root / f"docs/campaign_prep/a3/A3_{machine.upper()}{suffix.upper()}_DECISIONS.json")


def campaign_id(machine, revision, rehearsal=False):
    base = f"rehearsal-a3-{machine}" if rehearsal else f"a3-{machine}"
    if not rehearsal and (name := a3_units.config_name(machine, revision)):
        return f"{base}-{name}"  # Amendment 3.3 (a3-lab-wx, a3-lab2-post)
    return base if revision == 1 else f"{base}-r{revision}"


def existing_revisions(machine, output_root=ROOT, rehearsal=False):
    found = {}
    for revision in range(1, 100):
        _config, record = paths(machine, revision, output_root, rehearsal)
        if not record.is_file():
            break
        found[revision] = json.loads(record.read_text(encoding="utf-8"))
    return found


def imported_screen(screen_id, root=IMPORTED):
    """(path, record) of the imported FINAL decisions for ``screen_id``, from whichever machine ran it."""
    matches = sorted(Path(root).glob(f"*/{screen_id}.json"))
    if not matches:
        return None, None
    if len(matches) > 1:
        raise AllocError(f"{screen_id}: decisions imported from two machines: {[str(m) for m in matches]}")
    record = json.loads(matches[0].read_text(encoding="utf-8"))
    return matches[0], record


# --- helpers shared with the scheduler -----------------------------------------------------------

def seeds_text(seeds):
    seeds = sorted(seeds)
    if seeds == list(range(seeds[0], seeds[-1] + 1)):
        return f"s{seeds[0]}-{seeds[-1]}" if len(seeds) > 1 else f"s{seeds[0]}"
    return "s" + "_".join(str(s) for s in seeds)


def screen_timeout(decision: dict) -> float:
    """CPU-time timeout of a screened task's trainings: the derive formula
    4 * (mean + 1.645 sd) * E/P over the screen's own noise trainings at the chosen budget."""
    seconds = decision.get("training_seconds") or {}
    mean, sd = float(seconds.get("mean") or 0.0), float(seconds.get("sd") or 0.0)
    if mean <= 0:
        raise AllocError(f"{decision.get('task')}: screen decision has no training time for the timeout")
    return 4 * (mean + 1.645 * sd) * E_OVER_P


def selected_task(record: dict, slot_primary: str):
    """The task holding the slot after screening, or None when every candidate failed."""
    return (record.get("selected") or {}).get(slot_primary)


def _check_screen_record(record, path, allow_test, rehearsal=False):
    if record.get("format") != SCREEN_FORMAT or record.get("status") != "FINAL":
        raise AllocError(f"{path}: not FINAL screen decisions")
    if rehearsal:
        if record.get("label") != REHEARSAL:
            raise AllocError(f"{path}: a rehearsal derives only from REHEARSAL screen decisions "
                             f"(not {record.get('label')!r})")
        return
    if record.get("label") != "PRODUCTION" and not allow_test:
        raise AllocError(f"{path}: production screen decisions required (not {record.get('label')!r})")


def resolve_phase(pending: dict, record: dict, grid_path, cache, rehearsal=None) -> dict | None:
    """A pending E3 phase made concrete from its screen's decisions (None: slot not run).

    ``rehearsal`` (an F7 plan's ``design.rehearsal``): the decided task and K
    at the rehearsal's tiny PPO budget and timeout."""
    task = selected_task(record, pending["primary"])
    if task is None:
        return None
    decision = record["tasks"][task]
    if not decision.get("passed"):
        raise AllocError(f"{pending['screen']}: selected task {task} did not pass its gates")
    timesteps = int(decision["ppo_timesteps"]) if rehearsal is None else int(rehearsal["ppo_timesteps"])
    phase = {"id": pending["id"], "task": task, "arms": list(pending["arms"]), "seeds": list(pending["seeds"]),
             "eval_budget": int(pending["eval_budget"]), "ppo_timesteps": timesteps,
             "ppo_seeds": int(decision["ppo_seeds"]), "grid": int(pending["grid"]),
             "from_screen": pending["screen"], "slot": pending["slot"], "block": pending["block"]}
    phase["runs"] = _run_configs(phase, grid_path, cache, pending.get("population_size", 15),
                                 pending.get("offspring_size", 15))
    phase["timeout_s"] = screen_timeout(decision) if rehearsal is None else float(rehearsal["timeout_s"])
    return phase


def resolve(spec: dict, records: dict, grid_path=None) -> dict:
    """``spec`` (an amendment3 block) with every pending phase whose screen is in
    ``records`` ({screen id: decision record}) made concrete. A slot whose every
    candidate failed keeps its phases pending and lists them in ``unrunnable``."""
    design = json.loads(json.dumps(spec["design"]))
    grid_path = resolve_path(grid_path or design.get("grid_decisions") or DEFAULT_GRID)
    remaining = []
    for pending in design.get("pending_phases", []):
        record = records.get(pending["screen"])
        if record is None:
            remaining.append(pending)
            continue
        phase = resolve_phase(pending, record, grid_path, spec["cache_enabled"], design.get("rehearsal"))
        if phase is None:
            remaining.append({**pending, "unrunnable": "no candidate task passed screening"})
            continue
        design["phases"].append(phase)
    design["pending_phases"] = remaining
    design["phases"].sort(key=lambda p: design["sequence"].index(p["id"]))
    design["lock_hash"] = plan_lock(design["phases"])
    return {**spec, "design": design}


def resolve_capacity(spec: dict, evaluations: int, timeout_s: float) -> dict:
    """``spec`` with its "from capacity" phases made concrete (Amendment 3.2 d: the same count for every run)."""
    design = json.loads(json.dumps(spec["design"]))
    grid_path = resolve_path(design.get("grid_decisions") or DEFAULT_GRID)
    remaining = []
    for pending in design.get("pending_phases", []):
        if not pending.get("capacity"):
            remaining.append(pending)
            continue
        phase = {"id": pending["id"], "task": pending["primary"], "arms": list(pending["arms"]),
                 "seeds": list(pending["seeds"]), "eval_budget": int(evaluations),
                 "ppo_timesteps": int(pending["ppo_timesteps"]), "ppo_seeds": int(pending["ppo_seeds"]),
                 "grid": int(pending["grid"]), "from_screen": pending["screen"], "slot": pending["slot"],
                 "block": pending["block"]}
        phase["runs"] = _run_configs(phase, grid_path, spec["cache_enabled"])
        phase["timeout_s"] = float(timeout_s)
        design["phases"].append(phase)
    design["pending_phases"] = remaining
    design["phases"].sort(key=lambda p: design["sequence"].index(p["id"]))
    design["lock_hash"] = plan_lock(design["phases"])
    return {**spec, "design": design}


def superseded(campaign: str) -> str | None:
    """Amendment 3.2 (j): why this campaign's config may no longer be checked or launched, or None."""
    section = a3_units.amendment_3_2()
    return None if section is None else a3_units.change_3_2(section, "j")["campaigns"].get(campaign)


def recorded_decisions(screen_id: str) -> dict | None:
    """Amendment 3.2 (a): a recorded screen in the shape of its decision file, or None."""
    recorded = a3_units.recorded_screen(screen_id)
    return None if recorded is None else {"selected": recorded["selected"], "tasks": recorded["tasks"]}


def resolve_path(path):
    path = Path(path)
    return path if path.is_absolute() else ROOT / path


def units_collision_check(units: dict) -> dict:
    """Every run unit has its own run key, for every task an E3 slot can hold."""
    keys = {}
    for unit in units["units"]:
        if unit["kind"] != "run":
            continue
        for task in unit.get("candidates") or [unit["task"]]:
            key = f"{unit['arm']}/{task}/grid_{unit['grid']}/seed_{unit['seed']}"
            if key in keys and keys[key] != unit["id"]:
                raise AllocError(f"run-key collision: {key}: {keys[key]} / {unit['id']}")
            keys[key] = unit["id"]
    return {"passed": True, "run_keys": len(keys), "rule": "one run key per unit and candidate task"}


def plan_of(spec: dict) -> CampaignPlan:
    return amend3.build_plan(BenchmarkConfig(encoders=[], tasks=[], seeds=[], profile="campaign", amendment3=spec))


# --- derive ----------------------------------------------------------------------------------------

def _run_key_group(unit):
    return (unit["experiment"], unit["task"], unit["grid"], unit["block"], json.dumps(unit["evaluation_budget"]),
            json.dumps(unit["ppo"], sort_keys=True))



def _covered_units(ledger, records, through_revision):
    """Units already covered by a config from their current assignment."""
    covered = set()
    for record in records:
        for unit_id in record["units"]:
            if not any(record["ledger_revision"] < state["rev"] <= through_revision
                       and state["state"] == f"released:{record['machine']}"
                       for state in ledger["units"][unit_id]["history"]):
                covered.add(unit_id)
    return covered


def _post_run_stage(machine, key, unit, group, missing, source, records, catalog):
    """Amendment 3.3 (b): a stage whose champions come from the runs of an earlier revision's campaign (the
    registered source). Its sources name that campaign, its arms and seeds; its CPU-time limit is read from
    that campaign's manifest at launch (``timeout_s`` None here)."""
    owners = [r for r in records.values() if r["campaign_id"] == source["campaign_id"]]
    if len(owners) != 1:
        raise AllocError(f"{machine}: post-run source {source['campaign_id']} is not one earlier revision of "
                         f"{machine}")
    runs = {u for u in owners[0]["units"] if catalog[u]["kind"] == "run" and catalog[u]["task"] == unit["task"]}
    if set(missing) - runs:
        raise AllocError(f"{machine}: {sorted(set(missing) - runs)} are not runs of {source['campaign_id']}")
    wanted = {(u["arm"], u["seed"]) for u in group}
    if wanted != {(catalog[u]["arm"], catalog[u]["seed"]) for u in runs}:
        raise AllocError(f"{machine}: post-run units {sorted(wanted)} must cover exactly the {unit['task']} runs of "
                         f"{source['campaign_id']}")
    arms = list(dict.fromkeys(catalog[u]["arm"] for u in owners[0]["units"] if u in runs))
    seeds = sorted({seed for _arm, seed in wanted})
    grids = {catalog[u]["grid"] for u in runs}
    if len(grids) != 1:
        raise AllocError(f"{machine}: the runs of {source['campaign_id']} have more than one grid")
    # Separate lists, so that the rendered YAML has no anchors.
    source = {"campaign_id": source["campaign_id"], "campaign_root": source["campaign_root"], "task": unit["task"],
              "arms": list(arms), "seeds": list(seeds)}
    stage = {"id": key, "task": unit["task"], "n": unit["ppo"]["trainings"], "seed_base": unit["ppo"]["seed_base"],
             "budget": unit["ppo"]["timesteps"],
             "sources": [{"source_campaign": source["campaign_id"], "arms": list(arms), "seeds": list(seeds),
                          "grid": grids.pop()}], "timeout_s": None}
    if unit["kind"] != "reevaluation":
        stage["kind"] = STAGE_PREFIX[unit["kind"]]
    return stage, source


def resolve_post_run(spec: dict, timeouts: dict) -> dict:
    """``spec`` with the CPU-time limit of each post-run stage set ({stage id: seconds}, from the source campaign's
    manifest at launch: Amendment 3.3 b)."""
    design = json.loads(json.dumps(spec["design"]))
    for stage in design["stages"]:
        if any("source_campaign" in s for s in stage["sources"]):
            stage["timeout_s"] = float(timeouts[stage["id"]])
    return {**spec, "design": design}


def derive(machine, *, revision=1, ledger_revision=None, units_path=a3_units.UNITS_PATH,
           ledger_path=a3_ledger.LEDGER_PATH, grid=DEFAULT_GRID, lab_estimate=DEFAULT_LAB, bench=None,
           output_root=ROOT, imported_root=IMPORTED, commit=None, allow_test=False, rehearsal=None):
    if machine not in MACHINES:
        raise AllocError(f"unknown machine {machine!r}; derive builds {list(MACHINES)}")
    section = a3_units.amendment_3_2()
    if rehearsal is None and (reason := superseded(campaign_id(machine, revision))):
        raise AllocError(reason)
    # F7: a rehearsal spec (evodevo-a3-rehearsal-v2) gives the same shape with tiny budgets.
    rspec = load_rehearsal(rehearsal) if rehearsal is not None else None
    if rspec is not None:
        if resolve_path(ledger_path).resolve() != a3_ledger.LEDGER_PATH.resolve():
            ledger_path = rehearsal_input(ledger_path, "ledger")
        if Path(imported_root).resolve() != Path(IMPORTED).resolve():
            imported_root = rehearsal_input(imported_root, "imported-decisions directory")
    units_path, ledger_path = resolve_path(units_path), resolve_path(ledger_path)
    grid_path, estimate_path = resolve_path(grid), resolve_path(lab_estimate)
    units = a3_units.load(units_path)
    catalog = a3_units.by_id(units)
    ledger = a3_ledger.load(ledger_path, units)
    current = a3_ledger.revision(ledger)
    ledger_revision = current if ledger_revision is None else int(ledger_revision)
    if not 0 < ledger_revision <= current:
        raise AllocError(f"ledger revision {ledger_revision} does not exist (latest {current})")
    queue = a3_ledger.machine_queue(ledger, machine, ledger_revision)
    earlier, records = set(), {}
    if revision > 1:
        records = existing_revisions(machine, output_root, rspec is not None)
        for r in range(1, revision):
            if r not in records:
                raise AllocError(f"{machine} revision {revision} needs revision {r} first")
        earlier = _covered_units(ledger, (records[r] for r in range(1, revision)), ledger_revision)
    # Amendment 3.3 (b): a stand-alone post-run config re-trains the champions of an earlier revision's campaign.
    post_source = None if rspec is not None else a3_units.post_run_source_3_3(machine, revision)
    after = None if rspec is not None else a3_units.after_campaign_3_3(machine, revision)
    queue = [(u, s) for u, s in queue if u not in earlier]
    if not queue:
        raise AllocError(f"no units for {machine} at ledger revision {ledger_revision}"
                         + (f" beyond revision {revision - 1}" if revision > 1 else ""))
    estimate = json.loads(estimate_path.read_text(encoding="utf-8"))
    a2_timeouts = estimate["a2"]["timeout_s"]
    i2_text = I2.read_text(encoding="utf-8")
    cache = i2_text.startswith("STATUS: PASS") and "Cache equivalence" in i2_text
    sources = [units_path, a3_units.REGISTRATION, grid_path, estimate_path, I2,
               a3_units.DOCS / "AMENDMENT_3.md", a3_units.DOCS / "AMENDMENT_3_1.md",
               *([a3_units.DOCS / "AMENDMENT_3_2.md"] if section else []),
               *([a3_units.DOCS / "AMENDMENT_3_3.md"] if a3_units.amendment_3_3() else [])]
    applied = ["Units and order from A3_LEDGER.json at the recorded ledger revision (AMENDMENT_3_1 change 7)",
               "Cache enabled iff I2 equivalence passed", "Invalid below valid; incomplete runs excluded",
               "Population/offspring 15; max over K",
               *(["Tiers (AMENDMENT_3_2 c): core starts only with a p95 finish by 2026-12-25 18:00 IST, the extension "
                  "before 2026-12-29 18:00 IST, the hard stop for new trainings",
                  "Projected p95 finish from journal throughput, else bench x 1.45 (AMENDMENT_3_2 g)"] if section else
                 ["Cutoffs: E4 2026-12-19 18:00 IST, everything else 2026-12-18 18:00 IST (AMENDMENT_3_1 change 3)",
                  "Block start: projected p95 finish (measured throughput from campaign.local.yaml) before the "
                  "unit's cutoff; block 2 of a task only after its block 1 (AMENDMENT_3_1 change 2)"]),
               "Timeouts are CPU time (AMENDMENT_3_1 change 6): E2 uses the registered E1 timeout of the same "
               "task and budget" + (", measured on lab (AMENDMENT_3_2 g)" if section else
                                    "; screened tasks 4*(mean+1.645 sd)*E/P of the screen's noise trainings")]
    phases, stages, screens, pending, sequence = [], [], [], [], []
    unit_map, cutoffs, imported, dependencies = {}, {}, {}, {}
    start_by, tiers, recorded = {}, {}, {}
    screens_here = {u for u, _ in queue if catalog[u]["kind"] == "screen"}
    phase_of_run, design_post_run = {}, {}
    b18_record = None
    rehearsal_block = None if rspec is None else {
        k: rspec[k] for k in (*REHEARSAL_COUNTS, "screen_outcomes")}

    def deadlines(key, unit):
        cutoffs[key] = unit["cutoff"] if rspec is None else rspec["cutoff"]
        if "tier" in unit:
            tiers[key] = unit["tier"]
            start_by[key] = unit["start_if_p95_finish_by"] if rspec is None else rspec["cutoff"]

    def unique(key):
        base, n = key, 2
        while key in sequence:
            key, n = f"{base}#{n}", n + 1
        return key

    index = 0
    while index < len(queue):
        unit = catalog[queue[index][0]]
        if unit["kind"] == "screen":
            label = unit["id"][2:]
            screens.append({"id": unit["id"], "slot": unit["slot"], "label": label, "primary": unit["task"],
                            "fallback": unit["fallback"], "grid": unit["grid"]})
            sequence.append(unit["id"])
            cutoffs[unit["id"]] = unit["cutoff"] if rspec is None else rspec["cutoff"]
            unit_map[unit["id"]] = {"key": unit["id"], "kind": "screen"}
            index += 1
            continue
        group = [unit]
        while index + len(group) < len(queue):
            following = catalog[queue[index + len(group)][0]]
            if following["kind"] != unit["kind"] or following.get("tier") != unit.get("tier") or (
                    unit["kind"] == "run" and _run_key_group(following) != _run_key_group(unit)) or (
                    unit["kind"] in a3_units.CHAMPION_KINDS
                    and (following["task"], following["ppo"]) != (unit["task"], unit["ppo"])):
                break
            group.append(following)
        index += len(group)
        seeds = sorted({u["seed"] for u in group})
        arms = list(dict.fromkeys(u["arm"] for u in group))
        if unit["kind"] in a3_units.CHAMPION_KINDS:
            missing = [u["requires"][0] for u in group if u["requires"][0] not in phase_of_run]
            if missing and post_source is not None:
                key = unique(f"{STAGE_PREFIX[unit['kind']]}:{unit['task']}:g{unit['grid']}:{seeds_text(seeds)}")
                stage, source = _post_run_stage(machine, key, unit, group, missing, post_source, records, catalog)
                if design_post_run.setdefault("source", source) != source:
                    raise AllocError(f"{machine}: post-run stages of one config must share one source campaign")
                stages.append(stage)
                sequence.append(key)
                deadlines(key, unit)
                for u in group:
                    unit_map[u["id"]] = {"key": key, "kind": u["kind"], "arm": u["arm"], "seed": u["seed"]}
                continue
            if missing:
                raise AllocError(f"{machine}: re-evaluation needs its run units in the same config: {missing}")
            key = unique(f"{STAGE_PREFIX[unit['kind']]}:{unit['task']}:g{unit['grid']}:{seeds_text(seeds)}")
            source_phases = list(dict.fromkeys(phase_of_run[u["requires"][0]] for u in group))
            # A stage re-evaluates every champion of its source phases.
            covered = {(r["arm"], r["seed"]) for p in phases if p["id"] in source_phases for r in p["runs"]}
            wanted = {(u["arm"], u["seed"]) for u in group}
            if covered != wanted:
                raise AllocError(f"{machine}: re-evaluation units {sorted(wanted)} must cover exactly the runs "
                                 f"of their phases {source_phases}")
            timeout = a2_timeouts[A2_TIMEOUT_KEYS[(unit["task"], unit["kind"])]]
            stage = {"id": key, "task": unit["task"], "n": unit["ppo"]["trainings"],
                     "seed_base": unit["ppo"]["seed_base"], "budget": unit["ppo"]["timesteps"],
                     "sources": [{"phase": p} for p in source_phases], "timeout_s": timeout}
            if unit["kind"] != "reevaluation":
                stage["kind"] = STAGE_PREFIX[unit["kind"]]
            if rspec is not None:
                stage.update(n=rspec["reeval_trainings"], budget=rspec["ppo_timesteps"],
                             timeout_s=float(rspec["timeout_s"]))
            stages.append(stage)
            sequence.append(key)
            deadlines(key, unit)
            for u in group:
                unit_map[u["id"]] = {"key": key, "kind": u["kind"], "arm": u["arm"], "seed": u["seed"]}
            continue
        if unit["experiment"] == "E3":
            label = unit["id"].split("-")[1]
            screen_id = unit["requires"][0]
            key = unique(f"{label}:g{unit['grid']}:{seeds_text(seeds)}")
            template = {"id": key, "slot": unit["slot"], "label": label, "screen": screen_id,
                        "primary": unit["candidates"][0], "fallback": unit["candidates"][1],
                        "arms": arms, "seeds": seeds, "eval_budget": unit["evaluation_budget"],
                        "grid": unit["grid"], "block": unit["block"]}
            if rspec is not None:
                template.update(eval_budget=rspec["eval_budget"], population_size=rspec["population_size"],
                                offspring_size=rspec["offspring_size"])
            if len(group) != len(arms) * len(seeds):
                raise AllocError(f"{machine}: {key} must hold every arm for each of its seeds")
            decided = recorded_decisions(screen_id)
            if decided is not None:
                # Amendment 3.2 (a, d): task, budget and K as recorded; evaluations and CPU-time limit from capacity.
                task = selected_task(decided, template["primary"])
                if task is None:
                    raise AllocError(f"{machine}: no task passed {screen_id}, so {unit['id']} cannot run: mark its "
                                     "slot's units not_run (amend3 ledger mark --state not_run)")
                recorded[screen_id] = task
                if rspec is not None:
                    phase = {"id": key, "task": task, "arms": arms, "seeds": seeds,
                             "eval_budget": rspec["eval_budget"], "ppo_timesteps": rspec["ppo_timesteps"],
                             "ppo_seeds": decided["tasks"][task]["ppo_seeds"], "grid": unit["grid"],
                             "from_screen": screen_id, "slot": unit["slot"], "block": unit["block"]}
                    phase["runs"] = _run_configs(phase, grid_path, cache, rspec["population_size"],
                                                 rspec["offspring_size"])
                    phase["timeout_s"] = float(rspec["timeout_s"])
                    phases.append(phase)
                else:
                    pending.append({**template, "primary": task, "capacity": True,
                                    "ppo_timesteps": unit["ppo"]["timesteps"], "ppo_seeds": unit["ppo"]["K"]})
            elif screen_id in screens_here:
                if screen_id not in sequence:
                    raise AllocError(f"{machine}: {unit['id']} comes before its screen {screen_id} in the queue")
                pending.append(template)
            else:
                path, record = imported_screen(screen_id, imported_root)
                if record is None:
                    raise AllocError(f"{machine}: {screen_id} decisions are not imported "
                                     "(amend3 import-decisions on the Mac first)")
                _check_screen_record(record, path, allow_test, rspec is not None)
                imported[screen_id] = rel(path)
                sources.append(path)
                phase = resolve_phase(template, record, grid_path, cache, rehearsal_block)
                if phase is None:
                    raise AllocError(f"{machine}: no task passed {screen_id}, so {unit['id']} cannot run: mark its "
                                     "slot's units not_run (amend3 ledger mark --state not_run)")
                phases.append(phase)
            # Block 2 starts only after the same slot's block 1 (on this machine).
            if unit["block"] == "block_2":
                first = next((item["id"] for item in phases + pending
                              if item.get("slot") == unit["slot"] and item.get("block") == "block_1"), None)
                if first is not None:
                    dependencies[key] = [first]
        else:
            if len(arms) != 1 and len(group) != len(arms) * len(seeds):
                raise AllocError(f"{machine}: phase must hold every arm for each of its seeds")
            budget = unit["evaluation_budget"]
            if rspec is not None:
                # F7 rehearsal: E4 takes the rehearsal budget; B18 needs no benchmark.
                budget, timeout = rspec["eval_budget"], float(rspec["timeout_s"])
            elif unit["experiment"] == "E4":
                if bench is None:
                    raise AllocError("E4 needs the B18 benchmark (--bench); its source machine is open "
                                     "(F1 open question 1)")
                bench_path = resolve_path(bench)
                b18_record = json.loads(bench_path.read_text(encoding="utf-8"))
                if b18_record.get("label") != "PRODUCTION" and not allow_test:
                    raise AllocError(f"{bench}: production benchmark required")
                from .a3_measure import b18
                cells = b18_record["cells"]
                budget = b18(cells["Walker-v0|7"]["measured_seconds_mean"] /
                             cells["Walker-v0|5"]["measured_seconds_mean"])["eval_budget"]
                cell = cells["Walker-v0|7"]
                timeout = 4 * (cell["protocol_seconds_mean"] + 1.645 * cell.get("protocol_seconds_sd", 0.0)) * E_OVER_P
                sources.append(bench_path)
                applied.append("E4: B18 evaluations from the benchmark; seeds 0-2 as one block whose start gate "
                               "is the block start rule at the E4 cutoff")
            else:
                timeout = a2_timeouts[A2_TIMEOUT_KEYS[(unit["task"], "run")]]
            key = unique(f"{unit['task']}:g{unit['grid']}:{seeds_text(seeds)}")
            phase = {"id": key, "task": unit["task"], "arms": arms, "seeds": seeds, "eval_budget": int(budget),
                     "ppo_timesteps": unit["ppo"]["timesteps"], "ppo_seeds": unit["ppo"]["K"], "grid": unit["grid"]}
            if rspec is not None:
                phase["ppo_timesteps"] = rspec["ppo_timesteps"]
                phase["runs"] = _run_configs(phase, grid_path, cache, rspec["population_size"],
                                             rspec["offspring_size"])
            else:
                phase["runs"] = _run_configs(phase, grid_path, cache)
            phase["timeout_s"] = timeout
            phases.append(phase)
        sequence.append(key)
        deadlines(key, unit)
        for u in group:
            unit_map[u["id"]] = {"key": key, "kind": "run", "arm": u["arm"], "seed": u["seed"]}
            phase_of_run[u["id"]] = key
    lock = plan_lock(phases)
    stop = max(cutoffs.values(), key=lambda text: amend3.parse_instant(text))
    design = {"format_version": 2, "machine": machine, "campaign_id": campaign_id(machine, revision, rspec is not None),
              "revision": revision, "workers": None, "plan_start": None,
              "phases": phases, "stages": stages, "screens": screens, "pending_phases": pending,
              "sequence": sequence, "stage_conditions": {}, "block_p95_h": {}, "phase_dependencies": dependencies,
              "unit_cutoffs": cutoffs, "units": unit_map, "projection": PROJECTION,
              "grid_decisions": rel(grid_path), "lock_hash": lock, "ranking": "invalid_below_valid"}
    if tiers:
        design.update(unit_tiers=tiers, unit_start_by=start_by)
    exploratory = [k for k in sequence if any(catalog[u].get("label") == "EXPLORATORY"
                                              for u, e in unit_map.items() if e["key"] == k)]
    if exploratory:
        design["exploratory"] = exploratory
    if section and machine in a3_units.LAUNCH_PROFILES:
        design["launch_profile"] = a3_units.LAUNCH_PROFILES[machine]
    if any(p.get("capacity") for p in pending):
        rule = a3_units.change_3_2(section, "d")
        design["capacity"] = {"rule": rule["rule"], "maximum": rule["maximum"], "step": rule["step"],
                              "floor": rule["floor"], "finish_by": a3_units.change_3_2(section, "c")["core_p95_finish_by"],
                              "phases": [p["id"] for p in pending if p.get("capacity")]}
        applied.append("E3 evaluations per run and CPU-time limit: from capacity (amend3 capacity, AMENDMENT_3_2 d, g), "
                       "locked in the run state before launch")
    if rehearsal_block is not None:
        design["rehearsal"] = rehearsal_block
    if design_post_run:
        source = design_post_run["source"]
        design["post_run_source"] = source
        applied.append(f"Post-run campaign (AMENDMENT_3_3 b, EXPLORATORY): the champions of {source['campaign_id']}'s "
                       f"{source['task']} runs ({', '.join(source['arms'])}; seeds {seeds_text(source['seeds'])}), "
                       "re-trained with a2-production's stage rules; launch refused unless that campaign is complete "
                       "with 0 infra failures and the p95 finish (measured throughput) is in time; champions locked "
                       "once in champions.lock.json (hashes, never fitness); CPU-time limits = the source run "
                       "phase's limit x the budget multiple, read at launch")
    if after is not None:
        design["after_campaign"] = after
        applied.append(f"Launch only after campaign {after['campaign_id']} is complete (AMENDMENT_3_3 a)")
    spec = {"cache_enabled": cache, "stop_dispatch_at": stop, "block_start_rule": "p95_finish_before_stop",
            "design": design}
    sources += [ROOT / p for p in ("evodevo/experiments/benchmark.py", "evodevo/experiments/grid_settings.py",
                                    "evodevo/experiments/configs/benchmark.yaml",
                                    "evodevo/experiments/configs/shared/base.yaml",
                                    "results/mutation/mutation_calibration_raw.json")]
    sources += [ROOT / f"evodevo/experiments/configs/{a}/walker.yaml" for a in ("direct", "nca", "rule_based")]
    sources += list((ROOT / "evodevo").rglob("*.py"))
    sources += [p for p in (ROOT / "scripts/campaign").iterdir() if p.suffix in {".py", ".sh"}]
    test_input = any(json.loads(Path(resolve_path(p)).read_text(encoding="utf-8")).get("label") != "PRODUCTION"
                     for p in imported.values()) or (b18_record is not None and b18_record.get("label") != "PRODUCTION")
    label = "TEST" if test_input else "PRODUCTION"
    if rspec is not None:
        label = REHEARSAL
        sources.append(resolve_path(rehearsal))
        applied.append(f"{REHEARSAL}: the {machine} shape with tiny budgets ({rspec['ppo_timesteps']} PPO steps, "
                       f"{rspec['eval_budget']} evaluations, population {rspec['population_size']}, offspring "
                       f"{rspec['offspring_size']}, {rspec['reeval_trainings']} re-evaluation trainings, "
                       f"{rspec['timeout_s']} s CPU timeouts) and one cutoff {rspec['cutoff']}; screens judge "
                       "synthetic measurements with the registered rules; not a registered plan")
    if screens:
        applied.append("Screens " + ", ".join(s["id"] for s in screens) + ": decisions applied by the registered "
                       "rules after the screen, locked in the run state, then fixed for every machine")
    if recorded:
        applied.append("Screens as recorded in the registration (AMENDMENT_3_2 a): "
                       + ", ".join(f"{k}: {v}" for k, v in sorted(recorded.items())))
    if imported:
        applied.append("Imported screen decisions: " + ", ".join(f"{k} ({v})" for k, v in sorted(imported.items())))
    record = {"format": FORMAT, "status": "FINAL", "label": label, "machine": machine,
              "machine_os": a3_units.MACHINES[machine]["os"],
              "campaign_id": campaign_id(machine, revision, rspec is not None),
              "revision": revision, "ledger_revision": ledger_revision,
              "units": [u for u, _ in queue], "queue": [[u, s] for u, s in queue],
              "commit": commit or subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
              "inputs": {rel(p): sha256(p) for p in sorted(set(map(Path, sources)), key=posix_key)},
              "arguments": {"machine": machine, "revision": revision, "ledger_revision": ledger_revision,
                            "units_path": rel(units_path), "ledger_path": rel(ledger_path), "grid": rel(grid_path),
                            "lab_estimate": rel(estimate_path),
                            "bench": rel(resolve_path(bench)) if bench is not None else None,
                            **({"rehearsal": rel(resolve_path(rehearsal)), "imported_root": rel(Path(imported_root)),
                                "output_root": rel(Path(output_root))} if rspec is not None else {})},
              "imported_decisions": imported, "rules_applied": applied, "lock_hash": lock,
              "lock_hash_note": "over resolved phases only; pending phases are locked after their screen",
              "collision_check": units_collision_check(units), "campaign_spec": spec}
    record["plan_hash"] = plan_of(spec).config_hash
    return record


def _screen_slot_template(record):
    """RA-1: a plan whose only units are screens (its blocks run elsewhere or are unassigned) has no
    phase to take the YAML's shared encoder factors from; take them from the first screen's slot,
    as a pending block 1 of that slot would. Only the YAML header uses this: encoders and seeds stay
    empty and the plan (amendment3 block) is unchanged."""
    screen = record["campaign_spec"]["design"]["screens"][0]
    units = a3_units.load(resolve_path(record["arguments"]["units_path"]))
    group = [u for u in units["units"] if u["kind"] == "run" and u["experiment"] == "E3"
             and u.get("slot") == screen["slot"] and u["block"] == "block_1"]
    if not group:
        raise AllocError(f"{screen['id']}: no block 1 units of slot {screen['slot']} in the unit catalog")
    return {"primary": screen["primary"], "arms": list(dict.fromkeys(u["arm"] for u in group)),
            "seeds": sorted({u["seed"] for u in group}), "eval_budget": group[0]["evaluation_budget"],
            "grid": screen["grid"]}


def render_yaml(record, record_path):
    design = record["campaign_spec"]["design"]
    arms = list(dict.fromkeys([a for p in design["phases"] for a in p["arms"]] +
                              [a for p in design["pending_phases"] for a in p["arms"]]))
    tasks = list(dict.fromkeys([p["task"] for p in design["phases"]] + [s["primary"] for s in design["screens"]] +
                               [p["primary"] for p in design["pending_phases"]] + [s["task"] for s in design["stages"]]))
    seeds = sorted({s for p in design["phases"] + design["pending_phases"] for s in p["seeds"]})
    post_run = design.get("post_run_source")
    if design["phases"]:
        kwargs = design["phases"][0]["runs"][0]["config"]["campaign_encoder_kwargs"]
    elif post_run:
        # Amendment 3.3 (b): no phase of its own; the header's arms, seeds and encoder factors are the source runs'.
        arms, seeds = list(post_run["arms"]), list(post_run["seeds"])
        grid = next(src["grid"] for s in design["stages"] for src in s["sources"])
        template = {"task": post_run["task"], "arms": arms, "seeds": [seeds[0]], "grid": grid, "ppo_timesteps": 1_000_000,
                    "ppo_seeds": 1, "eval_budget": a3_units.change_3_2(a3_units.amendment_3_2(), "d")["maximum"]}
        kwargs = _run_configs(template, resolve_path(design["grid_decisions"]),
                              record["campaign_spec"]["cache_enabled"])[0]["config"]["campaign_encoder_kwargs"]
    else:
        first = design["pending_phases"][0] if design["pending_phases"] else _screen_slot_template(record)
        template = dict(first, task=first["primary"], ppo_timesteps=1_000_000, ppo_seeds=1, seeds=[first["seeds"][0]])
        if first["eval_budget"] == a3_units.FROM_CAPACITY:
            template["eval_budget"] = design["capacity"]["maximum"]  # only the encoder factors are read from it
        kwargs = _run_configs(template, resolve_path(design["grid_decisions"]),
                              record["campaign_spec"]["cache_enabled"])[0]["config"]["campaign_encoder_kwargs"]
    payload = {"profile": "campaign", "encoders": arms, "tasks": tasks, "seeds": seeds,
               "factors": {"dev_steps": kwargs["dev_steps"], "init_condition": kwargs["init_condition"]},
               "decisions_path": rel(record_path), "estimate_path": rel(record_path),
               "amendment3": record["campaign_spec"]}
    return "# GENERATED by amend3 derive (F6, from A3_LEDGER.json); do not edit by hand.\n" + \
        yaml.safe_dump(payload, sort_keys=True)


def render_md(record):
    design = record["campaign_spec"]["design"]
    lines = [f"# Amendment 3 {record['machine']} decisions (revision {record['revision']})", "",
             "GENERATED by amend3 derive from A3_LEDGER.json; do not edit by hand.", "",
             f"Campaign `{record['campaign_id']}`; ledger revision {record['ledger_revision']}; "
             f"OS {record['machine_os']}; workers from the launcher.", "",
             f"Label: {record['label']}; commit: `{record['commit']}`; lock hash (resolved phases): "
             f"`{record['lock_hash']}`; plan hash `{record['plan_hash']}`.", "",
             "| # | Unit | Kind | Task | Seeds | Evaluations | PPO steps | K | Cutoff |", "|---|---|---|---|---|---|---|---|---|"]
    by_key = {p["id"]: p for p in design["phases"]}
    pending = {p["id"]: p for p in design["pending_phases"]}
    stages = {s["id"]: s for s in design["stages"]}
    screens = {s["id"]: s for s in design["screens"]}
    tiers = design.get("unit_tiers") or {}
    for number, key in enumerate(design["sequence"], 1):
        cutoff = design["unit_cutoffs"][key]
        if key in tiers:
            cutoff = f"{tiers[key]}: p95 by {design['unit_start_by'][key]}; hard stop {cutoff}"
        if key in screens:
            s = screens[key]
            lines.append(f"| {number} | {key} | screen | {s['primary']} (fallback {s['fallback']}) | - | - | D6 | D16 | {cutoff} |")
        elif key in pending and pending[key].get("capacity"):
            p = pending[key]
            lines.append(f"| {number} | {key} | phase ({p['screen']}, recorded) | {p['primary']} | {p['seeds']} | "
                         f"{p['eval_budget']} | {p['ppo_timesteps']:,} | {p['ppo_seeds']} | {cutoff} |")
        elif key in pending:
            p = pending[key]
            lines.append(f"| {number} | {key} | phase (from {p['screen']}) | {p['primary']} or {p['fallback']} | "
                         f"{p['seeds']} | {p['eval_budget']} | from screen | from screen | {cutoff} |")
        elif key in by_key:
            p = by_key[key]
            lines.append(f"| {number} | {key} | phase | {p['task']} | {p['seeds']} | {p['eval_budget']} | "
                         f"{p['ppo_timesteps']:,} | {p['ppo_seeds']} | {cutoff} |")
        else:
            s = stages[key]
            kind = "robustness" if s.get("kind") == "robustness" else "re-evaluation"
            kind += " (EXPLORATORY)" if key in design.get("exploratory", ()) else ""
            lines.append(f"| {number} | {key} | {kind} | {s['task']} | {s['n']}/champion | - | "
                         f"{s['budget']:,} | - | {cutoff} |")
    lines += ["", "Units: " + ", ".join(record["units"]), "", "Rules:", ""] + [f"- {r}" for r in record["rules_applied"]]
    lines += ["", "Input sha256:", ""] + [f"- `{p}`: `{s}`" for p, s in record["inputs"].items()]
    return "\n".join(lines) + "\n"


def write(machine, *, revision=None, output_root=ROOT, **kwargs):
    """Derive and write a machine's config. Without ``revision``: the first
    config, or a new revision when units were added since the last one, or an
    identical rewrite of the last one. With ``rehearsal`` (F7) the plan goes
    under ``output_root``, which must be inside results/."""
    rehearsal = kwargs.get("rehearsal") is not None
    if rehearsal:
        output_root = rehearsal_dir(output_root)
    existing = existing_revisions(machine, output_root, rehearsal)
    if revision is None:
        units_path = resolve_path(kwargs.get("units_path", a3_units.UNITS_PATH))
        ledger_path = resolve_path(kwargs.get("ledger_path", a3_ledger.LEDGER_PATH))
        units = a3_units.load(units_path)
        ledger = a3_ledger.load(ledger_path, units)
        covered = _covered_units(ledger, existing.values(), a3_ledger.revision(ledger))
        new = [u for u, _ in a3_ledger.machine_queue(ledger, machine) if u not in covered]
        if new or not existing:
            revision = max(existing, default=0) + 1
        else:
            revision = max(existing)
            kwargs.setdefault("ledger_revision", existing[revision]["ledger_revision"])
    elif revision in existing:
        pinned = existing[revision]["ledger_revision"]
        wanted = kwargs.get("ledger_revision")
        if wanted is not None and int(wanted) != pinned:
            # F10: re-derive an existing revision at a later ledger revision. Only a pure reorder of the same
            # units is allowed (a machine that has not started yet gets its queue order fixed); any unit added
            # or removed needs a new revision, so configs already handed out stay valid.
            fresh = derive(machine, revision=revision, output_root=output_root, **kwargs)
            if set(fresh["units"]) != set(existing[revision]["units"]):
                raise AllocError(f"{machine} revision {revision}: ledger revision {wanted} changes its units "
                                 f"(not only their order); derive a new revision instead")
        kwargs.setdefault("ledger_revision", pinned)
    record = derive(machine, revision=revision, output_root=output_root, **kwargs)
    config_path, record_path = paths(machine, revision, output_root, rehearsal)
    write_json(record_path, record)
    config_path.parent.mkdir(parents=True, exist_ok=True)
    platform_files.atomic_write_text(config_path, render_yaml(record, record_path))
    platform_files.atomic_write_text(record_path.with_suffix(".md"), render_md(record))
    return record


def _arguments(record, **overrides):
    args = dict(record["arguments"])
    args.pop("machine")
    for key in ("imported_root", "output_root"):  # F7 rehearsal records only
        if key in args:
            args[key] = resolve_path(args[key])
    args.update(overrides)
    return args


def _release_replay(record):
    """Identify the four frozen records by their full canonical content."""
    policy = json.loads(Path(__file__).with_name("a3_release_replay.json").read_text(encoding="utf-8"))
    digest = hashlib.sha256(dump(record).encode("utf-8")).hexdigest()
    return policy if policy["records"].get(record.get("campaign_id")) == digest else None


def _registered_input(name, actual, replay):
    change = replay["replacements"].get(name) if replay else None
    return change["registered"] if change and actual == change["release"] else actual


def _rederive_record(machine, record, arguments, allow_test, replay):
    fresh = derive(machine, **arguments, commit=record["commit"], allow_test=allow_test)
    if replay:
        # R1 added post-processing sources to the old recursive inventory. The
        # checker can project the reviewed release additions out of a replay.
        # Missing registered files and any other new or changed files still differ.
        fresh["inputs"] = {
            name: _registered_input(name, digest, replay)
            for name, digest in fresh["inputs"].items()
            if name in record["inputs"] or replay["additions"].get(name) != digest
        }
    return fresh


def verify_record(benchmark, record, path, allow_test=False, imported_root=IMPORTED):
    """Launch-time check (plan.verify_decision_record): the YAML is the record's
    spec, every input is unchanged, and a fresh derivation gives the record."""
    if reason := superseded(record.get("campaign_id")):
        raise AllocError(reason)
    if record.get("status") != "FINAL" or (record.get("label") != "PRODUCTION" and not allow_test):
        raise AllocError("A3 plan requires FINAL production decisions")
    if benchmark.amendment3 != record["campaign_spec"]:
        raise AllocError("A3 YAML differs from generated decision record")
    replay = _release_replay(record)
    for p, digest in record["inputs"].items():
        source = resolve_path(p)
        if not source.is_file() or _registered_input(p, sha256(source), replay) != digest:
            raise AllocError(f"A3 input changed: {p}")
    arguments = _arguments(record)
    arguments.setdefault("imported_root", imported_root)
    fresh = _rederive_record(record["machine"], record, arguments, allow_test, replay)
    if fresh != record:
        raise AllocError(f"{path}: A3 decision record differs from canonical derivation")


def check(machine, *, revision=None, output_root=ROOT, allow_test=False, imported_root=IMPORTED, rehearsal=False,
          **paths_kwargs):
    """Byte-for-byte check of every revision (or one) of a machine's config
    (``rehearsal``: the F7 REHEARSAL plans under ``output_root``)."""
    problems = []
    paths_kwargs.pop("commit", None)  # a check always re-derives with the recorded commit
    existing = existing_revisions(machine, output_root, rehearsal)
    if not existing:
        return [f"{machine}: no derived config at {paths(machine, 1, output_root, rehearsal)[1]}"]
    for r, record in existing.items():
        if revision is not None and r != revision:
            continue
        config_path, record_path = paths(machine, r, output_root, rehearsal)
        if reason := superseded(record.get("campaign_id")):
            problems.append(f"refused: {reason}")
            continue
        if rehearsal != (record.get("label") == REHEARSAL):
            problems.append(f"{record_path}: label {record.get('label')!r} in a "
                            f"{'rehearsal' if rehearsal else 'registered'} location")
            continue
        try:
            if record.get("format") != FORMAT:
                raise AllocError(f"{record_path}: not a {FORMAT} record")
            arguments = _arguments(record, **paths_kwargs)
            arguments.setdefault("imported_root", imported_root)
            arguments.setdefault("output_root", output_root)
            fresh = _rederive_record(machine, record, arguments, allow_test or rehearsal, _release_replay(record))
            expected = {record_path: dump(fresh), record_path.with_suffix(".md"): render_md(fresh),
                        config_path: render_yaml(fresh, record_path)}
            problems += [f"{p}: differs byte-for-byte from derivation (hand edit?)"
                         for p, text in expected.items() if not p.is_file() or p.read_text(encoding="utf-8") != text]
            plan = plan_of(fresh["campaign_spec"])
            if plan.config_hash != fresh["plan_hash"]:
                problems.append(f"{record_path}: A3 plan hash differs")
            if benchmark_hash(config_path) != fresh["plan_hash"]:
                problems.append(f"{config_path}: the YAML does not build the recorded plan")
        except (OSError, ValueError, KeyError, TypeError) as exc:
            problems.append(f"A3 check failed for {machine} revision {r}: {exc}")
    return problems


def benchmark_hash(config_path) -> str:
    return plan_of(BenchmarkConfig.from_yaml(str(config_path)).amendment3).config_hash
