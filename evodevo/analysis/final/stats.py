"""Statistics.

* REGISTERED implementation for E1 (a2-production packages): ``evodevo.campaign.milestone._stats``
  (Kruskal-Wallis, pairwise Mann-Whitney U, Holm over the pairs given, A12, bootstrap 95% CI with
  seed 0 and 4,000 resamples). Its Mann-Whitney p is exact by enumeration only when
  C(n_a + n_b, n_a) <= 100,000 and a normal approximation (no tie or continuity correction) otherwise.
* EXACT Mann-Whitney (registered for E2-E5 by Amendment 3 section 6): implemented here by exact
  enumeration of the permutation distribution of the rank sum with the observed tie structure
  (dynamic programming over doubled average ranks), two-sided as in milestone: P(|U - mean| >= |u - mean|).
* scipy cross-checks (SciPy is optional).
"""

from __future__ import annotations

import itertools
import math
from collections import defaultdict

import numpy as np

from evodevo.analysis import stats_protocol as sp
from evodevo.campaign import milestone as ms  # registered implementation (read-only import)

NEG_INF = float("-inf")


def registered_stats(finals):
    """{arm: [values]} -> (omnibus, pairwise) exactly as the milestone package computes them."""
    return ms._stats(finals)


def a12(a, b):
    """Return the Vargha-Delaney A12 effect size: P(a > b) + 0.5 P(a = b)."""
    return ms._a12(a, b)


def a12_ci(a, b, level=0.95, seed=0, n_boot=4000):
    """Use the milestone percentile bootstrap, including seed 0 and 4,000 resamples.

    ANALYSIS_NOTE_A3_3a.md, “90% A12 interval”, specifies the same resample
    stream and the 5th and 95th percentiles for the wording interval.
    """
    if abs(level - 0.95) < 1e-12:
        return ms._a12_ci(a, b, seed=seed, n_boot=n_boot)
    rng = np.random.default_rng(seed)
    samples = [ms._a12(rng.choice(a, len(a)), rng.choice(b, len(b))) for _ in range(n_boot)]
    lo, hi = (0.05, 0.95) if level == 0.90 else ((1 - level) / 2, (1 + level) / 2)
    return tuple(float(v) for v in np.quantile(samples, [lo, hi]))


def holm(pvalues):
    """Holm step-down adjusted p-values, same rule as milestone._stats and stats_protocol."""
    if not pvalues:
        return []
    return list(sp.holm_bonferroni(list(pvalues)).p_holm)


def _ranks(values):
    ranks, _ = ms._average_ranks(values)
    return ranks


def exact_mann_whitney(a, b):
    """Exact two-sided permutation p for U with ties (conditional on the pooled tie structure)."""
    a = [float(v) for v in a]
    b = [float(v) for v in b]
    na, nb = len(a), len(b)
    ranks = _ranks(a + b)
    doubled = [int(round(2 * r)) for r in ranks]
    u2 = sum(doubled[:na]) - na * (na + 1)  # 2U
    mean2 = na * nb  # 2 * mean U
    # DP: number of ways to choose k items with doubled-rank sum s
    dp = [defaultdict(int) for _ in range(na + 1)]
    dp[0][0] = 1
    for r in doubled:
        for k in range(min(na, len(doubled)), 0, -1):
            prev = dp[k - 1]
            if not prev:
                continue
            cur = dp[k]
            for s, c in prev.items():
                cur[s + r] += c
    total = math.comb(na + nb, na)
    extreme = 0
    obs = abs(u2 - mean2)
    for s, c in dp[na].items():
        if abs((s - na * (na + 1)) - mean2) >= obs:
            extreme += c
    return u2 / 2.0, extreme / total


def mw_registered(a, b):
    """Registered milestone p (exact enumeration if C <= 100,000, else normal approximation)."""
    u, p = ms._mann_whitney(a, b)
    method = "exact enumeration" if math.comb(len(a) + len(b), len(a)) <= 100000 else "normal approximation"
    return u, p, method


def mw_protocol(a, b):
    """analysis-protocol.md section 1 implementation (statistics.mann_whitney_u, normal approximation)."""
    u, p = sp.mann_whitney_u(np.asarray(a, float), np.asarray(b, float))
    return float(u), float(p)


def scipy_stats():
    """Returns scipy results if scipy is importable; else None."""
    try:
        from scipy import stats as st
    except ImportError:
        return None
    return st


def scipy_mw(a, b):
    """Return SciPy's two-sided Mann-Whitney U p-values (asymptotic and exact) as a cross-check."""
    st = scipy_stats()
    if st is None:
        return None
    a = np.asarray(a, float)
    b = np.asarray(b, float)
    out = {}
    finite = np.all(np.isfinite(a)) and np.all(np.isfinite(b))
    pooled = np.concatenate([a, b])
    has_ties = len(np.unique(pooled)) < len(pooled)
    if finite:
        res = st.mannwhitneyu(a, b, alternative="two-sided", method="asymptotic", use_continuity=False)
        out["asymptotic_no_cc_p"] = float(res.pvalue)
        if not has_ties:
            res = st.mannwhitneyu(a, b, alternative="two-sided", method="exact")
            out["exact_p"] = float(res.pvalue)
            out["U"] = float(res.statistic)
    # permutation test of the rank-sum statistic, exact enumeration (works with ties and -inf)
    ranks = np.asarray(_ranks(list(a) + list(b)))
    na = len(a)

    def stat(x, y):
        return np.sum(x) - na * (na + 1) / 2.0

    total = math.comb(len(pooled), na)
    if total <= 2_000_000:
        res = st.permutation_test(
            (ranks[:na], ranks[na:]), stat, permutation_type="independent", alternative="two-sided", n_resamples=np.inf
        )
        out["permutation_exact_p"] = float(res.pvalue)
    return out


def scipy_kruskal(groups):
    """Return SciPy's Kruskal-Wallis p-value as a cross-check."""
    st = scipy_stats()
    if st is None:
        return None
    if not all(np.all(np.isfinite(np.asarray(g, float))) for g in groups):
        # replace -inf by a value below every finite one (rank-equivalent)
        finite = [v for g in groups for v in g if np.isfinite(v)]
        floor = (min(finite) if finite else 0.0) - 1e9
        groups = [[v if np.isfinite(v) else floor for v in g] for g in groups]
    res = st.kruskal(*groups)
    return {"H": float(res.statistic), "p": float(res.pvalue)}


def describe(values):
    """Return count, median, quartiles, mean and range of a list of values."""
    vals = [float(v) for v in values if v is not None and np.isfinite(v)]
    if not vals:
        return {"n": 0}
    arr = np.asarray(vals)
    q25, med, q75 = np.quantile(arr, [0.25, 0.5, 0.75])
    return {
        "n": len(vals),
        "mean": float(arr.mean()),
        "sd": float(arr.std(ddof=1)) if len(vals) > 1 else None,
        "median": float(med),
        "q25": float(q25),
        "q75": float(q75),
        "iqr": float(q75 - q25),
        "min": float(arr.min()),
        "max": float(arr.max()),
    }


def kendall_tau_b(x, y):
    """Kendall tau-b (EXPLORATORY rank agreement), numpy-only."""
    n = len(x)
    conc = disc = tx = ty = 0
    for i in range(n):
        for j in range(i + 1, n):
            dx = np.sign(x[i] - x[j])
            dy = np.sign(y[i] - y[j])
            if dx == 0 and dy == 0:
                continue
            if dx == 0:
                tx += 1
            elif dy == 0:
                ty += 1
            elif dx == dy:
                conc += 1
            else:
                disc += 1
    denom = math.sqrt((conc + disc + tx) * (conc + disc + ty))
    return (conc - disc) / denom if denom else float("nan")


def spearman(x, y):
    """Return Spearman's rank correlation, or NaN when either input is constant."""
    rx = np.asarray(_ranks(list(map(float, x))))
    ry = np.asarray(_ranks(list(map(float, y))))
    if rx.std() == 0 or ry.std() == 0:
        return float("nan")
    return float(np.corrcoef(rx, ry)[0, 1])


def min_two_sided_exact_p(na, nb):
    """Return the smallest two-sided exact Mann-Whitney p-value for sizes na and nb."""
    return 2.0 / math.comb(na + nb, na)


def pairs(arms):
    """Return every unordered pair of arms in sorted order."""
    return list(itertools.combinations(sorted(arms), 2))
