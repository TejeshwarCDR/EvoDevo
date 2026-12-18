# Reproduce the results

Start from the repository root on `release`. Use a separate output directory for replays and reruns.

## Install and verify

You need CPython 3.10 (the registered runs used 3.10.20), Git and about 5 GB of free disk. The bootstrap scripts install the exact library versions of the registered lab environment ([`scripts/win/requirements-windows.txt`](scripts/win/requirements-windows.txt)), PyTorch 2.14.0 and EvoGym 2.0.0 into `.venv`.

### Linux and macOS

```sh
bash scripts/setup/bootstrap.sh    # creates .venv; add --tools for the release-check tools
make doctor                        # Python, pinned libraries, simulator, host tools, data
make test                          # full suite: 0 failures expected; skips list their reason
```

By default the bootstrap installs the EvoGym 2.0.0 wheel from PyPI. `--simulator source` builds EvoGym from source at commit `f63c649c` instead, as on the Linux lab; that needs CMake and a C++ compiler ([EvoGym build requirements](https://github.com/EvolutionGym/evogym/tree/f63c649c688adda1accad5f86731aad96606388a)). On Apple silicon use a native arm64 interpreter. Pass `--python /path/to/python3.10` if `python3.10` is not on `PATH`.

### Windows

```powershell
powershell -ExecutionPolicy Bypass -File scripts\setup\bootstrap.ps1
.venv\Scripts\python.exe scripts\setup\doctor.py
.venv\Scripts\python.exe -m pytest
```

Windows uses the PyPI EvoGym wheel, like the Amendment 3.2a lab2 machine. The native Windows runbook covers the launcher and its operator prerequisites. [Windows setup](docs/campaign_prep/a3/WINDOWS_SETUP.md).

### What to expect

`make test` runs about 2,300 tests. Tests that need hardware or tools the machine lacks (the lab's 28-CPU hybrid layout, util-linux `setsid`, `/proc`, PowerShell, `tmux`) or the campaign data skip with a precise reason (`pytest -rs` lists them). The simulator wheel and the source build can differ in the last digits of PPO fitness; the paper discloses the measured lab2 difference. [Required disclosures](docs/results/paper_facts.md#required-disclosures) · [Mac environment record](docs/campaign_prep/a3/ENV_MAC.md) · [Linux lab setup record](docs/LAB_MACHINE_SETUP.md).

To install by hand, follow [`scripts/setup/bootstrap.sh`](scripts/setup/bootstrap.sh): it is a short, commented list of `pip install --no-deps` commands.

## Regenerate the analysis

Verify and extract the package as described in [DATA.md](DATA.md). With the pinned environment active, use its extracted root as the input. Add additional transferred campaign roots after they pass the registered arrival checks.

```sh
results_out=$(mktemp -d)
nice -n 10 python -m evodevo.analysis.final run --data ./campaign_data --out "$results_out/results"
cp README.md "$results_out/README.md"
python -m evodevo.analysis.final readme --summary "$results_out/results/results_summary.json" --readme "$results_out/README.md"
nice -n 10 python -m evodevo.analysis.final check --data ./campaign_data --against "$results_out/results"
```

The scratch check verifies that a second run using the same package reproduces the scratch outputs. The input inventory records the transfer exclusions and data-root layout. To check the committed snapshot from the release maintainer's full local layout, run `nice -n 10 make results-check DATA=.`. [Results index](docs/results/README.md).

## Rerun one experiment

This standalone command launches a new direct Walker-v0 experiment with the shipped single-run configuration and seed. It copies the config to a scratch directory and sends all output there.

```sh
run_dir=$(mktemp -d)
python - "$run_dir" <<'PY'
from pathlib import Path
import sys
from dataclasses import replace
from evodevo.core.config import ExperimentConfig

directory = Path(sys.argv[1])
config = ExperimentConfig.from_method_yaml("evodevo/experiments/configs/direct/walker.yaml")
replace(config, output_dir=str(directory / "runs")).to_yaml(directory / "walker.yaml")
PY
nice -n 10 python -m evodevo.experiments.run_experiment --config "$run_dir/walker.yaml" --seed 0
```

To replay a single archived PPO training with the recorded body and fitness, use the campaign replay entry point. This read-only comparison requires the original campaign at the repository layout, a clean tree, compatible CPU affinity and the recorded simulator. The output directory is new.

```sh
nice -n 10 python -m evodevo.campaign replay --campaign results/campaign/20260930T044002Z \
  --item Walker-v0:direct:0:28 --output-dir "$(mktemp -d)"
```

## Rerun a campaign

In a separate pinned checkout and output directory, run the campaign's matching configuration and platform. Check the plan first. Launching the real command requires the registered production environment and operator controls. Existing lab checkouts continue to use their current registered branch.

```sh
campaign_root=$(mktemp -d)
nice -n 10 python -m evodevo.campaign --config evodevo/experiments/configs/campaign_a2.yaml \
  --campaign-id reproduce-a2 --output-root "$campaign_root" --cpu-profile unpinned \
  --workers 1 --no-mirror --dry-run
sudo nice -n 10 bash scripts/campaign/run_production_campaign.sh \
  --config evodevo/experiments/configs/campaign_a2.yaml --campaign-id reproduce-a2 \
  --output-root "$campaign_root" --mirror-dir "$EVO_REPLAY_MIRROR"
```

Set `EVO_REPLAY_MIRROR` to a separate writable mirror root on the reproduction machine. The production wrapper requires the registered power controls and local notification configuration. For E2 or E3 use the registered platform launcher and plan, including the campaign-specific capacity, cutoff and acceptance checks. [Linux launcher](scripts/campaign/run_a3_campaign.sh) · [Windows launcher](scripts/win/evodevo.ps1) · [Registered decisions](docs/preregistration.md).

The E1 campaign manifests record the wall time from `started_at` to `ended_at`. The original campaign spans 23 days, 10:06:34. Amendment 2 spans 41 days, 21:02:46. These are elapsed campaign times rounded to the nearest second, including pause time. The data package preserves both manifests. [Data package](DATA.md).

## Release checks

One command runs every release gate in order and prints a PASS/FAIL/SKIP table: the frozen-path gate, the identity and attribution scan, ruff, codespell, the link and docs-index checks, the test suite, the results check, the anonymous-export scan, detect-secrets and `cffconvert`.

```sh
bash scripts/setup/bootstrap.sh --tools    # only if .tools-venv is missing
make release-check DATA=./campaign_data    # about 35 minutes with the test suite
```

Without the data the results gate is skipped with a notice; without the private `release.local.yaml` the export gate is skipped. CI runs the data-free gates on every push. [Release check script](scripts/release/release_check.py).

## Release artifacts

Use the checked, ignored local configuration described in [the example](release.local.yaml.example). Run from the release checkout.

```sh
nice -n 10 python scripts/release/make_anonymous_export.py release
nice -n 10 bash scripts/release/archive_local_branches.sh
```

The ZIP and checksum and the private branch bundle are written to the sibling `release_artifacts/` directory. The data-package command is in [DATA.md](DATA.md#build-the-package).
