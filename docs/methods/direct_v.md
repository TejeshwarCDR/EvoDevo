# Direct encoding with valid initialization

`direct_v` shares the direct genome, decoder and mutation operator. The registered 5×5 sampler keeps valid draws from the direct prior. Later offspring use the ordinary direct mutation and reject invalid proposals before spending an evaluation slot. The sampler retries the parent before drawing another survivor. [Registered ablation](../campaign_prep/a3/AMENDMENT_3.md#e2-ablation) · [ValidityFilterSampler](../../evodevo/evolution/samplers.py).

Produce an example using the registered sampler wrapper.

```python
from evodevo.core.config import ExperimentConfig
from dataclasses import replace
from evodevo.encoders.direct.encoder import DirectEncoder
from evodevo.core.factors import ExperimentFactors
from evodevo.evolution.samplers import DIRECT_V_SAMPLER, arm_rng, make_sampler

encoder = DirectEncoder(ExperimentFactors(dev_steps=10, init_condition="center_seed", seed=0))
config = replace(ExperimentConfig.from_method_yaml("evodevo/experiments/configs/direct/walker.yaml"), sampler=DIRECT_V_SAMPLER)
sampler = make_sampler(encoder, config, "direct_v")
[(genome, sampling_record)] = sampler.initial(arm_rng(0, "direct_v"), 1)
print(encoder.serialize_genome(genome))
```
