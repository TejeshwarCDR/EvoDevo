# Reproduce the results

Start from the repository root on `release`. Use a separate output directory for replays and reruns.

## Install and verify

You need CPython 3.10 (the registered runs used 3.10.20), Git and about 6 GB of free disk: about 1 GB for `.venv` and about 5 GB of temporary files while the full test suite runs. The bootstrap scripts install the exact library versions of the registered lab environment, PyTorch 2.14.0 and EvoGym 2.0.0 into `.venv`. The lock file is [`scripts/win/requirements-windows.txt`](scripts/win/requirements-windows.txt); despite its name it serves every platform, and it keeps its registered path because the frozen Windows lab kit ([`install.ps1`](scripts/win/install.ps1), [`evodevo_actions.py`](scripts/win/evodevo_actions.py)) reads it from there. Its header still says that Windows builds EvoGym from source; since Amendment 3.2a Windows uses the PyPI wheel, as below.

### Linux and macOS

```sh
bash scripts/setup/bootstrap.sh    # creates .venv (--tools also creates .tools-venv; later: --tools-only)
make doctor                        # Python, pinned libraries, simulator, host tools, data
make test                          # full suite: 0 failures expected; skips list their reason
```

By default the bootstrap installs the EvoGym 2.0.0 wheel from PyPI. `--simulator source` builds EvoGym from source at commit `f63c649c` instead, as on the Linux lab; that needs CMake and a C++ compiler ([EvoGym build requirements](https://github.com/EvolutionGym/evogym/tree/f63c649c688adda1accad5f86731aad96606388a)). On Apple silicon use a native arm64 interpreter. Pass `--python /path/to/python3.10` if `python3.10` is not on `PATH`.

### Windows

```powershell
powershell -ExecutionPolicy Bypass -File scripts\setup\bootstrap.ps1
$env:PYTHONUTF8 = "1"                       # UTF-8 mode, as on the registered Windows platform
.venv\Scripts\python.exe scripts\setup\doctor.py
.venv\Scripts\python.exe -m pytest -m "not slow" tests/core tests/morphology tests/evaluation tests/evolution   # quick check
.venv\Scripts\python.exe -m pytest           # full suite
```

Windows uses the PyPI EvoGym wheel, like the Amendment 3.2a lab2 machine. The native Windows runbook covers the launcher and its operator prerequisites. [Windows setup](docs/campaign_prep/a3/WINDOWS_SETUP.md).

### What to expect

`make test` runs about 2,300 tests and takes about 30 minutes on an Apple-silicon Mac and about 50 minutes on a GitHub-hosted Ubuntu runner; long subprocess tests print nothing for minutes at a time. For a check of about a minute and a half, run `make test-core` (shared core, surrogate evaluator only). Tests that need hardware or tools the machine lacks (the lab's 28-CPU hybrid layout, util-linux `setsid`, `/proc`, PowerShell, `tmux`) or the campaign data skip with a precise reason (`pytest -rs` lists them). The simulator wheel and the source build can differ in the last digits of PPO fitness; the paper discloses the measured lab2 difference. Importing EvoGym prints `Using Evolution Gym Simulator v2.2.5`: that is the simulator core's own version string inside the EvoGym 2.0.0 package, not a different package. A `pkg_resources` deprecation warning from a dependency is harmless. [Required disclosures](docs/results/paper_facts.md#required-disclosures) · [Mac environment record](docs/campaign_prep/a3/ENV_MAC.md) · [Linux lab setup record](docs/LAB_MACHINE_SETUP.md).

To install by hand, follow [`scripts/setup/bootstrap.sh`](scripts/setup/bootstrap.sh): it is a short, commented list of `pip install --no-deps` commands. To import `evodevo` from outside the repository root, also run `.venv/bin/python -m pip install --no-deps -e .` ([`pyproject.toml`](pyproject.toml) declares the package but no dependencies; the lock file stays the single source of versions).

## Regenerate the analysis

Verify and extract the package as described in [DATA.md](DATA.md). The commands below assume you extracted it into `campaign_data/` at the repository root; otherwise replace `./campaign_data` with its path. With the pinned environment active (`source .venv/bin/activate`), use the extracted root as the input. Further campaign roots (E2, E3) are added only after they pass the [arrival checks](docs/campaign_prep/a3/ANALYSIS_NOTE_A3_3a.md#arrival-checks-for-transferred-campaigns); [Campaign status](docs/results/pending.md) lists them.

```sh
results_out=$(mktemp -d)
nice -n 10 python -m evodevo.analysis.final run --data ./campaign_data --out "$results_out/results"
cp README.md "$results_out/README.md"
python -m evodevo.analysis.final readme --summary "$results_out/results/results_summary.json" --readme "$results_out/README.md"
nice -n 10 python -m evodevo.analysis.final check --data ./campaign_data --against "$results_out/results"
```

The scratch check verifies that a second run using the same package reproduces the scratch outputs. The input inventory records the transfer exclusions and data-root layout.

To check the committed snapshot in `docs/results/`, run `nice -n 10 make results-check DATA=./campaign_data` (about 40 seconds). The snapshot was generated with the data inside the repository, so its provenance labels read `repo:results/...`; with the data elsewhere they read `campaign_data:results/...`. `check` reports the files that differ only in that label (`data_sources.json`, `provenance.json`, `e1_main.md`) and still requires every value, input path and input SHA-256 to match. [Results index](docs/results/README.md).

## Rerun one experiment

This standalone command launches a new direct Walker-v0 experiment with the shipped single-run configuration and seed. It copies the config to a scratch directory and sends all output there. This is a small-scale run, not an E1 run: the single-run configuration inherits 5,000 PPO steps per training from [`configs/shared`](evodevo/experiments/configs/shared), and it takes roughly half an hour on one core. Add `--surrogate` to the last command for a run of a few seconds with the physics-free evaluator. The E1 budgets and PPO steps are in [`campaign_a2.yaml`](evodevo/experiments/configs/campaign_a2.yaml); at those settings one arm on one task takes days, which is why E1 ran as a campaign.

```sh
source .venv/bin/activate     # Windows: .venv\Scripts\activate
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

To replay a single archived PPO training with the recorded body and fitness, use the campaign replay entry point. This read-only comparison requires the original campaign at the repository layout, one free CPU per training (`--cpus`, default `0,2,4`) and the recorded simulator. The output directory is new. For the repository layout, extract the data package into the repository root instead (`python -m zipfile -e evodevo-data.zip .`): `results/campaign/` is git-ignored, so the tree stays clean and `--data .` then works for the analysis too.

```sh
nice -n 10 python -m evodevo.campaign replay --campaign results/campaign/20260930T044002Z \
  --item Walker-v0:direct:0:28 --output-dir "$(mktemp -d)"
```

The replay runs one full-length training of the recorded size (1,000,000 PPO steps for this Walker item, 200 times the single-run example above), so let it run unattended. It ends with `ALL BIT-IDENTICAL` when every replayed fitness equals the recorded one, and `REPLAY MISMATCH` otherwise. Bit-identity needs the recorded Linux build: `bash scripts/setup/bootstrap.sh --simulator source` on Linux, which installs `torch==2.14.0+cpu` and EvoGym from commit `f63c649c`. With the default wheel install, or on macOS or Windows, expect `REPLAY MISMATCH` in the last digits; that is the documented build difference, not a broken artifact. Without the data package in the repository root the command stops with a `FileNotFoundError` naming `results/campaign/20260930T044002Z/manifest.json`.

## Rerun a campaign

In a separate pinned checkout and output directory, run the campaign's matching configuration and platform. Check the plan first. The dry run reads the original campaign's manifest, so it needs the data package extracted into the repository root as described above; without it the command stops with a `FileNotFoundError` naming that manifest. Its launch checks compare the installed versions with the recorded ones, so outside the Linux source build (`--simulator source`) it reports `LAUNCH CHECKS: WOULD BE REFUSED`; the printed plan is still the registered one. Launching the real command requires the registered production environment and operator controls. Existing lab checkouts continue to use their current registered branch.

```sh
campaign_root=$(mktemp -d)
nice -n 10 python -m evodevo.campaign --config evodevo/experiments/configs/campaign_a2.yaml \
  --campaign-id reproduce-a2 --output-root "$campaign_root" --cpu-profile unpinned \
  --workers 1 --no-mirror --dry-run
```

Registered lab machine only (see below):

```sh
sudo nice -n 10 bash scripts/campaign/run_production_campaign.sh \
  --config evodevo/experiments/configs/campaign_a2.yaml --campaign-id reproduce-a2 \
  --output-root "$campaign_root" --mirror-dir "$EVO_REPLAY_MIRROR"
```

Set `EVO_REPLAY_MIRROR` to a separate writable mirror root on the reproduction machine. The production wrapper needs root because a root-held guardian fixes the CPU power controls for the whole run (turbo, frequency caps, RAPL power limits) and restores them when the scheduler stops; it also refuses any invoking account other than the lab's registered one. It is therefore runnable only on a machine that matches the registered lab; elsewhere, use the dry run and the replay above. It also needs the local notification configuration. The original E1 campaign (`20260930T044002Z`, seeds 0–4 of Walker and UpStepper) was launched from [`benchmark.yaml`](evodevo/experiments/configs/benchmark.yaml) with seeds 0–4; a test checks that this still yields the manifest's recorded plan hash. For E2 or E3 use the registered platform launcher and plan, including the campaign-specific capacity, cutoff and acceptance checks. [Linux launcher](scripts/campaign/run_a3_campaign.sh) · [Windows launcher](scripts/win/evodevo.ps1) · [Registered decisions](docs/preregistration.md).

The E1 campaign manifests record the wall time from `started_at` to `ended_at`. The original campaign spans 23 days, 10:06:34. Amendment 2 spans 41 days, 21:02:46. These are elapsed campaign times rounded to the nearest second, including pause time. The data package preserves both manifests. [Data package](DATA.md).

## Release checks

One command runs every release gate in order and prints a PASS/FAIL/SKIP table: the frozen-path gate, the identity and attribution scan, ruff, codespell, the link and docs-index checks, the test suite, the results check, the anonymous-export scan, detect-secrets and `cffconvert`.

```sh
bash scripts/setup/bootstrap.sh --tools-only   # once: creates .tools-venv next to .venv
make release-check DATA=./campaign_data    # about 35 minutes with the test suite
```

Without the data the results gate is skipped with a notice; without the private `release.local.yaml` the export gate is skipped. CI runs the data-free gates on every push. [Release check script](scripts/release/release_check.py).

## Release artifacts

*Maintainer only:* these commands need the private `release.local.yaml`, so they cannot run outside the maintainer's checkout. Use the checked, ignored local configuration described in [the example](release.local.yaml.example). Run from the release checkout.

```sh
nice -n 10 python scripts/release/make_anonymous_export.py release
nice -n 10 bash scripts/release/archive_local_branches.sh
```

The ZIP and checksum and the private branch bundle are written to the sibling `release_artifacts/` directory. The data-package command is in [DATA.md](DATA.md#build-the-package).
