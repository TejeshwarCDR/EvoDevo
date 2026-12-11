"""3.2a (LAB2-W1): the Windows dry run shows the governor line for a plan that names the windows profile (lab2,
a desktop), as for the lab and wsl desktops, and also warns about rest breaks and duty cycling, which a desktop
without the admin-only temperature task does not want (workers by day = by night, rest_every_minutes 0,
heat_fallback alert_only). The laptops' plans name no profile and get no governor line, as before."""
from __future__ import annotations

from types import SimpleNamespace

from evodevo.campaign import a3_launch
from evodevo.extension import a3_alloc


def test_the_windows_dry_run_checks_the_governor_only_for_a_windows_profile_plan(tmp_path):
    lab2, lab = str(a3_alloc.paths("lab2")[0]), str(a3_alloc.paths("lab")[0])
    laptop = tmp_path / "laptop.yaml"  # a plan without launch_profile, as every laptop plan
    laptop.write_text("profile: campaign\n")
    assert a3_launch.governor_check(SimpleNamespace(profile="windows", config=lab2)) is not None
    assert a3_launch.governor_check(SimpleNamespace(profile="windows", config=str(laptop))) is None
    assert a3_launch.governor_check(SimpleNamespace(profile="lab", config=lab)) is not None
    assert a3_launch.governor_check(SimpleNamespace(profile="wsl", config=str(laptop))) is not None
    assert a3_launch.governor_check(SimpleNamespace(profile="macos", config=str(laptop))) is None


def test_a_windows_desktop_without_a_sensor_wants_alert_only_and_no_rest_breaks(tmp_path):
    local = tmp_path / "local.yaml"
    args = SimpleNamespace(local_config=str(local), workers=22, profile="windows",
                           config=str(a3_alloc.paths("lab2")[0]))
    # enabled: true as the real default (tests/conftest.py turns the governor off for the suite)
    local.write_text("machine_id: lab2\ngovernor: {enabled: true}\n")  # otherwise the laptop defaults
    status, text = a3_launch.governor_check(args)()
    assert status == "WARN" and "2 worker(s) 09:00-23:00" in text
    assert "workers_day and workers_night" in text and "rest_every_minutes: 0" in text
    assert "heat_fallback: alert_only" in text
    local.write_text("machine_id: lab2\ngovernor: {enabled: true, workers_day: 22, workers_night: 22, "
                     "rest_every_minutes: 0, heat_fallback: alert_only}\n")
    status, text = a3_launch.governor_check(args)()
    assert status == "INFO" and "22 worker(s) 09:00-23:00 and 22 otherwise, of 22" in text
    assert text.endswith("without a temperature: alert only")


def test_the_lab_and_wsl_governor_wording_is_unchanged(tmp_path):
    local = tmp_path / "local.yaml"
    local.write_text("machine_id: lab\ngovernor: {enabled: true, workers_day: 18, workers_night: 18}\n")
    status, text = a3_launch.check_governor(SimpleNamespace(local_config=str(local), workers=18))
    assert status == "INFO"  # rest breaks and duty cycling are a WARN only on a windows-profile desktop
    local.write_text("machine_id: lab\ngovernor: {enabled: true}\n")
    status, text = a3_launch.check_governor(SimpleNamespace(local_config=str(local), workers=18))
    assert status == "WARN" and text.endswith("(set workers_day and workers_night in the governor: block to use "
                                              "them all)")
