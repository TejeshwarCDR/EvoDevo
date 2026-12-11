"""3.2a (LAB2-W2): Windows low-priority processes opt out of power throttling (EcoQoS); timing only."""
import sys
import types

import pytest

from evodevo.campaign import a3_launch
from evodevo.platform import base, process, winapi


def test_off_on_non_windows(monkeypatch):
    monkeypatch.setattr(base, "is_windows", lambda: False)
    assert process.power_throttling_off() == "n/a"


def test_never_raises(monkeypatch):
    monkeypatch.setattr(base, "is_windows", lambda: True)

    def refuse(pid=None):
        raise OSError("denied")
    monkeypatch.setattr(winapi, "disable_power_throttling", refuse)
    assert process.power_throttling_off(1234).startswith("failed: ")


def test_low_priority_worker_opts_out(monkeypatch):
    calls = []
    monkeypatch.setattr(base, "is_windows", lambda: True)
    monkeypatch.setattr(winapi, "set_current_priority_below_normal", lambda: calls.append("below_normal"))
    monkeypatch.setattr(winapi, "disable_power_throttling", lambda pid=None: calls.append(("off", pid)))
    record = process.apply_priority("low")
    assert record == {"level": "low", "applied": True, "windows_priority_class": "BELOW_NORMAL"}
    assert calls == ["below_normal", ("off", None)]


def test_normal_priority_unchanged(monkeypatch):
    monkeypatch.setattr(winapi, "disable_power_throttling", lambda pid=None: pytest.fail("must not be called"))
    assert process.apply_priority("normal") == {"level": "normal", "applied": False}


@pytest.mark.parametrize("priority,expected", [("low", [4321]), ("normal", [])])
def test_detached_low_priority_start_opts_out(monkeypatch, tmp_path, priority, expected):
    seen = []
    monkeypatch.setattr(base, "is_windows", lambda: True)
    monkeypatch.setattr(process, "power_throttling_off", lambda pid=None: seen.append(pid) or "off")
    monkeypatch.setattr(winapi, "CREATE_NEW_PROCESS_GROUP", 0x200, raising=False)
    fake = types.SimpleNamespace(pid=4321)
    real_start = lambda argv, **kw: fake  # noqa: E731 -- stands in for subprocess.Popen, the real start
    monkeypatch.setattr(process.subprocess, "Popen", real_start)
    pid = process.start_detached([sys.executable, "-c", "pass"], cwd=tmp_path, log_path=tmp_path / "x.log",
                                 priority=priority, popen=real_start)
    assert pid == 4321 and seen == expected
    seen.clear()  # an injected popen (tests, no real process) is never touched
    process.start_detached([sys.executable], cwd=tmp_path, log_path=tmp_path / "x.log", priority="low",
                           popen=lambda argv, **kw: fake)
    assert seen == []


def test_launch_check_warns_when_refused(monkeypatch):
    monkeypatch.setattr(process, "power_throttling_off", lambda pid=None: "failed: denied")
    status, text = a3_launch.check_power_throttling()
    assert status == "WARN" and "0.4 core" in text


def test_launch_check_warns_when_still_active(monkeypatch):
    monkeypatch.setattr(process, "power_throttling_off", lambda pid=None: "off")
    monkeypatch.setattr(winapi, "power_throttling_state", lambda pid=None: (1, 1))
    assert a3_launch.check_power_throttling()[0] == "WARN"


def test_launch_check_passes_when_off(monkeypatch):
    monkeypatch.setattr(process, "power_throttling_off", lambda pid=None: "off")
    monkeypatch.setattr(winapi, "power_throttling_state", lambda pid=None: (1, 0))
    assert a3_launch.check_power_throttling()[0] == "PASS"


@pytest.mark.skipif(not base.is_windows(), reason="real Windows API")
def test_real_api_turns_it_off():
    assert process.power_throttling_off() == "off"
    assert winapi.power_throttling_state() == (1, 0)