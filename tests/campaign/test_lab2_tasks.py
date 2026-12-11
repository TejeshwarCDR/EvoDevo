"""3.2a (LAB2-W1): install.ps1 -EnvScript FILE, for a machine whose PATH lives only in a temporary profile
(lab2): every task and shortcut runs "powershell -NoProfile -ExecutionPolicy Bypass", dot-sources FILE (an
absolute path, such as C:\\evodevo\\env.ps1) and then runs Python, so it works with only the machine PATH."""
from __future__ import annotations

import pytest

from tests.campaign.test_f7_windows_kit import NS, Sim, _runs, needs_pwsh
from tests.campaign.test_lab2_installer import _install


@needs_pwsh
def test_the_tasks_and_shortcuts_dot_source_the_environment_file(tmp_path):
    sim = Sim(tmp_path)
    env = tmp_path / "env.ps1"
    env.write_text("$env:Path = 'C:\\evodevo\\tools\\PortableGit\\cmd;' + $env:Path\n")
    result = _install(sim, "-NoAdmin", "-SkipBuild", "-EnvScript", str(env), tools=("git", "uv"), fresh=False)
    assert result.returncode == 0, result.stdout + result.stderr
    exec_ = sim.task("autoresume").find("t:Actions/t:Exec", NS)
    assert exec_.find("t:Command", NS).text.lower().endswith("powershell.exe")
    arguments = exec_.find("t:Arguments", NS).text
    assert arguments.startswith("-NoProfile -NonInteractive -ExecutionPolicy Bypass -WindowStyle Hidden -Command ")
    assert f". '{env}'; & '" in arguments and "python.exe' '" in arguments  # python.exe: the task waits for it
    assert "evodevo_actions.py' autoresume --log '" in arguments and arguments.endswith("; exit $LASTEXITCODE\"")
    backup = sim.task("backup").find("t:Actions/t:Exec/t:Arguments", NS).text
    assert f". '{env}';" in backup and "evodevo_actions.py' backup --log '" in backup
    shortcut = (tmp_path / "desk" / "EvoDevo Resume.lnk").read_text()
    assert "-ExecutionPolicy Bypass -Command" in shortcut and f". '{env}'; & '" in shortcut
    assert "evodevo_button.ps1' -Action resume" in shortcut


@needs_pwsh
def test_without_env_script_the_tasks_are_unchanged(tmp_path):
    sim = Sim(tmp_path)
    assert _install(sim, "-NoAdmin", "-SkipBuild", tools=("git", "uv"), fresh=False).returncode == 0
    exec_ = sim.task("autoresume").find("t:Actions/t:Exec", NS)
    assert exec_.find("t:Command", NS).text.endswith("pythonw.exe")
    assert "evodevo_actions.py\" autoresume --log " in exec_.find("t:Arguments", NS).text
    assert "-File" in (tmp_path / "desk" / "EvoDevo Resume.lnk").read_text()


@needs_pwsh
@pytest.mark.parametrize("bad", ["env.ps1", "missing.ps1", "it's.ps1"])
def test_env_script_must_be_an_existing_absolute_path_without_a_quote(tmp_path, bad):
    sim = Sim(tmp_path)
    path = bad if bad == "env.ps1" else str(tmp_path / bad)
    if bad == "it's.ps1":
        (tmp_path / bad).write_text("")
    result = _install(sim, "-NoAdmin", "-SkipBuild", "-EnvScript", path, tools=("git", "uv"), fresh=False)
    assert result.returncode == 1 and "-EnvScript" in result.stdout
    assert not _runs(result.log, r"schtasks")
