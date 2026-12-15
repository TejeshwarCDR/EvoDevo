"""The Amendment 3.1 ledger (change 7): where each unit runs, and every move.

``docs/campaign_prep/a3/A3_LEDGER.json`` holds, for each unit of
``A3_UNITS.json``, its state and the history of its states:

- ``planned``        not given to a machine;
- ``assigned:X``     X will run it;
- ``running:X``      X has started it;
- ``released:X``     X drained it (``amend3 release``) and gives it up;
- ``done:X``         X finished it;
- ``not_run``        it will not run (Amendment 3.2 a: its slot has no task);
- ``withdrawn``      its experiment was withdrawn (Amendment 3.2 e).

Every change is one ledger revision. A history entry carries the revision,
the date (IST), the new state, the unit's position in the machine's queue
(``order``), the command and the reason. History is append-only, so the
state at any earlier revision can be replayed; a machine config records the
revision it was derived from, and later moves never invalidate it.

Only the Mac changes the ledger. On any other machine the commands that write
it refuse unless ``--force-local`` is given (``require_mac``).
"""
from __future__ import annotations

import copy
import datetime as dt
import json
import platform
from pathlib import Path

from . import a3_units
from .a3_io import write_json

FORMAT = "evodevo-a3-ledger-v1"
LEDGER_PATH = a3_units.DOCS / "A3_LEDGER.json"
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
STATES = ("planned", "assigned", "running", "released", "done", "not_run", "withdrawn")
NO_MACHINE = ("planned", "not_run", "withdrawn")
# (from kind, to kind) -> allowed. A NO_MACHINE state names no machine; every other state names one.
TRANSITIONS = {
    ("planned", "assigned"),
    ("assigned", "assigned"),     # reassign before it started
    ("released", "assigned"),     # reassign after a release
    ("assigned", "running"),
    ("running", "done"),
    ("assigned", "done"),
    ("assigned", "released"),
    ("running", "released"),
    *((before, after) for before in ("planned", "assigned", "released") for after in ("not_run", "withdrawn")),
}

class LedgerError(ValueError):
    """A ledger command that would break a rule, or a ledger that is not valid."""


def initial_allocation(units: dict) -> dict:
    """{machine: [unit id, ...]} in queue order (AMENDMENT_3_1 section 4)."""
    ids = set(a3_units.by_id(units))

    def runs(task, seeds):
        return [f"U-{task}-direct_v-s{s}" for s in seeds]

    def reevals(task, seeds):
        return [f"R-{task}-direct_v-s{s}" for s in seeds]

    def block(label, number):
        return [u["id"] for u in units["units"] if u["kind"] == "run" and u["experiment"] == "E3"
                and u["id"].startswith(f"U-{label}-") and u["block"] == f"block_{number}"]

    allocation = {
        "acer": runs("UpStepper", range(4)) + reevals("UpStepper", range(4)),
        "msi": ["S-Pusher"] + runs("Walker", range(5)) + runs("UpStepper", [9]) + reevals("UpStepper", [9]),
        "lenovo": ["S-Carrier"] + block("Carrier", 1) + block("Carrier", 2),
        "lab": (runs("UpStepper", range(4, 9)) + reevals("UpStepper", range(4, 9)) + block("Pusher", 1)
                + block("Pusher", 2) + [u["id"] for u in units["units"] if u["experiment"] == "E4"]),
    }
    listed = [unit for queue in allocation.values() for unit in queue]
    if len(set(listed)) != len(listed) or not set(listed) <= ids:
        raise LedgerError("initial allocation lists a unit twice or a unit that does not exist")
    return allocation


def parse_state(state: str) -> tuple:
    kind, _, machine = state.partition(":")
    if kind not in STATES or (kind in NO_MACHINE) != (machine == ""):
        raise LedgerError(f"invalid ledger state {state!r}")
    if machine and machine not in a3_units.MACHINES:
        raise LedgerError(f"unknown machine {machine!r} in state {state!r}")
    return kind, machine or None


def now_ist() -> str:
    return dt.datetime.now(IST).replace(microsecond=0).isoformat()


def require_mac(force_local: bool = False, local_config=None) -> None:
    """Only the Mac changes the ledger (``--force-local`` overrides, and is recorded)."""
    if force_local:
        return
    machine_id = None
    try:
        from evodevo.campaign import localcfg
        machine_id = localcfg.read_raw(local_config).get("machine_id")
    except Exception:  # noqa: BLE001 -- an unreadable local config falls back to the OS check
        machine_id = None
    if platform.system() == "Darwin" and machine_id in (None, "mac"):
        return
    raise LedgerError("only the Mac changes A3_LEDGER.json; this machine is "
                      f"{machine_id or platform.system()} (pass --force-local to change a local copy)")


# --- reading -----------------------------------------------------------------------------------------

def load(path=LEDGER_PATH, units=None) -> dict:
    path = Path(path)
    if not path.is_file():
        raise LedgerError(f"{path}: no ledger yet; run amend3 assign")
    ledger = json.loads(path.read_text(encoding="utf-8"))
    validate(ledger, units)
    return ledger


def validate(ledger: dict, units=None) -> None:
    if ledger.get("format") != FORMAT:
        raise LedgerError(f"ledger format {ledger.get('format')!r} is not {FORMAT}")
    if units is not None:
        known = set(a3_units.by_id(units))
        if set(ledger["units"]) != known:
            raise LedgerError("ledger units differ from A3_UNITS.json")
    for unit_id, entry in ledger["units"].items():
        history = entry["history"]
        if not history:
            raise LedgerError(f"{unit_id}: empty history")
        revs = [h["rev"] for h in history]
        if revs != sorted(revs) or len(set(revs)) != len(revs):
            raise LedgerError(f"{unit_id}: history revisions out of order")
        previous = None
        for item in history:
            kind, _machine = parse_state(item["state"])
            if previous is not None and (previous, kind) not in TRANSITIONS:
                raise LedgerError(f"{unit_id}: history has the disallowed move {previous} -> {kind}")
            previous = kind
        if entry["state"] != history[-1]["state"] or entry.get("order") != history[-1].get("order"):
            raise LedgerError(f"{unit_id}: state differs from its last history entry")


def revision(ledger: dict) -> int:
    return max((h["rev"] for e in ledger["units"].values() for h in e["history"]), default=0)


def state_at(ledger: dict, unit_id: str, rev: int | None = None) -> tuple:
    """(state, order) of a unit at ledger revision ``rev`` (default: now)."""
    entry = ledger["units"][unit_id]
    if rev is None:
        return entry["state"], entry.get("order")
    chosen = None
    for item in entry["history"]:
        if item["rev"] <= rev:
            chosen = item
    if chosen is None:
        return "planned", None
    return chosen["state"], chosen.get("order")


def machine_queue(ledger: dict, machine: str, rev: int | None = None) -> list:
    """[(unit id, state)] that belong to ``machine`` at ``rev``, in queue order.

    A unit belongs to the machine it is assigned to, running on or done on;
    a released unit no longer belongs to any queue."""
    rows = []
    for unit_id in ledger["units"]:
        state, order = state_at(ledger, unit_id, rev)
        kind, owner = parse_state(state)
        if owner == machine and kind in {"assigned", "running", "done"}:
            rows.append((order, unit_id, state))
    rows.sort(key=lambda row: (row[0] if row[0] is not None else 10**9, row[1]))
    return [(unit_id, state) for _order, unit_id, state in rows]


def owner(ledger: dict, unit_id: str, rev: int | None = None):
    return parse_state(state_at(ledger, unit_id, rev)[0])[1]


# --- changing ----------------------------------------------------------------------------------------

def _apply(ledger, changes, *, command, reason, now):
    """changes: [(unit id, new state, order)]; one new revision for all of them."""
    if not reason or not str(reason).strip():
        raise LedgerError("every ledger change needs a reason")
    rev = revision(ledger) + 1
    out = copy.deepcopy(ledger)
    for unit_id, state, order in changes:
        entry = out["units"][unit_id]
        old_kind, _ = parse_state(entry["state"])
        new_kind, _ = parse_state(state)
        if (old_kind, new_kind) not in TRANSITIONS:
            raise LedgerError(f"{unit_id}: {entry['state']} -> {state} is not an allowed move")
        entry["history"].append({"rev": rev, "date": now, "state": state, "order": order,
                                 "command": command, "reason": str(reason).strip()})
        entry["state"], entry["order"] = state, order
    validate(out)
    return out


def create(units: dict) -> dict:
    """A ledger with every unit planned (revision 0, no machine)."""
    entries = {u["id"]: {"state": "planned", "order": None,
                         "history": [{"rev": 0, "date": None, "state": "planned", "order": None,
                                      "command": "amend3 units", "reason": "generated from A3_UNITS.json"}]}
               for u in units["units"]}
    return {"format": FORMAT, "note": "Changed only by amend3 assign/reassign/release/ledger on the Mac.",
            "units_file": "docs/campaign_prep/a3/A3_UNITS.json",
            "units_sha256": units["_sha256"] if "_sha256" in units else None, "units": entries}


def assign(units: dict, ledger: dict | None = None, *, now=None) -> dict:
    """Initial allocation (AMENDMENT_3_1 section 4): planned -> assigned:X, in queue order."""
    ledger = create(units) if ledger is None else ledger
    allocation = initial_allocation(units)
    not_planned = [u for queue in allocation.values() for u in queue if ledger["units"][u]["state"] != "planned"]
    if not_planned:
        raise LedgerError(f"assign is the initial allocation; already allocated: {not_planned[:5]}"
                          f"{' ...' if len(not_planned) > 5 else ''}")
    changes = [(unit_id, f"assigned:{machine}", index)
               for machine, queue in allocation.items() for index, unit_id in enumerate(queue)]
    return _apply(ledger, changes, command="amend3 assign",
                  reason="initial allocation (AMENDMENT_3_1 section 4)", now=now or now_ist())


def reassign_problems(units: dict, ledger: dict, unit_ids, target: str, derived=None, receipts=()) -> list:
    """Why moving ``unit_ids`` to ``target`` would break a rule ([] = allowed).

    Rules: 3.1 change 4 (executors; the Mac runs no experiments), change 5
    (an ARM machine takes only whole tasks), the unit must not be running or
    done (release it first), a re-evaluation stays with its run unit, block 2
    of an E3 slot runs where block 1 runs unless block 1 is done, and the E4
    block (one all-or-nothing start gate) stays on one machine.

    A unit in a derived config needs both a released ledger state and a receipt from each source
    campaign that could dispatch it. Check block dependencies whenever either block moves."""
    catalog = a3_units.by_id(units)
    problems = []
    unknown = [u for u in unit_ids if u not in catalog]
    if unknown:
        return [f"unknown unit(s) {unknown}"]
    if target not in a3_units.MACHINES:
        return [f"unknown machine {target!r}; executors are {list(a3_units.EXECUTORS)}"]
    if not a3_units.MACHINES[target]["executor"]:
        problems.append(f"{target} is not an executor: the Mac no longer runs experiments (AMENDMENT_3_1 change 4)")
    if (units.get("machines") or {}).get(target, {}).get("production") is False \
            and a3_units.MACHINES[target]["executor"]:
        problems.append(f"{target} runs no production units (AMENDMENT_3_2 b)")
    moving = set(unit_ids)
    for unit_id in unit_ids:
        kind, machine = parse_state(ledger["units"][unit_id]["state"])
        if kind in {"not_run", "withdrawn"}:
            problems.append(f"{unit_id} is {kind}; it does not run")
        campaigns = (derived or {}).get((machine, unit_id), ()) if machine != target else ()
        for campaign_id in sorted(campaigns):
            if kind != "released" or (machine, unit_id, campaign_id) not in receipts:
                problems.append(f"{unit_id} is in derived campaign {campaign_id} on {machine}: release it there, "
                                "mark it released on the Mac, and pass its --release-receipt")
        if kind in {"running", "done"}:
            problems.append(f"{unit_id} is {kind}:{machine}; only an assigned, planned or released unit moves "
                            f"(run amend3 release on {machine} first)" if kind == "running" else
                            f"{unit_id} is done:{machine}; a finished unit does not move")
    after = {u: (target if u in moving else owner(ledger, u)) for u in catalog}
    # Whole-task rule for ARM machines (change 5).
    if a3_units.MACHINES[target]["architecture"] != "x86_64":
        for unit_id in unit_ids:
            pool = catalog[unit_id]["pool"].split("|")[:2]
            group = [u for u, value in catalog.items() if value["pool"].split("|")[:2] == pool]
            if any(after[u] != target for u in group):
                problems.append(f"{target} is ARM: it may only take the whole task {'|'.join(pool)} "
                                "(AMENDMENT_3_1 change 5)")
                break
    for unit_id, unit in catalog.items():
        if unit["kind"] in a3_units.CHAMPION_KINDS:
            run = unit["requires"][0]
            if (unit_id in moving or run in moving) and after[unit_id] != after[run]:
                problems.append(f"{unit_id} must run where its run unit {run} runs "
                                f"({after[run]}), not on {after[unit_id]}: move them together")
    e3_runs = {u: v for u, v in catalog.items() if v["kind"] == "run" and v["experiment"] == "E3"}
    for label in sorted({u.split("-")[1] for u in e3_runs}):
        slot = {u: v for u, v in e3_runs.items() if u.startswith(f"U-{label}-")}
        if not moving & set(slot):
            continue
        first = [u for u, v in slot.items() if v["block"] == "block_1"
                 and parse_state(ledger["units"][u]["state"])[0] != "done"]
        second = [u for u, v in slot.items() if v["block"] == "block_2"
                  and parse_state(ledger["units"][u]["state"])[0] != "done"]
        for unit_id in second:
            elsewhere = [u for u in first if after[u] != after[unit_id]]
            if elsewhere:
                problems.append(f"{unit_id} is block 2 of {label}: it starts only after block 1, so it runs where "
                                f"block 1 runs unless block 1 is done ({len(elsewhere)} block-1 units are not)")
        # Amendment 3.2 b, h: one machine runs every seed and arm (blocks seed_0 ... seed_4).
        by_seed = [u for u, v in slot.items() if v["block"].startswith("seed_")]
        if len({after[u] for u in by_seed}) > 1:
            problems.append(f"{label}: all {len(by_seed)} units run on one machine (AMENDMENT_3_2 b): "
                            "move them together")
    e4 = [u for u, v in catalog.items() if v["experiment"] == "E4"]
    if moving & set(e4) and len({after[u] for u in e4}) != 1:
        problems.append("E4 is one block with an all-or-nothing start gate: move all its units together")
    return sorted(set(problems))


def reassign(units, ledger, unit_ids, target, reason, *, before=None, now=None, derived=None, receipts=()) -> dict:
    """Move units to ``target``: appended to its queue, or placed just before ``before``.

    Other units keep their state and position; positions are numbers, so a
    unit placed between two others gets a fractional position."""
    unit_ids = list(dict.fromkeys(unit_ids))
    problems = reassign_problems(units, ledger, unit_ids, target, derived, receipts)
    if problems:
        raise LedgerError("reassign refused:\n  - " + "\n  - ".join(problems))
    queue = [(ledger["units"][u]["order"], u) for u, _ in machine_queue(ledger, target) if u not in unit_ids]
    if before is not None:
        positions = [order for order, u in queue if u == before]
        if not positions:
            raise LedgerError(f"--before {before}: not in {target}'s queue")
        earlier = [order for order, _u in queue if order < positions[0]]
        low = max(earlier) if earlier else positions[0] - 1
        step = (positions[0] - low) / (len(unit_ids) + 1)
        orders = [low + step * (i + 1) for i in range(len(unit_ids))]
    else:
        top = max((order for order, _u in queue), default=-1)
        orders = [top + 1 + i for i in range(len(unit_ids))]
    changes = [(u, f"assigned:{target}", order) for u, order in zip(unit_ids, orders)]
    return _apply(ledger, changes, command=f"amend3 reassign --to {target}", reason=reason, now=now or now_ist())


def release(ledger, unit_ids, reason, *, machine=None, now=None) -> dict:
    changes = []
    for unit_id in unit_ids:
        if unit_id not in ledger["units"]:
            raise LedgerError(f"unknown unit {unit_id}")
        kind, owner_machine = parse_state(ledger["units"][unit_id]["state"])
        if kind not in {"assigned", "running"}:
            raise LedgerError(f"{unit_id} is {ledger['units'][unit_id]['state']}; only an assigned or running "
                              "unit is released")
        if machine is not None and owner_machine != machine:
            raise LedgerError(f"{unit_id} belongs to {owner_machine}, not {machine}")
        changes.append((unit_id, f"released:{owner_machine}", None))
    return _apply(ledger, changes, command="amend3 release", reason=reason, now=now or now_ist())


def mark(ledger, unit_ids, state_kind, reason, *, machine=None, now=None) -> dict:
    if state_kind not in {"running", "done", "not_run", "withdrawn"}:
        raise LedgerError("ledger mark sets running, done, not_run or withdrawn")
    changes = []
    for unit_id in unit_ids:
        if unit_id not in ledger["units"]:
            raise LedgerError(f"unknown unit {unit_id}")
        if state_kind in NO_MACHINE:
            changes.append((unit_id, state_kind, None))
            continue
        _kind, owner_machine = parse_state(ledger["units"][unit_id]["state"])
        if owner_machine is None or (machine is not None and owner_machine != machine):
            raise LedgerError(f"{unit_id} is {ledger['units'][unit_id]['state']}, not on {machine}")
        changes.append((unit_id, f"{state_kind}:{owner_machine}", ledger["units"][unit_id]["order"]))
    return _apply(ledger, changes, command=f"amend3 ledger mark --state {state_kind}", reason=reason,
                  now=now or now_ist())


def allocation_3_2() -> dict:
    """{machine: [unit id, ...]} in queue order (AMENDMENT_3_2 b, c, i): each block's post-run stages after it."""
    def block(task, seeds):
        return [f"{letter}-{task}-direct_v-s{s}" for letter in "URB" for s in seeds]
    capacity = a3_units.change_3_2(a3_units.amendment_3_2(), "d")
    return {"lab": block("UpStepper", range(5)) + block("Walker", range(5)) + block("UpStepper", range(5, 10)),
            "lab2": [f"U-Pusher-{arm}-s{s}" for s in capacity["seeds"] for arm in capacity["arms"]]}


def apply_3_2(units: dict, ledger: dict, note: str, *, units_sha256=None, now=None) -> dict:
    """Amendment 3.2 in one ledger revision: the screens done, Carrier not run, E4 withdrawn, E2 on lab, Pusher
    on lab2, and the new post-run units. Each unit gets its own reason, followed by ``note``.

    No release receipt is asked of the laptops: their configs are refused from 3.2 on (item j), and the screen
    reports show that they started none of these units."""
    if not note or not note.strip():
        raise LedgerError("every ledger change needs a reason")
    catalog = a3_units.by_id(units)
    if set(ledger["units"]) - set(catalog):
        raise LedgerError("the ledger has units that A3_UNITS.json does not")
    done = [u for u, e in ledger["units"].items() if any(h["command"].startswith("amend3 ledger apply-3.2")
                                                          for h in e["history"])]
    if done:
        raise LedgerError("Amendment 3.2 is already in this ledger")
    changes = {"S-Pusher": ("done:msi", "S-Pusher locked on msi on 2026-12-04 17:20 IST (Pusher-v0, 1,100,000 steps, "
                            "K=1); values recorded from the screen report, zip import pending (AMENDMENT_3_2 a)"),
               "S-Carrier": ("done:acer", "S-Carrier locked on acer on 2026-12-05 16:48 IST (no task passed its "
                             "gates); values recorded from the screen report, zip import pending (AMENDMENT_3_2 a)")}
    for unit_id, unit in catalog.items():
        if unit_id.startswith("U-Carrier-"):
            changes[unit_id] = ("not_run", "no task passed its gates (S-Carrier); AMENDMENT_3_2 a")
        elif unit["experiment"] == "E4":
            changes[unit_id] = ("withdrawn", "E4 (7x7) withdrawn: the NCA at 7x7 is chaotic, 86% of children "
                                "unchanged at the calibrated sigma; AMENDMENT_3_2 e")
    orders = {}
    for machine, queue in allocation_3_2().items():
        for order, unit_id in enumerate(queue):
            orders[unit_id] = order
            entry = ledger["units"].get(unit_id)
            old = parse_state(entry["state"])[1] if entry else None
            if entry is None:
                reason = "new post-run unit, EXPLORATORY (AMENDMENT_3_2 f), on the machine of its run"
            elif machine == "lab2":
                reason = "E3 Pusher-v0 runs on lab2, seed by seed, all four arms (AMENDMENT_3_2 b)"
            elif old == "msi":
                reason = ("lab runs all of E2 (AMENDMENT_3_2 b). msi did not run it: MSI-8 (2026-12-03) set "
                          "throughput utilization 0.5 so that the start gate skipped every unit after S-Pusher, and "
                          "no ledger entry recorded that; this entry closes the gap")
            elif old == "acer":
                reason = ("lab runs all of E2 (AMENDMENT_3_2 b): acer, like the other laptops, overheated and its "
                          "throughput is too low for production units; acer never started it")
            else:
                reason = "stays on lab; queue order of AMENDMENT_3_2 i"
            changes[unit_id] = (f"assigned:{machine}", reason)
    if missing := [u for u in catalog if u not in changes]:
        raise LedgerError(f"Amendment 3.2 does not place {missing}")
    rev, now = revision(ledger) + 1, now or now_ist()
    out = copy.deepcopy(ledger)
    if units_sha256 is not None:
        out["units_sha256"] = units_sha256
    for unit_id, (state, reason) in changes.items():
        entry = out["units"].setdefault(unit_id, {"state": "planned", "order": None, "history": []})
        order = orders.get(unit_id, entry["order"] if state.startswith("done:") else None)
        entry["history"].append({"rev": rev, "date": now, "state": state, "order": order,
                                 "command": "amend3 ledger apply-3.2", "reason": f"{reason}; {note.strip()}"})
        entry["state"], entry["order"] = state, order
    validate(out, units)
    return out


def allocation_3_3() -> dict:
    """{machine: [unit id, ...]} of the units Amendment 3.3 adds, in queue order: Walker-v0 seeds 5-9 on lab (runs,
    then re-evaluations, then robustness, as each block of 3.2), and every Pusher-v0 re-evaluation, then every
    robustness, on lab2 (b), seed by seed with all four arms."""
    changes = {c["id"]: c for c in a3_units.amendment_3_3()["changes"]}
    walker, pusher = changes["a"], changes["b"]
    task = a3_units.short_task(walker["task"])
    return {walker["config"]["machine"]: [f"{letter}-{task}-{walker['arm']}-s{s}" for letter in "URB"
                                         for s in walker["seeds"]],
            pusher["config"]["machine"]: [f"{letter}-{a3_units.SLOT_LABELS[pusher['slot']]}-{arm}-s{s}"
                                          for letter in "RB" for s in pusher["seeds"] for arm in pusher["arms"]]}


def apply_3_3(units: dict, ledger: dict, note: str, *, units_sha256=None, now=None) -> dict:
    """Amendment 3.3 in one ledger revision: its new units assigned, each after its machine's queue. No earlier
    unit changes, so every config derived at an earlier revision stays as it was."""
    if not note or not note.strip():
        raise LedgerError("every ledger change needs a reason")
    catalog = a3_units.by_id(units)
    if set(ledger["units"]) - set(catalog):
        raise LedgerError("the ledger has units that A3_UNITS.json does not")
    if any(h["command"].startswith("amend3 ledger apply-3.3") for e in ledger["units"].values() for h in e["history"]):
        raise LedgerError("Amendment 3.3 is already in this ledger")
    if a3_units.amendment_3_3() is None:
        raise LedgerError("the registration has no Amendment 3.3 section")
    reasons = {"lab": "E2 Walker-v0 direct_v seeds 5-9, settings and post-run stages of seeds 0-4, on lab after the "
                      "E2 extension (AMENDMENT_3_3 a)",
               "lab2": "E3 Pusher-v0 champion re-evaluation and 2x robustness, EXPLORATORY, on lab2, the machine of "
                       "its runs, after a3-lab2 (AMENDMENT_3_3 b)"}
    changes = {}
    for machine, queue in allocation_3_3().items():
        start = 1 + max((e["order"] for e in ledger["units"].values()
                         if parse_state(e["state"])[1] == machine and e.get("order") is not None), default=-1)
        for offset, unit_id in enumerate(queue):
            if unit_id not in catalog:
                raise LedgerError(f"{unit_id}: not in A3_UNITS.json (regenerate it with amend3 units)")
            if unit_id in ledger["units"]:
                raise LedgerError(f"{unit_id}: already in the ledger")
            changes[unit_id] = (f"assigned:{machine}", start + offset, reasons[machine])
    if missing := [u for u in catalog if u not in ledger["units"] and u not in changes]:
        raise LedgerError(f"Amendment 3.3 does not place {missing}")
    rev, now = revision(ledger) + 1, now or now_ist()
    out = copy.deepcopy(ledger)
    if units_sha256 is not None:
        out["units_sha256"] = units_sha256
    for unit_id, (state, order, reason) in changes.items():
        out["units"][unit_id] = {"state": state, "order": order, "history": [
            {"rev": rev, "date": now, "state": state, "order": order, "command": "amend3 ledger apply-3.3",
             "reason": f"{reason}; {note.strip()}"}]}
    validate(out, units)
    return out


def save(ledger, path=LEDGER_PATH) -> None:
    validate(ledger)
    write_json(path, ledger)


def summary(ledger) -> list:
    lines = [f"ledger revision {revision(ledger)}"]
    for machine in a3_units.MACHINES:
        queue = machine_queue(ledger, machine)
        if queue:
            lines.append(f"{machine}: " + ", ".join(f"{u} [{s.split(':')[0]}]" for u, s in queue))
    released = [u for u, e in ledger["units"].items() if e["state"].startswith("released:")]
    planned = [u for u, e in ledger["units"].items() if e["state"] == "planned"]
    if released:
        lines.append("released: " + ", ".join(released))
    if planned:
        lines.append("planned: " + ", ".join(planned))
    for kind in ("not_run", "withdrawn"):
        listed = [u for u, e in ledger["units"].items() if e["state"] == kind]
        if listed:
            lines.append(f"{kind}: " + ", ".join(listed))
    return lines
