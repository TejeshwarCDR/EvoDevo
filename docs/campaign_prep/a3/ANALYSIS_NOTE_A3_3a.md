# A3.3a analysis implementation note

Date 2026-12-17

## Scope

This note specifies analysis implementation details only. All registered endpoints, tests, Holm families, thresholds, seed sets, and budgets remain in force.

## 90% A12 interval

For the Amendment 3 wording rules, use the same percentile bootstrap as the registered 95% A12 interval. Use seed 0 and 4,000 resamples. The 90% interval runs from the 5th to the 95th percentile of the bootstrap estimates.

## Walker-v0 evaluations to reach 10.0 (P3′)

Apply this ranking to both the total and valid evaluation counts. Runs that reach 10.0 within the 200-evaluation window rank by the number of evaluations needed to reach it, with smaller counts ranking faster. Runs that never reach 10.0 within that window rank worse than all runs that do and tie with one another. Orient A12 so that values above 0.5 mean the first arm is faster.

## E1 p-values

As registered, the normal approximation at 10 versus 10 provides the primary p-value. Report the exact permutation p-value alongside it.

## Arrival checks for transferred campaigns

Admit a transferred campaign to analysis only when its manifest is complete, re-hashing its plan reproduces its `config_hash`, every registered run is complete, and the journal records zero failed trainings. List intentionally omitted files in `TRANSFER_EXCLUDES.txt` beside the data and report them as excluded. When `mirror_checksums.json` is present, every file other than those listed exclusions must match its recorded checksum.

## EXPLORATORY analyses

Drop the generation-0 “lottery” baseline. Generation 0 has 15 bodies per run, so an unbiased per-run estimate does not exist. The pooled estimate is biased upward.

Keep the matched-valid comparison in the appendix only. Set the matched count using the direct arm's run with the fewest valid evaluations.

## Disclosure

No a3-lab, a3-lab-wx, a3-lab2 or a3-lab2-post result had been viewed when this note was committed (Tejeshwar).
