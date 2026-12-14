"""Model of record (SPEC §8.1): success ~ harness * model with tasks as a random effect.

Primary: Bayesian mixed-effects logistic regression (statsmodels BinomialBayesMixedGLM, variational
Bayes) with a random intercept per task. Robustness check (and fallback when the GLMM fails or is
degenerate): GEE with a binomial family and exchangeable correlation, clustered by task.
Coefficients are log-odds; odds ratios and 95 % intervals are reported for each term.
"""

from __future__ import annotations

import math
import warnings

import numpy as np
import pandas as pd
from scipy import stats as sps


def _design(df: pd.DataFrame, outcome: str, baseline: str | None) -> tuple[pd.DataFrame, str]:
    d = df[[outcome, "harness", "model", "task_id"]].dropna().copy()
    d["y"] = d[outcome].astype(float)
    harnesses = sorted(d["harness"].unique())
    ref = baseline if baseline in harnesses else harnesses[0]
    models = sorted(d["model"].unique())
    h = f"C(harness, Treatment(reference={ref!r}))"
    if len(models) > 1:
        m = f"C(model, Treatment(reference={models[0]!r}))"
        formula = f"y ~ {h} * {m}" if len(harnesses) > 1 else f"y ~ {m}"
    else:
        formula = f"y ~ {h}"
    return d, formula


def _clean_term(term: str) -> str:
    """'C(harness, Treatment(reference='x'))[T.aider]' -> 'harness[aider]'."""
    out = []
    for part in term.split(":"):
        if part.startswith("C(") and "[T." in part:
            var = part[2:].split(",")[0].split(")")[0]
            level = part.split("[T.", 1)[1].rstrip("]")
            out.append(f"{var}[{level}]")
        else:
            out.append(part)
    return " x ".join(out)


def _terms(names, est, se, p=None) -> list[dict]:
    rows = []
    for i, name in enumerate(names):
        e, s = float(est[i]), float(se[i])
        pv = float(p[i]) if p is not None else (2 * sps.norm.sf(abs(e / s)) if s > 0 else float("nan"))
        rows.append(
            {
                "term": _clean_term(name),
                "estimate": e,
                "se": s,
                "ci_low": e - 1.96 * s,
                "ci_high": e + 1.96 * s,
                "p": pv,
                "odds_ratio": math.exp(e) if abs(e) < 50 else float("inf"),
            }
        )
    return rows


def fit_gee(df: pd.DataFrame, outcome: str = "success", baseline: str | None = None) -> dict:
    import statsmodels.api as sm
    import statsmodels.formula.api as smf

    d, formula = _design(df, outcome, baseline)
    base = {
        "method": "GEE (binomial, exchangeable, clustered by task)",
        "formula": formula,
        "n_obs": len(d),
        "n_groups": int(d["task_id"].nunique()),
    }
    if d["y"].nunique() < 2:
        return {**base, "ok": False, "reason": "outcome has no variation"}
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            res = smf.gee(
                formula, "task_id", d, family=sm.families.Binomial(), cov_struct=sm.cov_struct.Exchangeable()
            ).fit()
        est, se = np.asarray(res.params), np.asarray(res.bse)
        if not (np.all(np.isfinite(est)) and np.all(np.isfinite(se))) or np.any(np.abs(est) > 15):
            return {**base, "ok": False, "reason": "non-finite or separated estimates (perfect prediction)"}
        return {**base, "ok": True, "terms": _terms(list(res.params.index), est, se, np.asarray(res.pvalues))}
    except Exception as e:  # singular design, separation, ...
        return {**base, "ok": False, "reason": f"{type(e).__name__}: {e}"}


def fit_glmm(df: pd.DataFrame, outcome: str = "success", baseline: str | None = None, seed: int = 0) -> dict:
    from statsmodels.genmod.bayes_mixed_glm import BinomialBayesMixedGLM

    d, formula = _design(df, outcome, baseline)
    base = {
        "method": "GLMM (logit, random intercept per task, variational Bayes)",
        "formula": formula,
        "n_obs": len(d),
        "n_groups": int(d["task_id"].nunique()),
    }
    if d["y"].nunique() < 2:
        return {**base, "ok": False, "reason": "outcome has no variation"}
    if d["task_id"].nunique() < 3:
        return {**base, "ok": False, "reason": "fewer than 3 tasks"}
    try:
        np.random.seed(seed)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            mdl = BinomialBayesMixedGLM.from_formula(formula, {"task": "0 + C(task_id)"}, d)
            res = mdl.fit_vb()
        est, sd = np.asarray(res.fe_mean), np.asarray(res.fe_sd)
        if not (np.all(np.isfinite(est)) and np.all(np.isfinite(sd))) or np.any(np.abs(est) > 15):
            return {**base, "ok": False, "reason": "non-finite or separated estimates"}
        task_sd = float(np.exp(res.vcp_mean[0])) if len(res.vcp_mean) else None
        return {
            **base,
            "ok": True,
            "terms": _terms(mdl.exog_names, est, sd),
            "task_sd": task_sd,
            "note": "intervals are posterior mean +/- 1.96 posterior SD; p from the normal approximation",
        }
    except Exception as e:
        return {**base, "ok": False, "reason": f"{type(e).__name__}: {e}"}


def model_of_record(df: pd.DataFrame, outcome: str = "success", baseline: str | None = None) -> dict:
    """GLMM if it fits, GEE as robustness check / fallback. Returns both."""
    glmm = fit_glmm(df, outcome, baseline)
    gee = fit_gee(df, outcome, baseline)
    primary = glmm if glmm.get("ok") else (gee if gee.get("ok") else None)
    return {"primary": primary, "glmm": glmm, "gee": gee}
