# Neural cellular automaton

The genome stores a vector of standard-normal coordinates. The decoder unpacks the coordinates into a dense per-cell network and develops a grid from a central seed. The primary configuration uses bounded leaky updates and a modal window readout. [Encoder](../../evodevo/encoders/nca/encoder.py) · [Primary parameters](../../evodevo/encoders/nca/resolved_config.py) · [Parameter count](../architecture.md#nca-parameter-count).

This example uses the primary NCA architecture and readout to generate a genome.

```python
import numpy as np
from evodevo.core.factors import ExperimentFactors
from evodevo.encoders.nca.encoder import NCAEncoder
from evodevo.encoders.nca.resolved_config import PRIMARY

encoder = NCAEncoder(
    factors=ExperimentFactors(dev_steps=100, init_condition="center_seed", seed=0, hidden_channels=PRIMARY.hidden_channels),
    update_rule=PRIMARY.update_rule,
    readout_mode=PRIMARY.readout_mode,
)
genome = encoder.random_genome(np.random.default_rng(0))
print(encoder.serialize_genome(genome))
```
