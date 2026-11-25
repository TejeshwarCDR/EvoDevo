"""F2: evodevo.platform.process. POSIX branches run for real; Windows branches with
evodevo.platform.base.is_windows patched to True and the ctypes calls replaced."""
from __future__ import annotations

import os
import subprocess
import sys
import time
import types

import pytest

from evodevo.platform import base, process, winapi

POSIX = os.name != "nt"


@pytest.fixture
def windows(monkeypatch):
    """Take every Windows branch; any real kernel32 call fails the test."""
    monkeypatch.setattr(base, "is_windows", lambda: True)

    def no_kernel32():
        raise AssertionError("a test reached the real kernel32")
    monkeypatch.setattr(winapi, "_kernel32", no_kernel32)
    return monkeypatch


def _dead_pid():
    child = subprocess.Popen([sys.executable, "-c", "pass"])
    child.wait()
    return child.pid


def test_spawn_is_the_only_start_method():
    assert process.spawn_context().get_start_method() == "spawn"


@pytest.mark.skipif(not POSIX, reason="POSIX behaviour")
def test_posix_liveness_and_group_are_the_i5_behaviour():
    assert process.process_group_id() == os.getpgrp()
    assert process.pid_alive(os.getpid()) is True
    assert process.pid_alive(_dead_pid()) is False
    assert process.group_alive(os.getpgrp()) is True
    for bad in (None, "x", 0, 1):
        assert process.pid_alive(bad) is None and process.group_alive(bad) is None


def test_windows_liveness_never_calls_os_kill(windows):
    # os.kill(pid, 0) is CTRL_C_EVENT on Windows: it must never be used as a probe there.
    windows.setattr(os, "kill", lambda *a: pytest.fail("os.kill used on Windows"))
    windows.setattr(os, "killpg", lambda *a: pytest.fail("os.killpg used on Windows"), raising=False)
    seen = []
    windows.setattr(winapi, "pid_alive", lambda pid: seen.append(pid) or pid == 4242)
    assert process.pid_alive(4242) is True and process.pid_alive(77) is False
    assert process.group_alive("4242") is True
    assert seen == [4242, 77, 4242]
    assert process.process_group_id() == os.getpid()


def test_process_tree_is_contained_only_on_windows(windows):
    calls = []
    windows.setattr(winapi, "create_kill_on_close_job", lambda name: calls.append(("create", name)) or 99)
    windows.setattr(winapi, "assign_current_process", lambda job: calls.append(("assign", job)))
    record = process.contain_process_tree(process.job_name("c1"))
    assert record == {"kind": "job_object", "name": "Local\\evodevo-campaign-c1", "applied": True,
                      "kill_on_close": True}
    assert calls == [("create", "Local\\evodevo-campaign-c1"), ("assign", 99)] and 99 in process._JOBS

    def refuse(job):
        raise OSError(5, "denied")
    windows.setattr(winapi, "assign_current_process", refuse)
    record = process.contain_process_tree("Local\\x")
    assert record["applied"] is False and "denied" in record["reason"]


def test_process_tree_is_untouched_on_posix(monkeypatch):
    monkeypatch.setattr(base, "is_windows", lambda: False)
    monkeypatch.setattr(winapi, "create_kill_on_close_job", lambda name: pytest.fail("job on POSIX"))
    assert process.contain_process_tree("x") is None
    assert process.keep_awake() is None


def test_windows_terminate_tree_kills_the_job_then_falls_back_to_the_pid(windows):
    calls = []
    windows.setattr(winapi, "terminate_job", lambda name: calls.append(("job", name)) or name == "J")
    windows.setattr(winapi, "terminate_pid", lambda pid: calls.append(("pid", pid)) or True)
    assert process.terminate_tree(pid=5, job="J") is True
    assert process.terminate_tree(pid=6, job="missing") is True
    assert process.terminate_tree(pid=None, job="missing") is False
    assert calls == [("job", "J"), ("job", "missing"), ("pid", 6), ("job", "missing")]


@pytest.mark.skipif(not POSIX, reason="POSIX behaviour")
def test_posix_terminate_tree_kills_the_whole_group():
    parent = subprocess.Popen([sys.executable, "-c",
                               "import subprocess, sys, time\n"
                               "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
                               "time.sleep(60)"], start_new_session=True)
    try:
        time.sleep(0.5)
        assert process.terminate_tree(pgid=parent.pid) is True
        parent.wait(timeout=10)
        deadline = time.time() + 10
        while process.group_alive(parent.pid) and time.time() < deadline:
            time.sleep(0.1)
        assert process.group_alive(parent.pid) is False
        assert process.terminate_tree(pgid=parent.pid) is False
    finally:
        if parent.poll() is None:
            parent.kill()


class _FakeProcess:
    def __init__(self, pid, log, gone=False):
        self.pid, self.log, self.gone = pid, log, gone

    def suspend(self):
        if self.gone:
            raise _FakePsutil.NoSuchProcess()
        self.log.append(("suspend", self.pid))

    def resume(self):
        if self.gone:
            raise _FakePsutil.NoSuchProcess()
        self.log.append(("resume", self.pid))


class _FakePsutil(types.ModuleType):
    class Error(Exception):
        pass

    class NoSuchProcess(Error):
        pass

    def __init__(self):
        super().__init__("psutil")
        self.log = []

    def Process(self, pid):  # noqa: N802 -- psutil's name
        log = self.log
        root = _FakeProcess(pid, log)
        root.children = lambda recursive: [_FakeProcess(pid + 1, log), _FakeProcess(pid + 2, log, gone=True)]
        return root


def test_suspend_parent_first_resume_children_first(monkeypatch):
    fake = _FakePsutil()
    monkeypatch.setitem(sys.modules, "psutil", fake)
    assert process.suspend_tree(10) == [10, 11]
    assert process.resume_tree(10) == [11, 10]
    assert fake.log == [("suspend", 10), ("suspend", 11), ("resume", 11), ("resume", 10)]


def test_suspend_without_psutil_is_a_clear_error(monkeypatch):
    monkeypatch.setitem(sys.modules, "psutil", None)
    with pytest.raises(base.PlatformError, match="psutil==7.2.2"):
        process.suspend_tree(os.getpid())


def test_priority_low_is_below_normal_on_windows(windows):
    calls = []
    windows.setattr(winapi, "set_current_priority_below_normal", lambda: calls.append("below"))
    assert process.apply_priority("low") == {"level": "low", "applied": True,
                                             "windows_priority_class": "BELOW_NORMAL"}
    assert process.apply_priority("normal") == {"level": "normal", "applied": False} and calls == ["below"]
    with pytest.raises(ValueError):
        process.apply_priority("idle")


@pytest.mark.skipif(not POSIX, reason="POSIX behaviour")
def test_priority_low_is_nice_10_on_posix_and_never_raises_it(monkeypatch):
    state = {"nice": 0, "set": []}
    monkeypatch.setattr(os, "getpriority", lambda which, who: state["nice"])
    monkeypatch.setattr(os, "setpriority", lambda which, who, value: state["set"].append(value))
    assert process.apply_priority("low") == {"level": "low", "applied": True, "nice": 10}
    state["nice"] = 15
    assert process.apply_priority("low")["nice"] == 15
    assert state["set"] == [10]

    def denied(*a):
        raise PermissionError("no")
    monkeypatch.setattr(os, "getpriority", denied)
    assert process.apply_priority("low")["applied"] is False


@pytest.mark.skipif(not POSIX, reason="real spawned workers, POSIX nice")
def test_pool_workers_run_at_nice_10_only_when_asked():
    from evodevo.campaign.scheduler import cpu_placement
    from evodevo.parallel.topology import detect_topology
    from evodevo.parallel.worker_pool import EvaluationPool
    plan, _ = cpu_placement(detect_topology(), 2, "unpinned")
    own = os.getpriority(os.PRIO_PROCESS, 0)
    for priority, expected in ((None, own), ("low", max(own, 10))):
        pool = EvaluationPool(2, plan, "real", ignore_sigint=True, shutdown_empty_pool=True,
                              worker_priority=priority)
        try:
            pids = list(pool._ppo_worker_pids)
            assert all(pids) and {os.getpriority(os.PRIO_PROCESS, pid) for pid in pids} == {expected}
        finally:
            pool.shutdown(wait=True)


def test_cpu_seconds_of_this_process_and_another():
    assert process.cpu_seconds() >= 0
    if POSIX:
        busy = subprocess.Popen([sys.executable, "-c", "import time\nt=time.time()\nwhile time.time()-t<1.5: pass\n"
                                 "time.sleep(30)"])
        try:
            time.sleep(1.8)
            assert process.cpu_seconds(busy.pid) > 0.5
        finally:
            busy.kill()
            busy.wait()
    assert process.parse_ps_time("1-02:03:04") == 93784 and process.parse_ps_time("0:01.50") == 1.5
    assert process.parse_ps_time("") is None


def test_cpu_seconds_on_windows_uses_get_process_times(windows):
    windows.setattr(winapi, "process_cpu_seconds", lambda pid: 12.5)
    assert process.cpu_seconds(os.getpid() + 1) == 12.5

    def gone(pid):
        raise OSError(87, "no such process")
    windows.setattr(winapi, "process_cpu_seconds", gone)
    assert process.cpu_seconds(os.getpid() + 1) is None


def test_start_detached_on_windows_uses_a_hidden_console_new_group_and_breakaway(windows, tmp_path):
    seen = []

    def popen(argv, creationflags, **kwargs):
        seen.append(creationflags)
        if len(seen) == 1 and creationflags & winapi.CREATE_BREAKAWAY_FROM_JOB:
            error = OSError("access denied")
            error.winerror = 5
            raise error
        assert kwargs["stdin"] is subprocess.DEVNULL and kwargs["stderr"] is subprocess.STDOUT
        return types.SimpleNamespace(pid=321)
    log = tmp_path / "logs" / "scheduler.log"
    assert process.start_detached(["py", "-m", "x"], cwd=tmp_path, log_path=log, priority="low", popen=popen) == 321
    base_flags = winapi.CREATE_NEW_PROCESS_GROUP | winapi.CREATE_NO_WINDOW | winapi.BELOW_NORMAL_PRIORITY_CLASS
    assert seen == [base_flags | winapi.CREATE_BREAKAWAY_FROM_JOB, base_flags] and log.parent.is_dir()

    def other_error(argv, creationflags, **kwargs):
        raise OSError("file not found")
    with pytest.raises(OSError, match="file not found"):
        process.start_detached(["py"], cwd=tmp_path, log_path=log, popen=other_error)


@pytest.mark.skipif(not POSIX, reason="POSIX behaviour")
def test_start_detached_on_posix_starts_a_new_session_and_logs(tmp_path):
    log = tmp_path / "out.log"
    pid = process.start_detached([sys.executable, "-c", "import os; print('pgid', os.getpgrp())"], cwd=tmp_path,
                                 log_path=log)
    deadline = time.time() + 20
    while "pgid" not in (log.read_text() if log.exists() else "") and time.time() < deadline:
        time.sleep(0.1)
    assert log.read_text().split() == ["pgid", str(pid)] and pid != os.getpgrp()


def test_stop_requests_are_watched_only_where_enabled(tmp_path):
    assert process.watch_stop_requests(tmp_path, lambda: None, enabled=False) is None
    if POSIX:
        assert process.watch_stop_requests(tmp_path, lambda: None) is None  # POSIX stops use signals
    hits = []
    thread = process.watch_stop_requests(tmp_path, lambda: hits.append(1), interval_s=0.05, enabled=True)
    assert thread.daemon
    path = process.request_stop(tmp_path, reason="test")
    deadline = time.time() + 10
    while not hits and time.time() < deadline:
        time.sleep(0.05)
    assert hits == [1] and not os.path.exists(path) and os.path.exists(path + ".handled")
    process.request_stop(tmp_path)
    assert process.clear_stop_request(tmp_path) is True and process.clear_stop_request(tmp_path) is False


def test_keep_awake_on_windows(windows):
    calls = []
    windows.setattr(winapi, "keep_system_awake", lambda: calls.append(1))
    assert process.keep_awake() == "SetThreadExecutionState" and calls == [1]


@pytest.mark.skipif(not POSIX, reason="POSIX behaviour")
def test_platform_cli_alive_and_stop(tmp_path):
    camp = tmp_path / "camp"
    camp.mkdir()
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], start_new_session=True)
    try:
        (camp / "scheduler.pgid").write_text(f"{child.pid}\n")
        run = lambda *a: subprocess.run([sys.executable, "-m", "evodevo.platform", *a], capture_output=True,  # noqa: E731
                                        text=True, timeout=60)
        assert run("alive", "--campaign-dir", str(camp)).returncode == 0
        stopped = run("stop", "--campaign-dir", str(camp), "--wait-s", "1")
        assert stopped.returncode == 1 and (camp / "stop.request").exists()
        assert "killed" in run("stop", "--campaign-dir", str(camp), "--kill").stdout
        child.wait(timeout=10)
        assert run("alive", "--campaign-dir", str(camp)).returncode == 1
    finally:
        if child.poll() is None:
            child.kill()


def test_winapi_core_record_count_and_off_windows_refusal(monkeypatch):
    def record(relationship, size=48):
        return relationship.to_bytes(4, "little") + size.to_bytes(4, "little") + bytes(size - 8)
    assert winapi.count_core_records(record(0) * 6 + record(2, 32) + record(0)) == 7
    assert winapi.count_core_records(b"") == 0
    monkeypatch.setattr(base, "is_windows", lambda: False)
    winapi._kernel32.cache_clear()
    with pytest.raises(base.PlatformError):
        winapi.pid_alive(1)
