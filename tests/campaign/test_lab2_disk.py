"""3.2a (LAB2-W1): campaign.local.yaml disk_watch, so the low-disk alert and the dry run watch more drives than
the campaign's own (lab2: the system drive C: besides the results drive D:). Without it nothing changes."""
from __future__ import annotations

import pytest

from evodevo.campaign import a3_launch, localcfg
from tests.campaign.test_a3_notify import Clock, _events, _sent


def test_disk_watch_is_validated_and_defaults_to_nothing():
    assert localcfg.normalize({})["disk_watch"] == []
    assert localcfg.normalize({"disk_watch": ["C:\\", " D:\\ "]})["disk_watch"] == ["C:\\", "D:\\"]
    for bad in ("C:\\", [1], [""], {"c": 1}):
        with pytest.raises(localcfg.LocalConfigError, match="disk_watch"):
            localcfg.normalize({"disk_watch": bad})


def test_every_watched_drive_raises_its_own_disk_low_alert(tmp_path):
    free = {str(tmp_path / "camp"): 500.0, "C:\\": 50.0, "D:\\": 500.0}
    stream = _events(tmp_path, Clock(), disk_reader=lambda path: free[str(path)],
                     config={"disk_free_alert_gb": 10, "disk_watch": ["C:\\", "D:\\"]})
    stream.check_disk()
    assert _sent(tmp_path / "camp") == []
    free["C:\\"] = 9.0
    stream.check_disk()
    sent = _sent(tmp_path / "camp")
    assert [r["kind"] for r in sent] == ["disk_low"] and "on C:\\" in sent[0]["title"]
    free["C:\\"] = 40.0
    stream.check_disk()
    assert [r["kind"] for r in _sent(tmp_path / "camp")] == ["disk_low", "cleared"]


def test_without_disk_watch_only_the_campaign_disk_is_read(tmp_path):
    read = []
    stream = _events(tmp_path, Clock(), disk_reader=lambda path: read.append(str(path)) or 500.0)
    stream.check_disk()
    assert read == [str(tmp_path / "camp")]


def test_the_dry_run_disk_line_names_each_watched_drive(monkeypatch):
    free = {"out": 800.0, "C:\\": 13.0, "D:\\": 800.0}
    monkeypatch.setattr(a3_launch.machine, "disk_free_gb", lambda path: free[str(path)])
    config = localcfg.normalize({"disk_watch": ["C:\\", "D:\\"]})
    status, text = a3_launch.check_disk("out", config)
    assert status == "PASS" and "; C:\\: 13.0 GB; D:\\: 800.0 GB" in text
    free["C:\\"] = 9.0
    assert a3_launch.check_disk("out", config)[0] == "FAIL"
    assert a3_launch.check_disk("out", localcfg.normalize({}))[0] == "PASS"
