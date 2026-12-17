# Experimental design

## E1 · Locomotion

The original campaign supplies Walker-v0 and UpStepper-v0 seeds 0–4. Amendment 2 extends both tasks through seed 9 and adds ObstacleTraverser-v1 seeds 0–9. The primary arms are `direct`, `nca` and `rule_based`. The original campaign also records the monotone ablation on its two tasks. The primary endpoint is each run's best fitness at 300 genome evaluations. Test families are task-specific. [Amendment 2](campaign_prep/ext/PREREGISTRATION_EXT.md) · [E1 analysis](results/e1_main.md) · [Champion reliability](results/reliability.md).

The Climber-v0 floor and CaveCrawler-v0 saturation screens set those tasks aside. Walker-v0, UpStepper-v0 and ObstacleTraverser-v1 provide one task per locomotion tier. [Preflight decisions](campaign_prep/ext/A2_DECISIONS.md).

## E2 · Valid initialization

Compare `direct_v` with E1 arms at a common task and evaluation count. Walker-v0 has a primary seeds 0–4 analysis at evaluation 200, a separate seeds 0–9 secondary analysis and the registered threshold endpoint. UpStepper-v0 compares seeds 0–9 at evaluation 300 and includes registered champion re-evaluation. The designated broader post-run checks are EXPLORATORY. Results are PENDING. [E2 plan](campaign_prep/a3/A3_LAB_DECISIONS.md) · [Walker extension](campaign_prep/a3/A3_LAB_WX_DECISIONS.md) · [Status](results/pending.md).

## E3 · Pushing

Pusher-v0 passed the screen for the four-arm manipulation comparison. Carrier-v0 and BeamToppler-v0 failed CEILING. The Carrier decision rested on one random body within one training-noise standard deviation of the threshold. Amendment 3.2a assigns the entire comparison to the same native Windows machine. The capacity rule locks the evaluation budget at launch. Pusher champion re-evaluation and 2× robustness are EXPLORATORY. Results are PENDING. [Screens and capacity](campaign_prep/a3/AMENDMENT_3_2.md) · [E3 plan](campaign_prep/a3/A3_LAB2_DECISIONS.md) · [Post-run amendment](campaign_prep/a3/AMENDMENT_3_3.md).

## E4 · Withdrawn scaling experiment

Amendment 3.2 withdrew the Walker-v0 physics comparison at 7×7 after the NCA mutation checks. P7 was not tested. [Withdrawal](campaign_prep/a3/AMENDMENT_3_2.md).

## E5 · Encoding study

The grid study examines sampled validity, diversity, mutation displacement, coverage along random walks and structural properties across 5×5, 7×7, 9×9 and 11×11 grids. It uses decoded bodies and structural checks without training controllers. [Grid-study record](campaign_prep/a3/A3_GRID_DECISIONS.json) · [E5 results](results/e5_encoding.md).
