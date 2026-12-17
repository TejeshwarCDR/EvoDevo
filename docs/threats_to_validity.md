# Threats to validity

## Evaluation budget

The unit of search effort is a genome submitted for evaluation. Rejected proposals in the validity-filtered arm are logged separately. Invalid genomes receive the registered sentinel without controller training. Valid repeats consume a slot and retrain with caching disabled. The recorded repeats return identical fitness. UpStepper-v0 repeats PPO training for each valid genome. Counts of genome evaluations therefore differ from counts of distinct bodies and from compute time. [E1 analyses](results/e1_main.md) · [Search dynamics](results/dynamics.md).

Generation zero is shared across tasks for the same arm and seed. Use registered task-specific tests. EXPLORATORY matched-valid and parent–child analyses describe search dynamics. The match count is limited by the direct run with the fewest valid evaluations. [Dynamics](results/dynamics.md) · [A3.3a note](campaign_prep/a3/ANALYSIS_NOTE_A3_3a.md).

## Mutation and developmental dynamics

EXPLORATORY. E5 found that the deployed NCA exceeded the registered mutation-displacement tolerance under the same decoded Hamming-distance metric. Its development horizon and readout differ from calibration, and their individual contributions remain unresolved. NCA development does not settle at the deployed settings. The validity proxy assumes random fitness. The registered direct_v mechanism contrasts remain PENDING. [Mutation step size](results/mutation_step.md) · [Paper facts](results/paper_facts.md#required-disclosures).

## Task and simulator scope

Physics experiments use 5×5 bodies. E5 studies larger grids without physics. Walker-v0, UpStepper-v0 and ObstacleTraverser-v1 are the only tasks for their respective locomotion tiers. Climber-v0 was excluded after the floor check and CaveCrawler-v0 after saturation. ObstacleTraverser-v1 uses the registered 1.5M-step cap and fails the D6 fallback test. Both carrying candidates failed CEILING and the Carrier decision was sensitive to training noise. E4 was withdrawn following the larger-grid mutation checks. [Amendment 2](campaign_prep/ext/PREREGISTRATION_EXT.md) · [Amendment 3.2](campaign_prep/a3/AMENDMENT_3_2.md).

The native Windows lab2 replay using the PyPI EvoGym wheel differed from the lab reference. All arms in the Pusher-v0 comparison use the same lab2 campaign. [Windows replay and measured difference](results/paper_facts.md#required-disclosures).

## Fitness noise and inference

Single PPO trainings are noisy. Recorded champion fitness overstates retrained fitness across the registered E1 tasks. UpStepper-v0 champion re-evaluation shows no detectable difference at this sample size. [Champion reliability](results/reliability.md) · [Paper facts](results/paper_facts.md).

E1 uses registered normal-approximation p-values and reports exact values alongside. For ObstacleTraverser-v1 at the E1 primary endpoint, the `rule_based` versus `direct` decision depends on the Holm family. The registered within-task family governs. Broader corrections are EXPLORATORY sensitivity analyses. [E1 family sensitivity](results/e1_main.md#sensitivity-to-the-holm-family-flagged-in-earlier-analysis).

## Timing of decisions

The registration history records the original analysis plan, the extension screens, the interim E1 information seen before Amendment 3, and the timing of subsequent amendments. [Registration history](preregistration.md) · [Generated disclosure list](results/paper_facts.md#required-disclosures).
