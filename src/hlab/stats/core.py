"""Statistics (SPEC §8.1). Per-task aggregation first, then task-level resampling.

Every function has a known-answer unit test in tests/test_stats.py.
"""

from __future__ import annotations

from dataclasses import dataclass
from math import comb

import numpy as np
import pandas as pd
from scipy import stats as sps


@dataclass
class CI:
    estimate: float
    low: float
    high: float
    n: int

    def fmt(self, pct: bool = True) -> str:
        if self.n == 0 or np.isnan(self.estimate):
            return "–"
        if pct:
            return f"{100 * self.estimate:.0f}% [{100 * self.low:.0f}, {100 * self.high:.0f}]"
        return f"{self.estimate:.3g} [{self.low:.3g}, {self.high:.3g}]"


def per_task(df: pd.DataFrame, value: str, by: list[str]) -> pd.DataFrame:
    """Mean of ``value`` over repeats for each (by..., task) cell."""
    return df.groupby([*by, "task_id"], as_index=False)[value].mean()


def cluster_bootstrap_ci(
    df: pd.DataFrame, value: str, cluster: str = "task_id", n_boot: int = 2000, alpha: float = 0.05, seed: int = 0
) -> CI:
    """95% CI of the mean, resampling clusters (tasks) and repeats nested within tasks."""
    d = df[[cluster, value]].dropna()
    if d.empty:
        return CI(float("nan"), float("nan"), float("nan"), 0)
    groups = [g[value].to_numpy(dtype=float) for _, g in d.groupby(cluster)]
    est = float(np.mean([g.mean() for g in groups]))
    if len(groups) == 1 and len(groups[0]) == 1:
        return CI(est, est, est, 1)
    rng = np.random.default_rng(seed)
    k = len(groups)
    boots = np.empty(n_boot)
    for b in range(n_boot):
        idx = rng.integers(0, k, k)
        means = []
        for i in idx:
            g = groups[i]
            means.append(g[rng.integers(0, len(g), len(g))].mean())
        boots[b] = np.mean(means)
    lo, hi = np.quantile(boots, [alpha / 2, 1 - alpha / 2])
    return CI(est, float(lo), float(hi), k)


def paired_bootstrap_diff(a: np.ndarray, b: np.ndarray, n_boot: int = 5000, alpha: float = 0.05, seed: int = 0) -> CI:
    """CI for mean(a - b) over paired units (tasks)."""
    a, b = np.asarray(a, float), np.asarray(b, float)
    d = a - b
    if len(d) == 0:
        return CI(float("nan"), float("nan"), float("nan"), 0)
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, len(d), (n_boot, len(d)))
    boots = d[idx].mean(axis=1)
    lo, hi = np.quantile(boots, [alpha / 2, 1 - alpha / 2])
    return CI(float(d.mean()), float(lo), float(hi), len(d))


def paired_permutation_test(a: np.ndarray, b: np.ndarray, n_perm: int = 10000, seed: int = 0) -> float:
    """Two-sided sign-flip permutation test for mean(a - b) = 0. Exact when 2^n <= n_perm."""
    d = np.asarray(a, float) - np.asarray(b, float)
    n = len(d)
    if n == 0 or np.allclose(d, 0):
        return 1.0
    obs = abs(d.mean())
    if 2**n <= n_perm:
        signs = ((np.arange(2**n)[:, None] >> np.arange(n)) & 1) * 2 - 1
        null = np.abs((signs * d).mean(axis=1))
        return float(np.mean(null >= obs - 1e-12))
    rng = np.random.default_rng(seed)
    signs = rng.choice([-1, 1], size=(n_perm, n))
    null = np.abs((signs * d).mean(axis=1))
    return float((np.sum(null >= obs - 1e-12) + 1) / (n_perm + 1))


def mcnemar(a: np.ndarray, b: np.ndarray) -> float:
    """Exact McNemar test on paired binary outcomes (single repeat)."""
    a, b = np.asarray(a, bool), np.asarray(b, bool)
    n01 = int(np.sum(a & ~b))
    n10 = int(np.sum(~a & b))
    n = n01 + n10
    if n == 0:
        return 1.0
    return float(min(1.0, sps.binomtest(n01, n, 0.5).pvalue))


def holm(pvals: list[float]) -> list[float]:
    """Holm-Bonferroni adjusted p-values (same order as input)."""
    m = len(pvals)
    order = np.argsort(pvals)
    adj = np.empty(m)
    running = 0.0
    for rank, i in enumerate(order):
        running = max(running, (m - rank) * pvals[i])
        adj[i] = min(1.0, running)
    return adj.tolist()


def pass_at_k(n: int, c: int, k: int) -> float:
    """Unbiased pass@k estimator (Chen et al. 2021): n samples, c correct."""
    if n - c < k:
        return 1.0
    return 1.0 - comb(n - c, k) / comb(n, k)


def min_detectable_effect(n_tasks: int, p: float = 0.5, alpha: float = 0.05, power: float = 0.8) -> float:
    """Approximate MDE for a paired difference in success rate across n tasks (normal approx.)."""
    if n_tasks <= 0:
        return float("nan")
    z = sps.norm.ppf(1 - alpha / 2) + sps.norm.ppf(power)
    sd = np.sqrt(2 * p * (1 - p))  # conservative sd of per-task paired differences
    return float(z * sd / np.sqrt(n_tasks))


def pairwise_comparisons(
    df: pd.DataFrame,
    value: str = "success",
    factor: str = "harness",
    within: str = "model",
    baseline: str | None = None,
    seed: int = 0,
) -> pd.DataFrame:
    """Paired comparisons of ``factor`` levels within each ``within`` level, Holm-corrected.

    With ``baseline`` set, compares every level against it (lift over baseline);
    otherwise all pairs.
    """
    rows = []
    for w, sub in df.groupby(within):
        pt = per_task(sub, value, [factor]).pivot(index="task_id", columns=factor, values=value)
        levels = list(pt.columns)
        if baseline and baseline in levels:
            pairs = [(lv, baseline) for lv in levels if lv != baseline]
        else:
            pairs = [(x, y) for i, x in enumerate(levels) for y in levels[i + 1 :]]
        repeats = sub.groupby([factor, "task_id"]).size().max()
        for x, y in pairs:
            both = pt[[x, y]].dropna()
            a, b = both[x].to_numpy(), both[y].to_numpy()
            ci = paired_bootstrap_diff(a, b, seed=seed)
            if repeats == 1 and value == "success":
                p, test = mcnemar(a, b), "mcnemar"
            else:
                p, test = paired_permutation_test(a, b, seed=seed), "permutation"
            rows.append(
                {
                    within: w,
                    "a": x,
                    "b": y,
                    "diff": ci.estimate,
                    "ci_low": ci.low,
                    "ci_high": ci.high,
                    "n_tasks": ci.n,
                    "p": p,
                    "test": test,
                }
            )
    out = pd.DataFrame(rows)
    if not out.empty:
        out["p_holm"] = holm(out["p"].tolist())
    return out
