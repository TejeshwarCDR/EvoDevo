"""Check that this machine can run the tests and the release analysis.

Prints one PASS / WARN / FAIL / INFO line per check and exits 1 if any check
FAILs. WARN means the step works but may not reproduce the recorded
environment exactly. Run it with the environment's own interpreter.

Example:
    .venv/bin/python scripts/setup/doctor.py      (or: make doctor)
"""

from __future__ import annotations

import argparse
import importlib.metadata as metadata
import platform
import shutil
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
PINS = REPO / "scripts/win/requirements-windows.txt"
RECORDED_PYTHON = "3.10.20"
DATA_CAMPAIGNS = ("results/campaign/20260930T044002Z", "results/campaign/a2-production")

results: list[tuple[str, str, str]] = []


def report(status: str, name: str, detail: str) -> None:
    """Record and print one check result."""
    results.append((status, name, detail))
    print(f"{status:<5} {name:<22} {detail}")


def pinned_versions() -> dict[str, str]:
    """Return the exact pins of the lab environment, minus Windows-only lines elsewhere."""
    pins = {}
    for line in PINS.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "==" in line:
            name, version = line.split("==", 1)
            pins[name.lower()] = version
    if sys.platform != "win32":
        pins.pop("colorama", None)
    return pins


def check_python() -> None:
    """Python must be 3.10; 3.10.20 is the recorded version."""
    version = platform.python_version()
    if not version.startswith("3.10."):
        report("FAIL", "python", f"{version}; Python 3.10 is required (run scripts/setup/bootstrap.sh)")
    elif version != RECORDED_PYTHON:
        report("WARN", "python", f"{version}; the registered runs used {RECORDED_PYTHON}")
    else:
        report("PASS", "python", version)


def check_pins() -> None:
    """Every pinned library is installed at its pinned version."""
    missing, different = [], []
    for name, version in sorted(pinned_versions().items()):
        try:
            installed = metadata.version(name)
        except metadata.PackageNotFoundError:
            missing.append(name)
            continue
        if installed != version:
            different.append(f"{name} {installed} (pinned {version})")
    if missing:
        report("FAIL", "pinned libraries", f"missing: {', '.join(missing)}. Run scripts/setup/bootstrap.sh.")
    elif different:
        report("WARN", "pinned libraries", "; ".join(different))
    else:
        report("PASS", "pinned libraries", f"{len(pinned_versions())} exact pins")


def check_torch_and_simulator() -> None:
    """PyTorch 2.14.0 and EvoGym 2.0.0 import, and Walker-v0 steps."""
    try:
        torch = metadata.version("torch")
    except metadata.PackageNotFoundError:
        report("FAIL", "torch", "not installed. Run scripts/setup/bootstrap.sh.")
    else:
        status = "PASS" if torch.split("+")[0] == "2.14.0" else "WARN"
        report(status, "torch", f"{torch} (recorded 2.14.0+cpu on Linux and Windows, 2.14.0 on macOS)")
    try:
        import warnings

        import gymnasium
        import numpy as np

        with warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)  # evogym imports the deprecated pkg_resources
            import evogym.envs  # noqa: F401 - registers the environments
        from evogym import sample_robot

        body, connections = sample_robot((5, 5))
        env = gymnasium.make("Walker-v0", body=body, connections=connections)
        env.reset(seed=0)
        env.step(np.zeros(env.action_space.shape, dtype=np.float64))
        env.close()
        report("PASS", "evogym", f"{metadata.version('evogym')}: Walker-v0 resets and steps")
    except Exception as error:  # report any import or simulator failure as a check result
        report("FAIL", "evogym", f"{type(error).__name__}: {error}. Reinstall with scripts/setup/bootstrap.sh.")


def check_tools() -> None:
    """Host tools used by tests and release checks."""
    git = shutil.which("git")
    report("PASS" if git else "FAIL", "git", git or "not found; install Git")
    tmux = shutil.which("tmux")
    report("PASS" if tmux else "INFO", "tmux", tmux or "not found; launcher tests that need it will skip")
    tools = REPO / (".tools-venv/Scripts" if sys.platform == "win32" else ".tools-venv/bin")
    if (tools / ("ruff.exe" if sys.platform == "win32" else "ruff")).exists():
        report("PASS", "release tools", ".tools-venv present")
    else:
        report(
            "INFO",
            "release tools",
            "no .tools-venv; `make release-check` needs it: run `bash scripts/setup/bootstrap.sh --tools-only`",
        )


def check_repository() -> None:
    """Report the branch and whether the analysis data is present."""
    try:
        branch = subprocess.run(
            ["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=REPO, capture_output=True, text=True, check=True
        ).stdout.strip()
        report("INFO", "git branch", branch)
    except (OSError, subprocess.CalledProcessError):
        report("WARN", "git branch", "not a Git checkout; the frozen-path gate needs Git history")
    present = [path for path in DATA_CAMPAIGNS if (REPO / path / "manifest.json").is_file()]
    if len(present) == len(DATA_CAMPAIGNS):
        report("INFO", "analysis data", "E1 campaigns present: `make results-check` can run here")
    else:
        report("INFO", "analysis data", "not in this checkout; download it (DATA.md) and pass DATA=<root>")
    free = shutil.disk_usage(REPO).free / 1e9
    report("PASS" if free >= 5 else "WARN", "disk free", f"{free:.1f} GB (the full test suite needs about 5 GB)")


def main(argv: list[str] | None = None) -> int:
    """Run every check and return 1 if any failed."""
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.parse_args(argv)
    print(f"EvoDevo environment check ({platform.system()} {platform.machine()}, {sys.executable})")
    check_python()
    check_pins()
    check_torch_and_simulator()
    check_tools()
    check_repository()
    failed = [name for status, name, _ in results if status == "FAIL"]
    print(f"\n{'FAIL: ' + ', '.join(failed) if failed else 'OK'} ({len(results)} checks)")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
