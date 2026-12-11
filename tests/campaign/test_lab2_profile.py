"""3.2a (LAB2-W1): lab2 runs E3 natively on Windows (no administrator rights; WSL impossible), so its derived
plan names the native "windows" launcher profile and refuses every other one."""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from evodevo.campaign import a3_launch
from evodevo.extension import a3_alloc, a3_units


def test_lab2_runs_under_the_windows_profile_and_the_lab_is_unchanged():
    assert a3_units.LAUNCH_PROFILES == {"lab": "lab", "lab2": "windows"}
    # The registered unit catalog (A3_UNITS.json) is unchanged: only the launcher profile moved.
    assert a3_units.MACHINES["lab2"] == {"architecture": "x86_64", "os": "Linux", "executor": True}
    assert a3_launch.launch_profile(a3_alloc.paths("lab2")[0]) == "windows"
    assert a3_launch.launch_profile(a3_alloc.paths("lab")[0]) == "lab"
    record = json.loads(a3_alloc.paths("lab2")[1].read_text(encoding="utf-8"))
    assert record["campaign_spec"]["design"]["launch_profile"] == "windows"


@pytest.mark.parametrize("profile", ["wsl", "linux", "lab"])
def test_the_lab2_plan_refuses_every_other_profile(profile):
    config = str(a3_alloc.paths("lab2")[0])
    status, text = a3_launch.check_config(SimpleNamespace(config=config, profile=profile), "python")
    assert status == "FAIL" and "runs under the windows profile" in text
