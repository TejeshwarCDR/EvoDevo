# Operating the research release

Use the `release` checkout for analysis, documentation and packaging. Active laboratories use their existing `amend3` checkouts and launcher configurations. Keep machine-local configuration outside Git.

```sh
nice -n 10 make test PYTHON=.venv/bin/python
nice -n 10 make results-check DATA=.
```

Copy completed campaigns into separate data roots while preserving their directory structure. The analysis admission check verifies the manifest, plan hash, expected runs, training failures and mirror checksums. Missing inputs remain PENDING. [Data layout](../DATA.md) · [Campaign status](results/pending.md) · [Admission rules](campaign_prep/a3/ANALYSIS_NOTE_A3_3a.md#arrival-checks-for-transferred-campaigns).

For active operations, use the relevant platform runbook and registered campaign plan. [Linux lab setup](LAB_MACHINE_SETUP.md) · [Windows setup](campaign_prep/a3/WINDOWS_SETUP.md) · [Amendment 3.3](campaign_prep/a3/AMENDMENT_3_3.md).

The anonymous export scans a committed tree after removing citation metadata and redacting the checked local terms. The branch bundle contains private backup history and is for local recovery. [Release artifact commands](../REPRODUCE.md#release-artifacts).
