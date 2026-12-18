---
name: Reproduction problem
about: A documented reproduction step (REPRODUCE.md, DATA.md) fails or gives different results
labels: reproduction
---

## Step that failed

<!-- Section and command from REPRODUCE.md or DATA.md. -->

## Output

<!-- Full output. For a results mismatch, paste the lines printed by
     `python -m evodevo.analysis.final check`. -->

## Inputs

- Commit (`git rev-parse HEAD`):
- Data package version and checksum result (`shasum -a 256 -c evodevo-data.sha256`):
- Output of `make doctor`:

## Environment

- OS and CPU architecture:
- Python version (`python -V`):
- How you installed (bootstrap script, manual):

<!-- Never paste notification topics, tokens, host names or the contents of
     campaign.local.yaml or release.local.yaml. -->
