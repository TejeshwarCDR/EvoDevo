"""Amendment 3 (I5): the portable launcher's dry-run checklist and argument
refusals. No campaign is started; the notifier test goes to a fake sink."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from evodevo.campaign import a3_launch
from tests.campaign.ntfy_sink import NtfySink
from tests.data_requirements import needs_final_estimate

REPO = Path(__file__).resolve().parents[2]
SCRIPT = "scripts/campaign/run_a3_campaign.sh"
RECORDED = {"python": "3.10.20", "torch": "2.14.0+cpu", "numpy": "1.26.4"}


def _args(**overrides):
    values = dict(profile="linux", campaign_id="c1", config="x.yaml", local_config="l.yaml", workers=4,
                  cpu_profile="unpinned", output_root="results/campaign", mirror_dir=None, resume=False)
    values.update(overrides)
    return SimpleNamespace(**values)


def test_checklist_ends_in_pass_only_when_every_check_passes():
    lines = []
    code = a3_launch.run_checklist(_args(), checks=[lambda: ("PASS", "a"), lambda: ("INFO", "b")], out=lines.append)
    assert code == 0 and lines[-1] == "LAUNCH CHECKS: PASS" and "[INFO] b" in lines
    lines = []
    code = a3_launch.run_checklist(_args(), checks=[lambda: ("PASS", "a"), lambda: ("FAIL", "b"),
                                                    lambda: 1 / 0], out=lines.append)
    assert code == 1 and lines[-1] == "LAUNCH CHECKS: FAIL"
    assert any(line.startswith("[FAIL] check crashed: ZeroDivisionError") for line in lines)


def test_versions_exact_on_x86_and_a_recorded_difference_allowed_on_macos():
    mac = {"python": "3.10.20", "torch": "2.14.0", "numpy": "1.26.4"}
    assert a3_launch.check_versions("linux", installed=dict(RECORDED), recorded=RECORDED)[0] == "PASS"
    status, text = a3_launch.check_versions("wsl", installed=mac, recorded=RECORDED)
    assert status == "FAIL" and "torch" in text
    status, text = a3_launch.check_versions("macos", installed=mac, recorded=RECORDED)
    assert status == "PASS" and "recorded macOS build" in text
    status, text = a3_launch.check_versions("macos", installed={**mac, "numpy": "2.0.0"}, recorded=RECORDED)
    assert status == "FAIL" and "numpy" in text


def test_other_evodevo_processes_are_found_but_not_ourselves():
    ps = ("  101 /usr/bin/python3 -m evodevo.campaign --config c.yaml --campaign-id X\n"
          "  102 python -m evodevo.campaign.watchdog --campaign-dir results/campaign/X\n"
          "  103 python -m evodevo.preflight run\n"
          "  104 python -m evodevo.campaign.a3_launch checklist --profile lab\n"
          "  105 vim evodevo/campaign/scheduler.py\n"
          "  106 python -m evodevo.campaign status --campaign X\n")
    found = a3_launch.other_evodevo_processes(ps, own={106})
    assert [line.split()[0] for line in found] == ["101", "102", "103"]


def test_default_workers():
    assert a3_launch.default_workers("lab") == 18
    assert a3_launch.default_workers("macos") == max(1, a3_launch.machine.physical_cores() - 2)


@pytest.mark.parametrize("argv, message", [
    (["--campaign-id", "c", "--config", SCRIPT, "--local-config", SCRIPT], "--profile must be"),
    (["--profile", "linux", "--config", SCRIPT, "--local-config", SCRIPT], "--campaign-id is required"),
    (["--profile", "linux", "--campaign-id", "a b", "--config", SCRIPT, "--local-config", SCRIPT], "campaign ID"),
    (["--profile", "linux", "--campaign-id", "c", "--config", "missing.yaml", "--local-config", SCRIPT], "--config"),
    (["--profile", "lab", "--campaign-id", "c", "--config", SCRIPT, "--local-config", SCRIPT, "--workers", "8"],
     "exactly 18 workers"),
    (["--profile", "macos", "--campaign-id", "c", "--config", SCRIPT, "--local-config", SCRIPT, "--pin"],
     "cannot pin"),
    (["--profile", "linux", "--campaign-id", "c", "--config", SCRIPT, "--local-config", SCRIPT, "--workers", "0"],
     "positive integer"),
])
def test_launcher_refuses_bad_arguments(argv, message):
    result = subprocess.run(["bash", SCRIPT, *argv, "--dry-run"], cwd=REPO, capture_output=True, text=True,
                            timeout=60, env={**os.environ, "EVODEVO_CAMPAIGN_PYTHON": sys.executable})
    assert result.returncode == 2 and message in result.stderr, result.stderr


@pytest.mark.skipif(os.geteuid() == 0, reason="the refusal under test is for non-root users")
def test_lab_profile_needs_sudo_like_the_production_launcher():
    result = subprocess.run(["bash", SCRIPT, "--profile", "lab", "--campaign-id", "c", "--config", SCRIPT,
                             "--local-config", SCRIPT, "--dry-run"], cwd=REPO, capture_output=True, text=True,
                            timeout=60)
    assert result.returncode == 2 and "needs root" in result.stderr


def _smoke_config(path):
    path.write_text(
        "profile: campaign\nencoders: [direct]\ntasks: [Walker-v0]\nseeds: [0]\n"
        f"configs_root: {REPO}/evodevo/experiments/configs\noutput_dir: results/runs\n"
        "surrogate: false\nfactors: {dev_steps: 100, init_condition: center_seed}\n"
        "profile_overrides: {population_size: 2, offspring_size: 2, eval_budget: 2, "
        "ppo_timesteps: {Walker-v0: 500}, ppo_seeds: {Walker-v0: 1}}\n")
    return path


@needs_final_estimate
def test_dry_run_prints_the_checklist_writes_nothing_and_starts_nothing(tmp_path):
    out = tmp_path / "out"
    with NtfySink() as sink:
        local = tmp_path / "campaign.local.yaml"
        local.write_text(sink.config_text(machine="mac", extra="disk_free_alert_gb: 1\n"))
        result = subprocess.run(
            ["bash", SCRIPT, "--profile", "macos" if sys.platform == "darwin" else "linux",
             "--campaign-id", "dryrun-i5", "--config", str(_smoke_config(tmp_path / "smoke.yaml")),
             "--local-config", str(local), "--output-root", str(out), "--dry-run"],
            cwd=REPO, capture_output=True, text=True, timeout=600,
            env={**os.environ, "EVODEVO_CAMPAIGN_PYTHON": sys.executable})
    lines = result.stdout.strip().splitlines()
    assert lines[0].startswith("A3 LAUNCH CHECKLIST: campaign dryrun-i5"), result.stdout + result.stderr
    assert lines[-1] in ("LAUNCH CHECKS: PASS", "LAUNCH CHECKS: FAIL")
    assert (result.returncode == 0) == (lines[-1] == "LAUNCH CHECKS: PASS")
    text = "\n".join(lines)
    for prefix in ("git tree:", "local config:", "config check", "library versions:", "notifier test:",
                   "time zone: Asia/Kolkata resolves", "disk free:", "other evodevo processes",
                   "tools:", "stop_dispatch_at"):
        assert prefix in text, (prefix, text)
    assert "[PASS] notifier test: Test notification delivered via ntfy (machine_id mac, time zone Asia/Kolkata" in text
    assert "[PASS] time zone" in text and "[PASS] local config" in text
    assert "stop_dispatch_at none (no amendment3 cutoff in this config)" in text
    assert len(sink.requests) == 1 and sink.requests[0]["headers"]["Title"].startswith("[mac] test notification")
    assert not out.exists()
    assert subprocess.run(["tmux", "has-session", "-t", "=dryrun-i5"], capture_output=True).returncode != 0


def test_production_environment_enforces_pooling_identity_and_versions(monkeypatch):
    from evodevo.campaign import amend2
    import evodevo.campaign.a3_launch as launch

    versions = dict(amend2.RECORDED_VERSIONS)
    monkeypatch.setattr(amend2, "installed_versions", lambda _: versions)
    monkeypatch.setattr(launch.platform, "system", lambda: "Linux")
    monkeypatch.setattr(launch.platform, "machine", lambda: "x86_64")
    reasons, evidence = launch.production_environment({"machine": "msi"}, {"machine_id": "msi"})
    assert not reasons and evidence["installed_versions"] == versions
    laptop = {"machine": "msi", "format_version": 2}
    lab = {"machine": "lab", "format_version": 2}
    assert "cannot run on Linux" in launch.production_environment(laptop, {"machine_id": "msi"})[0][0]
    assert launch.production_environment(lab, {"machine_id": "lab"})[0] == []
    monkeypatch.setattr(launch.platform, "system", lambda: "Windows")
    assert launch.production_environment(laptop, {"machine_id": "msi"})[0] == []
    assert "cannot run on Windows" in launch.production_environment(lab, {"machine_id": "lab"})[0][0]
    monkeypatch.setattr(launch.platform, "system", lambda: "Linux")
    versions["numpy"] = "0"
    assert "numpy" in launch.production_environment({"machine": "msi"}, {"machine_id": "msi"})[0][0]
    versions["numpy"] = None
    assert "numpy" in launch.production_environment({"machine": "msi"}, {"machine_id": "msi"})[0][0]
    versions.update(amend2.RECORDED_VERSIONS)
    monkeypatch.setattr(launch.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(launch.platform, "machine", lambda: "arm64")
    versions.update(launch.RECORDED_MACOS_BUILDS)
    assert launch.production_environment({"machine": "msi"}, {"machine_id": "mac"})[0]
    assert not launch.production_environment({"machine": "mac"}, {"machine_id": "mac"})[0]
