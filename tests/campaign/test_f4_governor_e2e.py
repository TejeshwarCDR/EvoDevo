"""F4 end to end on a real worker pool: a fake sensors.json heats up and cools down
while the I2 Amendment 3 test world runs (tests/campaign/f3_driver.py, real
EvaluationPool, deterministic debug trainings). The governor freezes half the
workers, then all of them (overheat), then thaws them one by one; the campaign
completes, and its final records are identical to an uninterrupted run. No
training is killed: frozen workers are SIGSTOPped and continue unchanged.
"""
import json
import os
import threading
import time

import pytest

from evodevo.campaign import intent
from evodevo.platform import process as platform_process
from tests.campaign.ntfy_sink import NtfySink
from tests.campaign.test_f3_resilience import (  # noqa: F401 -- reference is a fixture
    Driver, _rows, _same_world_records, final_records, journal_count, reference, wait_for)

pytestmark = pytest.mark.skipif(os.name == "nt", reason="POSIX process control (Windows paths are mocked elsewhere)")


class HeatSource:
    """Rewrites sensors.json four times a second with the current temperature, like the bridge."""

    def __init__(self, path, temperature=60.0):
        self.path, self.temperature = path, temperature
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def _run(self):
        while not self._stop.is_set():
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps({"format": "evodevo-sensors-v1", "status": "ok", "ts": time.time(),
                                       "package_c": self.temperature, "package_sensor": "CPU Package",
                                       "hottest_core_c": self.temperature + 2, "hottest_core_sensor": "CPU Core #1"}))
            os.replace(tmp, self.path)
            self._stop.wait(0.25)

    def __enter__(self):
        self._run_once = None
        self._thread.start()
        return self

    def __exit__(self, *exc):
        self._stop.set()
        self._thread.join(5)


GOVERNOR = """governor:
  enabled: true
  sensors_file: {sensors}
  heat_half_for_s: 3
  heat_all_for_s: 1
  heat_thaw_after_s: 1
  sensor_sample_s: 0.25
  rest_every_minutes: 0
  workers_day: 8
  workers_night: 8
  battery_pause_after_s: null
  ram_free_min_gb: 0
"""


def _decoded(title):
    """ntfy titles go out RFC 2047-encoded when they are not ASCII (°C)."""
    from email.header import decode_header
    return "".join(part.decode(charset or "ascii") if isinstance(part, bytes) else part
                   for part, charset in decode_header(title or ""))


def _state(root):
    return intent.read_control_state(root) or {}


def test_heat_freezes_half_then_all_then_thaws_and_the_records_are_identical(tmp_path, reference):
    sensors = tmp_path / "sensors.json"
    with NtfySink() as sink, HeatSource(sensors) as heat:
        (tmp_path / "campaign.local.yaml").write_text(sink.config_text(extra=GOVERNOR.format(sensors=sensors)))
        run = Driver(tmp_path, "hot", "--mode", "real", "--workers", "3", "--sleep", "1.0", "--phases", "2")
        try:
            wait_for(lambda: journal_count(run.root) >= 3, timeout=120)
            wait_for(lambda: "governor" in _state(run.root), timeout=30)
            assert not _state(run.root).get("limits")
            heat.temperature = 92.0
            wait_for(lambda: (_state(run.root).get("limits") or {}).get("heat", {}).get("cap") in (1, 2), timeout=30)
            state = _state(run.root)
            assert state["reasons"] == ["heat"] and state["mode"] == "running"
            assert all(platform_process.pid_alive(pid) for pid in state["worker_pids"])   # frozen, not killed
            heat.temperature = 97.0
            wait_for(lambda: _state(run.root).get("mode") == "frozen", timeout=30)
            state = _state(run.root)
            assert state["reasons"] == ["heat"] and len(state["suspended_pids"]) == 3
            assert all(platform_process.process_state(pid) == "stopped" for pid in state["suspended_pids"])
            time.sleep(0.5)  # a result that finished just before the freeze may still be journalled
            cpu = {pid: platform_process.cpu_seconds(pid) for pid in state["suspended_pids"]}
            before = journal_count(run.root)
            time.sleep(2.0)
            assert journal_count(run.root) == before                                      # nothing finishes
            assert {pid: platform_process.cpu_seconds(pid) for pid in cpu} == cpu         # no CPU time used
            heat.temperature = 70.0
            wait_for(lambda: _state(run.root).get("mode") == "running"
                     and not _state(run.root).get("limits"), timeout=60)
            assert run.wait() == 0
        finally:
            run.close()
        titles = [_decoded(t) for t in sink.titles()]
    events = [row for row in _rows(run.root / "events.jsonl") if (row.get("details") or {}).get("reason") == "heat"]
    kinds = [row["kind"] for row in events]
    assert kinds[0] == "governor_freeze" and "overheat" in kinds and kinds[-1] == "governor_thaw"
    assert [row["details"]["new"] for row in events if row["kind"] == "governor_freeze"][0] == 2   # half of 3 running
    overheat = next(row for row in events if row["kind"] == "overheat")
    assert overheat["priority"] == "high" and "OVERHEAT 97 °C" in overheat["title"]
    thaws = [row["details"]["new"] for row in events if row["kind"] == "governor_thaw"]
    assert thaws == [1, 2, None]                                                          # one worker at a time
    assert any("hot: freeze (heat): 92 °C" in t for t in titles) and any("OVERHEAT" in t for t in titles)
    assert any("hot: thaw (heat)" in t for t in titles)
    _same_world_records(final_records(run.root), reference["real"])
