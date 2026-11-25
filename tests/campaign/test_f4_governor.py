"""F4: heat governor, rest breaks, day and night workers, battery pause, RAM guard, owner comfort.

The governor is driven with a fake clock and fake readings: a real sensors.json
file in the Windows bridge format (spikes, sustained heat, stale and missing
readings, "unavailable"), a fake battery and a fake RAM probe. RunControl is
driven with a fake pool to show that every limit freezes or thaws workers and
never kills a training, and that every change carries its reason. The
PowerShell bridge itself runs here with its -FakeSensors hook when pwsh is on
PATH.
"""
import datetime as dt
import json
import os
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from evodevo.campaign import ctl, governor as governor_mod, intent, localcfg, machine
from evodevo.campaign.governor import Governor, in_day
from evodevo.campaign.runcontrol import RunControl
from evodevo.platform import system as platform_system

REPO = Path(__file__).resolve().parents[2]
ZONE = ZoneInfo("Asia/Kolkata")
BRIDGE = REPO / "scripts" / "win" / "evodevo_sensors.ps1"


def at(hour, minute=0, day=1):
    """Epoch seconds of 2026-12-<day> hour:minute in Asia/Kolkata."""
    return dt.datetime(2026, 12, day, hour, minute, tzinfo=ZONE).timestamp()


class Clock:
    def __init__(self, start):
        self.now = float(start)

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


class SensorFile:
    """A sensors.json in the bridge's format, stamped by the fake clock."""

    def __init__(self, path, clock):
        self.path, self.clock = Path(path), clock

    def write(self, package=None, core=None, status="ok", reason=None, ts=None):
        self.path.write_text(json.dumps({
            "format": "evodevo-sensors-v1", "status": status, "ts": self.clock() if ts is None else ts,
            "package_c": package, "package_sensor": "CPU Package" if package is not None else None,
            "hottest_core_c": core, "hottest_core_sensor": "CPU Core #3" if core is not None else None,
            "reason": reason}))

    def remove(self):
        self.path.unlink(missing_ok=True)


def settings(**changes):
    return localcfg.governor_settings({"governor": {"enabled": True, **changes}})


QUIET = dict(rest_every_minutes=0, battery_pause_after_s=None, ram_free_min_gb=0, workers_day=8, workers_night=8)


def make(tmp_path, clock, workers=8, *, battery=None, ram=None, **changes):
    sensor = SensorFile(tmp_path / "sensors.json", clock)
    config = settings(**{**QUIET, **changes, "sensors_file": str(sensor.path)})
    gov = Governor(config, workers=workers, physical_cores=10, clock=clock, zone=ZONE, kind="windows",
                   read_heat=lambda: machine.read_sensors_file(sensor.path, now=clock(),
                                                               max_age_s=config["sensor_max_age_s"]),
                   read_battery=battery or (lambda: {"present": False, "plugged": None}),
                   read_ram=ram or (lambda: None))
    return gov, sensor


def run_for(gov, clock, seconds, *, running=None, step=1.0, write=None):
    """Advance the fake clock ``seconds`` in ``step`` steps; returns every note. ``running`` follows the limit."""
    notes = []
    elapsed = 0.0
    while elapsed < seconds:
        clock.advance(step)
        elapsed += step
        if write:
            write()
        limit = min(gov.limits.values()) if gov.limits else gov.workers
        now_running = limit if running is None else min(running, limit)
        notes += gov.update(running=now_running, limit=limit)
    return notes


# --- settings ---------------------------------------------------------------------------------------

def test_defaults_are_the_prompts_and_live_in_the_local_file(monkeypatch):
    monkeypatch.setitem(localcfg.GOVERNOR_DEFAULTS, "enabled", True)
    s = localcfg.governor_settings({})
    assert s["enabled"] is True
    assert (s["heat_half_c"], s["heat_half_for_s"], s["heat_all_c"], s["heat_all_for_s"]) == (90, 30, 95, 10)
    assert (s["heat_thaw_below_c"], s["heat_thaw_after_s"]) == (80, 120)
    assert (s["no_reading_minutes"], s["duty_on_minutes"], s["duty_off_minutes"]) == (5, 40, 10)
    assert (s["rest_every_minutes"], s["rest_minutes"]) == (120, 10)
    assert (s["workers_day"], s["workers_night"], s["day_start"], s["day_end"]) == (2, None, "09:00", "23:00")
    assert s["battery_pause_after_s"] == 120 and s["ram_free_min_gb"] == 2 and s["worker_priority"] == "low"
    assert governor_mod.default_night_workers(10) == 8 and governor_mod.default_night_workers(2) == 1


def test_both_yaml_readers_agree_on_a_governor_block():
    import yaml
    text = ("timezone: Asia/Kolkata\ngovernor:\n  workers_day: 3\n  workers_night: 10\n  day_start: 08:30\n"
            "  day_end: \"22:00\"\n  heat_half_c: 88\n  battery_pause_after_s: null\n  rest_every_minutes: 0\n")
    ours = localcfg.governor_settings(localcfg.parse_yaml_subset(text))
    assert ours == localcfg.governor_settings(yaml.safe_load(text))
    assert ours["day_start"] == "08:30" and ours["heat_half_c"] == 88.0 and ours["battery_pause_after_s"] is None


@pytest.mark.parametrize("block, message", [
    ({"workers_dayy": 2}, "unknown key"),
    ({"heat_half_c": 96}, "heat_thaw_below_c < heat_half_c <= heat_all_c"),
    ({"heat_thaw_below_c": 91}, "heat_thaw_below_c < heat_half_c"),
    ({"workers_day": 0}, "at least 1"),
    ({"workers_night": 2.5}, "whole number"),
    ({"day_start": "9am"}, "HH:MM"),
    ({"day_start": "10:00", "day_end": "10:00"}, "must differ"),
    ({"heat_half_for_s": 0}, "greater than 0"),
    ({"battery_pause_after_s": -1}, "seconds"),
    ({"worker_priority": "idle"}, "low or normal"),
    ({"enabled": "yes"}, "true or false"),
    ({"ram_free_min_gb": 4, "ram_thaw_gb": 3}, "ram_thaw_gb"),
])
def test_bad_governor_settings_are_refused(block, message):
    with pytest.raises(localcfg.LocalConfigError, match=message):
        localcfg.governor_settings({"governor": block})


def test_the_governor_block_is_not_part_of_any_hash_locked_input():
    # campaign.local.yaml is git-ignored and never a derive input; the governor
    # is configured only there (AMENDMENT_3_1 §6: these operations cannot change results).
    from evodevo.campaign import amend3
    assert "campaign.local.yaml" in (REPO / ".gitignore").read_text().split()
    assert not set(localcfg.GOVERNOR_DEFAULTS) & set(amend3.FIELDS)
    assert "governor" not in amend3.FIELDS


# --- the sensors file -------------------------------------------------------------------------------

def test_sensors_file_readings_ok_unavailable_stale_missing_and_garbage(tmp_path):
    clock = Clock(1_000_000)
    sensor = SensorFile(tmp_path / "sensors.json", clock)
    assert "does not exist" in machine.read_sensors_file(sensor.path, now=clock())["reason"]
    sensor.write(package=71.5, core=74.0)
    reading = machine.read_sensors_file(sensor.path, now=clock())
    assert reading["available"] and reading["temperature_c"] == 71.5 and reading["hottest_core_c"] == 74.0
    assert reading["source"] == "sensors.json:CPU Package" and not reading["hot"]
    sensor.write(core=96.0)  # no package sensor: the hottest core stands in
    assert machine.read_sensors_file(sensor.path, now=clock())["temperature_c"] == 96.0
    assert machine.read_sensors_file(sensor.path, now=clock())["hot"]
    sensor.write(status="unavailable", reason="PawnIO driver missing")
    assert "PawnIO driver missing" in machine.read_sensors_file(sensor.path, now=clock())["reason"]
    sensor.write(package=70.0, ts=clock() - 31)
    assert "31 s old" in machine.read_sensors_file(sensor.path, now=clock())["reason"]
    sensor.path.write_text("{not json")
    assert not machine.read_sensors_file(sensor.path, now=clock())["available"]
    sensor.path.write_text(json.dumps({"format": "other", "status": "ok", "ts": clock(), "package_c": 50}))
    assert "is not evodevo-sensors-v1" in machine.read_sensors_file(sensor.path, now=clock())["reason"]
    sensor.path.write_text("\ufeff" + json.dumps({"format": "evodevo-sensors-v1", "status": "ok", "ts": clock(),
                                                  "package_c": 60}))  # a BOM from PowerShell is fine
    assert machine.read_sensors_file(sensor.path, now=clock())["temperature_c"] == 60


def test_windows_heat_now_comes_from_the_bridge_file(tmp_path, monkeypatch):
    monkeypatch.setenv("ProgramData", str(tmp_path))
    (tmp_path / "EvoDevo").mkdir()
    assert machine.default_sensors_file() == str(tmp_path / "EvoDevo" / "sensors.json")
    assert not machine.read_heat("windows")["available"]
    SensorFile(tmp_path / "EvoDevo" / "sensors.json", lambda: __import__("time").time()).write(package=97.0)
    heat = machine.read_heat("windows")
    assert heat["available"] and heat["hot"] and machine.heat_text(heat) == "97 °C package"


# --- heat -------------------------------------------------------------------------------------------

def test_a_spike_does_nothing(tmp_path):
    clock = Clock(at(12))
    gov, sensor = make(tmp_path, clock)
    sensor.write(package=70)
    run_for(gov, clock, 20)
    sensor.write(package=99)       # one hot sample ...
    notes = run_for(gov, clock, 5)
    sensor.write(package=72)       # ... and back
    notes += run_for(gov, clock, 60)
    assert notes == [] and "heat" not in gov.limits


def test_sustained_heat_halves_then_freezes_all_then_thaws_step_by_step(tmp_path):
    clock = Clock(at(12))
    gov, sensor = make(tmp_path, clock)
    sensor.write(package=70)
    run_for(gov, clock, 10)
    sensor.write(package=92)
    notes = run_for(gov, clock, 29, write=lambda: sensor.write(package=92))
    assert "heat" not in gov.limits and notes == []          # not yet 30 s of samples above 90
    notes = run_for(gov, clock, 8, write=lambda: sensor.write(package=92))
    assert gov.limits["heat"] == 4                           # 8 running -> half frozen
    assert [n["verb"] for n in notes] == ["freeze"] and notes[0]["reason"] == "heat"
    assert "92 °C" in notes[0]["text"] and notes[0]["priority"] == "default"
    run_for(gov, clock, 31, write=lambda: sensor.write(package=92))
    assert gov.limits["heat"] == 2                           # still above 90 after another 30 s: half again
    notes = run_for(gov, clock, 15, write=lambda: sensor.write(package=96))
    assert gov.limits["heat"] == 0 and gov.heat_all
    overheat = [n for n in notes if n["kind"] == "overheat"]
    assert len(overheat) == 1 and overheat[0]["priority"] == "high" and "OVERHEAT 96 °C" in overheat[0]["text"]
    notes = run_for(gov, clock, 300, write=lambda: sensor.write(package=85))
    assert gov.limits["heat"] == 0 and notes == []           # between 80 and 90: hold
    notes = run_for(gov, clock, 119, write=lambda: sensor.write(package=70))
    assert gov.limits["heat"] == 0                           # not yet 2 minutes below 80
    steps = []
    for _ in range(8):
        steps += run_for(gov, clock, 120, write=lambda: sensor.write(package=70))
        steps += run_for(gov, clock, 1, write=lambda: sensor.write(package=70))
    caps = [n["new"] for n in steps if n["reason"] == "heat"]
    assert caps == [1, 2, 3, 4, 5, 6, 7, None]               # one worker per 2 minutes, then no limit
    assert all(n["verb"] == "thaw" for n in steps) and "heat" not in gov.limits


def test_a_missing_sample_restarts_the_heat_window(tmp_path):
    clock = Clock(at(12))
    gov, sensor = make(tmp_path, clock)
    sensor.write(package=93)
    run_for(gov, clock, 20, write=lambda: sensor.write(package=93))
    sensor.remove()
    run_for(gov, clock, 6)
    notes = run_for(gov, clock, 25, write=lambda: sensor.write(package=93))
    assert notes == [] and "heat" not in gov.limits          # 20 s + 25 s, but not 30 s in a row
    run_for(gov, clock, 10, write=lambda: sensor.write(package=93))
    assert gov.limits["heat"] == 4


def test_no_reading_for_5_minutes_alerts_once_and_duty_cycles_with_the_day_count(tmp_path):
    clock = Clock(at(2))  # night: no schedule limit (workers_night 8)
    gov, sensor = make(tmp_path, clock, workers_day=2)
    sensor.write(status="unavailable", reason="PawnIO driver missing")
    notes = run_for(gov, clock, 299, write=lambda: sensor.write(status="unavailable", reason="PawnIO driver missing"))
    assert notes == [] and not gov.sensorless
    notes = run_for(gov, clock, 5)
    alerts = [n for n in notes if n["kind"] == "no_temperature"]
    assert len(alerts) == 1 and alerts[0]["priority"] == "high" and "PawnIO driver missing" in alerts[0]["lines"][0]
    assert gov.limits["heat"] == 2 and gov.sensorless       # at most the day worker count, at night too
    notes = run_for(gov, clock, 40 * 60 - 10)
    assert gov.limits["heat"] == 2 and not [n for n in notes if n["kind"] == "no_temperature"]  # alerted once
    notes = run_for(gov, clock, 20)
    assert gov.limits["heat"] == 0 and gov.until["heat"] > clock()   # 40 min on -> 10 min all frozen
    assert [n["verb"] for n in notes] == ["freeze"] and "duty cycle off" in notes[0]["text"]
    notes = run_for(gov, clock, 10 * 60)
    assert gov.limits["heat"] == 2 and [n["verb"] for n in notes] == ["thaw"]
    sensor.write(package=60)
    notes = run_for(gov, clock, 6, write=lambda: sensor.write(package=60))
    assert [n["kind"] for n in notes][:1] == ["temperature_back"] and "heat" not in gov.limits
    assert not gov.sensorless
    sensor.remove()
    notes = run_for(gov, clock, 5 * 60 + 6)
    assert [n["priority"] for n in notes if n["kind"] == "no_temperature"] == ["low"]  # a later loss: low priority


def test_macos_throttling_counts_as_heat_without_a_temperature(tmp_path):
    clock = Clock(at(12))
    reading = {"available": True, "hot": False, "cpu_speed_limit": 100, "source": "pmset -g therm"}
    gov = Governor(settings(**QUIET), workers=6, clock=clock, zone=ZONE, kind="macos", read_heat=lambda: dict(reading),
                   read_battery=lambda: {"present": False}, read_ram=lambda: None)
    run_for(gov, clock, 60)
    assert "heat" not in gov.limits
    reading["cpu_speed_limit"] = 70
    run_for(gov, clock, 36)
    assert gov.limits["heat"] == 3
    reading["cpu_speed_limit"] = 100
    run_for(gov, clock, 130)
    assert gov.limits["heat"] == 4


# --- rest -------------------------------------------------------------------------------------------

def test_rest_after_120_minutes_of_compute_freezes_all_for_10_minutes(tmp_path):
    clock = Clock(at(2))
    gov, sensor = make(tmp_path, clock, rest_every_minutes=120, rest_minutes=10)
    write = lambda: sensor.write(package=60)  # noqa: E731
    notes = run_for(gov, clock, 119 * 60, step=5, write=write)
    assert "rest" not in gov.limits and notes == []
    notes = run_for(gov, clock, 65, step=5, write=write)
    assert gov.limits["rest"] == 0 and [n["verb"] for n in notes] == ["freeze"]
    assert notes[0]["reason"] == "rest" and notes[0]["until"] - clock() <= 600
    notes = run_for(gov, clock, 9 * 60, step=5, write=write)
    assert gov.limits["rest"] == 0 and notes == []
    notes = run_for(gov, clock, 65, step=5, write=write)
    assert "rest" not in gov.limits and [n["verb"] for n in notes] == ["thaw"] and gov.compute_s < 120


def test_rest_counts_only_compute_and_a_long_idle_stretch_counts_as_the_rest(tmp_path):
    clock = Clock(at(2))
    gov, sensor = make(tmp_path, clock, rest_every_minutes=120, rest_minutes=10)
    write = lambda: sensor.write(package=60)  # noqa: E731
    run_for(gov, clock, 100 * 60, step=5, write=write)
    run_for(gov, clock, 60 * 60, step=5, running=0, write=write)     # an hour with nothing running
    assert gov.compute_s == 0                                         # ... was a rest
    run_for(gov, clock, 100 * 60, step=5, write=write)
    clock.advance(8 * 3600)                                           # the laptop slept 8 h with trainings in flight
    run_for(gov, clock, 5, write=write)
    assert "rest" not in gov.limits and gov.compute_s < 101 * 60     # sleep adds no compute time


# --- day and night ----------------------------------------------------------------------------------

def test_day_and_night_worker_counts_freeze_and_thaw_at_the_boundaries(tmp_path):
    clock = Clock(at(8, 58))
    gov, sensor = make(tmp_path, clock, workers=8, workers_day=2, workers_night=None)
    write = lambda: sensor.write(package=60)  # noqa: E731
    run_for(gov, clock, 60, write=write)
    assert gov.night_workers == 8 and "schedule" not in gov.limits    # 10 cores - 2 = 8 = every worker
    notes = run_for(gov, clock, 61, write=write)                      # 09:00
    assert gov.limits["schedule"] == 2
    assert [(n["reason"], n["verb"], n["new"]) for n in notes] == [("schedule", "freeze", 2)]
    assert "day hours (09:00-23:00)" in notes[0]["text"]
    clock.now = at(22, 59)
    notes = run_for(gov, clock, 61, write=write)                      # 23:00
    assert "schedule" not in gov.limits and [(n["verb"], n["new"]) for n in notes] == [("thaw", None)]
    assert "night hours" in notes[0]["text"]


def test_a_night_count_below_the_pool_is_a_limit_and_windows_wrap_midnight(tmp_path):
    clock = Clock(at(3))
    gov, sensor = make(tmp_path, clock, workers=8, workers_day=2, workers_night=5)
    run_for(gov, clock, 2, write=lambda: sensor.write(package=60))
    assert gov.limits["schedule"] == 5
    assert in_day(dt.datetime(2026, 12, 1, 23, 30, tzinfo=ZONE), "22:00", "06:00")
    assert in_day(dt.datetime(2026, 12, 1, 5, 59, tzinfo=ZONE), "22:00", "06:00")
    assert not in_day(dt.datetime(2026, 12, 1, 6, 0, tzinfo=ZONE), "22:00", "06:00")
    assert in_day(dt.datetime(2026, 12, 1, 9, 0, tzinfo=ZONE), "09:00", "23:00")
    assert not in_day(dt.datetime(2026, 12, 1, 23, 0, tzinfo=ZONE), "09:00", "23:00")


def test_day_and_night_follow_the_configured_zone_not_utc(tmp_path):
    clock = Clock(dt.datetime(2026, 12, 1, 4, 0, tzinfo=dt.timezone.utc).timestamp())  # 09:30 in Kolkata
    gov, sensor = make(tmp_path, clock, workers_day=2)
    run_for(gov, clock, 2, write=lambda: sensor.write(package=60))
    assert gov.limits["schedule"] == 2 and gov.day


def test_an_unknown_zone_falls_back_to_the_system_zone_and_says_so():
    zone, note = governor_mod.resolve_zone({"timezone": "Nowhere/Atlantis"})
    assert zone is not None and "system zone" in note
    zone, note = governor_mod.resolve_zone({"timezone": "Asia/Kolkata"})
    assert str(zone) == "Asia/Kolkata" and note is None


# --- battery ----------------------------------------------------------------------------------------

def test_more_than_2_minutes_on_battery_freezes_all_and_plugging_in_thaws(tmp_path):
    clock = Clock(at(2))
    power = {"present": True, "plugged": True, "percent": 80.0}
    gov, sensor = make(tmp_path, clock, battery=lambda: dict(power), battery_pause_after_s=120)
    write = lambda: sensor.write(package=60)  # noqa: E731
    run_for(gov, clock, 30, write=write)
    power["plugged"] = False
    notes = run_for(gov, clock, 115, write=write)
    assert "battery" not in gov.limits and notes == []
    notes = run_for(gov, clock, 20, write=write)
    assert gov.limits["battery"] == 0 and [n["verb"] for n in notes] == ["freeze"]
    assert "on battery for more than 2 min (80%)" in notes[0]["text"]
    power["plugged"] = None                                   # unknown: hold
    assert run_for(gov, clock, 30, write=write) == [] and gov.limits["battery"] == 0
    power["plugged"] = True
    notes = run_for(gov, clock, 11, write=write)
    assert "battery" not in gov.limits and [(n["verb"], n["text"]) for n in notes] == [("thaw", "plugged in")]
    power["plugged"] = False                                  # a short unplug does nothing
    run_for(gov, clock, 60, write=write)
    power["plugged"] = True
    assert run_for(gov, clock, 200, write=write) == []


# --- RAM ----------------------------------------------------------------------------------------------

def test_low_ram_freezes_one_worker_at_a_time_and_thaws_one_at_a_time(tmp_path):
    clock = Clock(at(2))
    ram = {"free": 8.0}
    gov, sensor = make(tmp_path, clock, workers=6, ram=lambda: ram["free"], ram_free_min_gb=2, ram_thaw_gb=3)
    write = lambda: sensor.write(package=60)  # noqa: E731
    run_for(gov, clock, 20, write=write)
    ram["free"] = 1.5
    notes = run_for(gov, clock, 11, write=write)
    assert gov.limits["ram"] == 5 and [n["verb"] for n in notes] == ["freeze"] and "1.5 GB" in notes[0]["text"]
    run_for(gov, clock, 48, write=write)
    assert gov.limits["ram"] == 5                              # one step per minute
    run_for(gov, clock, 3, write=write)
    assert gov.limits["ram"] == 4
    ram["free"] = 2.5                                          # between the two thresholds: hold
    run_for(gov, clock, 600, write=write)
    assert gov.limits["ram"] == 4
    ram["free"] = 3.5
    run_for(gov, clock, 135, write=write)
    assert gov.limits["ram"] == 5
    run_for(gov, clock, 125, write=write)
    assert "ram" not in gov.limits


def test_a_disabled_governor_does_nothing(tmp_path):
    clock = Clock(at(12))
    gov, sensor = make(tmp_path, clock, enabled=False, workers_day=1)
    sensor.write(package=99)
    assert run_for(gov, clock, 120, write=lambda: sensor.write(package=99)) == [] and gov.limits == {}


# --- RunControl: freeze and thaw, never kill --------------------------------------------------------

class FakePool:
    def __init__(self, busy):
        self.busy = dict(busy)
        self.aborted = False

    def worker_activity(self):
        return sorted(self.busy.items())

    def abort_ppo(self):  # would discard trainings; the governor must never call it
        self.aborted = True


class Signals:
    def __init__(self):
        self.stopped, self.calls = set(), []

    def suspend(self, pid):
        self.calls.append(("stop", pid))
        self.stopped.add(pid)
        return True

    def resume(self, pid):
        self.calls.append(("cont", pid))
        self.stopped.discard(pid)
        return True


class Events:
    def __init__(self):
        self.rows = []

    def __call__(self, kind, text, lines=(), notify=False, priority="default", details=None):
        self.rows.append({"kind": kind, "text": text, "lines": list(lines), "notify": notify,
                          "priority": priority, "details": details or {}})


def _governed(tmp_path, clock, pool, **changes):
    gov, sensor = make(tmp_path, clock, workers=len(pool.busy), **changes)
    signals, events = Signals(), Events()
    control = RunControl(tmp_path, workers=len(pool.busy), clock=clock, suspend=signals.suspend,
                         resume=signals.resume, on_event=events, governor=gov)
    control.attach_pool(pool)
    return control, gov, sensor, signals, events


def _apply_for(control, clock, seconds, write=None, step=1.0):
    state = None
    elapsed = 0.0
    while elapsed < seconds:
        clock.advance(step)
        elapsed += step
        if write:
            write()
        state = control.apply_once()
    return state


def test_heat_freezes_and_thaws_real_worker_pids_through_run_control_without_killing(tmp_path):
    clock = Clock(at(2))
    pool = FakePool({11: True, 12: True, 13: True, 14: True})
    control, gov, sensor, signals, events = _governed(tmp_path, clock, pool)
    _apply_for(control, clock, 5, write=lambda: sensor.write(package=60))
    assert signals.stopped == set()
    state = _apply_for(control, clock, 36, write=lambda: sensor.write(package=93))
    assert state["worker_cap"] == 2 and len(signals.stopped) == 2 and state["reasons"] == ["heat"]
    assert state["limits"]["heat"]["cap"] == 2 and "93 °C" in state["limits"]["heat"]["text"]
    freeze = events.rows[-1]
    assert freeze["kind"] == "governor_freeze" and freeze["text"].startswith("freeze (heat): 93 °C")
    assert freeze["details"]["reason"] == "heat" and freeze["notify"]
    assert any("at most 2 of 4 workers (heat)" in line for line in freeze["lines"])
    state = _apply_for(control, clock, 20, write=lambda: sensor.write(package=97))
    assert state["mode"] == "frozen" and signals.stopped == {11, 12, 13, 14} and state["reasons"] == ["heat"]
    assert events.rows[-1]["kind"] == "overheat" and events.rows[-1]["priority"] == "high"
    assert control.gate(inflight=4) is False
    state = _apply_for(control, clock, 130, write=lambda: sensor.write(package=70))
    assert state["mode"] == "running" and state["worker_cap"] == 1 and len(signals.stopped) == 3
    assert events.rows[-1]["kind"] == "governor_thaw" and events.rows[-1]["text"].startswith("thaw (heat)")
    for _ in range(3):
        state = _apply_for(control, clock, 121, write=lambda: sensor.write(package=70))
    assert state["worker_cap"] is None and signals.stopped == set() and not state["limits"]
    assert not pool.aborted and not control.abort and not control.drain  # nothing discarded, ever
    saved = json.loads((tmp_path / "control_state.json").read_text())
    assert "governor" in saved and saved["governor"]["heat"]["reading"]["temperature_c"] == 70


def test_owner_and_governor_limits_combine_and_the_smallest_applies_with_its_reason(tmp_path):
    clock = Clock(at(12))
    pool = FakePool({11: True, 12: True, 13: True, 14: True, 15: True, 16: True})
    control, gov, sensor, signals, events = _governed(tmp_path, clock, pool, workers_day=3, workers_night=6,
                                                         battery_pause_after_s=120)
    state = _apply_for(control, clock, 2, write=lambda: sensor.write(package=60))
    assert state["worker_cap"] == 3 and state["reasons"] == ["schedule"] and len(signals.stopped) == 3
    assert events.rows[0]["text"].startswith("freeze (schedule): day hours")
    intent.update(tmp_path, intent=intent.RUNNING, worker_cap=2, by="t", command="light")
    state = _apply_for(control, clock, 1, write=lambda: sensor.write(package=60))
    assert state["worker_cap"] == 2 and state["reasons"] == ["owner"] and state["owner_cap"] == 2
    intent.update(tmp_path, intent=intent.FROZEN, by="t", command="freeze")
    state = _apply_for(control, clock, 1, write=lambda: sensor.write(package=60))
    assert state["mode"] == "frozen" and state["reasons"] == ["owner"] and len(signals.stopped) == 6
    # The owner resumes, but the battery has been out for 3 minutes: still frozen, now for "battery".
    power = {"present": True, "plugged": False, "percent": 50.0}
    gov.read_battery = lambda: dict(power)
    _apply_for(control, clock, 140, write=lambda: sensor.write(package=60))
    intent.update(tmp_path, intent=intent.RUNNING, worker_cap=None, by="t", command="resume")
    state = _apply_for(control, clock, 1, write=lambda: sensor.write(package=60))
    assert state["mode"] == "frozen" and state["reasons"] == ["battery"]
    assert ctl.applied_words(state).endswith("(reason: battery)")
    power["plugged"] = True
    state = _apply_for(control, clock, 11, write=lambda: sensor.write(package=60))
    assert state["worker_cap"] == 3 and state["reasons"] == ["schedule"] and len(signals.stopped) == 3


def test_a_drain_keeps_the_governors_heat_limit_and_a_stop_releases_everything(tmp_path):
    clock = Clock(at(2))
    pool = FakePool({11: True, 12: True})
    control, gov, sensor, signals, events = _governed(tmp_path, clock, pool)
    _apply_for(control, clock, 12, write=lambda: sensor.write(package=97))
    assert signals.stopped == {11, 12}
    intent.update(tmp_path, intent=intent.DRAINED_BY_OWNER, by="t", command="drain")
    state = _apply_for(control, clock, 1, write=lambda: sensor.write(package=97))
    assert control.drain and state["mode"] == "draining" and signals.stopped == {11, 12}   # still too hot
    intent.update(tmp_path, intent=intent.STOPPED_BY_OWNER, by="t", command="stop")
    state = _apply_for(control, clock, 1, write=lambda: sensor.write(package=97))
    assert control.abort and signals.stopped == set() and state["mode"] == "stopping"


def test_every_freeze_and_thaw_names_its_reason(tmp_path):
    clock = Clock(at(8, 59, day=2))
    pool = FakePool({11: True, 12: True, 13: True, 14: True})
    ram = {"free": 8.0}
    power = {"present": True, "plugged": True}
    control, gov, sensor, signals, events = _governed(
        tmp_path, clock, pool, workers_day=2, workers_night=4, rest_every_minutes=1, rest_minutes=1,
        battery_pause_after_s=10, ram_free_min_gb=2, ram=lambda: ram["free"], battery=lambda: dict(power))
    write = lambda: sensor.write(package=60)  # noqa: E731
    _apply_for(control, clock, 120, write=write)           # 09:00 schedule freeze; a rest after 1 min
    ram["free"] = 1.0
    _apply_for(control, clock, 30, write=write)
    power["plugged"] = False
    _apply_for(control, clock, 30, write=write)
    power["plugged"] = True
    _apply_for(control, clock, 15, write=write)
    _apply_for(control, clock, 40, write=lambda: sensor.write(package=97))
    reasons = {row["details"].get("reason") for row in events.rows}
    assert {"schedule", "rest", "ram", "battery", "heat"} <= reasons
    for row in events.rows:
        reason = row["details"]["reason"]
        assert row["text"].startswith((f"freeze ({reason})", f"thaw ({reason})")), row["text"]


# --- events and status ---------------------------------------------------------------------------------

def test_governor_events_reach_events_jsonl_with_their_priority_and_reason(tmp_path):
    from evodevo.campaign.events import CampaignEvents
    events = CampaignEvents(tmp_path, "c1", localcfg.normalize({"machine_id": "msi"}), notifier=None,
                            plan={"amendment3": {}})
    events.control("overheat", "freeze (heat): OVERHEAT 97 °C", ["applied: all 4 workers frozen (heat)"],
                   notify=True, priority="high", details={"reason": "heat"})
    row = json.loads((tmp_path / "events.jsonl").read_text().splitlines()[-1])
    assert row["priority"] == "high" and row["kind"] == "overheat" and row["details"]["reason"] == "heat"
    assert row["title"] == "[msi] c1: freeze (heat): OVERHEAT 97 °C" and "fire" in row["tags"]


def _campaign(tmp_path, name="c1"):
    root = tmp_path / "campaigns" / name
    root.mkdir(parents=True)
    (root / "manifest.json").write_text(json.dumps({"campaign_id": name, "status": "running",
                                                    "worker_slots": {"n_workers": 4},
                                                    "plan": {"amendment3": {"cache_enabled": True}}}))
    (root / "scheduler.pgid").write_text(f"{os.getpid()}\n")
    return root


def test_status_shows_each_limit_with_its_reason_and_the_governor_readings(tmp_path, monkeypatch, capsys):
    root = _campaign(tmp_path)
    intent.update(root, intent=intent.RUNNING, by="t", command="launch")
    clock = Clock(at(12))
    pool = FakePool({11: True, 12: True, 13: True, 14: True})
    control, gov, sensor, signals, events = _governed(root, clock, pool, workers_day=2)
    _apply_for(control, clock, 2, write=lambda: sensor.write(package=64))
    monkeypatch.setattr(ctl, "scheduler_pid", lambda campaign, table=None: os.getpid())
    lines = []
    code = ctl.main(["status", "--output-root", str(tmp_path / "campaigns"), "--campaign-id", "c1",
                     "--local-config", str(tmp_path / "absent.yaml")], out=lines.append, table=lambda: [])
    assert code == 0
    text = "\n".join(lines)
    assert "worker cap of 2 of 4 (reason: schedule)" in text
    assert "schedule: at most 2 of 4 (day hours (09:00-23:00): 2 worker(s))" in text
    assert "Governor: 64 °C (sensors.json:CPU Package)" in text and "day (2 day / 4 night workers" in text


def test_ctl_owner_events_say_reason_owner(tmp_path):
    root = _campaign(tmp_path)
    (root / "scheduler.pgid").write_text("999999\n")
    rows = []
    code = ctl.main(["freeze", "--output-root", str(tmp_path / "campaigns"), "--campaign-id", "c1",
                     "--local-config", str(tmp_path / "absent.yaml")], out=rows.append, table=lambda: [])
    assert code == 0
    event = json.loads((root / "events.jsonl").read_text().splitlines()[-1])
    assert "reason: owner" in event["body"]


# --- the Windows bridge task -------------------------------------------------------------------------

class Schtasks:
    def __init__(self, installed=True, fail=None):
        self.installed, self.fail, self.calls = installed, fail, []

    def __call__(self, argv, **kwargs):
        self.calls.append(argv)
        code = 0
        if argv[1] == "/Query" and not self.installed:
            code = 1
        if self.fail and argv[1] == self.fail:
            code = 1
        return SimpleNamespace(returncode=code, stdout="", stderr="ERROR: Access is denied." if code else "")


def test_the_bridge_task_is_run_and_ended_through_schtasks_on_windows():
    run = Schtasks()
    assert ctl.bridge_task("run", run=run, windows=True) == "temperature bridge: scheduled task 'EvoDevo sensors' started"
    assert ctl.bridge_task("end", run=run, windows=True) == "temperature bridge: scheduled task 'EvoDevo sensors' stopped"
    assert run.calls == [["schtasks", "/Query", "/TN", "EvoDevo sensors"], ["schtasks", "/Run", "/TN", "EvoDevo sensors"],
                         ["schtasks", "/Query", "/TN", "EvoDevo sensors"], ["schtasks", "/End", "/TN", "EvoDevo sensors"]]
    assert ctl.bridge_task("run", run=Schtasks(installed=False), windows=True) is None   # F7 not done yet
    assert "FAILED (ERROR: Access is denied.)" in ctl.bridge_task("end", run=Schtasks(fail="/End"), windows=True)
    assert ctl.bridge_task("run", run=run, windows=False) is None
    assert ctl.OUR_COMMAND.search("powershell.exe -File C:\\evodevo\\scripts\\win\\evodevo_sensors.ps1")


def test_resume_after_oa_starts_the_bridge_task_when_no_command_is_configured(tmp_path, monkeypatch):
    monkeypatch.setattr(ctl.platform_base, "is_windows", lambda: True)
    run = Schtasks()
    assert ctl.start_bridge(tmp_path / "absent.yaml", run=run).endswith("started")
    assert "not configured" in ctl.start_bridge(tmp_path / "absent.yaml", run=Schtasks(installed=False))


# --- owner comfort: priority -------------------------------------------------------------------------

@pytest.fixture
def a3_world(tmp_path):
    from tests.campaign.a2_helpers import make_original, make_plan
    from tests.campaign.test_a3_campaign import SPEC, _plan_with
    original = make_original(tmp_path / "orig")
    plan = make_plan(original)
    return tmp_path, _plan_with(plan, {**SPEC, "block_start_rule": None}), plan


def _scheduler(tmp_path, plan, text=None, **kwargs):
    from evodevo.campaign.scheduler import CampaignScheduler
    config = tmp_path / "local.yaml"
    config.write_text(text or "machine_id: msi\n")
    return CampaignScheduler(plan, "a3p", output_root=str(tmp_path / "out"), workers=2, mode="surrogate",
                             no_mirror=True, local_config=str(config), **kwargs)


def test_a3_workers_default_to_low_priority_and_other_plans_are_unchanged(a3_world):
    tmp_path, a3_plan, legacy_plan = a3_world
    assert _scheduler(tmp_path, a3_plan).worker_priority == "low"
    assert _scheduler(tmp_path, a3_plan, "governor:\n  worker_priority: normal\n").worker_priority == "normal"
    assert _scheduler(tmp_path, a3_plan, worker_priority="normal").worker_priority == "normal"  # explicit wins
    assert _scheduler(tmp_path, legacy_plan).worker_priority == "normal"
    assert _scheduler(tmp_path, legacy_plan).governor is None


def test_a3_scheduler_builds_its_governor_from_the_local_file_and_refuses_a_bad_block(a3_world):
    tmp_path, a3_plan, _legacy = a3_world
    governed = _scheduler(tmp_path, a3_plan, "governor:\n  enabled: true\n  workers_day: 1\n")
    assert governed.governor is not None and governed.control.governor is governed.governor
    assert governed.governor.settings["workers_day"] == 1 and str(governed.governor.zone) == "Asia/Kolkata"
    assert _scheduler(tmp_path, a3_plan, "governor:\n  enabled: false\n").governor is None
    with pytest.raises(localcfg.LocalConfigError, match="unknown key"):
        _scheduler(tmp_path, a3_plan, "governor:\n  heat_limit: 90\n")


def test_the_pool_runs_a3_workers_at_low_priority(a3_world, monkeypatch):
    tmp_path, a3_plan, _legacy = a3_world
    scheduler = _scheduler(tmp_path, a3_plan)
    seen = {}

    class Pool:
        def __init__(self, *args, **kwargs):
            seen.update(kwargs)
            raise RuntimeError("stop here")

    import evodevo.campaign.scheduler as scheduler_module
    monkeypatch.setattr(scheduler_module, "EvaluationPool", Pool)
    scheduler.mode = "real"
    with pytest.raises(RuntimeError, match="stop here"):
        scheduler._run()
    assert seen["worker_priority"] == "low" and seen["timeout_clock"] == "cpu"


# --- RAM probes -----------------------------------------------------------------------------------------

def test_free_ram_parsers_and_probe():
    assert platform_system.parse_meminfo("MemTotal: 16000000 kB\nMemFree: 1000000 kB\nMemAvailable: 4000000 kB\n") \
        == pytest.approx(4.096)
    assert platform_system.parse_meminfo("MemFree: 1000000 kB\nBuffers: 0 kB\nCached: 1000000 kB\n") \
        == pytest.approx(2.048)
    text = ("Mach Virtual Memory Statistics: (page size of 16384 bytes)\nPages free: 1000.\n"
            "Pages active: 5.\nPages inactive: 2000.\nPages speculative: 100.\nPages purgeable: 900.\n")
    assert platform_system.parse_vm_stat(text) == pytest.approx(4000 * 16384 / 1e9)
    assert platform_system.parse_vm_stat("garbage") is None
    value = platform_system.memory_available_gb()
    assert value is None or value > 0


def test_windows_free_ram_comes_from_global_memory_status(monkeypatch):
    from evodevo.platform import winapi
    monkeypatch.setattr(winapi, "memory_status", lambda: {"total": 16e9, "available": 3.5e9})
    assert platform_system.memory_available_gb("windows") == 3.5


# --- the PowerShell bridge --------------------------------------------------------------------------------

def _pwsh():
    return shutil.which("pwsh") or shutil.which("powershell")


def _bridge(tmp_path, *args):
    out = tmp_path / "out" / "sensors.json"
    result = subprocess.run([_pwsh(), "-NoProfile", "-NonInteractive", "-File", str(BRIDGE), "-Once",
                             "-Out", str(out), *map(str, args)], capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stdout + result.stderr
    return json.loads(out.read_text(encoding="utf-8"))


def test_the_bridge_script_is_ascii_and_pins_the_library():
    text = BRIDGE.read_bytes()
    assert all(byte < 128 for byte in text)
    assert b"6ebc194316536ba61af5be24508ad9fcbb2ecc685e716c12e787c79530f66bf0" in text
    setup = (REPO / "docs" / "campaign_prep" / "a3" / "WINDOWS_SETUP.md").read_text()
    for pinned in ("086d9f1b5a99e643edc2cfaaac16051685b551e4c5ac0b32a57c58c0e529c001",
                   "6ebc194316536ba61af5be24508ad9fcbb2ecc685e716c12e787c79530f66bf0",
                   "releases/download/v0.9.6/LibreHardwareMonitor.zip"):
        assert pinned in setup


@pytest.mark.skipif(_pwsh() is None, reason="needs PowerShell (pwsh) on PATH")
@pytest.mark.parametrize("sensors, package, core", [
    ([{"Name": "CPU Core #1", "Value": 71.0}, {"Name": "CPU Core #2", "Value": 78.5}, {"Name": "Core Max", "Value": 99},
      {"Name": "CPU Package", "Value": 80.0}, {"Name": "CPU Core #1 Distance to TjMax", "Value": 29.0}],
     ("CPU Package", 80.0), ("CPU Core #2", 78.5)),
    ([{"Name": "Core (Tctl/Tdie)", "Value": 88.25}, {"Name": "CCD1 (Tdie)", "Value": 84.0},
      {"Name": "CCD2 (Tdie)", "Value": 86.0}],
     ("Core (Tctl/Tdie)", 88.25), ("CCD2 (Tdie)", 86.0)),
    ([{"Name": "P-Core #1", "Value": 60.0}, {"Name": "E-Core #4", "Value": 64.0}], (None, None), ("E-Core #4", 64.0)),
])
def test_the_bridge_picks_the_package_and_hottest_core(tmp_path, sensors, package, core):
    fake = tmp_path / "fake.json"
    fake.write_text(json.dumps(sensors))
    data = _bridge(tmp_path, "-FakeSensors", fake)
    assert data["format"] == "evodevo-sensors-v1" and data["status"] == "ok"
    assert (data["package_sensor"], data["package_c"]) == package
    assert (data["hottest_core_sensor"], data["hottest_core_c"]) == core
    reading = machine.read_sensors_file(tmp_path / "out" / "sensors.json")
    expected = package[1] if package[1] is not None else core[1]
    assert reading["available"] and reading["temperature_c"] == round(expected, 1)


@pytest.mark.skipif(_pwsh() is None, reason="needs PowerShell (pwsh) on PATH")
def test_the_bridge_writes_unavailable_without_sensors_library_or_with_a_wrong_hash(tmp_path):
    fake = tmp_path / "fake.json"
    fake.write_text(json.dumps([{"Name": "Something else", "Value": 40.0}]))
    data = _bridge(tmp_path, "-FakeSensors", fake)
    assert data["status"] == "unavailable" and "PawnIO" in data["reason"] and data["package_c"] is None
    assert "bridge reports unavailable" in machine.read_sensors_file(tmp_path / "out" / "sensors.json")["reason"]
    data = _bridge(tmp_path, "-LibDir", tmp_path / "nolib")
    assert data["status"] == "unavailable" and "LibreHardwareMonitorLib.dll not found" in data["reason"]
    (tmp_path / "lib").mkdir()
    (tmp_path / "lib" / "LibreHardwareMonitorLib.dll").write_bytes(b"not the pinned library")
    data = _bridge(tmp_path, "-LibDir", tmp_path / "lib")
    assert data["status"] == "unavailable" and "sha256 mismatch" in data["reason"]


def test_the_example_governor_block_uncommented_gives_the_defaults(monkeypatch):
    monkeypatch.setitem(localcfg.GOVERNOR_DEFAULTS, "enabled", True)
    lines = (REPO / "campaign.local.yaml.example").read_text().splitlines()
    start = lines.index("# governor:")
    block = []
    for line in lines[start:]:
        if line.strip() == "#":
            break
        block.append(line[2:])
    import yaml
    text = "\n".join(block) + "\n"
    assert localcfg.governor_settings(localcfg.parse_yaml_subset(text)) == localcfg.governor_settings({})
    assert localcfg.governor_settings(yaml.safe_load(text)) == localcfg.governor_settings({})


def test_the_windows_status_view_shows_the_limits_and_their_reasons(tmp_path):
    from evodevo.campaign import a3_launch
    clock = Clock(at(12))
    pool = FakePool({11: True, 12: True, 13: True, 14: True})
    control, gov, sensor, signals, events = _governed(tmp_path, clock, pool, workers_day=2)
    _apply_for(control, clock, 2, write=lambda: sensor.write(package=66))
    lines = a3_launch.status_lines(tmp_path, "c1", now=clock(), launch={})
    text = "\n".join(lines)
    assert "Applied: running with a worker cap of 2 of 4 (reason: schedule)" in text
    assert "  schedule: at most 2 of 4" in text and "Governor: 66 °C" in text
