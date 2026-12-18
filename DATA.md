# Data package

**Status: PENDING.** The package is deposited in an archive with a DOI at the v1.0.0 release, and its link and DOI are added here then. Until then, the maintainer's checkout holds the data in the repository layout, and `make results-check DATA=.` verifies the committed results from it.

## Contents and layout

The analysis package includes the original and Amendment 2 campaign manifests and plans, journals, per-genome and per-generation logs, run-final records when available, champion re-evaluation and robustness records, champion and capacity locks, mirror checksums, and the compressed E5 grid-study records. New completed campaign roots can be included with the same layout. See the generated [data-source inventory](docs/results/data_sources.json) for the input files used in the release analysis.

```text
campaign_data/
  results/
    campaign/
      <campaign-id>/
        manifest.json
        mirror_checksums.json
        TRANSFER_EXCLUDES.txt
        runs/<arm>/<task>/seed_<seed>/
        ...
    a3/
      grid_study/
        grid_<size>.json
```

The bundle excludes controller policies, checkpoints larger than 1 MB, videos, alert streams, transcripts and machine-local configuration. It records intentionally omitted mirror files in the campaign-relative `TRANSFER_EXCLUDES.txt`. The original mirror manifests retain their recorded hashes. The build scans every included record for configured private topics and tokens and refuses to publish any matching package.

## Verify and extract

Download all numbered parts and the `evodevo-data.sha256` manifest to one directory. Verify the part hashes there, concatenate in numeric order, and extract into an empty data root. Each part is at most 1.9 GB (decimal). The commands below extract to `campaign_data/` in the download directory; [REPRODUCE.md](REPRODUCE.md#regenerate-the-analysis) assumes `campaign_data/` at the repository root, so either download there or pass the full path. To replay single trainings or dry-run a campaign, extract into the repository root instead (`python -m zipfile -e evodevo-data.zip .`).

```sh
shasum -a 256 -c evodevo-data.sha256
cat evodevo-data.zip.part[0-9]* > evodevo-data.zip
python -m zipfile -e evodevo-data.zip campaign_data
```

Generate the reports from the extracted root with [the reproduction commands](REPRODUCE.md#regenerate-the-analysis).

## Build the package

*Maintainer only:* building the package needs the campaign mirrors and the private `release.local.yaml`.

Copy [the release-local example](release.local.yaml.example) to an ignored private `release.local.yaml` and check that it contains the sensitive literals used in the campaigns. From the maintainer's checkout, preview the compressed size and part count with the following command. Drop `--dry-run` to write the parts and SHA-256 manifest into the sibling `release_artifacts/` directory.

```sh
nice -n 10 python scripts/release/make_data_package.py --dry-run \
  --campaign results/campaign/20260930T044002Z \
  --campaign results/campaign/a2-production \
  --grid-study results/a3/grid_study
```

Data, release figures and documentation are available under [CC BY 4.0](LICENSE-DATA.md).
