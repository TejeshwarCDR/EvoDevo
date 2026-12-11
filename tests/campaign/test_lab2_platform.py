"""3.2a: a plan derived with launch profile windows (lab2) may run on native Windows; nothing else changes."""
import pytest

from evodevo.campaign import a3_launch, amend2


@pytest.fixture
def env(monkeypatch):
    def set_platform(system, arch="AMD64"):
        monkeypatch.setattr(a3_launch.platform, "system", lambda: system)
        monkeypatch.setattr(a3_launch.platform, "machine", lambda: arch)
    monkeypatch.setattr(amend2, "installed_versions", lambda root: dict(amend2.RECORDED_VERSIONS))
    return set_platform


def _platform_problems(design, machine):
    problems, _observed = a3_launch.production_environment(design, {"machine_id": machine})
    return [p for p in problems if "cannot run on" in p]


def test_lab2_windows_profile_runs_on_windows(env):
    env("Windows")
    assert _platform_problems({"machine": "lab2", "format_version": 2, "launch_profile": "windows"}, "lab2") == []


def test_windows_profile_plan_still_refused_on_linux(env):
    env("Linux", "x86_64")
    assert _platform_problems({"machine": "lab2", "format_version": 2, "launch_profile": "windows"}, "lab2")


@pytest.mark.parametrize("profile", ["lab", "wsl", None])
def test_other_profiles_unchanged(env, profile):
    design = {"machine": "lab", "format_version": 2, **({"launch_profile": profile} if profile else {})}
    env("Windows")
    assert _platform_problems(design, "lab")
    env("Linux", "x86_64")
    assert _platform_problems(design, "lab") == []


def test_laptops_unchanged(env):
    env("Windows")
    assert _platform_problems({"machine": "msi", "format_version": 2}, "msi") == []