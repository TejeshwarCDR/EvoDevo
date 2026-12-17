# Grown, Not Drawn: developmental vs direct encodings for evolving soft-robot bodies

Can developmental encodings help evolution find effective soft-robot bodies? We compare direct voxel genomes, neural cellular automata and local developmental rules in one EvoGym and PPO pipeline. Encoders produce bodies, while shared code checks morphology validity, counts every genome submitted for evaluation and matches evolutionary budgets, controller settings and fitness aggregation within each task. A validity-filtered direct arm tests the contribution of validity during initialization and mutation.

<!-- results:begin -->

| Experiment | Status |
|---|---|
| E1 | COMPLETE |
| E2 | PENDING |
| E2 post run | PENDING |
| E3 | PENDING |
| E3 post run | PENDING |
| E4 | WITHDRAWN |
| E5 | COMPLETE |

### E1 primary endpoint — median best fitness at 300 genome evaluations

| Task | direct | nca | rule_based |
|---|---|---|---|
| Walker-v0 | 10.053 [P:E1/Walker-v0/primary/direct/median] | 10.580 [P:E1/Walker-v0/primary/nca/median] | 10.574 [P:E1/Walker-v0/primary/rule_based/median] |
| UpStepper-v0 | 2.028 [P:E1/UpStepper-v0/primary/direct/median] | 3.999 [P:E1/UpStepper-v0/primary/nca/median] | 2.722 [P:E1/UpStepper-v0/primary/rule_based/median] |
| ObstacleTraverser-v1 | 1.515 [P:E1/ObstacleTraverser-v1/primary/direct/median] | 3.757 [P:E1/ObstacleTraverser-v1/primary/nca/median] | 2.593 [P:E1/ObstacleTraverser-v1/primary/rule_based/median] |

### Registered hypotheses and verdicts

| Hypothesis | Status | Verdict |
|---|---|---|
| Floor check | VERDICT | E1 ObstacleTraverser-v1 primary endpoint vs valid generation zero: not floor-limited: every arm's median exceeds Q75 |
| H1 | PENDING | PENDING |
| P1 | VERDICT | E1 Walker-v0 primary endpoint: no detectable difference at this sample size for either developmental arm against direct (Holm p 0.2248 [P:E1/Walker-v0/pair/direct-vs-nca/p_holm_task] nca, 0.1481 [P:E1/Walker-v0/pair/direct-vs-rule_based/p_holm_task] rule_based); A12 of the developmental arm over direct 0.71 [P:E1/Walker-v0/a12_over_direct/nca] (nca), 0.76 [P:E1/Walker-v0/a12_over_direct/rule_based] (rule_based): consistent with 'small or absent' at the registered test, but the point estimates are not small, so absence is not shown |
| P2 | VERDICT | Descriptive comparison of task-specific E1 primary estimates: mixed: A12 vs direct UpStepper / Walker = 0.86 [P:E1/UpStepper-v0/a12_over_direct/nca] / 0.71 [P:E1/Walker-v0/a12_over_direct/nca] for nca (UpStepper Holm p 0.013 [P:E1/UpStepper-v0/pair/direct-vs-nca/p_holm_task]) and 0.67 [P:E1/UpStepper-v0/a12_over_direct/rule_based] / 0.76 [P:E1/Walker-v0/a12_over_direct/rule_based] for rule_based (UpStepper Holm p 0.1988 [P:E1/UpStepper-v0/pair/direct-vs-rule_based/p_holm_task]); larger on UpStepper for: nca. At UpStepper-v0 champion re-evaluation there is no detectable difference at this sample size (see [champion reliability](docs/results/reliability.md)) |
| P3 | PENDING | PENDING |
| P3' | PENDING (a3-lab; secondary a3-lab-wx) | PENDING |
| P4 | VERDICT (EXPLORATORY) | Descriptive comparison of task-specific E1 primary estimates: nca 0.93 [P:E1/ObstacleTraverser-v1/a12_over_direct/nca] vs 0.71 [P:E1/Walker-v0/a12_over_direct/nca]; rule_based 0.81 [P:E1/ObstacleTraverser-v1/a12_over_direct/rule_based] vs 0.76 [P:E1/Walker-v0/a12_over_direct/rule_based] (ObstacleTraverser-v1 vs Walker-v0): holds for both arms; no medium extension task exists |
| P5 | NOT TESTED | NOT TESTED: Carrier-v0 and BeamToppler-v0 both failed the CEILING gate (Amendment 3.2 a) |
| P6 | PENDING (a3-lab2) | PENDING |
| P7 | NOT TESTED | NOT TESTED: E4 (7x7) withdrawn (Amendment 3.2 e); scaling reported from E5 only |
| V-rule Pusher-v0 nca | PENDING | PENDING |
| V-rule Pusher-v0 rule_based | PENDING | PENDING |
| V-rule UpStepper-v0 nca | PENDING (a3-lab) | PENDING |
| V-rule UpStepper-v0 rule_based | PENDING (a3-lab) | PENDING |
| V-rule Walker-v0 nca | PENDING (a3-lab) | PENDING |
| V-rule Walker-v0 rule_based | PENDING (a3-lab) | PENDING |

[Results and provenance](docs/results/README.md)

<!-- results:end -->

![Best-so-far fitness curves by task and encoding](docs/results/figures/fig01_best_so_far_curves.png)

![Recorded champion fitness and fitness after controller retraining](docs/results/figures/fig03_recorded_vs_reevaluated.png)

## Encodings

| Arm | Genome and decoding |
| --- | --- |
| [`direct`](docs/methods/direct.md) | One material ID per voxel, reshaped into a body grid. |
| [`direct_v`](docs/methods/direct_v.md) | The direct genome and mutation operator with validity-filtered initialization and offspring. |
| [`nca`](docs/methods/nca.md) | Neural weights control local updates from a central seed. |
| [`rule_based`](docs/methods/rule_based.md) | A variable-length rule list controls local cell updates. |
| [`rule_based_monotone`](docs/methods/rule_based.md#monotone-ablation) | A within-encoding ablation that prevents deletion of occupied cells. |

## Experiments

| Experiment | Task | Seeds | Genome evaluations per run | PPO steps per training | K | Machine |
| --- | --- | --- | --- | --- | --- | --- |
| E1 | Walker-v0 | 0–9 | 300 | 1,000,000 | 1 | lab-1 |
| E1 | UpStepper-v0 | 0–9 | 300 | 1,200,000 | 2 | lab-1 |
| E1 | ObstacleTraverser-v1 | 0–9 | 300 | 1,500,000 | 1 | lab-1 |
| E2 | Walker-v0 | 0–4 primary, 0–9 secondary | 200 | 1,000,000 | 1 | lab-1 |
| E2 | UpStepper-v0 | 0–9 | 300 | 1,200,000 | 2 | lab-1 |
| E3 | Pusher-v0 | 0–4 | Capacity lock, 150–300 in steps of 15 | 1,100,000 | 1 | lab2, native Windows |
| E4 | Walker-v0 at 7×7 | Withdrawn | — | — | — | — |
| E5 | Encoding grids 5×5, 7×7, 9×9, 11×11 | 0 (grid-study RNG seed) | No evolution | — | — | macOS |

K is the number of PPO trainings per valid genome. E1 includes a separate monotone contrast on Walker-v0 and UpStepper-v0 seeds 0–4. [Experiment designs and registered stages](docs/experiments.md).

## Quickstart

Bootstrap the pinned environment for your OS, then check the simulator and run the tests. [Install and verify](REPRODUCE.md#install-and-verify).

```sh
. .venv/bin/activate
python -c "import evogym.envs, gymnasium, stable_baselines3; print('Simulator and PPO dependencies import')"
nice -n 10 make test PYTHON=python
```

## Reproduce the results

Download the analysis inputs and regenerate the reports, tables and figures. [Data package](DATA.md) · [Reproduction commands](REPRODUCE.md).

## Repository map

| Path | Contents |
| --- | --- |
| [`evodevo/encoders/`](evodevo/encoders/) | Genomes, mutations and decoders |
| [`evodevo/evolution/`](evodevo/evolution/) and [`evodevo/evaluation/`](evodevo/evaluation/) | Search and controller fitness |
| [`evodevo/experiments/`](evodevo/experiments/) and [`evodevo/campaign/`](evodevo/campaign/) | Configurations and campaign execution |
| [`evodevo/analysis/final/`](evodevo/analysis/final/) | Release analysis and README generator |
| [`docs/`](docs/README.md) and [`tests/`](tests/) | Documentation and tests |

The pre-registration chain runs from the original decisions and analysis protocol through the extension and amendments. [Registration history](docs/preregistration.md) · [Threats to validity](docs/threats_to_validity.md).

## Citation and licence

Cite *Grown, Not Drawn: developmental vs direct encodings for evolving soft-robot bodies* and the release version used.

<!-- identity:begin -->
Use the author and version metadata in [CITATION.cff](CITATION.cff). See [AUTHORS.md](AUTHORS.md) for affiliations.
<!-- identity:end -->

Code is available under the [MIT License](LICENSE). The data, figures and documentation are available under [CC BY 4.0](LICENSE-DATA.md).

The project uses [EvoGym](https://evolutiongym.github.io/) for simulation and [Stable-Baselines3](https://stable-baselines3.readthedocs.io/) for PPO.
