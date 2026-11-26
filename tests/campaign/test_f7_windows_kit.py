"""F7: the Windows setup kit (scripts/win/install.ps1, evodevo_actions.py, evodevo_button.ps1,
requirements-windows.txt) and the watchdog's first-heartbeat fix.

install.ps1 runs here under PowerShell 7 (pwsh on PATH) with its -Simulate hook: native commands,
downloads, shortcuts and the UAC step are recorded instead of run, with canned answers. The real
Windows calls (schtasks, powercfg, WScript.Shell, Start-Process -Verb RunAs) run first on S2.
"""
from __future__ import annotations

import io
import json
import re
import shutil
import subprocess
import sys
import zipfile
import hashlib
import xml.etree.ElementTree as ET
from pathlib import Path
from types import SimpleNamespace

import pytest

from evodevo.campaign import ctl, intent as intent_mod
from evodevo.campaign.amend2 import RECORDED_VERSIONS

REPO = Path(__file__).resolve().parents[2]
WIN = REPO / "scripts" / "win"
INSTALL = WIN / "install.ps1"
BUTTON = WIN / "evodevo_button.ps1"
ACTIONS = WIN / "evodevo_actions.py"
MANIFEST = WIN / "requirements-windows.txt"
SETUP_DOC = REPO / "docs" / "campaign_prep" / "a3" / "WINDOWS_SETUP.md"
GUIDE = REPO / "docs" / "campaign_prep" / "a3" / "TEAM_GUIDE.md"
NS = {"t": "http://schemas.microsoft.com/windows/2004/02/mit/task"}
SID = "S-1-5-21-111-222-333-1001"


def _pwsh():
    return shutil.which("pwsh") or shutil.which("powershell")


needs_pwsh = pytest.mark.skipif(_pwsh() is None, reason="needs PowerShell (pwsh) on PATH")


def _actions():
    sys.path.insert(0, str(WIN))
    try:
        import evodevo_actions  # noqa: PLC0415
    finally:
        sys.path.remove(str(WIN))
    return evodevo_actions


# --- the manifest (R10) --------------------------------------------------------------------------------

def _lab_list():
    text = (REPO / "ENVIRONMENT_REPORT.md").read_text(encoding="utf-8")
    block = text.split("Full frozen package list", 1)[1].split("```", 2)[1]
    return [line.strip() for line in block.splitlines() if "==" in line]


def test_the_windows_manifest_is_the_lab_list_with_torch_and_evogym_moved_out_and_colorama_added():
    actions = _actions()
    lab = {actions._norm(line.split("==")[0]): line.split("==")[1] for line in _lab_list()}
    pinned = {key: version for key, (_name, version) in actions.read_manifest(MANIFEST).items()}
    assert pinned == {**lab, "colorama": "0.4.6"}
    raw = [line for line in MANIFEST.read_text(encoding="utf-8").splitlines() if line and not line.startswith("#")]
    assert all(re.fullmatch(r"[A-Za-z0-9_.-]+==[A-Za-z0-9_.+-]+", line) for line in raw)
    assert not any(line.lower().startswith(("torch", "evogym")) for line in raw)
    for name in ("torch", "numpy", "gymnasium", "stable-baselines3", "cloudpickle", "evogym"):
        assert pinned[actions._norm(name)] == RECORDED_VERSIONS[name]
    assert pinned["torch"] == "2.14.0+cpu" and pinned["tzdata"] == "2026.4" and pinned["psutil"] == "7.2.2"


def test_check_env_compares_pip_list_with_the_manifest(tmp_path):
    actions = _actions()
    wanted = actions.read_manifest(MANIFEST)
    exact = "\n".join(f"{name}=={version}" for name, version in wanted.values())
    assert actions.compare(wanted, actions.parse_freeze(exact)) == []
    drift = exact.replace("numpy==1.26.4", "numpy==2.2.6").replace("psutil==7.2.2\n", "") + "\nrich==13.0.0"
    problems = actions.compare(wanted, actions.parse_freeze(drift))
    assert problems == ["wrong version: numpy is 2.2.6, the lab has 1.26.4", "missing: psutil==7.2.2",
                        "not in the lab manifest: rich==13.0.0"]
    fake = tmp_path / "fakepy.py"
    fake.write_text(f"print(open({str(tmp_path / 'list.txt')!r}).read())\n")  # stands in for `python -m pip list`
    for text, code in ((exact, 0), (drift, 1)):
        (tmp_path / "list.txt").write_text(text)
        wrapper = tmp_path / "py"
        wrapper.write_text(f"#!/bin/sh\nexec {sys.executable} {fake}\n")
        wrapper.chmod(0o755)
        result = subprocess.run([sys.executable, str(ACTIONS), "check-env", "--python", str(wrapper)],
                                capture_output=True, text=True)
        assert result.returncode == code, result.stdout + result.stderr
        assert ("PASS" if code == 0 else "FAIL") in result.stdout


# --- the scripts ----------------------------------------------------------------------------------------

@pytest.mark.parametrize("path", [INSTALL, BUTTON, ACTIONS, MANIFEST, WIN / "backup.ps1"])
def test_the_kit_files_are_ascii_lf_and_powershell_51_compatible(path):
    data = path.read_bytes()
    assert data.isascii() and b"\r\n" not in data
    if path.suffix == ".ps1":
        text = data.decode()
        code = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))
        for token in (" ?? ", "?.", " && ", " || ", "-AsHashtable", "::new(", "clean {"):
            assert token not in code, f"{path.name}: PowerShell 7-only syntax {token!r}"


@needs_pwsh
@pytest.mark.parametrize("path", [INSTALL, BUTTON, WIN / "backup.ps1"])
def test_the_powershell_scripts_parse(path):
    command = (f"$e=$null; [void][System.Management.Automation.Language.Parser]::ParseFile('{path}',[ref]$null,"
               "[ref]$e); if ($e) { $e | % { $_.ToString() }; exit 1 }")
    result = subprocess.run([_pwsh(), "-NoProfile", "-NonInteractive", "-Command", command],
                            capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr


def test_install_pins_agree_with_the_sensor_bridge_and_windows_setup():
    install = INSTALL.read_text(encoding="utf-8")
    sensors = (WIN / "evodevo_sensors.ps1").read_text(encoding="utf-8")
    doc = SETUP_DOC.read_text(encoding="utf-8")
    pins = dict(re.findall(r'^\$(\w+) = "([^"]+)"', install, re.M))
    assert pins["PythonVersion"] == RECORDED_VERSIONS["python"] == "3.10.20"
    assert pins["TorchPin"] == "torch==" + RECORDED_VERSIONS["torch"]
    assert pins["TorchIndex"] == "https://download.pytorch.org/whl/cpu"
    assert pins["EvoGymCommit"] == RECORDED_VERSIONS["evogym_commit"]
    for key in ("LhmUrl", "LhmZipSha256", "LhmDllSha256", "PawnIoUrl", "PawnIoSha256", "EvoGymCommit"):
        assert pins[key] in doc, key
    assert pins["LhmDllSha256"] in sensors and pins["LhmZipSha256"] in sensors
    for path, commit in re.findall(r'Path = "([^"]+)"; Commit = "([0-9a-f]+)"', install):
        assert any(f"`{path}`" in line and f"`{commit}`" in line for line in doc.splitlines()), path
    assert pins["AutoresumeTask"] == "EvoDevo autoresume" and pins["SensorsTask"] == ctl.BRIDGE_TASK
    names = re.findall(r'^\s+"(EvoDevo [^"]+)"\s+= "([a-z-]+)"', install, re.M)
    assert names == [("EvoDevo Status", "status"), ("EvoDevo Freeze", "freeze"), ("EvoDevo Resume", "resume"),
                     ("EvoDevo Light mode", "light"), ("EvoDevo Stop for OA or shutdown", "stop-oa"),
                     ("EvoDevo Resume after OA", "resume-after-oa"), ("EvoDevo Backup now", "backup")]  # F10
    assert pins["BackupTask"] == "EvoDevo backup" and pins["BackupAt"] == "19:00"  # F10
    assert "$MaxProcessorStateAc = 99" in install
    assert "standby-timeout" not in install and "wuauserv" not in install  # sleep and updates: the guide's


# --- install.ps1 under -Simulate ----------------------------------------------------------------------

def _zip_with_dll(path):
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("LibreHardwareMonitorLib.dll", b"fake LHM library for the F7 simulation")
        z.writestr("HidSharp.dll", b"fake dependency")
    return hashlib.sha256(path.read_bytes()).hexdigest(), \
        hashlib.sha256(b"fake LHM library for the F7 simulation").hexdigest()


class Sim:
    """One simulated Windows laptop: a repository, ProgramData, a desktop, a task folder and a log."""

    def __init__(self, tmp_path):
        self.root = tmp_path
        self.repo = tmp_path / "repo"
        (self.repo / "scripts" / "win").mkdir(parents=True)
        for name in ("install.ps1", "evodevo_button.ps1", "evodevo_actions.py", "evodevo_sensors.ps1",
                     "requirements-windows.txt"):
            shutil.copy(WIN / name, self.repo / "scripts" / "win" / name)
        for name in ("pd", "desk", "tasks"):
            (tmp_path / name).mkdir()
        self.zip = tmp_path / "lhm.zip"
        self.zip_sha, self.dll_sha = _zip_with_dll(self.zip)
        self.pawnio = tmp_path / "PawnIO_setup.exe"
        self.pawnio.write_bytes(b"fake PawnIO installer")
        self.pawnio_sha = hashlib.sha256(self.pawnio.read_bytes()).hexdigest()
        self.log = tmp_path / "log.txt"

    def config(self, *, fresh=True, tools=("git", "cmake", "uv"), autocrlf="false", pawnio=False, current=0x64,
               check_env=None, elevated=False, scheme="381b4222-f694-41f0-9685-ff5bb260df2e",
               query_answers=None, delete_answers=None, language="en"):
        if check_env is None:
            check_env = [{"code": 1, "out": "check-env: FAIL"}, {"code": 0, "out": "check-env: PASS"}] if fresh \
                else [{"code": 0, "out": "check-env: PASS"}]
        return {"log": str(self.log), "programdata": str(self.root / "pd"), "desktop": str(self.root / "desk"),
                "task_dir": str(self.root / "tasks"), "user_sid": SID, "user_name": "LAPTOP\\owner",
                "tools": list(tools), "vs_path": "C:\\BuildTools", "pawnio_installed": pawnio, "elevated": elevated,
                "lhm_zip_sha256": self.zip_sha, "lhm_dll_sha256": self.dll_sha, "pawnio_sha256": self.pawnio_sha,
                "downloads": {
                    "https://github.com/LibreHardwareMonitor/LibreHardwareMonitor/releases/download/v0.9.6/"
                    "LibreHardwareMonitor.zip": str(self.zip),
                    "https://github.com/namazso/PawnIO.Setup/releases/download/2.1.0/PawnIO_setup.exe":
                        str(self.pawnio)},
                "answers": [
                    {"match": "config --get core.autocrlf", "out": autocrlf},
                    {"match": "config --get core.longpaths", "out": "true"},
                    {"match": "cmake --version", "out": "cmake version 4.1.2"},
                    {"match": "uv --version", "out": "uv 0.9.9"},
                    {"match": "python.exe --version", "out": "Python 3.10.20"},
                    {"match": "rev-parse HEAD", "out": RECORDED_VERSIONS["evogym_commit"]},
                    {"match": "submodule status", "out": "\n".join(
                        f" {c}0000000000000000000000000000000 {p} (heads/x)" for p, c in (
                            ("evogym/simulator/externals/pybind11", "bcb6d63c"),
                            ("evogym/simulator/externals/glfw", "df8d7bc8"),
                            ("evogym/simulator/externals/glew", "7c2b7514")))},
                    {"match": "check-env", "seq": check_env},
                    {"match": "importlib.metadata", "code": 1, "out": ""},
                    {"match": "evogym OK|import evogym", "out": "evogym OK 2.14.0+cpu 1.26.4"},
                    {"match": "/getactivescheme", "out": f"Power Scheme GUID: {scheme} (Balanced)"},
                    {"match": "/query .* SUB_PROCESSOR$", "out": (
                        "Power Setting GUID: bc5038f7-23e0-4960-96da-33abaf5935ec\n" +
                        (f"    Current AC Power Setting Index: 0x{current:08x}\n"
                         "    Current DC Power Setting Index: 0x00000064\n" if language == "en" else
                         f"    Indice secteur actuel: 0x{current:08x}\n"
                         "    Indice batterie actuel: 0x00000064\n") +
                        "Power Setting GUID: aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee\n"
                        "    Indice secteur actuel: 0x00000001\n    Indice batterie actuel: 0x00000001")},
                    {"match": "schtasks.exe /Query", **({"seq": query_answers} if query_answers else
                                                      {"code": 0 if not fresh else 1, "out": ""})},
                    *([{"match": "schtasks.exe /Delete /TN EvoDevo autoresume", "seq": delete_answers}]
                      if delete_answers else []),
                ]}

    def run(self, *extra, **config):
        path = self.root / "sim.json"
        path.write_text(json.dumps(self.config(**config)))
        if self.log.exists():
            self.log.unlink()
        result = subprocess.run([_pwsh(), "-NoProfile", "-NonInteractive", "-File",
                                 str(self.repo / "scripts" / "win" / "install.ps1"), "-Simulate", str(path),
                                 "-RepoRoot", str(self.repo), *extra],
                                capture_output=True, text=True, timeout=300, cwd=self.root)
        result.log = self.log.read_text().splitlines() if self.log.exists() else []
        return result

    def state(self):
        path = self.root / "pd" / "EvoDevo" / "install_state.json"
        return json.loads(path.read_text(encoding="utf-8-sig")) if path.exists() else None

    def task(self, name):
        return ET.fromstring((self.root / "tasks" / f"EvoDevo_{name}.xml").read_text(encoding="utf-16"))


def _runs(log, pattern):
    return [line for line in log if line.startswith("[run]") and re.search(pattern, line)]


@needs_pwsh
def test_install_on_a_fresh_laptop_does_every_step_once(tmp_path):
    sim = Sim(tmp_path)
    result = sim.run()
    assert result.returncode == 0, result.stdout + result.stderr
    assert "SETUP DONE." in result.stdout
    log = result.log
    assert _runs(log, r"uv python install 3\.10\.20$") and _runs(log, r"uv venv --python 3\.10\.20 --seed ")
    torch = _runs(log, r"pip install .*torch==2\.14\.0\+cpu")
    assert len(torch) == 1 and "--no-deps" in torch[0] and "--index-url https://download.pytorch.org/whl/cpu" in torch[0]
    reqs = _runs(log, r"pip install .*-r .*requirements-windows\.txt")
    assert len(reqs) == 1 and "--no-deps" in reqs[0]
    assert _runs(log, r"git clone -c core\.autocrlf=false https://github\.com/EvolutionGym/evogym\.git")
    assert _runs(log, "checkout " + RECORDED_VERSIONS["evogym_commit"])
    assert _runs(log, "submodule update --init evogym/simulator/externals/pybind11 "
                      "evogym/simulator/externals/glfw evogym/simulator/externals/glew$")
    assert _runs(log, r"evodevo_build_evogym\.ps1") and _runs(log, r"pip check$")
    assert len(_runs(log, "check-env")) == 2  # before (FAIL: install) and after (PASS)
    creates = _runs(log, r"schtasks\.exe /Create /TN ")
    assert [re.search(r"/TN (EvoDevo \w+)", line).group(1) for line in creates] == \
        ["EvoDevo autoresume", "EvoDevo backup", "EvoDevo sensors"]  # F10: + the daily backup task
    assert not _runs(log, r"schtasks\.exe /Run /TN EvoDevo sensors$")
    assert [line for line in log if line.startswith("[elevate]")] == ["[elevate] in-process (simulated UAC)"]
    assert _runs(log, r"PawnIO_setup\.exe$")  # not installed yet: its own installer window
    assert _runs(log, r"powercfg\.exe /setacvalueindex 381b4222-f694-41f0-9685-ff5bb260df2e SUB_PROCESSOR "
                      r"PROCTHROTTLEMAX 99$")
    assert _runs(log, r"powercfg\.exe /setactive 381b4222")
    assert not _runs(log, r"standby|hibernate|LIDACTION|wuauserv")
    shortcuts = sorted(p.name for p in (tmp_path / "desk").iterdir())
    assert shortcuts == sorted(f"{n}.lnk" for n in (
        "EvoDevo Status", "EvoDevo Freeze", "EvoDevo Resume", "EvoDevo Light mode",
        "EvoDevo Stop for OA or shutdown", "EvoDevo Resume after OA", "EvoDevo Backup now"))
    assert "-Action backup" in (tmp_path / "desk" / "EvoDevo Backup now.lnk").read_text()  # F10
    assert "-Action stop-oa" in (tmp_path / "desk" / "EvoDevo Stop for OA or shutdown.lnk").read_text()
    lhm = tmp_path / "pd" / "EvoDevo" / sim.state()["payload"] / "LibreHardwareMonitor"
    assert (lhm / "LibreHardwareMonitorLib.dll").is_file() and (lhm / "HidSharp.dll").is_file()
    assert set(json.loads((lhm / "dependencies.json").read_text())) == {"LibreHardwareMonitorLib.dll", "HidSharp.dll"}
    assert sim.state()["power"]["ac_max_processor_state"] == 100
    assert sim.state()["power"]["scheme"] == "381b4222-f694-41f0-9685-ff5bb260df2e"


@needs_pwsh
def test_the_scheduled_tasks_are_what_ctl_and_the_guide_expect(tmp_path):
    sim = Sim(tmp_path)
    assert sim.run().returncode == 0
    auto = sim.task("autoresume")
    assert auto.find("t:Principals/t:Principal/t:UserId", NS).text == SID
    assert auto.find("t:Principals/t:Principal/t:LogonType", NS).text == "InteractiveToken"
    assert auto.find("t:Principals/t:Principal/t:RunLevel", NS).text == "LeastPrivilege"
    assert auto.find("t:Triggers/t:LogonTrigger/t:UserId", NS).text == SID
    assert auto.find("t:Triggers/t:TimeTrigger/t:Repetition/t:Interval", NS).text == "PT30M"
    assert auto.find("t:Triggers/t:TimeTrigger/t:Repetition/t:Duration", NS) is None  # indefinitely
    exec_ = auto.find("t:Actions/t:Exec", NS)
    assert exec_.find("t:Command", NS).text.endswith("pythonw.exe")  # no console window every 30 min
    assert "evodevo_actions.py\" autoresume --log " in exec_.find("t:Arguments", NS).text
    assert exec_.find("t:Arguments", NS).text.endswith('autoresume.log"')
    sensors = sim.task("sensors")
    assert sensors.find("t:Principals/t:Principal/t:UserId", NS).text == "S-1-5-18"
    assert sensors.find("t:Principals/t:Principal/t:RunLevel", NS).text == "HighestAvailable"
    assert len(sensors.find("t:Triggers", NS)) == 0
    assert sensors.find("t:RegistrationInfo/t:SecurityDescriptor", NS).text == \
        f"D:(A;;FA;;;BA)(A;;FA;;;SY)(A;;GRGX;;;{SID})"  # the owner may run and end it, never change it
    assert sensors.find("t:Settings/t:ExecutionTimeLimit", NS).text == "PT0S"
    assert sensors.find("t:Settings/t:RestartOnFailure/t:Interval", NS).text == "PT1M"
    arguments = sensors.find("t:Actions/t:Exec/t:Arguments", NS).text
    payload = tmp_path / "pd" / "EvoDevo" / sim.state()["payload"]
    installed = payload / "bin" / "evodevo_sensors.ps1"
    assert str(installed) in arguments and str(sim.repo) not in arguments
    assert str(payload / "LibreHardwareMonitor") in arguments
    assert installed.read_bytes() == (WIN / "evodevo_sensors.ps1").read_bytes()
    for task in (auto, sensors):
        settings = task.find("t:Settings", NS)
        assert settings.find("t:DisallowStartIfOnBatteries", NS).text == "false"
        assert settings.find("t:StopIfGoingOnBatteries", NS).text == "false"
        assert settings.find("t:MultipleInstancesPolicy", NS).text == "IgnoreNew"
    assert ctl.BRIDGE_TASK == "EvoDevo sensors"


@needs_pwsh
def test_install_again_changes_nothing_and_keeps_the_saved_power_value(tmp_path):
    sim = Sim(tmp_path)
    assert sim.run().returncode == 0
    venv = sim.repo / ".venv" / "Scripts"
    venv.mkdir(parents=True)
    (venv / "python.exe").write_text("")
    (sim.repo / "external" / "evogym" / ".git").mkdir(parents=True)
    again = sim.run(fresh=False, pawnio=True, current=99)
    assert again.returncode == 0, again.stdout + again.stderr
    log = again.log
    assert not _runs(log, r"uv (python|venv)|pip install|git clone|evodevo_build|PawnIO_setup|setacvalueindex")
    assert not [line for line in log if line.startswith("[download]")]
    assert "already exactly the lab manifest" in again.stdout and "verified: zip" in again.stdout
    assert "original value already saved (100 %" in again.stdout
    assert sim.state()["power"]["ac_max_processor_state"] == 100  # never overwritten with 99
    assert len(_runs(log, r"schtasks\.exe /Create")) == 3  # re-registered with /F: the same definitions (F10: 3)


@needs_pwsh
def test_uninstall_removes_tasks_and_shortcuts_and_restores_the_power_setting(tmp_path):
    sim = Sim(tmp_path)
    assert sim.run().returncode == 0
    # /Query order: user part autoresume, backup (F10); elevated part sensors, autoresume, backup.
    result = sim.run("-Uninstall", fresh=False, current=99,
                     query_answers=[{"code": 0}, {"code": 0}, {"code": 0}, {"code": 1}, {"code": 1}])
    assert result.returncode == 0, result.stdout + result.stderr
    assert list((tmp_path / "desk").iterdir()) == []
    deletes = _runs(result.log, r"schtasks\.exe /Delete /TN ")
    assert sorted(re.search(r"/TN (EvoDevo \w+)", line).group(1) for line in deletes) == \
        ["EvoDevo autoresume", "EvoDevo backup", "EvoDevo sensors"]  # F10
    assert _runs(result.log, r"setacvalueindex 381b4222-f694-41f0-9685-ff5bb260df2e SUB_PROCESSOR PROCTHROTTLEMAX 100$")
    assert sim.state()["power"] is None and sim.state()["uninstalled_at"]
    assert not _runs(result.log, r"pip|uv |git clone")
    again = sim.run("-Uninstall", fresh=True)  # nothing left: idempotent
    assert again.returncode == 0 and "nothing saved, nothing to restore" in again.stdout


@needs_pwsh
def test_missing_prerequisites_print_the_fix_and_change_nothing(tmp_path):
    sim = Sim(tmp_path)
    result = sim.run(tools=("git",), autocrlf="true")
    assert result.returncode == 1
    out = result.stdout
    assert "git config --global core.autocrlf false" in out
    assert "winget install --id Kitware.CMake -e" in out and "winget install --id astral-sh.uv -e" in out
    assert "3 prerequisite(s) missing; nothing was changed" in out
    assert not _runs(result.log, r"uv |pip|schtasks|powercfg|clone") and not list((tmp_path / "desk").iterdir())


@needs_pwsh
def test_a_download_that_is_not_the_pinned_file_is_deleted_and_stops_the_setup(tmp_path):
    sim = Sim(tmp_path)
    path = tmp_path / "sim.json"
    config = sim.config()
    config["lhm_zip_sha256"] = "0" * 64
    path.write_text(json.dumps(config))
    result = subprocess.run([_pwsh(), "-NoProfile", "-NonInteractive", "-File", str(sim.repo / "scripts/win/install.ps1"),
                             "-Simulate", str(path), "-RepoRoot", str(sim.repo)], capture_output=True, text=True)
    assert result.returncode == 1 and "not the pinned" in result.stdout
    assert not list((tmp_path / "pd" / "EvoDevo").rglob("LibreHardwareMonitor.zip"))
    assert not (tmp_path / "tasks" / "EvoDevo_sensors.xml").exists()


# --- evodevo_actions.py (what the shortcuts and the autoresume task run) ---------------------------

@pytest.fixture
def campaigns(tmp_path, monkeypatch):
    """Fake unfinished A3 campaigns; ctl.main and scheduler_pid recorded/faked."""
    actions = _actions()
    calls, alive = [], set()
    made = {}

    def make(name, intent=None, cap=None, status="running", by="test", reason=None):
        directory = tmp_path / "out" / name
        directory.mkdir(parents=True)
        (directory / "manifest.json").write_text(json.dumps({"campaign_id": name, "status": status,
                                                             "plan": {"amendment3": {"design": {}}}}))
        if intent is not None or cap is not None:
            intent_mod.update(directory, intent=intent or "RUNNING", worker_cap=cap, by=by, reason=reason, command="test")
        made[name] = ctl.Campaign.at(directory)
        return made[name]

    def fake_main(argv):
        calls.append(list(argv))
        return 0
    monkeypatch.setattr(ctl, "main", fake_main)
    monkeypatch.setattr(ctl, "scheduler_pid", lambda c, **k: 4242 if c.id in alive else None)
    return SimpleNamespace(actions=actions, make=make, calls=calls, alive=alive, root=str(tmp_path / "out"))


def _verbs(calls):
    return [(c[0], c[c.index("--campaign-id") + 1] if "--campaign-id" in c else None) for c in calls]


def test_freeze_and_light_apply_to_every_unfinished_campaign(campaigns, capsys):
    a = campaigns.actions
    assert a.main(["freeze", "--output-root", campaigns.root]) == 0
    assert "Nothing to do" in capsys.readouterr().out and campaigns.calls == []
    campaigns.make("a3-msi")
    campaigns.make("a3-msi-r2")
    campaigns.make("a3-old", status="complete")
    assert a.main(["freeze", "--output-root", campaigns.root]) == 0
    assert a.main(["light", "--output-root", campaigns.root]) == 0
    assert _verbs(campaigns.calls) == [("freeze", "a3-msi"), ("freeze", "a3-msi-r2"),
                                       ("light", "a3-msi"), ("light", "a3-msi-r2")]
    assert all("--reason" in c for c in campaigns.calls)
    assert campaigns.calls[0][campaigns.calls[0].index("--reason") + 1] == "EvoDevo Freeze shortcut"


def test_resume_is_back_to_normal_whatever_the_state(campaigns, capsys):
    a = campaigns.actions
    campaigns.make("a-running")
    campaigns.alive.add("a-running")
    campaigns.make("b-frozen", intent="FROZEN")
    campaigns.alive.add("b-frozen")
    campaigns.make("c-light", cap=1)
    campaigns.alive.add("c-light")
    campaigns.make("d-oa", intent="STOPPED_OA")
    campaigns.make("e-drained", intent="DRAINED_BY_OWNER")
    campaigns.make("f-stopped", intent="STOPPED_BY_OWNER", by=intent_mod.who("ctl"),
                   reason=a.SHORTCUT_REASON["freeze"])
    campaigns.make("g-maintenance", intent="STOPPED_BY_OWNER", by="Tejeshwar@mac (ctl)",
                   reason=a.SHORTCUT_REASON["freeze"])
    assert a.main(["resume", "--output-root", campaigns.root]) == 0
    out = capsys.readouterr().out
    assert _verbs(campaigns.calls) == [("resume-after-oa", None), ("resume", "b-frozen"), ("resume", "c-light"),
                                       ("normal", "c-light"), ("resume", "f-stopped")]
    assert "a-running: already running normally; nothing to do." in out  # no "(no change)" notification
    assert "e-drained: it was told to finish and stop (drain); left alone." in out
    assert "g-maintenance: it was stopped by Tejeshwar@mac (ctl)" in out


def test_stop_oa_prints_safe_only_when_ctl_says_so(campaigns, capsys, monkeypatch):
    a = campaigns.actions
    assert a.main(["stop-oa", "--output-root", campaigns.root]) == 0
    assert "SAFE FOR OA: no EvoDevo program is running." in capsys.readouterr().out
    monkeypatch.setattr(ctl, "main", lambda argv: 1)
    assert a.main(["stop-oa", "--output-root", campaigns.root]) == 1
    out = capsys.readouterr().out
    assert "NOT SAFE FOR OA" in out and "SAFE FOR OA: no EvoDevo" not in out


def test_status_names_each_campaign_in_plain_words(campaigns, capsys):
    a = campaigns.actions
    campaigns.make("a3-acer", intent="STOPPED_OA")
    campaigns.make("a3-msi", intent="FROZEN")
    campaigns.alive.add("a3-msi")
    campaigns.make("a3-lenovo")
    assert a.main(["status", "--output-root", campaigns.root]) == 0
    out = capsys.readouterr().out
    assert "a3-acer: STOPPED FOR OA - press 'EvoDevo Resume after OA' when you are done" in out
    assert "a3-msi: PAUSED (Freeze)" in out
    assert "a3-lenovo: RUNNING - working normally (its program is not running right now" in out
    assert [c[0] for c in campaigns.calls] == ["status", "status", "status"]


def test_autoresume_with_log_writes_everything_to_the_file(campaigns, tmp_path, capsys):
    log = tmp_path / "logs" / "autoresume.log"
    assert campaigns.actions.main(["autoresume", "--output-root", campaigns.root, "--log", str(log)]) == 0
    assert capsys.readouterr().out == ""
    text = log.read_text()
    assert "--- autoresume at " in text and "> ctl autoresume --output-root" in text
    assert campaigns.calls == [["autoresume", "--output-root", campaigns.root]]


def test_autoresume_under_pythonw_without_a_console_does_not_crash(campaigns, monkeypatch):
    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(sys, "stderr", None)
    assert campaigns.actions.main(["autoresume", "--output-root", campaigns.root]) == 0


@needs_pwsh
def test_the_button_wrapper_runs_the_action_and_reports_in_plain_words(tmp_path):
    env = {"EVODEVO_CAMPAIGN_PYTHON": sys.executable, "PATH": "/usr/bin:/bin"}
    result = subprocess.run([_pwsh(), "-NoProfile", "-NonInteractive", "-File", str(BUTTON), "-Action", "status",
                             "-Watch", "0", "-NoPause"], capture_output=True, text=True, env=env, cwd=tmp_path,
                            timeout=120)
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.startswith("EvoDevo Status") and "DONE." in result.stdout
    bad = subprocess.run([_pwsh(), "-NoProfile", "-NonInteractive", "-File", str(BUTTON), "-Action", "freeze",
                          "-NoPause"], capture_output=True, text=True, timeout=60, cwd=tmp_path,
                         env={"EVODEVO_CAMPAIGN_PYTHON": str(tmp_path / "missing.exe"), "PATH": "/usr/bin:/bin"})
    assert bad.returncode == 1 and "Call Tejeshwar" in bad.stdout


def test_the_team_guide_names_the_six_shortcuts_and_the_never_list():
    text = GUIDE.read_text(encoding="utf-8")
    for name in ("EvoDevo Status", "EvoDevo Freeze", "EvoDevo Resume", "EvoDevo Light mode",
                 "EvoDevo Stop for OA or shutdown", "EvoDevo Resume after OA", "SAFE FOR OA",
                 "EvoDevo Backup now", "backup FAILED", "number on the printed copy"):  # F10
        assert name in text
    for never in ("Task Manager", "C:\\evodevo", "git", "WSL", "Hyper-V", "Docker", "VirtualBox", "power plan",
                  "20 GB"):
        assert never in text, never
    assert text.isascii()


# --- the watchdog's first heartbeat (found by the F7 rehearsal) ------------------------------------

def test_the_watchdog_holds_a_stateless_first_heartbeat_until_the_scheduler_has_started(tmp_path):
    from tests.campaign.test_f5_notify import Clock, NOW, _beating_dog
    from tests.campaign.test_a3_watchdog import _fake_campaign
    root = tmp_path / "camp"
    root.mkdir()
    clock = Clock(NOW)
    dog, beats, _sent = _beating_dog(tmp_path, clock, root=root)
    assert dog.maybe_heartbeat(NOW) is False and beats == []
    assert dog.state.get("last_heartbeat_attempt") is None  # retried on the very next tick
    assert dog.maybe_heartbeat(NOW, force=True) is True and beats[-1]["state"] is None  # --heartbeat-now still posts
    dog.state.pop("last_heartbeat_at")
    dog.state.pop("last_heartbeat_attempt")
    _fake_campaign(root, heartbeat=NOW - 5)
    assert dog.maybe_heartbeat(NOW + 60) is True and beats[-1]["state"] == "RUNNING"


@needs_pwsh
def test_s8_restores_two_schemes_and_retries_autoresume_deletion_elevated(tmp_path):
    sim = Sim(tmp_path)
    first = "381b4222-f694-41f0-9685-ff5bb260df2e"
    second = "8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c"
    assert sim.run().returncode == 0
    install = sim.run("-SkipBuild", fresh=False, pawnio=True, scheme=second, current=93, language="fr")
    assert install.returncode == 0, install.stdout + install.stderr
    assert {key: value["ac_max_processor_state"] for key, value in sim.state()["power_schemes"].items()} == {
        first: 100, second: 93}
    uninstall = sim.run("-Uninstall", fresh=False, scheme=second, delete_answers=[{"code": 5}, {"code": 0}])
    assert uninstall.returncode == 0, uninstall.stdout + uninstall.stderr
    assert len(_runs(uninstall.log, r"/Delete /TN EvoDevo autoresume")) == 2
    assert _runs(uninstall.log, f"/setacvalueindex {first} SUB_PROCESSOR PROCTHROTTLEMAX 100$")
    assert _runs(uninstall.log, f"/setacvalueindex {second} SUB_PROCESSOR PROCTHROTTLEMAX 93$")
    assert _runs(uninstall.log, f"/setactive {second}$")
    assert sim.state()["power_schemes"] is None


@needs_pwsh
def test_b3_rejects_a_changed_sensors_payload_before_registering_it(tmp_path):
    sim = Sim(tmp_path)
    script = sim.repo / "scripts/win/evodevo_sensors.ps1"
    script.write_text(script.read_text() + "\n# changed\n")
    result = sim.run("-SkipBuild")
    assert result.returncode == 1 and "edited checkout" in result.stdout
    assert not _runs(result.log, r"/Create /TN EvoDevo sensors")
