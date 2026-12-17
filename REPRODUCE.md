# Reproduce the results

Start from the repository root on `release`. Use a separate output directory for replays and reruns.

## Install and verify

Use CPython 3.10.20. The commands use the repository's exact dependency list. For native builds, have a C++ compiler, CMake, Git and EvoGym's platform build prerequisites available. [EvoGym source and build requirements](https://github.com/EvolutionGym/evogym/tree/f63c649c688adda1accad5f86731aad96606388a).

### Linux and macOS

Run the common bootstrap in a POSIX shell. On macOS and Linux, omit the Windows-only colour package. Use a native arm64 interpreter on Apple silicon.

```sh
python3.10 -c 'import sys; assert sys.version_info[:3] == (3, 10, 20)'
python3.10 -m venv .venv
. .venv/bin/activate
r3_pins=$(mktemp)
case "$(uname -s)" in
  Darwin) awk '!/^colorama==/' scripts/win/requirements-windows.txt > "$r3_pins" ;;
  Linux) awk '!/^colorama==/' scripts/win/requirements-windows.txt > "$r3_pins" ;;
esac
nice -n 10 python -m pip install --no-deps -r "$r3_pins"
case "$(uname -s)" in
  Darwin) nice -n 10 python -m pip install --no-deps 'torch==2.14.0' ;;
  Linux) nice -n 10 python -m pip install --no-deps --index-url https://download.pytorch.org/whl/cpu 'torch==2.14.0+cpu' ;;
esac
r3_sim=$(mktemp -d)
nice -n 10 git clone --recursive https://github.com/EvolutionGym/evogym.git "$r3_sim"
git -C "$r3_sim" checkout --detach f63c649c688adda1accad5f86731aad96606388a
git -C "$r3_sim" submodule update --init --recursive
CMAKE_POLICY_VERSION_MINIMUM=3.5 nice -n 10 python -m pip install --no-build-isolation --no-deps "$r3_sim"
python -c "import evogym.envs, gymnasium, stable_baselines3; print(gymnasium.spec('Walker-v0').id)"
nice -n 10 make test PYTHON=python
```

The original Linux runs used the source-built simulator. The Mac environment record documents the local build and platform-specific test skips. [Mac environment](docs/campaign_prep/a3/ENV_MAC.md) · [Linux lab setup](docs/LAB_MACHINE_SETUP.md).

### Windows

In PowerShell, use the pinned native Windows stack. The wheel corresponds to the Amendment 3.2a lab2 environment.

```powershell
py -3.10 -c "import sys; assert sys.version_info[:3] == (3, 10, 20)"
py -3.10 -m venv .venv
.venv\Scripts\python.exe -m pip install --no-deps -r scripts\win\requirements-windows.txt
.venv\Scripts\python.exe -m pip install --no-deps --index-url https://download.pytorch.org/whl/cpu torch==2.14.0+cpu
.venv\Scripts\python.exe -m pip install --no-deps --only-binary=:all: evogym==2.0.0
.venv\Scripts\python.exe -c "import evogym.envs, gymnasium, stable_baselines3; print(gymnasium.spec('Walker-v0').id)"
.venv\Scripts\python.exe -m pytest
```

The native Windows runbook covers the launcher and its operator prerequisites. [Windows setup](docs/campaign_prep/a3/WINDOWS_SETUP.md).

## Regenerate the analysis

Verify and extract the package as described in [DATA.md](DATA.md). With the pinned environment active, use its extracted root as the input. Add additional transferred campaign roots after they pass the registered arrival checks.

```sh
r3_analysis=$(mktemp -d)
nice -n 10 python -m evodevo.analysis.final run --data ./campaign_data --out "$r3_analysis/results"
cp README.md "$r3_analysis/README.md"
python -m evodevo.analysis.final readme --summary "$r3_analysis/results/results_summary.json" --readme "$r3_analysis/README.md"
nice -n 10 python -m evodevo.analysis.final check --data ./campaign_data --against "$r3_analysis/results"
```

The scratch check verifies that a second run using the same package reproduces the scratch outputs. The input inventory records the transfer exclusions and data-root layout. To check the committed snapshot from the release maintainer's full local layout, run `nice -n 10 make results-check DATA=.`. [Results index](docs/results/README.md).

## Rerun one experiment

This standalone command launches a new direct Walker-v0 experiment with the shipped single-run configuration and seed. It copies the config to a scratch directory and sends all output there.

```sh
r3_run=$(mktemp -d)
python - "$r3_run" <<'PY'
from pathlib import Path
import sys
from dataclasses import replace
from evodevo.core.config import ExperimentConfig

directory = Path(sys.argv[1])
config = ExperimentConfig.from_method_yaml("evodevo/experiments/configs/direct/walker.yaml")
replace(config, output_dir=str(directory / "runs")).to_yaml(directory / "walker.yaml")
PY
nice -n 10 python -m evodevo.experiments.run_experiment --config "$r3_run/walker.yaml" --seed 0
```

To replay a single archived PPO training with the recorded body and fitness, use the campaign replay entry point. This read-only comparison requires the original campaign at the repository layout, a clean tree, compatible CPU affinity and the recorded simulator. The output directory is new.

```sh
nice -n 10 python -m evodevo.campaign replay --campaign results/campaign/20260930T044002Z \
  --item Walker-v0:direct:0:28 --output-dir "$(mktemp -d)"
```

## Rerun a campaign

In a separate pinned checkout and output directory, run the campaign's matching configuration and platform. Check the plan first. Launching the real command requires the registered production environment and operator controls. Existing lab checkouts continue to use their current registered branch.

```sh
r3_campaign=$(mktemp -d)
nice -n 10 python -m evodevo.campaign --config evodevo/experiments/configs/campaign_a2.yaml \
  --campaign-id reproduce-a2 --output-root "$r3_campaign" --cpu-profile unpinned \
  --workers 1 --no-mirror --dry-run
sudo nice -n 10 bash scripts/campaign/run_production_campaign.sh \
  --config evodevo/experiments/configs/campaign_a2.yaml --campaign-id reproduce-a2 \
  --output-root "$r3_campaign" --mirror-dir "$EVO_REPLAY_MIRROR"
```

Set `EVO_REPLAY_MIRROR` to a separate writable mirror root on the reproduction machine. The production wrapper requires the registered power controls and local notification configuration. For E2 or E3 use the registered platform launcher and plan, including the campaign-specific capacity, cutoff and acceptance checks. [Linux launcher](scripts/campaign/run_a3_campaign.sh) · [Windows launcher](scripts/win/evodevo.ps1) · [Registered decisions](docs/preregistration.md).

The E1 campaign manifests record the wall time from `started_at` to `ended_at`. The original campaign spans 23 days, 10:06:34. Amendment 2 spans 41 days, 21:02:46. These are elapsed campaign times rounded to the nearest second, including pause time. The data package preserves both manifests. [Data package](DATA.md).

## Release artifacts

Use the checked, ignored local configuration described in [the example](release.local.yaml.example). Run from the release checkout.

```sh
nice -n 10 python scripts/release/make_anonymous_export.py release
nice -n 10 bash scripts/release/archive_local_branches.sh
```

The ZIP and checksum and the private branch bundle are written to the sibling `release_artifacts/` directory. The data-package command is in [DATA.md](DATA.md#build-the-package).
