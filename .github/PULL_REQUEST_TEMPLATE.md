## Summary

<!-- What changes and why. -->

## Frozen code and records

Results-producing code and registration records are frozen byte for byte. This pull request must not change:

- `evodevo/{core,encoders,morphology,evaluation,evolution,campaign,experiments}/**`, `external/**`, `results/**`;
- the campaign launch scripts (`scripts/campaign/*.sh`, `scripts/win/*`);
- `docs/decisions.md`, `docs/final_decisions.md`, `docs/analysis-protocol.md`, `PREREGISTRATION_EXT.md`;
- `docs/campaign_prep/**/AMENDMENT_*.md`, `*_DECISIONS.json`, `a3_registration.json`, ledgers, and the other records listed in [CONTRIBUTING.md](../CONTRIBUTING.md#frozen-code-and-records).

Generated results (`docs/results/`, the README results block) change only by rerunning the generator.

## Checklist

- [ ] `make release-check` passes (or the data-free subset in CI)
- [ ] No frozen path changed (`python scripts/release/release_check.py --only frozen`)
- [ ] Non-significant results say "no detectable difference at this sample size"; exploratory analyses keep the EXPLORATORY label
- [ ] No credentials, topics, tokens, host names, absolute paths or personal names outside CITATION.cff and AUTHORS.md
