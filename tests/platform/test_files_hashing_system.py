"""F2: atomic Windows-safe files, line-ending-independent hashes, machine facts."""
from __future__ import annotations

import hashlib
import os
import subprocess
import sys
import types
from pathlib import Path

import pytest

from evodevo.platform import base, files, hashing, paths, system, winapi

REPO = Path(__file__).resolve().parents[2]
POSIX = os.name != "nt"


@pytest.fixture
def windows(monkeypatch):
    monkeypatch.setattr(base, "is_windows", lambda: True)
    return monkeypatch


# --- files --------------------------------------------------------------------------------------

def test_posix_replace_is_one_os_replace(monkeypatch):
    monkeypatch.setattr(base, "is_windows", lambda: False)
    calls = []

    def held(src, dst):
        calls.append((src, dst))
        raise PermissionError("held")
    monkeypatch.setattr(os, "replace", held)
    with pytest.raises(PermissionError):
        files.replace("a", "b", sleep=lambda s: pytest.fail("POSIX must not retry"))
    assert calls == [("a", "b")]


def test_windows_replace_retries_while_a_reader_holds_the_file(windows):
    attempts = []
    real = os.replace

    def flaky(src, dst):
        attempts.append(1)
        if len(attempts) < 4:
            raise PermissionError(13, "being used by another process")
        real(src, dst)
    windows.setattr(os, "replace", flaky)
    sleeps = []
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        src, dst = os.path.join(tmp, "a"), os.path.join(tmp, "b")
        Path(src).write_text("x")
        files.replace(src, dst, sleep=sleeps.append)
        assert Path(dst).read_text() == "x"
    assert len(attempts) == 4 and sleeps == [0.005, 0.01, 0.02]


def test_windows_replace_gives_up_after_the_timeout(windows):
    def held(src, dst):
        raise PermissionError("held")
    windows.setattr(os, "replace", held)
    with pytest.raises(PermissionError):
        files.replace("a", "b", timeout_s=0.05, sleep=lambda s: None)


def test_atomic_text_is_utf8_lf_and_leaves_no_temporary(tmp_path):
    target = tmp_path / "state.json"
    files.atomic_write_text(target, "a\nb °C ≥\n")
    assert target.read_bytes() == "a\nb °C ≥\n".encode("utf-8")
    assert os.listdir(tmp_path) == ["state.json"]


def test_atomic_write_removes_the_temporary_when_the_replace_fails(tmp_path, monkeypatch):
    def broken(src, dst):
        raise OSError("disk")
    monkeypatch.setattr(files, "replace", broken)
    with pytest.raises(OSError):
        files.atomic_write_bytes(tmp_path / "x", b"1", fsync=True)
    assert os.listdir(tmp_path) == []


def test_windows_readers_retry_permission_errors(windows, tmp_path):
    target = tmp_path / "heartbeat.json"
    target.write_text('{"ts": 1}')
    real_open = open
    attempts = []

    def flaky_open(path, mode="r", *a, **k):
        if str(path) == str(target):
            attempts.append(1)
            if len(attempts) < 3:
                raise PermissionError("mid-replace")
        return real_open(path, mode, *a, **k)
    windows.setattr("builtins.open", flaky_open)
    assert files.read_json(target, sleep=lambda s: None) == {"ts": 1} and len(attempts) == 3
    assert files.read_json(tmp_path / "missing.json", default="d") == "d"


@pytest.mark.skipif(not POSIX, reason="flock")
def test_posix_locks_exclude_a_second_holder(tmp_path):
    path = tmp_path / "lock"
    first = os.open(path, os.O_WRONLY | os.O_CREAT | files.O_NOFOLLOW)
    second = os.open(path, os.O_WRONLY)
    try:
        assert files.try_lock_exclusive(first) is True
        assert files.try_lock_exclusive(second) is False
    finally:
        os.close(first)
    try:
        assert files.try_lock_exclusive(second) is True
    finally:
        os.close(second)
    journal = tmp_path / "alerts.jsonl"
    with open(journal, "a+") as handle, files.locked(handle.fileno(), sidecar=str(journal) + ".lock"):
        other = os.open(journal, os.O_RDONLY)
        try:
            assert files.try_lock_exclusive(other) is False
        finally:
            os.close(other)
    assert not (tmp_path / "alerts.jsonl.lock").exists()  # POSIX locks the journal itself, as before


def test_windows_locks_use_msvcrt_and_a_sidecar(windows, tmp_path):
    calls = []
    fake = types.ModuleType("msvcrt")
    fake.LK_NBLCK, fake.LK_UNLCK = 2, 0
    held = {"busy": 2}

    def locking(fd, mode, nbytes):
        calls.append((mode, nbytes, os.lseek(fd, 0, os.SEEK_CUR)))
        if mode == fake.LK_NBLCK and held["busy"]:
            held["busy"] -= 1
            raise OSError("locked")
    fake.locking = locking
    windows.setitem(sys.modules, "msvcrt", fake)
    journal = tmp_path / "alerts.jsonl"
    with open(journal, "a+") as handle:
        handle.write("row\n")
        handle.flush()
        position = handle.tell()
        with files.locked(handle.fileno(), sidecar=str(journal) + ".lock", poll_s=0):
            assert handle.tell() == position  # the journal descriptor is not touched
    assert (tmp_path / "alerts.jsonl.lock").exists()
    assert calls == [(2, 1, 0)] * 3 + [(0, 1, 0)]
    fd = os.open(tmp_path / "summary.lock", os.O_WRONLY | os.O_CREAT)
    try:
        held["busy"] = 1
        assert files.try_lock_exclusive(fd) is False and files.try_lock_exclusive(fd) is True
    finally:
        os.close(fd)


# --- hashing ------------------------------------------------------------------------------------

def test_text_hash_ignores_crlf_and_equals_the_raw_hash_for_lf(tmp_path):
    lf, crlf = tmp_path / "a.yaml", tmp_path / "b.yaml"
    lf.write_bytes(b"x: 1\ny: [2, 3]\n")
    crlf.write_bytes(b"x: 1\r\ny: [2, 3]\r\n")
    assert hashing.file_sha256(lf) == hashing.file_sha256(crlf) == hashlib.sha256(lf.read_bytes()).hexdigest()
    assert hashing.has_crlf(crlf) and not hashing.has_crlf(lf)


def test_binary_files_and_lone_cr_are_hashed_as_they_are(tmp_path):
    data = b"\x00\r\n\x01\r"
    (tmp_path / "x.npz").write_bytes(data)
    assert hashing.file_sha256(tmp_path / "x.npz") == hashlib.sha256(data).hexdigest()
    (tmp_path / "t.md").write_bytes(b"a\rb\r\n")
    assert hashing.file_sha256(tmp_path / "t.md") == hashlib.sha256(b"a\rb\n").hexdigest()
    assert hashing.file_sha256(tmp_path / "t.md", text=False) == hashlib.sha256(b"a\rb\r\n").hexdigest()


def test_a_crlf_split_across_read_blocks_is_still_one_line_ending(tmp_path, monkeypatch):
    monkeypatch.setattr(hashing, "_BLOCK", 3)
    (tmp_path / "a.json").write_bytes(b"ab\r\ncd\r\r\n\r")
    assert hashing.file_sha256(tmp_path / "a.json") == hashlib.sha256(b"ab\ncd\r\n\r").hexdigest()
    monkeypatch.setattr(hashing, "_BLOCK", 2)
    (tmp_path / "b.json").write_bytes(b"a\r\nb")
    assert hashing.has_crlf(tmp_path / "b.json")


def test_every_tracked_text_file_hashes_exactly_as_before():
    """No recorded hash can move: for LF content the normalised hash is the raw one."""
    names = subprocess.run(["git", "ls-files", "-z"], cwd=REPO, capture_output=True, check=True).stdout
    checked = 0
    for name in filter(None, names.decode().split("\0")):
        path = REPO / name
        if hashing.is_text_path(name) and path.is_file() and path.stat().st_size < 5_000_000:
            assert hashing.file_sha256(path) == hashlib.sha256(path.read_bytes()).hexdigest(), name
            checked += 1
    assert checked > 500


def test_amendment_hash_helpers_are_line_ending_independent(tmp_path):
    from evodevo.campaign.amend2 import sha256_file
    from evodevo.extension import amend2 as ext_amend2
    from evodevo.extension.a3_io import sha256
    (tmp_path / "a.md").write_bytes(b"# A\n\nbody\n")
    (tmp_path / "b.md").write_bytes(b"# A\r\n\r\nbody\r\n")
    for function in (sha256, sha256_file, ext_amend2._sha256):
        assert function(tmp_path / "a.md") == function(tmp_path / "b.md")


def test_tracked_crlf_files_finds_only_crlf_working_copies(tmp_path):
    def git(*args):
        subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True)
    git("init", "-q")
    git("config", "core.autocrlf", "false")
    (tmp_path / "a.py").write_bytes(b"x = 1\n")
    (tmp_path / "b.yaml").write_bytes(b"a: 1\n")
    (tmp_path / "c.bin").write_bytes(b"\r\n")
    git("add", ".")
    assert hashing.tracked_crlf_files(tmp_path) == []
    (tmp_path / "b.yaml").write_bytes(b"a: 1\r\n")
    (tmp_path / "untracked.json").write_bytes(b"{}\r\n")
    assert hashing.tracked_crlf_files(tmp_path) == ["b.yaml"]


def test_gitattributes_forces_lf_for_the_six_types():
    text = (REPO / ".gitattributes").read_text()
    for pattern in hashing.LF_FORCED_PATTERNS:
        assert f"{pattern}" in text
    names = ["a.py", "a.yaml", "a.json", "a.md", "a.sh", "a.ps1"]
    out = subprocess.run(["git", "check-attr", "eol", "--", *names], cwd=REPO, capture_output=True, text=True,
                         check=True).stdout
    assert out.count("eol: lf") == 6


# --- system and paths ---------------------------------------------------------------------------

def test_battery_from_windows_power_status():
    on_battery = system.battery_from_windows({"ac_line": 0, "battery_flag": 1, "percent": 64, "seconds_left": 3600})
    assert on_battery == {"present": True, "percent": 64.0, "plugged": False, "seconds_left": 3600,
                          "source": "GetSystemPowerStatus"}
    assert system.battery_from_windows({"ac_line": 1, "battery_flag": 128, "percent": 255})["present"] is False
    assert system.battery_from_windows({"ac_line": 255, "battery_flag": 8, "percent": 255})["plugged"] is None


def test_battery_dispatch_per_platform(windows, tmp_path):
    windows.setattr(winapi, "power_status", lambda: {"ac_line": 1, "battery_flag": 8, "percent": 99,
                                                     "seconds_left": None})
    assert system.battery()["plugged"] is True
    windows.setattr(base, "is_windows", lambda: False)
    supply = tmp_path / "BAT0"
    supply.mkdir()
    (supply / "type").write_text("Battery\n")
    (supply / "capacity").write_text("42\n")
    (supply / "status").write_text("Discharging\n")
    ac = tmp_path / "AC"
    ac.mkdir()
    (ac / "type").write_text("Mains\n")
    (ac / "online").write_text("0\n")
    assert system.battery("linux", sysfs_root=str(tmp_path))["percent"] == 42.0
    assert system.battery("linux", sysfs_root=str(tmp_path))["plugged"] is False
    assert system.battery("linux", sysfs_root=str(tmp_path / "none"))["present"] is False
    pmset = types.SimpleNamespace(stdout="Now drawing from 'AC Power'\n -InternalBattery-0 (id=1)\t87%; charged;")
    mac = system.battery("macos", runner=lambda *a, **k: pmset)
    assert mac["percent"] == 87.0 and mac["plugged"] is True
    assert system.battery("other")["present"] is False


def test_physical_cores_on_windows_and_fallback(windows):
    windows.setattr(winapi, "physical_core_count", lambda: 10)
    assert system.physical_cores() == 10

    def broken():
        raise OSError("x")
    windows.setattr(winapi, "physical_core_count", broken)
    assert system.physical_cores() == (os.cpu_count() or 1)


def test_windows_process_list_with_psutil_and_with_powershell(windows):
    fake = types.ModuleType("psutil")
    fake.Error = Exception
    fake.process_iter = lambda attrs: [types.SimpleNamespace(info={"pid": 7, "cmdline": ["py", "-m", "x"]}),
                                       types.SimpleNamespace(info={"pid": 8, "cmdline": None})]
    windows.setitem(sys.modules, "psutil", fake)
    assert system.list_processes() == [(7, "py -m x"), (8, "")]
    windows.setitem(sys.modules, "psutil", None)
    seen = []

    def runner(command, **kwargs):
        seen.append(command[0])
        return types.SimpleNamespace(stdout="4 System\n123 python -m evodevo.campaign --x\n")
    assert system.list_processes(runner=runner) == [(4, "System"), (123, "python -m evodevo.campaign --x")]
    assert seen == ["powershell"]


def test_machine_reexports_the_platform_layer():
    from evodevo.campaign import machine
    from evodevo.platform import process
    assert machine.pid_alive is process.pid_alive and machine.group_alive is process.group_alive
    assert machine.disk_free_gb is system.disk_free_gb and machine.physical_cores is system.physical_cores
    # F4: Windows heat comes from the temperature bridge's sensors.json; without one it is "no reading".
    heat = machine.read_heat("windows", sensors_file=str(REPO / "does" / "not" / "exist" / "sensors.json"))
    assert heat["available"] is False and heat["hot"] is False and "does not exist" in heat["reason"]
    assert machine.platform_kind() == base.kind()
    assert system.disk_free_gb(REPO / "does" / "not" / "exist") > 0


def test_campaign_file_names_are_the_ones_the_runtime_uses(tmp_path):
    from evodevo.campaign import events
    camp = paths.CampaignFiles.at(tmp_path, "c1")
    assert camp.heartbeat == tmp_path / "c1" / events.HEARTBEAT_FILE
    assert camp.scheduler_pgid.name == "scheduler.pgid" and camp.manifest.name == "manifest.json"
    assert paths.scheduler_log("c1", tmp_path) == tmp_path / "results" / "a3" / "logs" / "c1" / "scheduler.log"
