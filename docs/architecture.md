# Architecture

```mermaid
flowchart LR
    A[Seeded or mutated genome] --> B[Arm-specific decoder]
    B --> C[Shared body validity gate]
    C -->|invalid| D[Sentinel fitness]
    C -->|valid| E[PPO trainings]
    E --> F[Aggregate task fitness]
    D --> G[Log evaluation and update search]
    F --> G
    G --> A
```

Each encoder provides initialization, mutation, decoding and serialization. Structural checks examine the decoded grid shape, valid materials, connectivity and actuators. PPO trains a fresh controller per configured repetition. Selection and logging consume the scalar fitness. [Encoder interface](../evodevo/encoders/base.py) · [Body checks](../evodevo/morphology/validate.py).

## NCA parameter count

The primary NCA has five material channels and zero hidden state channels. Its perception concatenates the centre and the four axial neighbours, yielding 25 inputs. A dense layer maps those inputs to 16 hidden activations, and a second layer maps those activations to five state updates. Both layers include biases, so the genome has `25 × 16 + 16 + 16 × 5 + 5 = 501` parameters. [Primary configuration](../evodevo/encoders/nca/resolved_config.py) · [Parameter sizing and packing](../evodevo/encoders/nca/encoder.py).

## Fairness enforced in code

| Rule | Enforcement |
| --- | --- |
| Match task, body grid, search budget and PPO configuration within comparisons | [`experiments/fairness.py:assert_comparable`](../evodevo/experiments/fairness.py) checks shared settings in [`experiments/benchmark.py:check_fairness`](../evodevo/experiments/benchmark.py). |
| Match evaluation accounting policy | [`experiments/fairness.py:assert_identical_policy`](../evodevo/experiments/fairness.py) compares invalid-genome handling, cache charges and budget counters. |
| Share decoder and mutation settings with the valid-initialization control | [`experiments/fairness.py:assert_sampler_arm_kwargs`](../evodevo/experiments/fairness.py) checks the control against its base. [`evolution/samplers.py:make_sampler`](../evodevo/evolution/samplers.py) selects the registered initializer. |
| Apply the same body validity and invalid fitness rules | [`evaluation/ppo_runner.py:validate_and_decode`](../evodevo/evaluation/ppo_runner.py) calls [`morphology/validate.py:validate_body`](../evodevo/morphology/validate.py). |
| Charge all genomes submitted for evaluation, including invalid and repeated bodies | [`evolution/ea.py:run_ea`](../evodevo/evolution/ea.py) caps the evaluation loop. [`evolution/eval_bookkeeping.py:EvaluationTracker.record_result`](../evodevo/evolution/eval_bookkeeping.py) records evaluations. |
| Use the configured controller repetition and aggregation | [`evaluation/ppo_runner.py:ppo_seed` and `aggregate_seed_results`](../evodevo/evaluation/ppo_runner.py) define seed repetition and fitness aggregation. |
| Retrain repeated bodies under cache-off settings | [`evolution/eval_bookkeeping.py:resolve_cache`](../evodevo/evolution/eval_bookkeeping.py) follows the cache setting. |
| Initialize runs reproducibly | [`evolution/samplers.py:arm_rng`](../evodevo/evolution/samplers.py) derives the sampler stream from the run seed and arm. [`evolution/ea.py:run_ea`](../evodevo/evolution/ea.py) initializes the EA stream. |

See the [mutation calibration disclosure](results/mutation_step.md) for the observed displacement at the deployed settings.

The validity-filtered arm logs rejected proposals separately and submits only accepted genomes to the evaluation budget. [Proposal sampler](../evodevo/evolution/samplers.py).
