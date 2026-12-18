import math

import numpy as np
import pandas as pd
import pytest

from evodevo.analysis.final import a3, stats
from evodevo.analysis.final.common import Prov, Roots


def test_registered_normal_and_exact_mann_whitney():
    a, b = list(range(10)), list(range(10, 20))
    u, p, method = stats.mw_registered(a, b)
    sigma = math.sqrt(10 * 10 * 21 / 12)
    assert u == 0
    assert p == pytest.approx(math.erfc(50 / (sigma * math.sqrt(2))), abs=1e-15)
    assert method == "normal approximation"
    assert stats.exact_mann_whitney(a, b) == (0, 2 / math.comb(20, 10))
    assert stats.mw_registered([1, 2], [3, 4]) == (0, 2 / 6, "exact enumeration")


def test_ties_and_holm():
    # Four of the six labelled assignments give the extreme U values
    # 0.5 and 3.5. The other two tie at the center.
    a, b = [1, 2], [2, 3]
    assert stats.exact_mann_whitney(a, b) == (0.5, 4 / 6)
    assert stats.a12(a, b) == 0.125
    assert stats.holm([0.025, 0.01, 0.024, 0.8]) == pytest.approx([0.072, 0.04, 0.072, 0.8])


def test_scipy_cross_check():
    scipy = pytest.importorskip(
        "scipy.stats", reason="optional cross-check against SciPy, which the pinned environment does not include"
    )
    a, b = list(range(10)), list(range(8, 18))
    u, p, _ = stats.mw_registered(a, list(range(10, 20)))
    normal = scipy.mannwhitneyu(a, list(range(10, 20)), method="asymptotic", use_continuity=False)
    assert u == normal.statistic
    assert p == pytest.approx(normal.pvalue)

    checks = stats.scipy_mw(a, b)
    exact_u, exact_p = stats.exact_mann_whitney(a, b)
    assert checks["permutation_exact_p"] == pytest.approx(exact_p)
    assert exact_u / (len(a) * len(b)) == stats.a12(a, b)
    untied = scipy.mannwhitneyu([1, 4], [2, 3, 5], method="exact")
    assert stats.exact_mann_whitney([1, 4], [2, 3, 5]) == pytest.approx((untied.statistic, untied.pvalue))


def test_a12_90_percentile_interval():
    a, b = [1, 2, 3, 5, 7], [0, 3, 4, 6, 8]
    generator = np.random.default_rng(0)
    values = []
    for _ in range(4000):
        x = generator.choice(a, len(a))[:, None]
        y = generator.choice(b, len(b))
        values.append(((x > y).sum() + 0.5 * (x == y).sum()) / (len(a) * len(b)))
    expected = tuple(np.percentile(values, [5, 95]))
    assert stats.a12_ci(a, b, level=0.90) == expected
    assert stats.a12_ci(a, b, level=0.95) != expected


@pytest.mark.parametrize("counter", ["total", "valid"])
def test_threshold_boundary_and_not_reached_ranks(tmp_path, counter):
    frame = pd.DataFrame(
        [
            {"eval_index": 0, "evals_spent": 1, "evals_valid_cumulative": 0, "fitness": 100, "valid": False},
            {"eval_index": 198, "evals_spent": 199, "evals_valid_cumulative": 4, "fitness": 8, "valid": True},
            {"eval_index": 199, "evals_spent": 200, "evals_valid_cumulative": 5, "fitness": 10, "valid": True},
            {"eval_index": 200, "evals_spent": 201, "evals_valid_cumulative": 6, "fitness": 11, "valid": True},
        ]
    )
    key = "evals_to_target_" + counter
    hit = a3.endpoints(frame, 200, target=10)[key]
    assert hit == (200 if counter == "total" else 5)
    assert a3.endpoints(frame.drop(2), 200, target=10)[key] is None

    groups = {"x": [hit - 1, None], "y": [hit, None]}
    provenance = Prov(Roots([tmp_path], tmp_path))
    rows, _ = a3.family(provenance, "fixture", groups, [("x", "y")], [], lower_is_better=True)
    assert rows[0]["a12"] == 0.625
