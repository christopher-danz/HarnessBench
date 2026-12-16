"""Known-answer tests for hlab.stats (SPEC §8.1)."""

import numpy as np
import pandas as pd
import pytest
from scipy import stats as sps

from hlab.stats import core as st


def test_holm_known_answer():
    # classic example: p = [0.01, 0.04, 0.03, 0.005] -> sorted 0.005,0.01,0.03,0.04
    # adj: 4*0.005=0.02, 3*0.01=0.03, 2*0.03=0.06, 1*0.04=0.04 -> monotone 0.06
    assert st.holm([0.01, 0.04, 0.03, 0.005]) == pytest.approx([0.03, 0.06, 0.06, 0.02])


def test_holm_caps_at_one():
    assert st.holm([0.6, 0.9]) == [1.0, 1.0]


def test_pass_at_k():
    assert st.pass_at_k(5, 0, 1) == 0.0
    assert st.pass_at_k(5, 5, 3) == 1.0
    assert st.pass_at_k(4, 2, 1) == pytest.approx(0.5)
    # n=4, c=1, k=2 -> 1 - C(3,2)/C(4,2) = 1 - 3/6
    assert st.pass_at_k(4, 1, 2) == pytest.approx(0.5)


def test_mcnemar_exact():
    # 8 discordant pairs, all favour a -> two-sided binomial p = 2 * 0.5^8
    a = np.array([1] * 8 + [1, 0])
    b = np.array([0] * 8 + [1, 0])
    assert st.mcnemar(a, b) == pytest.approx(2 * 0.5**8)
    assert st.mcnemar(a, a) == 1.0


def test_permutation_exact_small():
    # d = [1,1,1,1]: only all-plus / all-minus reach |mean| = 1 -> p = 2/16
    assert st.paired_permutation_test(np.ones(4), np.zeros(4)) == pytest.approx(2 / 16)
    assert st.paired_permutation_test(np.zeros(3), np.zeros(3)) == 1.0


def test_permutation_matches_large_sample_direction():
    rng = np.random.default_rng(1)
    a = rng.normal(0.5, 1, 40)
    b = np.zeros(40)
    p = st.paired_permutation_test(a, b, n_perm=4000)
    p_t = sps.ttest_rel(a, b).pvalue
    assert p < 0.05 and abs(p - p_t) < 0.05


def test_paired_bootstrap_constant_difference():
    ci = st.paired_bootstrap_diff(np.full(10, 0.7), np.full(10, 0.2))
    assert ci.estimate == pytest.approx(0.5)
    assert ci.low == pytest.approx(0.5) and ci.high == pytest.approx(0.5)


def test_cluster_bootstrap_ci_mean_and_coverage():
    # per-task means are 0, 1, 0.5, 0.5 -> grand mean 0.5 regardless of repeats per task
    df = pd.DataFrame(
        {
            "task_id": ["a"] * 4 + ["b"] * 2 + ["c"] * 2 + ["d"] * 2,
            "success": [0, 0, 0, 0, 1, 1, 1, 0, 0, 1],
        }
    )
    ci = st.cluster_bootstrap_ci(df, "success", seed=3)
    assert ci.estimate == pytest.approx(0.5)  # task-weighted, not run-weighted (0.4)
    assert ci.low < 0.5 < ci.high
    assert ci.n == 4


def test_cluster_bootstrap_degenerate():
    df = pd.DataFrame({"task_id": ["a"], "success": [1.0]})
    ci = st.cluster_bootstrap_ci(df, "success")
    assert (ci.estimate, ci.low, ci.high) == (1.0, 1.0, 1.0)


def test_min_detectable_effect_shrinks_with_n():
    assert st.min_detectable_effect(100) < st.min_detectable_effect(25)
    # n=25, p=.5: z=1.96+0.8416=2.8016, sd=sqrt(.5)=.7071 -> 2.8016*.7071/5
    assert st.min_detectable_effect(25) == pytest.approx(2.8016 * 0.70711 / 5, rel=1e-3)


def test_pairwise_comparisons_lift():
    rows = []
    for t in range(6):
        for _ in range(2):
            rows.append({"harness": "base", "model": "m", "task_id": f"t{t}", "success": 0.0})
            rows.append({"harness": "good", "model": "m", "task_id": f"t{t}", "success": 1.0})
    out = st.pairwise_comparisons(pd.DataFrame(rows), baseline="base")
    assert len(out) == 1
    r = out.iloc[0]
    assert (r.a, r.b) == ("good", "base")
    assert r["diff"] == pytest.approx(1.0)
    assert r.p == pytest.approx(2 / 64)  # exact sign-flip test, 6 tasks
    assert r.p_holm == pytest.approx(r.p)


# --------------------------------------------------------------------------- model of record (GLMM / GEE)
def _two_harness_frame(p_a, p_b, n_tasks=20, reps=10):
    rows = []
    for t in range(n_tasks):
        for h, p in (("base", p_a), ("x", p_b)):
            k = round(p * reps)
            rows += [{"task_id": f"t{t}", "harness": h, "model": "m", "success": i < k} for i in range(reps)]
    return pd.DataFrame(rows)


def test_gee_known_log_odds_ratio():
    """Identical proportions in every task: the GEE coefficient is exactly logit(0.8) - logit(0.5) = log 4."""
    from hlab.stats.models import fit_gee

    res = fit_gee(_two_harness_frame(0.5, 0.8), baseline="base")
    assert res["ok"]
    term = next(t for t in res["terms"] if t["term"] == "harness[x]")
    assert term["estimate"] == pytest.approx(np.log(4), abs=1e-6)
    assert term["odds_ratio"] == pytest.approx(4.0, rel=1e-5)
    intercept = next(t for t in res["terms"] if t["term"] == "Intercept")
    assert intercept["estimate"] == pytest.approx(0.0, abs=1e-6)


def test_glmm_recovers_simulated_effect():
    """Simulated logit model with task random intercepts (sd 1.0) and a harness effect of +1.0."""
    from hlab.stats.models import fit_glmm

    rng = np.random.default_rng(7)
    rows = []
    for t in range(60):
        u = rng.normal(0, 1.0)
        for h, beta in (("base", 0.0), ("x", 1.0)):
            for _ in range(6):
                p = 1 / (1 + np.exp(-(u + beta)))
                rows.append({"task_id": f"t{t}", "harness": h, "model": "m", "success": bool(rng.random() < p)})
    res = fit_glmm(pd.DataFrame(rows), baseline="base")
    assert res["ok"], res
    term = next(t for t in res["terms"] if t["term"] == "harness[x]")
    assert 0.6 < term["estimate"] < 1.4
    assert term["ci_low"] > 0


def test_model_of_record_degenerate_and_interaction_terms():
    from hlab.stats.models import model_of_record

    allwin = _two_harness_frame(1.0, 1.0, n_tasks=5, reps=2)
    out = model_of_record(allwin, baseline="base")
    assert out["primary"] is None and not out["gee"]["ok"] and "variation" in out["gee"]["reason"]
    df = pd.concat([_two_harness_frame(0.4, 0.7).assign(model="a"), _two_harness_frame(0.3, 0.8).assign(model="b")])
    out = model_of_record(df, baseline="base")
    names = {t["term"] for t in out["gee"]["terms"]}
    assert {"harness[x]", "model[b]", "harness[x] x model[b]"} <= names


def test_check_poolable_only_harnesses_may_differ():
    from hlab.report.build import check_poolable

    base = {"models": ["m"], "suites": [{"own": {}}], "budgets": {"x": 1}, "repeats": 1, "seed": 7, "profile": "p"}
    assert check_poolable(base, {**base, "harnesses": ["other"], "id": "e2"}) == []
    assert check_poolable(base, {**base, "seed": 8}) == ["seed"]
    assert check_poolable(base, {**base, "models": ["n"], "budgets": {"x": 2}}) == ["models", "budgets"]


def test_budget_bound_harnesses_known_answer():
    import pandas as pd

    from hlab.report.build import budget_bound_harnesses

    df = pd.DataFrame(
        {
            "harness": ["a"] * 4 + ["b"] * 4,
            "termination_reason": ["budget_tokens", "budget_steps", "completed", "completed",
                                   "budget_tokens", "completed", "completed", "completed"],
        }
    )
    out = budget_bound_harnesses(df)  # a: 2/4 = 50%, b: 1/4 = 25% (threshold inclusive)
    assert len(out) == 1 and "a (50%), b (25%)" in out[0]
    assert budget_bound_harnesses(df, share=0.6) == []
