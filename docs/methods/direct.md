# Direct encoding

The genome is a flat array of integer material codes. The decoder reshapes it into a voxel grid. Mutation selects loci independently and draws a different material at each selected locus. [Encoder implementation](../../evodevo/encoders/direct/encoder.py) · [Material codes](../../evodevo/core/materials.py).

Generate and serialize an example using the implementation.

```python
import numpy as np
from evodevo.core.factors import ExperimentFactors
from evodevo.encoders.direct.encoder import DirectEncoder

encoder = DirectEncoder(ExperimentFactors(dev_steps=10, init_condition="center_seed", seed=0))
genome = encoder.random_genome(np.random.default_rng(0))
print(encoder.serialize_genome(genome))
print(encoder.decode(genome))
```
