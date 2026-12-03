STATUS: PASS

# RA1 — S-Carrier to acer; units leaving the laptops released

Ledger change under AMENDMENT_3_1 change 7, made before any A3 result exists.

## For the Acer

- Pull `amend3` at **`41b2d9fded984fca5cf0a577e781d63585c53c5e`** (the plans commit; the report commit follows it).
- Launch with `-Config evodevo/experiments/configs/campaign_a3_acer_r2.yaml -CampaignId a3-acer-r2`.
- acer revision 2: plan hash `f41234ae0d442d7edd4a76f8e8d4bf4237b2b7f8c6a88c5e369b8d44cef83a98`, lock hash `4f53cda18c2baa0c0354bb5f9a3ecbe5ed12ab4d8e11ba873c2f11161202b945`. The lock covers resolved phases only. There are none, so it equals lenovo r1's lock.
- Ledger revision **5**.
- Do not launch `a3-acer` (r1) or `a3-lenovo` (r1). Both still pass `check` at their recorded ledger revision, but every unit in them is released. Launch does not read the ledger.

## Ledger

| Rev | Command | Units |
|---|---|---|
| 3 | `release --machine acer --campaign-id a3-acer` | `UpStepper-v0:g5:s0-3` (U-UpStepper-direct_v-s0..3), `reeval:UpStepper-v0:g5:s0-3` (R-…-s0..3) |
| 4 | `release --machine lenovo --campaign-id a3-lenovo` | S-Carrier, `Carrier:g5:s0-2` (12 units), `Carrier:g5:s3-4` (8 units) |
| 5 | `reassign --units S-Carrier --to acer --release-receipt …` | S-Carrier → acer (queue position 0) |

The released units stay unassigned until Amendment 3.2. msi's units are untouched. Neither campaign had started, so the release receipts (`not_started`) were written on the Mac under the git-ignored `results/campaign/ra1-receipts/{a3-acer,a3-lenovo}/release_receipts.json`.

## Plans

- **acer r2** contains only S-Carrier. Its `screens` entry is identical to lenovo r1's: slot carrying, primary Carrier-v0, fallback BeamToppler-v0, grid 5. Its cutoff is identical too: 2026-12-18 18:00 IST. The D6/D16 rules, proxy bodies, noise and random trainings come from the registered screen code and are not plan fields. The plan stores no per-machine CPU limit for a screen, because the screen's CPU limit is computed at run time from its noise trainings. Only `machine`, `campaign_id`, `revision` and the fields for the dropped blocks differ. The Windows dry run gives `throughput` INFO (no blocks, nothing to measure) and `cpu headroom` PASS.
- **lenovo**: no plan. The tool refuses an empty one: `derive --machine lenovo --revision 2` gives "no units for lenovo at ledger revision 5".
- **msi r1**: plan `0f7809c8…047a` and lock `715856b7…288b` are unchanged. `check` PASS before and after.
- **lab**: `check` result unchanged ("no derived config"; lab is not derived yet).
- `check --units` PASS. `check --machine acer` (r1 and r2) and `check --machine lenovo` PASS.

## Deviation (approved): code change

`amend3 derive --machine acer` failed with an IndexError. `render_yaml` took the YAML header's shared encoder factors from a phase or pending phase, and a screen-only plan has neither. It also left a partial `A3_ACER_R2_DECISIONS.json`, which was deleted. Fix in `ceabf082e50fed1daccac221d1e6c41364f0fbaa`: with no phases, the factors come from the screen's slot (block 1 units in A3_UNITS.json). Encoders and seeds stay empty, and the amendment3 block is unchanged.

Every `evodevo/*.py` file is a derive input, so acer r1, msi r1 and lenovo r1 were re-derived at `ceabf08`. Each record changes only `commit` (a082c53 → ceabf08) and the `a3_alloc.py` input hash. YAMLs, plan hashes and lock hashes are byte-identical. If msi updates to this tip, its plan hash is the same.

| Hunk | Classification |
|---|---|
| `extension/a3_alloc.py` `_screen_slot_template`, `render_yaml` | NEW-PATH-ONLY. Reached only by a plan with no phases and no pending phases, which raised IndexError before. |

Legacy plan hashes are unchanged: original `e50111cb…`, a2-production `ff8d339e…`.

## Tests

- New `test_ra1_screen_only_plan_derives_checks_and_runs` covers the move, derive and check, and runs the screen-only plan as a surrogate campaign. Three tests that read the committed state now follow it. The F10 headroom tests pin acer r1, a new test checks that acer's latest config is r2, and the F7 CLI test derives acer instead of lenovo.
- Ledger, derive and affected tests (`test_a3_f6`, `test_f10_prelaptop`, `test_a3_rehearsal`, `test_f7_rehearsal_v2`): **84 passed, 3 skipped** (pwsh not on PATH).
- Full Mac suite at `41b2d9f`, clean tree: **2,025 passed, 35 failed, 27 skipped** in 1,890.8 s (31:31), `-p no:cacheprovider -rsfE`. All 35 failures are the known ENV_MAC set (A3 B5 C2 D7 E2 F14 G2), the same count as F11. F11 had 7 skips; the 20 extra need PowerShell (pwsh), which was not on PATH this session. `git status --porcelain` was empty afterwards.

## Open questions

- `47c49aa` (the msi launch commit named in the prompt) is not on origin or in this clone. Nothing here touches msi's units or plan hash.
- 28 units are released and unassigned (Carrier blocks 1–2, UpStepper-v0 direct_v s0–3 and their re-evaluations), pending Amendment 3.2.
