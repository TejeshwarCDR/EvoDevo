"""Per-grid-size encoder settings for odd N x N grids other than 5x5
(Amendment 3, E4/E5; prompt I4).

At 5x5 every setting keeps its current source: ``dev_steps`` from the
benchmark's ``factors`` block, the readout windows from each arm's resolved
config, and the mutation parameters from the 5x5 calibration
(``results/mutation/mutation_calibration_raw.json``).

For any other N they come only from the grid decision record
``docs/campaign_prep/a3/A3_GRID_DECISIONS.json``, written by the fitness-blind
grid study (T by the original T-shift-stability criterion, mutation
recalibrated to 2.5 changed cells). A record that is missing, has no entry for
N, or lacks a setting an arm needs makes the config refuse to build. There are
no fallbacks to the 5x5 values.

Record format (``evodevo-a3-grid-decisions-v1``)::

    {
      "format": "evodevo-a3-grid-decisions-v1",
      "provenance": {...},                       # optional, free-form
      "grids": {
        "7": {
          "dev_steps": 100,                      # T, shared by every arm
          "readout_window": {"nca": 50,          # W, per developmental arm id
                             "rule_based": 6},
          "mutation": {"direct": {"mutation_rate": 0.1},     # per base encoder
                       "nca": {"mutation_sigma": 0.03},
                       "rule_based": {"mutation_rate": 0.08}},
          "provenance": {...}                    # optional, free-form
        }
      }
    }

Keys are exactly the ones above. ``readout_window`` is keyed by arm id (as the
5x5 resolved defaults are), ``mutation`` by base encoder (as the 5x5
calibration is), so ``direct_v`` takes ``direct``'s mutation parameters and
``rule_based_monotone`` needs its own readout-window entry.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

from evodevo.core.config import check_grid_size

REPO_ROOT = Path(__file__).resolve().parents[2]
GRID_DECISIONS_PATH = Path("docs") / "campaign_prep" / "a3" / "A3_GRID_DECISIONS.json"
GRID_DECISIONS_FORMAT = "evodevo-a3-grid-decisions-v1"
LEGACY_GRID_SIZE = 5

# Base encoders with a development (and therefore T and a readout window).
DEVELOPMENTAL_ENCODERS = frozenset({"nca", "rule_based"})
# The mutation parameters each base encoder's constructor takes.
MUTATION_PARAMS = {
    "direct": frozenset({"mutation_rate"}),
    "nca": frozenset({"mutation_sigma", "mutation_fraction"}),
    "rule_based": frozenset({"mutation_rate"}),
}
_TOP_KEYS = frozenset({"format", "grids", "provenance"})
_GRID_KEYS = frozenset({"dev_steps", "readout_window", "mutation", "provenance"})


class GridDecisionsError(ValueError):
    """The grid decision record cannot supply a setting a config needs."""


def uses_grid_decisions(grid_size: Optional[int]) -> bool:
    """True when a grid's settings come from the grid decision record: any
    grid_size other than None (a legacy config) and 5."""
    if grid_size is None:
        return False
    return check_grid_size(grid_size) != LEGACY_GRID_SIZE


def resolve_decisions_path(path=None) -> Path:
    raw = Path(path) if path is not None else GRID_DECISIONS_PATH
    return raw if raw.is_absolute() else REPO_ROOT / raw


def load_grid_decisions(path=None) -> dict:
    resolved = resolve_decisions_path(path)
    if not resolved.is_file():
        raise GridDecisionsError(
            f"grid decision record {resolved} does not exist: settings for grids other than 5x5 "
            "(dev_steps, readout windows, mutation) come only from the grid study's record; "
            "refusing to build the config")
    record = json.loads(resolved.read_text())
    if not isinstance(record, dict) or record.get("format") != GRID_DECISIONS_FORMAT:
        raise GridDecisionsError(f"{resolved}: format must be {GRID_DECISIONS_FORMAT!r}, "
                                 f"got {record.get('format') if isinstance(record, dict) else record!r}")
    unknown = sorted(set(record) - _TOP_KEYS)
    if unknown:
        raise GridDecisionsError(f"{resolved}: unknown top-level key(s) {unknown}")
    if not isinstance(record.get("grids"), dict):
        raise GridDecisionsError(f"{resolved}: 'grids' must be a mapping of grid size to settings")
    return record


def _positive_int(value, what: str, where: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise GridDecisionsError(f"{where}: {what} must be an integer >= 1, got {value!r}")
    return value


def grid_arm_kwargs(grid_size: int, arm_id: str, base_encoder: str, path=None) -> dict:
    """The per-size encoder kwargs for one arm at an N x N grid (N != 5):
    ``dev_steps``, ``readout_window`` for a developmental arm, and the base
    encoder's mutation parameters. Raises GridDecisionsError when the record
    lacks any of them."""
    n = check_grid_size(grid_size)
    if n == LEGACY_GRID_SIZE:
        raise ValueError("5x5 keeps its current settings; grid_arm_kwargs is for other grid sizes only")
    record = load_grid_decisions(path)
    where = f"{resolve_decisions_path(path)} grids[{str(n)!r}]"
    entry = record["grids"].get(str(n))
    if entry is None:
        raise GridDecisionsError(
            f"{resolve_decisions_path(path)} has no entry for grid size {n} "
            f"(entries: {sorted(record['grids'], key=lambda k: int(k) if k.isdigit() else k)}); "
            "refusing to build the config: there are no default settings for this grid")
    if not isinstance(entry, dict):
        raise GridDecisionsError(f"{where} must be a mapping")
    if entry.get("provenance", {}).get("status") not in (None, "PASS"):
        raise GridDecisionsError(f"{where}: grid study is not deployable: {entry['provenance']['status']}")
    unknown = sorted(set(entry) - _GRID_KEYS)
    if unknown:
        raise GridDecisionsError(f"{where}: unknown key(s) {unknown}")
    if "dev_steps" not in entry:
        raise GridDecisionsError(f"{where} has no dev_steps")
    dev_steps = _positive_int(entry["dev_steps"], "dev_steps", where)
    kwargs = {"dev_steps": dev_steps}

    if base_encoder in DEVELOPMENTAL_ENCODERS:
        windows = entry.get("readout_window")
        if not isinstance(windows, dict) or arm_id not in windows:
            raise GridDecisionsError(f"{where} has no readout_window for arm {arm_id!r}")
        window = _positive_int(windows[arm_id], f"readout_window[{arm_id!r}]", where)
        if window > dev_steps + 1:
            raise GridDecisionsError(
                f"{where}: readout_window[{arm_id!r}] = {window} exceeds dev_steps + 1 = {dev_steps + 1}; "
                "the window would silently shrink to the whole trajectory")
        kwargs["readout_window"] = window
    if base_encoder == "rule_based":
        from evodevo.encoders.rule_based._rules.interpreter import HARD_MAX_ITERATIONS
        if dev_steps > HARD_MAX_ITERATIONS:
            if dev_steps > 400:
                raise GridDecisionsError(f"{where}: dev_steps {dev_steps} exceeds the registered sweep (400)")
            kwargs["extended_horizon"] = True

    mutation = entry.get("mutation")
    if base_encoder not in MUTATION_PARAMS:
        raise GridDecisionsError(f"no per-size mutation parameters are defined for encoder {base_encoder!r}")
    if not isinstance(mutation, dict) or not isinstance(mutation.get(base_encoder), dict) \
            or not mutation[base_encoder]:
        raise GridDecisionsError(f"{where} has no mutation parameters for encoder {base_encoder!r}")
    # New records explicitly name direct_v as well. Its one-draw encoder
    # parameter remains equal to direct's (section 2 / fairness gate).
    params = mutation.get(arm_id, mutation[base_encoder])
    if not isinstance(params, dict) or not params:
        raise GridDecisionsError(f"{where}: no mutation parameters for {arm_id!r}")
    bad = sorted(set(params) - MUTATION_PARAMS[base_encoder])
    if bad:
        raise GridDecisionsError(f"{where}: mutation[{base_encoder!r}] has unknown parameter(s) {bad}; "
                                 f"allowed {sorted(MUTATION_PARAMS[base_encoder])}")
    for name, value in params.items():
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not value > 0:
            raise GridDecisionsError(f"{where}: mutation[{base_encoder!r}][{name!r}] must be a positive "
                                     f"number, got {value!r}")
        kwargs[name] = value
    return kwargs


def grid_gen0_sampler(grid_size, path=None):
    """The explicit grid-study decision for the direct_v generation-0 prior."""
    entry = load_grid_decisions(path)["grids"].get(str(grid_size), {})
    mode = entry.get("provenance", {}).get("gen0_sampler")
    if mode not in ("rejection", "evogym") or (mode == "evogym" and grid_size != 7):
        raise GridDecisionsError(f"grid {grid_size}: unknown direct_v gen0_sampler {mode!r}")
    return mode
