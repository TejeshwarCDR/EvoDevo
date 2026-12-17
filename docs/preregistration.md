# Pre-registration and provenance

## Registration timeline

The commit timestamps below come from the analysis bundle’s sync and environment report (01). Time-zone offsets are preserved. Supplementary machine decisions document the resolved campaign plans.

| Registration record | Commit and time |
| --- | --- |
| [A2_DECISIONS.json first](campaign_prep/ext/A2_DECISIONS.json) | `f6d0197` 2026-10-25T01:30:36+05:30 |
| [A2_DECISIONS.json last](campaign_prep/ext/A2_DECISIONS.json) | `076dbe2` 2026-10-25T17:34:48+05:30 |
| [AMENDMENT_3.md](campaign_prep/a3/AMENDMENT_3.md) | `594345b` 2026-11-24T14:24:25+05:30 |
| [AMENDMENT_3_1.md](campaign_prep/a3/AMENDMENT_3_1.md) | `5228d44` 2026-11-25T11:54:27+05:30 (logistics log appended `a082c53` 2026-11-26T22:28:30+05:30) |
| [AMENDMENT_3_2.md](campaign_prep/a3/AMENDMENT_3_2.md) | `ba53625` 2026-12-08T22:30:03+05:30 (3.2a appended `cb18066` 2026-12-11T13:36:58+05:30 and `ed6ee5e` 2026-12-11T14:49:07+05:30) |
| [AMENDMENT_3_3.md](campaign_prep/a3/AMENDMENT_3_3.md) | `8f5c338` 2026-12-15T15:39:02+05:30 |
| [PREREGISTRATION_EXT Amendment 2](campaign_prep/ext/PREREGISTRATION_EXT.md) | `94026ae` 2026-10-25T01:38:49+05:30 |
| [PREREGISTRATION_EXT.md](campaign_prep/ext/PREREGISTRATION_EXT.md) | `334cbae` 2026-10-15T07:12:08Z |
| [analysis-protocol.md (lock)](analysis-protocol.md) | `f042697` 2026-09-17T04:29:54+05:30 |
| [analysis-protocol.md later edits](analysis-protocol.md) | `0c7f638` 2026-09-17T09:28:25+05:30 (ablation_within_arm label); `594345b` 2026-11-24T14:24:25+05:30 (Amendment 3 pointer note) |
| [decisions.md analysis plan](decisions.md) | `6c8fa95` 2026-09-27T17:16:48+05:30 |
| [final_decisions.md](final_decisions.md) | `309e41c` 2026-09-21T18:00:28+05:30 |

## Supplementary registration records

Commit times for records outside the 01 timeline come from the repository history. The table shows the commit that last updated each registered record.

| Record | Commit and time |
| --- | --- |
| [A3.3a analysis note and dated Amendment 3.3 pointer](campaign_prep/a3/ANALYSIS_NOTE_A3_3a.md) | `4753fa8` 2026-12-17T16:50:57+05:30 |
| [A3 machine-readable registration](campaign_prep/a3/a3_registration.json) | `8f5c338` 2026-12-15T15:39:02+05:30 |
| [A3.3a machine-readable analysis note](campaign_prep/a3/a3_analysis_note.json) | `4753fa8` 2026-12-17T16:50:57+05:30 |
| [A3 unit ledger](campaign_prep/a3/A3_LEDGER.json) | `8f5c338` 2026-12-15T15:39:02+05:30 |
| [Original campaign copy manifest](campaign_prep/a3/MAC_ORIGINAL_COPY_MANIFEST.json) | `93e29d0` 2026-11-24T18:49:02+05:30 |
| [Mac environment record](campaign_prep/a3/ENV_MAC.md) | `3f692b5` 2026-11-24T18:23:59+05:30 |
| [Extension decisions](campaign_prep/ext/EXT_DECISIONS.json) | `6f54d50` 2026-10-25T01:09:51+05:30 |
| [A3 ACER DECISIONS](campaign_prep/a3/A3_ACER_DECISIONS.json) | `a790cc5` 2026-12-08T17:21:34+05:30 |
| [A3 ACER R2 DECISIONS](campaign_prep/a3/A3_ACER_R2_DECISIONS.json) | `a790cc5` 2026-12-08T17:21:34+05:30 |
| [A3 GRID DECISIONS](campaign_prep/a3/A3_GRID_DECISIONS.json) | `7fb0abc` 2026-11-24T20:43:04+05:30 |
| [A3 LAB2 DECISIONS](campaign_prep/a3/A3_LAB2_DECISIONS.json) | `05f95b3` 2026-12-15T15:50:21+05:30 |
| [A3 LAB2 POST DECISIONS](campaign_prep/a3/A3_LAB2_POST_DECISIONS.json) | `05f95b3` 2026-12-15T15:50:21+05:30 |
| [A3 LAB DECISIONS](campaign_prep/a3/A3_LAB_DECISIONS.json) | `05f95b3` 2026-12-15T15:50:21+05:30 |
| [A3 LAB WX DECISIONS](campaign_prep/a3/A3_LAB_WX_DECISIONS.json) | `05f95b3` 2026-12-15T15:50:21+05:30 |
| [A3 LENOVO DECISIONS](campaign_prep/a3/A3_LENOVO_DECISIONS.json) | `a790cc5` 2026-12-08T17:21:34+05:30 |
| [A3 MSI DECISIONS](campaign_prep/a3/A3_MSI_DECISIONS.json) | `a790cc5` 2026-12-08T17:21:34+05:30 |

## Dated updates and disclosures

The original analysis protocol added the within-arm ablation label, then a pointer to Amendment 3. Amendment 3.1 appended a logistics log. Amendment 3.2a added native Windows lab2 logistics and the replay disclosure. A3.3a fixed the bootstrap-interval construction, tied unreached Walker thresholds, recorded the transferred-campaign admission rules, and limited exploratory analyses. [A3.3a implementation note](campaign_prep/a3/ANALYSIS_NOTE_A3_3a.md).

Amendment 2 followed the extension preflight and preceded new ObstacleTraverser-v1 and additional-seed data. Amendment 3 records interim ObstacleTraverser-v1 and direct validity information already seen. Amendments 3.1, 3.2 and 3.3 document the timing of later changes relative to the relevant runs and analysis. [Generated paper disclosures](results/paper_facts.md#required-disclosures).

## Original campaign commit

The original campaign manifest records `7774f76`. The published history maps it to `d51138e` with the same tree. [Commit hash map](provenance/commit_hash_map.tsv).
