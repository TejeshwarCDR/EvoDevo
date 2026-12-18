"""F3 end to end, with real processes on this machine: crash-and-resume identity,
freeze/resume of real workers (SIGSTOP), worker cap, drain, stop under 60 s,
auto-resume after a crash, and stop-oa.

Every campaign is the I2 Amendment 3 test world run by the real
CampaignScheduler in a process of its own (tests/campaign/f3_driver.py). In
"real" mode it uses the real EvaluationPool (spawned workers, CPU-time
timeouts) with deterministic debug trainings instead of PPO. Final records of
an interrupted-and-resumed campaign are compared with an uninterrupted run of
the same world: they must be identical (timing fields aside).

Processes are only ever signalled when they belong to the test (its driver's
process tree or a token in their command line), never anything else on the
machine.
"""
import json
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from evodevo.campaign import ctl, intent
from evodevo.campaign.watchdog import Watchdog
from evodevo.platform import process as platform_process
from evodevo.platform import system as platform_system
from tests.campaign.ntfy_sink import NtfySink

pytestmark = pytest.mark.skipif(os.name == "nt", reason="POSIX process control (Windows paths are mocked elsewhere)")

REPO = Path(__file__).resolve().parents[2]
DRIVER = Path(__file__).with_name("f3_driver.py")
TIMING = {"wall_clock_s", "cpu_s", "written_at", "completed_at", "finished_at", "started_at", "worker_pid", "worker_slot",
          "cpu_ids", "core_kind", "rss_mb", "peak_rss_mb", "torch_num_threads", "thread_env", "ts",
          "validation_planned_duration_s"}


IDENTITY = {"campaign_id", "source_campaign"}


def _strip(value, root=None):
    """Drop timing fields; the campaign's own directory and ID become placeholders."""
    if isinstance(value, dict):
        return {k: ("<id>" if k in IDENTITY else _strip(v, root)) for k, v in value.items() if k not in TIMING}
    if isinstance(value, list):
        return [_strip(v, root) for v in value]
    if isinstance(value, str) and root is not None and str(root) in value:
        return value.replace(str(root), "<root>")
    return value


def _rows(path):
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def final_records(root: Path) -> dict:
    """Every result record of a campaign, timing fields removed, stage rows in a fixed order."""
    records = {}
    for path in sorted(root.glob("runs/*/*/seed_*/*")):
        rel = str(path.relative_to(root))
        if path.name.endswith(".jsonl"):
            records[rel] = _strip(_rows(path), root)
        elif path.name == "run_final.json":
            records[rel] = _strip(json.loads(path.read_text()), root)
    for name in ("reeval.jsonl", "robustness.jsonl"):
        rows = _strip(_rows(root / name), root)
        records[name] = sorted(rows, key=lambda r: json.dumps([r.get("stage"), r.get("run_key"), r.get("k")]))
    journal = _strip(_rows(root / "journal.jsonl"), root)
    records["journal"] = sorted(journal, key=lambda r: json.dumps([r.get("run_key"), r.get("eval_index"),
                                                                    r.get("ppo_k")]))
    manifest = json.loads((root / "manifest.json").read_text())
    records["status"] = manifest["status"]
    records["phase_status"] = {k: v["status"] for k, v in manifest.get("phase_status", {}).items()}
    return records


class Driver:
    def __init__(self, world, name, *extra, log=None):
        self.world, self.name = Path(world), name
        command = [sys.executable, str(DRIVER), "-m", "evodevo.campaign", "--campaign-id", name,
                   "--world", str(world), *map(str, extra)]
        self.log = open(log or (self.world / f"{name}.{time.time_ns()}.log"), "w")
        self.proc = subprocess.Popen(command, cwd=REPO, env={**os.environ, "PYTHONPATH": str(REPO)},
                                     start_new_session=True, stdout=self.log, stderr=subprocess.STDOUT)
        self.code = None
        self._reaper = threading.Thread(target=self._reap, daemon=True)
        self._reaper.start()

    def _reap(self):
        self.code = self.proc.wait()

    @property
    def root(self):
        return self.world / "campaigns" / self.name

    def wait(self, timeout=300):
        self._reaper.join(timeout)
        assert self.code is not None, f"driver {self.name} still running after {timeout} s"
        return self.code

    def tree(self):
        """pids of the driver and everything below it."""
        table = platform_system.list_process_table() or []
        children = {}
        for row in table:
            children.setdefault(row["ppid"], []).append(row["pid"])
        pids, queue = set(), [self.proc.pid]
        while queue:
            pid = queue.pop()
            if pid not in pids:
                pids.add(pid)
                queue.extend(children.get(pid, ()))
        return pids

    def kill(self):
        try:
            os.killpg(self.proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass

    def close(self):
        if self.code is None:
            self.kill()
            self._reaper.join(30)
        self.log.close()


def wait_for(predicate, timeout=60, poll=0.1):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(poll)
    raise AssertionError(f"condition not met within {timeout} s")


def journal_count(root):
    return len(_rows(root / "journal.jsonl"))


def ctl_run(world, *argv, sink=None, **options):
    lines = []
    publish_calls = []

    def publish(url, **kwargs):
        publish_calls.append(kwargs)
        if sink is None:
            raise RuntimeError("no sink")
        from evodevo.campaign import ntfy
        return ntfy.publish(url, **kwargs)
    code = ctl.main([argv[0], "--output-root", str(Path(world) / "campaigns"), *argv[1:]],
                    out=lines.append, publish=publish if sink else None, **options)
    return code, lines, publish_calls


@pytest.fixture
def world(tmp_path):
    with NtfySink() as sink:
        (tmp_path / "campaign.local.yaml").write_text(sink.config_text())
        yield tmp_path, sink


@pytest.fixture(scope="module")
def reference(tmp_path_factory):
    """Uninterrupted runs of the test world: surrogate (all phases and stages) and real-pool (two phases)."""
    base = tmp_path_factory.mktemp("f3ref")
    (base / "s").mkdir()
    (base / "r").mkdir()
    surrogate = Driver(base / "s", "ref-s")
    real = Driver(base / "r", "ref-r", "--mode", "real", "--workers", "3", "--sleep", "0.02", "--phases", "2")
    try:
        assert surrogate.wait() == 0 and real.wait() == 0
        return {"surrogate": final_records(surrogate.root), "real": final_records(real.root)}
    finally:
        surrogate.close()
        real.close()


def _same_world_records(records, reference_records):
    assert records["status"] == reference_records["status"] == "complete"
    logged = sum(len(v) for k, v in records.items() if k.endswith("run_log.jsonl"))
    assert logged >= 60, "the comparison must cover real run logs"
    assert records.keys() == reference_records.keys()
    for key in records:
        assert records[key] == reference_records[key], key


# --- crash and resume ----------------------------------------------------------------------------

def test_a_scheduler_killed_mid_generation_resumes_to_identical_final_records(world, reference):
    tmp_path, _sink = world
    first = Driver(tmp_path, "crash", "--kill-at-eval", "40")
    try:
        assert first.wait() == -signal.SIGKILL
        logs = {p: len(_rows(p)) for p in first.root.glob("runs/*/*/seed_*/run_log.jsonl")}
        assert sum(logs.values()) == 40
        assert any(count % 6 for count in logs.values()), "the kill must land inside a generation"
        assert intent.read(first.root)["intent"] == intent.RUNNING  # SIGKILL: nobody could write CRASHED
    finally:
        first.close()
    resumed = Driver(tmp_path, "crash")
    try:
        assert resumed.wait() == 0
    finally:
        resumed.close()
    _same_world_records(final_records(resumed.root), reference["surrogate"])


def test_a_real_pool_killed_with_trainings_in_flight_resumes_to_identical_final_records(world, reference):
    tmp_path, _sink = world
    first = Driver(tmp_path, "crashr", "--mode", "real", "--workers", "3", "--sleep", "0.3", "--phases", "2")
    try:
        wait_for(lambda: journal_count(first.root) >= 10, timeout=120)
        state = wait_for(lambda: (intent.read_control_state(first.root) or {}).get("busy_pids"), timeout=30)
        assert state  # trainings are in flight
        first.kill()
        first.wait()
    finally:
        first.close()
    done = journal_count(first.root)
    resumed = Driver(tmp_path, "crashr", "--mode", "real", "--workers", "3", "--sleep", "0.02", "--phases", "2")
    try:
        assert resumed.wait() == 0
    finally:
        resumed.close()
    records = final_records(resumed.root)
    assert len(records["journal"]) == len(reference["real"]["journal"]) > done
    _same_world_records(records, reference["real"])


# --- freeze, cap, drain, stop ----------------------------------------------------------------------

def test_freeze_suspends_real_workers_and_resume_continues_identically(world, reference):
    tmp_path, sink = world
    run = Driver(tmp_path, "frz", "--mode", "real", "--workers", "3", "--sleep", "0.2", "--phases", "2")
    try:
        wait_for(lambda: journal_count(run.root) >= 6, timeout=120)
        code, lines, _ = ctl_run(tmp_path, "freeze", "--campaign-id", "frz", "--reason", "lecture", sink=sink)
        assert code == 0, lines
        assert "FROZEN" in lines[-1] and "3 of 3 worker processes suspended" in lines[-1]
        state = intent.read_control_state(run.root)
        assert state["mode"] == "frozen" and len(state["suspended_pids"]) == 3
        assert all(platform_process.process_state(pid) == "stopped" for pid in state["suspended_pids"])
        cpu = {pid: platform_process.cpu_seconds(pid) for pid in state["suspended_pids"]}
        before = journal_count(run.root)
        time.sleep(2.0)
        assert journal_count(run.root) == before  # nothing finishes while frozen
        assert all(platform_process.process_state(pid) == "stopped" for pid in cpu)
        # A stopped worker can still receive a final, sub-millisecond CPU
        # accounting update after the OS reports its stopped state.
        assert {pid: platform_process.cpu_seconds(pid) for pid in cpu} == pytest.approx(cpu, abs=0.001, rel=0)
        revision = intent.read(run.root)["revision"]
        again, lines2, _ = ctl_run(tmp_path, "freeze", "--campaign-id", "frz", sink=sink)
        assert again == 0 and "(unchanged)" in lines2[-1]  # idempotent: nothing changes the second time
        assert intent.read(run.root)["revision"] == revision
        code, lines, _ = ctl_run(tmp_path, "resume", "--campaign-id", "frz", sink=sink)
        assert code == 0 and "RUNNING" in lines[-1], lines
        assert all(platform_process.process_state(pid) == "running" for pid in state["suspended_pids"])
        assert run.wait() == 0
        titles = sink.titles()
        assert any("frz: freeze: FROZEN" in t for t in titles) and any("frz: resume: RUNNING" in t for t in titles)
        log = intent.read_log(run.root)
        freeze_row = next(r for r in log if r["command"] == "freeze")
        assert freeze_row["reason"] == "lecture" and "(ctl)" in freeze_row["by"] and freeze_row["changed"]
    finally:
        run.close()
    _same_world_records(final_records(run.root), reference["real"])


def test_freeze_for_a_duration_ends_by_itself(world):
    tmp_path, sink = world
    run = Driver(tmp_path, "frzfor", "--mode", "real", "--workers", "2", "--sleep", "0.1", "--phases", "1")
    try:
        wait_for(lambda: journal_count(run.root) >= 2, timeout=120)
        code, lines, _ = ctl_run(tmp_path, "freeze", "--campaign-id", "frzfor", "--for", "3s", sink=sink)
        assert code == 0 and "until" in lines[-1]
        assert intent.read(run.root)["intent"] == intent.FROZEN
        wait_for(lambda: intent.read(run.root)["intent"] == intent.RUNNING, timeout=20)
        row = intent.read_log(run.root)[-1]
        assert row["command"] == "freeze expired" and "(scheduler)" in row["by"]
        assert run.wait() == 0
        assert json.loads((run.root / "manifest.json").read_text())["status"] == "complete"
    finally:
        run.close()


def test_light_caps_running_trainings_and_normal_restores_all(world, reference):
    tmp_path, sink = world
    run = Driver(tmp_path, "cap", "--mode", "real", "--workers", "3", "--sleep", "0.25", "--phases", "2")
    try:
        wait_for(lambda: journal_count(run.root) >= 3, timeout=120)
        wait_for(lambda: len((intent.read_control_state(run.root) or {}).get("busy_pids") or ()) >= 2, timeout=30)
        code, lines, _ = ctl_run(tmp_path, "light", "--campaign-id", "cap", "--workers", "1", sink=sink)
        assert code == 0 and "worker cap of 1 of 3" in lines[-1], lines
        samples = []
        for _ in range(15):
            state = intent.read_control_state(run.root)
            running = [p for p in state["busy_pids"] if p not in state["suspended_pids"]]
            real_running = [p for p in running if platform_process.process_state(p) == "running"]
            samples.append(len(real_running))
            time.sleep(0.2)
        assert max(samples) <= 1, samples
        # extra workers are frozen (or idle), never killed
        assert all(platform_process.pid_alive(pid) for pid in state["worker_pids"])
        code, lines, _ = ctl_run(tmp_path, "normal", "--campaign-id", "cap", sink=sink)
        assert code == 0 and "all 3 workers" in lines[-1], lines
        assert run.wait() == 0
    finally:
        run.close()
    _same_world_records(final_records(run.root), reference["real"])


def test_drain_finishes_running_trainings_then_exits_and_is_not_auto_resumed(world, reference):
    tmp_path, sink = world
    run = Driver(tmp_path, "drn", "--mode", "real", "--workers", "3", "--sleep", "1.5", "--phases", "2")
    try:
        wait_for(lambda: journal_count(run.root) >= 3, timeout=120)
        wait_for(lambda: len((intent.read_control_state(run.root) or {}).get("busy_pids") or ()) >= 2, timeout=30)
        code, lines, _ = ctl_run(tmp_path, "drain", "--campaign-id", "drn", "--wait", "60", sink=sink)
        assert code == 0, lines
        assert "DRAINED_BY_OWNER" in lines[-1] and "it has exited" in lines[-1], lines
        assert run.wait(30) == 0
        manifest = json.loads((run.root / "manifest.json").read_text())
        assert manifest["status"] == "stopped"
        # running trainings finished: every journalled training belongs to a told generation or a
        # completed in-flight set; resume needs no rerun of a journalled one
        code, lines, _ = ctl_run(tmp_path, "autoresume", sink=sink)
        assert code == 0 and any("drn: nothing (DRAINED_BY_OWNER" in line for line in lines), lines
    finally:
        run.close()
    resumed = Driver(tmp_path, "drn", "--mode", "real", "--workers", "3", "--sleep", "0.02", "--phases", "2")
    try:
        assert resumed.wait() == 0
    finally:
        resumed.close()
    _same_world_records(final_records(resumed.root), reference["real"])


def test_stop_exits_within_60_s_discarding_in_flight_and_resume_is_identical(world, reference):
    tmp_path, sink = world
    # each training sleeps 600 s: only a stop that discards in-flight work can finish quickly
    run = Driver(tmp_path, "stp", "--mode", "real", "--workers", "3", "--sleep", "0.05", "--phases", "2")
    try:
        wait_for(lambda: journal_count(run.root) >= 6, timeout=120)
    finally:
        run.kill()
        run.wait()
        run.close()
    slow = Driver(tmp_path, "stp", "--mode", "real", "--workers", "3", "--sleep", "600", "--phases", "2")
    try:
        wait_for(lambda: len((intent.read_control_state(slow.root) or {}).get("busy_pids") or ()) == 3, timeout=60)
        done = journal_count(slow.root)
        started = time.monotonic()
        code, lines, _ = ctl_run(tmp_path, "stop", "--campaign-id", "stp", "--reason", "test", sink=sink)
        took = time.monotonic() - started
        assert code == 0, lines
        assert took < 60, took
        assert slow.wait(10) == 0  # a clean exit, not a kill
        assert "STOPPED_BY_OWNER" in lines[-1] and "exited cleanly" in lines[-1], lines
        assert journal_count(slow.root) == done  # the in-flight trainings were discarded
        assert json.loads((slow.root / "manifest.json").read_text())["status"] == "stopped"
        assert platform_process.group_alive(slow.proc.pid) is False  # no worker left behind
        code, lines, _ = ctl_run(tmp_path, "stop", "--campaign-id", "stp", sink=sink)
        assert code == 0 and "(unchanged)" in lines[-1] and "was not running" in lines[-1]
        code, lines, _ = ctl_run(tmp_path, "autoresume", sink=sink)
        assert any("stp: nothing (STOPPED_BY_OWNER" in line for line in lines), lines
    finally:
        slow.close()
    resumed = Driver(tmp_path, "stp", "--mode", "real", "--workers", "3", "--sleep", "0.02", "--phases", "2")
    try:
        assert resumed.wait() == 0
    finally:
        resumed.close()
    _same_world_records(final_records(resumed.root), reference["real"])


def test_ctl_resume_relaunches_a_stopped_campaign(world, reference):
    tmp_path, sink = world
    run = Driver(tmp_path, "rel", "--mode", "real", "--workers", "3", "--sleep", "0.3", "--phases", "2")
    try:
        wait_for(lambda: journal_count(run.root) >= 6, timeout=120)
        assert ctl_run(tmp_path, "stop", "--campaign-id", "rel", sink=sink)[0] == 0
        run.wait(60)
    finally:
        run.close()
    # the relaunch uses the command recorded in launch_context.json (here: the driver, fast trainings)
    context = json.loads((run.root / "launch_context.json").read_text())
    context["relaunch_argv"] = [a if a != "0.3" else "0.02" for a in context["relaunch_argv"]]
    (run.root / "launch_context.json").write_text(json.dumps(context))
    code, lines, _ = ctl_run(tmp_path, "resume", "--campaign-id", "rel", sink=sink)
    assert code == 0 and "scheduler running again" in " ".join(lines), lines
    new_pid = json.loads((run.root / "launch_context.json").read_text())["scheduler_pid"]
    wait_for(lambda: json.loads((run.root / "manifest.json").read_text())["status"] == "complete", timeout=180)
    wait_for(lambda: not ctl.running(new_pid), timeout=60)
    _same_world_records(final_records(run.root), reference["real"])


# --- auto-resume after a crash --------------------------------------------------------------------

def test_watchdog_marks_a_killed_scheduler_crashed_and_autoresume_relaunches_it(world, reference):
    tmp_path, sink = world
    run = Driver(tmp_path, "auto", "--mode", "real", "--workers", "3", "--sleep", "0.3", "--phases", "2")
    try:
        wait_for(lambda: journal_count(run.root) >= 6, timeout=120)
        run.kill()
        run.wait()
    finally:
        run.close()
    assert intent.read(run.root)["intent"] == intent.RUNNING
    # seen 10 min later: past the watchdog's relaunch grace for a freshly set intent
    dog = Watchdog(run.root, {"machine_id": "mac"}, state_path=tmp_path / "wd.json", sender=lambda *a: None,
                   clock=lambda: time.time() + 600,
                   heat_reader=lambda: {"available": False}, disk_reader=lambda p: 100.0, out=lambda line: None)
    dog.tick()
    assert intent.read(run.root)["intent"] == intent.CRASHED
    assert "(watchdog)" in intent.read(run.root)["set_by"]
    context = json.loads((run.root / "launch_context.json").read_text())
    context["relaunch_argv"] = [a if a != "0.3" else "0.02" for a in context["relaunch_argv"]]
    (run.root / "launch_context.json").write_text(json.dumps(context))
    code, lines, _ = ctl_run(tmp_path, "autoresume", sink=sink)
    assert code == 0 and any("auto: relaunch (the scheduler crashed)" in line for line in lines), lines
    assert any("auto: auto-resume: relaunched" in t for t in sink.titles())
    wait_for(lambda: json.loads((run.root / "manifest.json").read_text())["status"] == "complete", timeout=180)
    new_pid = json.loads((run.root / "launch_context.json").read_text())["scheduler_pid"]
    wait_for(lambda: not ctl.running(new_pid), timeout=60)
    code, lines, _ = ctl_run(tmp_path, "autoresume", "--campaign-id", "auto", sink=sink)
    assert any("nothing (campaign complete)" in line for line in lines), lines
    _same_world_records(final_records(run.root), reference["real"])


# --- OA mode --------------------------------------------------------------------------------------

def test_stop_oa_stops_the_a3_campaign_but_leaves_unrelated_processes_alone(world):
    tmp_path, sink = world
    token = f"f3oa{os.getpid()}"
    run = Driver(tmp_path, "oa", "--mode", "real", "--workers", "3", "--sleep", "600", "--phases", "1")
    stray = []
    try:
        wait_for(lambda: len((intent.read_control_state(run.root) or {}).get("busy_pids") or ()) == 3, timeout=60)
        # One process stands in for the matching watchdog and the other for an unrelated module.
        # Both are children of this test, so no real process can be targeted.
        for name in ("evodevo.campaign.watchdog", f"evodevo.campaign.{token}"):
            stray.append(subprocess.Popen([sys.executable, "-c", "import time; time.sleep(600)", "-m", name,
                                           "--campaign-dir", str(run.root), token], start_new_session=True))
        ours = run.tree() | {p.pid for p in stray}
        scope = lambda row: row["pid"] in ours  # noqa: E731 -- never touch anything outside this test
        started = time.monotonic()
        code, lines, _ = ctl_run(tmp_path, "stop-oa", "--campaign-id", "oa", sink=sink, scope=scope)
        assert code == 0, lines
        assert lines[-1] == "SAFE FOR OA: no EvoDevo processes running", lines
        assert any(line.startswith("watchdog loops: 1 stopped") for line in lines), lines
        assert time.monotonic() - started < 90
        watchdog, unrelated = stray
        watchdog.wait(10)
        run.wait(10)
        assert not [p for p in ours - {unrelated.pid} if ctl.running(p)]
        assert unrelated.poll() is None
        assert intent.read(run.root)["intent"] == intent.STOPPED_OA
        assert any("SAFE FOR OA" in t for t in sink.titles())
        code, lines, _ = ctl_run(tmp_path, "autoresume", sink=sink)
        assert any("oa: nothing (STOPPED_OA" in line for line in lines)
    finally:
        for proc in stray:
            if proc.poll() is None:
                proc.kill()
                proc.wait(10)
        run.close()
