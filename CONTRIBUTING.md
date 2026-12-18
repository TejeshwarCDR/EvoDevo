# Contributing

This project compares three morphology-generation encodings (Direct, NCA,
Rule-Based) under one shared, fairness-enforced pipeline. See
`docs/module-ownership.md` for who owns what and why, and
`docs/adding-an-encoder.md` if you are adding a new encoding rather than
working on an existing one.

## Encoder development workflow

1. **Branch per method.** Work on one encoder's arm (`nca`, `rule_based`,
   `direct`, or a shared module) on its own branch. Don't mix an encoder
   change with a shared-module change in the same branch unless they are
   genuinely inseparable.

2. **Run your method's tests before pushing.**

   ```
   make test-nca            # or: make test-direct / make test-rule-based
   ```

   This runs only the contract suite (parametrized to your encoder), your
   method-specific tests, and the shared-core tests your encoder depends
   on -- surrogate evaluation only, no real PPO, so it finishes in well
   under a minute. Run the relevant suite before pushing.

3. **Run the full suite before merging.**

   ```
   make test
   ```

   This is the only way to be sure a shared-module change (or an
   accidental import/registration mistake) hasn't broken one of the other
   two arms. A green `make test-<your-method>` on your own branch does
   NOT guarantee `make test` is green -- shared modules affect everyone.

4. **Touching a shared module?** (`evodevo/core/`, `evodevo/morphology/`,
   `evodevo/evaluation/`, `evodevo/evolution/`, `evodevo/analysis/`,
   `evodevo/visualization/`, `evodevo/encoders/base.py`,
   `evodevo/encoders/registry.py`, or `evodevo/encoders/direct/*` -- see
   `docs/module-ownership.md`) get agreement from the other owner before
   merging. These modules affect every arm's results, so an undiscussed
   change here can silently invalidate someone else's already-reported
   numbers.

5. **Adding config changes?** Per-method configs
   (`evodevo/experiments/configs/<method>/*.yaml`) may only add
   encoder-specific keys -- they inherit every fairness-critical field
   (population size, eval budget, PPO timesteps, etc.) from
   `evodevo/experiments/configs/shared/base.yaml` and will fail loudly at
   load time if they try to override one. If you need a shared field to
   differ for a real reason, that's a fairness-protocol decision to make
   explicitly (e.g. a labelled ablation arm), not a config edit -- raise
   it with the other owner first.

## Useful commands

| Command | What it does |
|---|---|
| `make test` | Full test suite, every arm + shared core |
| `make test-core` | Shared-core tests only |
| `make test-direct` / `make test-nca` / `make test-rule-based` | One method's tests only |
| `make inspect-direct` / `make inspect-nca` / `make inspect-rule-based` | PPO-free characterization of one encoder's prior over morphologies |
| `make benchmark` | Cross-method comparison run |
| `make docs` | Check Markdown links, anchors and the documentation index |
| `make doctor` | Check Python, the pinned libraries, the simulator and host tools |
| `make lint` / `make format` | Lint or format the non-frozen Python (ruff, pinned) |
| `make release-check` | Run every release gate and print a PASS/FAIL table |
| `make clean` | Remove caches/build artifacts |

## Scientific integrity

This project's fairness protocol (`evodevo/experiments/fairness.py`,
`evodevo/core/config.py::SHARED_BASE_KEYS`) exists to make sure any
difference in results between arms can be attributed to the encoding, not
to an accidental asymmetry in population size, PPO budget, or validation
policy. Don't work around `assert_comparable()` or the base/override config
mechanism to "just get a run working" -- if a fairness check is blocking
you, that means the comparison you're about to run isn't a fair one yet,
and the fix is a discussion, not a bypass.

## Frozen code and records

The registered results were produced by a fixed code base and pre-registered decision records. These paths are frozen byte for byte on `release`: do not edit, format, lint, rename or move them.

- Results-producing code: `evodevo/core/`, `evodevo/encoders/`, `evodevo/morphology/`, `evodevo/evaluation/`, `evodevo/evolution/`, `evodevo/campaign/`, `evodevo/experiments/`, and `external/`.
- Campaign launch scripts: `scripts/campaign/*.sh` and `scripts/win/*`.
- Recorded results: `results/`.
- Registration records: `docs/decisions.md`, `docs/final_decisions.md`, `docs/analysis-protocol.md`, `docs/campaign_prep/ext/PREREGISTRATION_EXT.md`, `docs/campaign_prep/**/AMENDMENT_*.md`, every `*_DECISIONS.json`, `a3_registration.json`, the A3 ledgers, `MAC_ORIGINAL_COPY_MANIFEST.json`, `ENV_MAC.md`, `ANALYSIS_NOTE_A3_3a.md` and `a3_analysis_note.json`.

The A3 decision records also hash every other `evodevo/**/*.py` file. A change anywhere under `evodevo/` makes `a3_alloc` record verification fail unless the change is in `evodevo/analysis/final/` and its digest is refreshed in `evodevo/extension/a3_release_replay.json` (see `scripts/release/refresh_replay.py`). Put new tooling under `scripts/`.

`python scripts/release/release_check.py --only frozen` verifies that the frozen paths match the registered `amend3` branch apart from the one dated pointer line in `AMENDMENT_3_3.md`. Document a problem in a frozen file instead of changing it.

## Research release workflow

Keep release documentation and analysis changes separate from code and records used to produce registered results. Preserve campaign inputs and registration history. Explain documented deviations with their registration and evidence. Keep credentials, local paths and machine-specific configuration out of contributions.

Run the full suite from the pinned environment. The focused targets help during development. [Install and verify](REPRODUCE.md#install-and-verify).

```sh
nice -n 10 make test
nice -n 10 make results-check
make release-check
```

Update release results by regenerating the artifacts and refreshing the README from the summary. Include provenance IDs for any result claim. Label exploratory analyses EXPLORATORY, keep tests within their registered tasks and stages, and use “no detectable difference at this sample size” for non-significant results. [Results and provenance](docs/results/README.md).
