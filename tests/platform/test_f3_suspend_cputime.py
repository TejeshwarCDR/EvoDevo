"""F3 platform pieces: suspend/resume of single processes (real SIGSTOP on POSIX,
mocked psutil on Windows), CPU-time timeouts (fake clock and real), the pool's
CPU-time vs wall-clock timeout, process table and boot time."""
import os
import signal
import subprocess
import sys
import threading
import time

import pytest

from evodevo.platform import base, cputime, process, system

POSIX = pytest.mark.skipif(os.name == "nt", reason="real SIGSTOP path")
BUSY = "import time\nend = time.process_time() + {cpu}\nwhile time.process_time() < end: pass\nprint('done', flush=True)"


def _busy_child(cpu_s=30.0):
    return subprocess.Popen([sys.executable, "-c", BUSY.format(cpu=cpu_s)], stdout=subprocess.PIPE, text=True)


# --- suspend / resume ----------------------------------------------------------------------------

@POSIX
def test_sigstop_suspends_a_real_child_which_uses_no_cpu_until_resumed():
    child = _busy_child()
    try:
        time.sleep(0.5)
        assert process.process_state(child.pid) == "running"
        assert process.suspend_pid(child.pid) is True
        time.sleep(0.2)
        assert process.process_state(child.pid) == "stopped"
        frozen_cpu = process.cpu_seconds(child.pid)
        time.sleep(1.0)
        assert process.cpu_seconds(child.pid) == pytest.approx(frozen_cpu, abs=0.02)
        assert process.suspend_pid(child.pid) is True  # idempotent
        assert process.resume_pid(child.pid) is True
        time.sleep(0.5)
        assert process.process_state(child.pid) == "running"
        assert process.cpu_seconds(child.pid) > frozen_cpu + 0.2
        assert process.resume_pid(child.pid) is True  # idempotent
    finally:
        child.kill()
        child.wait()
    assert process.suspend_pid(child.pid) is False and process.resume_pid(child.pid) is False  # gone
    assert process.process_state(child.pid) is None


class FakeProcess:
    calls = []

    def __init__(self, pid):
        if pid == 999:
            raise FakePsutil.NoSuchProcess(pid)
        self.pid = pid

    def suspend(self):
        FakeProcess.calls.append(("suspend", self.pid))

    def resume(self):
        FakeProcess.calls.append(("resume", self.pid))


class FakePsutil:
    class NoSuchProcess(Exception):
        pass

    Process = FakeProcess


def test_windows_suspend_and_resume_go_through_psutil_and_never_signal(monkeypatch):
    FakeProcess.calls = []
    monkeypatch.setattr(base, "is_windows", lambda: True)
    monkeypatch.setattr(process, "_psutil", lambda: FakePsutil)
    monkeypatch.setattr(os, "kill", lambda *a: pytest.fail("os.kill must not be used on Windows"))
    assert process.suspend_pid(41) is True and process.resume_pid(41) is True
    assert process.suspend_pid(999) is False and process.resume_pid(999) is False
    assert FakeProcess.calls == [("suspend", 41), ("resume", 41)]
    monkeypatch.setattr(process, "_psutil", lambda: None)
    with pytest.raises(base.PlatformError, match="psutil"):
        process.suspend_pid(41)


# --- CPU-time timeouts ----------------------------------------------------------------------------

class FakeCpu:
    def __init__(self):
        self.value = 100.0

    def __call__(self):
        return self.value


def test_cpu_timeout_fires_on_cpu_time_only_with_a_fake_clock():
    cpu = FakeCpu()
    raised = []
    watch = cputime.CpuTimeout(10.0, cpu_clock=cpu, thread_id=7, raiser=lambda tid, exc: raised.append((tid, exc)),
                               start_thread=False).start()
    # wall time passes, but the process is frozen or asleep: no CPU time, no timeout
    for _ in range(100):
        assert watch.check() is False
    cpu.value += 9.99
    assert watch.check() is False and raised == []
    cpu.value += 0.02
    assert watch.check() is True
    assert raised == [(7, cputime.CpuTimeLimitExceeded)]
    assert watch.check() is True and len(raised) == 1  # raised once
    watch.cancel()
    assert raised[-1] == (7, None)  # a pending raise is withdrawn on cancel
    assert "CPU time" in watch.message


def test_cpu_timeout_that_never_fires_is_cancelled_cleanly():
    cpu = FakeCpu()
    raised = []
    watch = cputime.CpuTimeout(5.0, cpu_clock=cpu, interval_s=0.01, raiser=lambda tid, exc: raised.append(exc)).start()
    time.sleep(0.1)
    watch.cancel()
    cpu.value += 100.0
    time.sleep(0.05)
    assert raised == [] and not watch.fired
    with pytest.raises(ValueError):
        cputime.CpuTimeout(0)


def test_cpu_timeout_interrupts_a_busy_thread_but_not_a_sleeping_one():
    with pytest.raises(cputime.CpuTimeLimitExceeded):
        with cputime.CpuTimeout(0.3, interval_s=0.05):
            end = time.time() + 20
            while time.time() < end:
                pass
    started = time.time()
    with cputime.CpuTimeout(0.3, interval_s=0.05) as watch:
        for _ in range(20):
            time.sleep(0.05)  # 1 s of wall time, almost no CPU
    assert not watch.fired and time.time() - started >= 1.0


@POSIX
def test_a_frozen_child_is_not_timed_out_for_its_frozen_time():
    """1 s of CPU work with a 2 s CPU budget, frozen for 3 s in the middle: completes."""
    code = ("import time, sys\nsys.path.insert(0, %r)\nfrom evodevo.platform.cputime import CpuTimeout\n"
            "with CpuTimeout(2.0, interval_s=0.05):\n"
            "    end = time.process_time() + 1.0\n    while time.process_time() < end: pass\n"
            "print('completed', flush=True)\n") % os.getcwd()
    child = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    time.sleep(0.4)
    started = time.time()
    process.suspend_pid(child.pid)
    time.sleep(3.0)
    process.resume_pid(child.pid)
    out, err = child.communicate(timeout=30)
    assert child.returncode == 0, err
    assert out.strip() == "completed" and time.time() - started >= 3.0


# --- the pool: CPU time for Amendment 3, wall clock otherwise --------------------------------------

def _debug_task(sleep_s):
    from evodevo.evaluation.ppo_runner import PPOTask
    task = PPOTask("r", "direct", "Walker-v0", 0, 0, 0, 0, 0, None, None, 1, 1, None)
    task.debug_meta = {"sleep_s": sleep_s, "fitness": 1.5}
    return task


@pytest.mark.parametrize("clock, completes", [("cpu", True), ("wall", hasattr(signal, "setitimer") is False)])
def test_pool_timeout_clock_cpu_ignores_idle_time_and_wall_keeps_the_old_timeout(clock, completes):
    from evodevo.parallel.topology import AffinityPlan
    from evodevo.parallel.worker_pool import EvaluationPool

    plan = AffinityPlan(n_workers=1, slots=((0,),), oversubscribed=False, allocation_order=(0,))
    with EvaluationPool(1, plan, "real", max_retries=0, timeout_clock=clock) as pool:
        pool.submit_ppo_task(_debug_task(1.5), timeout_s=0.5)
        task, result = pool.next_ppo_result()
    if completes:
        assert result.completed and result.fitness == 1.5
    else:
        assert not result.completed and "timed out" in (result.error or result.reason)


def test_pool_refuses_an_unknown_timeout_clock():
    from evodevo.parallel.topology import AffinityPlan
    from evodevo.parallel.worker_pool import EvaluationPool

    plan = AffinityPlan(n_workers=1, slots=((0,),), oversubscribed=False, allocation_order=(0,))
    with pytest.raises(ValueError, match="timeout_clock"):
        EvaluationPool(1, plan, "real", timeout_clock="monotonic")


def test_a_cpu_timeout_in_a_worker_is_an_infra_failure_naming_cpu_time():
    from evodevo.parallel import worker_pool

    class Busy:
        debug_meta = None
        validation_meta = None

    def busy_eval(task):
        end = time.time() + 30
        while time.time() < end:
            pass

    import evodevo.evaluation.ppo_runner as runner
    original = runner.evaluate_ppo_task
    runner.evaluate_ppo_task = busy_eval
    try:
        result = worker_pool._run_ppo_task(Busy(), 0.3, 0, "cpu")
    finally:
        runner.evaluate_ppo_task = original
    assert not result.completed
    assert result.reason.startswith("infra_failure: TimeoutError: ") and "CPU time" in result.reason


# --- process table, boot time ------------------------------------------------------------------------

@POSIX
def test_process_table_has_parent_and_group_and_boot_time_is_in_the_past():
    rows = {row["pid"]: row for row in system.list_process_table()}
    me = rows[os.getpid()]
    assert me["ppid"] == os.getppid() and me["pgid"] == os.getpgrp() and "python" in me["command"].lower()
    boot = system.boot_time()
    assert boot is not None and boot < time.time() - 60


def test_windows_process_table_and_boot_time_without_ps(monkeypatch):
    monkeypatch.setattr(base, "is_windows", lambda: True)
    import builtins
    real_import = builtins.__import__

    def no_psutil(name, *args, **kwargs):
        if name == "psutil":
            raise ImportError(name)
        return real_import(name, *args, **kwargs)
    monkeypatch.setattr(builtins, "__import__", no_psutil)

    def runner(command, **kwargs):
        assert command[0] == "powershell" and "ParentProcessId" in command[-1]
        return subprocess.CompletedProcess(command, 0, stdout="10 4 C:\\py.exe -m evodevo.campaign\n11 10\n", stderr="")
    rows = system.list_process_table(runner=runner)
    assert rows == [{"pid": 10, "ppid": 4, "pgid": None, "command": "C:\\py.exe -m evodevo.campaign"},
                    {"pid": 11, "ppid": 10, "pgid": None, "command": ""}]
    from evodevo.platform import winapi
    monkeypatch.setattr(winapi, "uptime_seconds", lambda: 3600.0)
    assert system.boot_time(now=10_000.0) == 6400.0
