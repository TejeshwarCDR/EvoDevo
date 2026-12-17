# Rule-based development

The genome is a variable-length list of conditional rewrite rules. Rules use local material neighbours to propose updates. The interpreter resolves competing proposals and reads out the developed material grid. Mutations edit rule fields and the rule list. [Encoder](../../evodevo/encoders/rule_based/encoder.py) · [Rule language](../rule-language-spec.md).

Generate and serialize a rule list from the implementation.

```python
import numpy as np
from evodevo.core.factors import ExperimentFactors
from evodevo.encoders.rule_based.encoder import RuleBasedEncoder

encoder = RuleBasedEncoder(ExperimentFactors(dev_steps=10, init_condition="center_seed", seed=0))
genome = encoder.random_genome(np.random.default_rng(0))
print(encoder.serialize_genome(genome))
print(encoder.decode(genome))
```

## Monotone ablation

`rule_based_monotone` prevents occupied cells from reverting to empty during development. The original campaign includes this within-encoding contrast on Walker-v0 and UpStepper-v0. [Rule-based configuration](../../evodevo/encoders/rule_based/resolved_config.py) · [E1 results](../results/e1_main.md).
