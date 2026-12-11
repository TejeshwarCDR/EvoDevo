"""3.2a (LAB2-W1): install.ps1 -NoAdmin, for an account without administrator rights (lab2). No Build Tools or
CMake check, no EvoGym build (the pinned PyPI wheel instead), no sensors task, LibreHardwareMonitor, PawnIO or
power-plan cap, no UAC step; only the current user's two tasks."""
from __future__ import annotations

import json
import subprocess

from tests.campaign.test_f7_windows_kit import NS, SID, WIN, Sim, _pwsh, _runs, needs_pwsh


def _install(sim, *extra, answers=(), **config):
    """install.ps1 under -Simulate, with -ExecutionPolicy Bypass (a machine whose policy is Restricted)."""
    path = sim.root / "sim.json"
    value = sim.config(**config)
    value["answers"] = list(answers) + value["answers"]  # the first match wins
    path.write_text(json.dumps(value))
    if sim.log.exists():
        sim.log.unlink()
    result = subprocess.run([_pwsh(), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File",
                             str(sim.repo / "scripts" / "win" / "install.ps1"), "-Simulate", str(path),
                             "-RepoRoot", str(sim.repo), *extra], capture_output=True, text=True, timeout=300,
                            cwd=sim.root)
    result.log = sim.log.read_text().splitlines() if sim.log.exists() else []
    return result


@needs_pwsh
def test_no_admin_installs_the_pinned_wheels_registers_the_user_tasks_and_nothing_elevated(tmp_path):
    sim = Sim(tmp_path)
    result = _install(sim, "-NoAdmin", tools=("git", "uv"))
    assert result.returncode == 0, result.stdout + result.stderr
    assert "SETUP DONE." in result.stdout and "skipped (-NoAdmin)" in result.stdout
    assert "heat_fallback: alert_only" in result.stdout
    assert "MISSING" not in result.stdout  # no Build Tools or CMake needed: nothing is built
    log = result.log
    assert not [line for line in log if line.startswith(("[elevate]", "[download]", "[acl]", "[sddl]"))]
    assert not _runs(log, r"powercfg|PawnIO|icacls|vswhere|cmake|evodevo_build_evogym")
    torch = _runs(log, r"pip install .*torch==2\.14\.0\+cpu")
    assert len(torch) == 1 and "--no-deps" in torch[0] and "--index-url https://download.pytorch.org/whl/cpu" in torch[0]
    assert len(_runs(log, r"pip install .*--no-deps -r .*requirements-windows\.txt")) == 1
    wheel = _runs(log, r"pip install .*--only-binary=:all: --require-hashes -r .*evodevo_evogym_wheel\.txt")
    assert len(wheel) == 1 and "--no-deps" in wheel[0]
    assert len(_runs(log, "check-env")) == 2
    creates = _runs(log, r"schtasks\.exe /Create /TN ")
    assert [line.split("/TN ")[1].split(" /XML")[0] for line in creates] == ["EvoDevo autoresume", "EvoDevo backup"]
    auto = sim.task("autoresume")
    assert auto.find("t:Principals/t:Principal/t:UserId", NS).text == SID
    assert auto.find("t:Principals/t:Principal/t:RunLevel", NS).text == "LeastPrivilege"
    assert auto.find("t:Triggers/t:LogonTrigger/t:UserId", NS).text == SID
    assert auto.find("t:Triggers/t:TimeTrigger/t:Repetition/t:Interval", NS).text == "PT30M"
    assert auto.find("t:Actions/t:Exec/t:Command", NS).text.endswith("pythonw.exe")


def test_the_pinned_wheel_hash_is_the_one_lab2_installed():
    text = (WIN / "install.ps1").read_text(encoding="utf-8")
    assert '$EvoGymWheelPin = "evogym==2.0.0"' in text
    assert '$EvoGymWheelSha256 = "e2c27e78f2bf90c151b8a7737d2ddfda6fbded74ac799fa8e4c84f7d51764c63"' in text


@needs_pwsh
def test_no_admin_stops_when_the_task_cannot_be_registered_and_never_asks_for_uac(tmp_path):
    sim = Sim(tmp_path)
    result = _install(sim, "-NoAdmin", "-SkipBuild", tools=("git", "uv"), fresh=False,
                      answers=[{"match": r"schtasks\.exe /Create", "code": 1, "out": "ERROR: Access is denied."}])
    assert result.returncode == 1 and "without administrator rights" in result.stdout
    assert not [line for line in result.log if line.startswith("[elevate]")]


@needs_pwsh
def test_no_admin_uninstall_has_no_elevated_part(tmp_path):
    sim = Sim(tmp_path)
    result = _install(sim, "-Uninstall", "-NoAdmin", fresh=False)
    assert result.returncode == 0, result.stdout + result.stderr
    assert not [line for line in result.log if line.startswith("[elevate]")]
    assert "-NoAdmin" in result.stdout
