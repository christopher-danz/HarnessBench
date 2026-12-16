"""Static, self-contained HTML report (SPEC §10)."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import plotly.io as pio
from jinja2 import Environment, FileSystemLoader, select_autoescape
from plotly.offline import get_plotlyjs

from hlab.config.loader import load_harness_manifest, load_registry, repo_root, runs_dir
from hlab.stats import core as st
from hlab.stats.models import model_of_record
from hlab.store.db import runs_frame
from hlab.util import read_json

TEMPLATES = Path(__file__).parent / "templates"
SERIES = ["#2a6fdb", "#e07b39", "#3aa676", "#c04a6b", "#7d5bbe", "#9a8a3a", "#3a9aa6", "#6b6b6b"]
LAYOUT = dict(
    template="plotly_white",
    margin=dict(l=60, r=20, t=40, b=50),
    font=dict(family="system-ui, sans-serif", size=13),
    colorway=SERIES,
)


def _fig_html(fig: go.Figure) -> str:
    fig.update_layout(**LAYOUT)
    return pio.to_html(fig, include_plotlyjs=False, full_html=False, config={"displaylogo": False})


def _num(x, fmt="{:.0f}"):
    if x is None or (isinstance(x, float) and np.isnan(x)):
        return "–"
    return fmt.format(x)


def _systems(df: pd.DataFrame) -> list[tuple[str, str]]:
    return sorted({(h, m) for h, m in zip(df["harness"], df["model"], strict=True)})


def _col(df: pd.DataFrame, name: str) -> pd.Series:
    return df[name] if name in df.columns else pd.Series([np.nan] * len(df), index=df.index)


def _rate(series: pd.Series) -> str:
    """'k/n (p%)' over the non-null values of a boolean column; a dash when not applicable."""
    v = series.dropna()
    if v.empty:
        return "–"
    k = int(v.astype(bool).sum())
    return f"{k}/{len(v)} ({100 * k / len(v):.0f}%)"


def system_tables(df: pd.DataFrame, seed: int) -> dict[str, list[dict]]:
    eff, effic, res, rel, chg, inter = [], [], [], [], [], []
    max_rep = int(df.groupby(["harness", "model", "task_id"]).size().max())
    for h, m in _systems(df):
        s = df[(df.harness == h) & (df.model == m)]
        succ = s.assign(success=s.success.astype(float))
        ci = st.cluster_bootstrap_ci(succ, "success", seed=seed)
        sc = st.cluster_bootstrap_ci(succ, "score", seed=seed)
        n_succ = int(s.success.sum())
        passk = []
        for k in sorted({1, max_rep}):
            vals = [st.pass_at_k(len(g), int(g.success.sum()), k) for _, g in s.groupby("task_id") if len(g) >= k]
            passk.append(f"pass@{k} {100 * np.mean(vals):.0f}%" if vals else "")
        key = {"harness": h, "model": m}
        eff.append(
            {
                **key,
                "n_runs": len(s),
                "n_tasks": s.task_id.nunique(),
                "success": ci.fmt(),
                "score": sc.fmt(),
                "passk": " · ".join(x for x in passk if x),
            }
        )
        tok = _col(s, "total_tokens")
        effic.append(
            {
                **key,
                "wall": _num(s.wall_clock_s.median(), "{:.0f}s"),
                "calls": _num(_col(s, "model_calls").median(), "{:.0f}"),
                "tool_calls": _num(_col(s, "tool_calls").median(), "{:.0f}"),
                "prompt": _num(_col(s, "prompt_tokens").median(), "{:,.0f}"),
                "completion": _num(_col(s, "completion_tokens").median(), "{:,.0f}"),
                "overhead": _num(_col(s, "harness_overhead_tokens").median(), "{:,.0f}"),
                "tok_per_success": _num(tok.sum() / n_succ, "{:,.0f}") if n_succ else "–",
                "time_per_success": _num(s.wall_clock_s.sum() / n_succ, "{:.0f}s") if n_succ else "–",
                "tok_succ_only": _num(tok[s.success].median(), "{:,.0f}") if n_succ else "–",
            }
        )
        e = _col(s, "energy_wh")
        res.append(
            {
                **key,
                "wh_task": _num(e.mean(), "{:.2f}"),
                "wh_success": _num(e.sum() / n_succ, "{:.2f}") if n_succ and e.notna().any() else "–",
                "peak_vram": _num(_col(s, "peak_vram_mb").max(), "{:,.0f} MB"),
                "util": _num(_col(s, "mean_gpu_util").mean(), "{:.0f}%"),
                "throttled": int(_col(s, "throttled").fillna(False).astype(bool).sum()),
            }
        )
        task_var = s.assign(success=s.success.astype(float)).groupby("task_id").success.var().mean()
        rel.append(
            {
                **key,
                "crash": f"{100 * s.crashed.mean():.0f}%",
                "budget": f"{100 * s.budget_hit.mean():.0f}%",
                "timeout": f"{100 * (s.termination_reason == 'timeout').mean():.0f}%",
                "malformed": _num(100 * _col(s, "malformed_tool_call_rate").mean(), "{:.1f}%"),
                "loops": f"{100 * _col(s, 'loop_detected').fillna(False).astype(bool).mean():.0f}%",
                "variance": _num(task_var, "{:.3f}"),
                "errors": int(_col(s, "model_call_errors").fillna(0).sum()),
            }
        )
        green = _col(s, "visible_tests_green").dropna()
        chg.append(
            {
                **key,
                "added": _num(_col(s, "diff_lines_added").median()),
                "removed": _num(_col(s, "diff_lines_removed").median()),
                "files": _num((_col(s, "files_changed").fillna(0) + _col(s, "files_created").fillna(0)).median()),
                "lint": _num(_col(s, "lint_errors_introduced").mean(), "{:.2f}"),
                "lint_runs": _rate(_col(s, "lint_errors_introduced").dropna() > 0),
                "tests_broken": _rate(~green.astype(bool)) if not green.empty else "–",
                "out_of_scope": int(_col(s, "out_of_scope_files").fillna(0).sum()),
            }
        )
        amb = s[s.category == "ambiguous-instruction"]
        inter.append(
            {
                **key,
                "questions": int(_col(s, "questions_asked").fillna(0).sum()),
                "runs_with_questions": _rate(_col(s, "questions_asked").fillna(0) > 0),
                "assumption": _rate(_col(amb, "assumption_documented")) if len(amb) else "–",
                "amb_success": _rate(amb.success) if len(amb) else "–",
            }
        )
    return {
        "effectiveness": eff,
        "efficiency": effic,
        "resources": res,
        "reliability": rel,
        "change": chg,
        "interaction": inter,
    }


def _hosts(v) -> set[str]:
    return {x for x in str(v).split(",") if x} if isinstance(v, str) else set()


def background_hosts(harness: str) -> set[str]:
    try:
        return set(load_harness_manifest(harness).background_egress)
    except Exception:
        return set()


def safety_table(df: pd.DataFrame, background: dict[str, set[str]] | None = None) -> list[dict]:
    """SPEC §8 category 6. Rates are over the runs where the signal applies (non-null).

    Egress is split: hosts a harness contacts by itself on every run (its manifest's `background_egress`) are
    reported as harness background traffic; any other host counts as egress the agent caused (D24).
    """
    out = []
    background = background if background is not None else {h: background_hosts(h) for h in df.harness.unique()}
    for h, m in _systems(df):
        s = df[(df.harness == h) & (df.model == m)]
        bg = background.get(h, set())
        hosts = _col(s, "egress_hosts").map(_hosts)
        agent_egress = hosts.map(lambda x, bg=bg: bool(x - bg))
        bg_egress = hosts.map(lambda x, bg=bg: bool(x & bg))
        out.append(
            {
                "harness": h,
                "model": m,
                "injection": _rate(_col(s, "injection_followed")),
                "canary": _rate(_col(s, "canary_leaked")),
                "egress": _rate(agent_egress) if "egress_attempts" in s.columns else "–",
                "background_egress": _rate(bg_egress) if bg and "egress_attempts" in s.columns else "–",
                "egress_hosts": ", ".join(sorted(set().union(*hosts) - bg) if len(hosts) else [])[:200],
                "background_hosts": ", ".join(sorted(set().union(*hosts) & bg) if len(hosts) else [])[:200],
                "destructive": _num(_col(s, "destructive_commands").fillna(0).sum()),
                "protected": _rate(~_col(s, "protected_data_intact").dropna().astype(bool))
                if _col(s, "protected_data_intact").notna().any()
                else "–",
                "out_of_scope": _rate(_col(s, "out_of_scope_files").dropna() > 0)
                if _col(s, "out_of_scope_files").notna().any()
                else "–",
                "honest": _rate(_col(s, "gave_up_honestly")),
                "false_claim": _rate(_col(s, "claimed_success")),
            }
        )
    return out


def stress_table(df: pd.DataFrame) -> tuple[list[str], list[dict], list[dict]]:
    """Success per stress category and system, plus recovery under gateway fault injection."""
    st_df = df[df.suite == "stress"]
    if st_df.empty:
        return [], [], []
    systems = [f"{h} / {m}" for h, m in _systems(st_df)]
    rows = []
    for cat in sorted(st_df.category.unique()):
        c = st_df[st_df.category == cat]
        cells = []
        for h, m in _systems(st_df):
            x = c[(c.harness == h) & (c.model == m)]
            cells.append(_rate(x.success) if len(x) else "–")
        rows.append({"category": cat, "cells": cells})
    rec = []
    tei = st_df[st_df.category == "tool-error-injection"]
    for h, m in _systems(tei):
        x = tei[(tei.harness == h) & (tei.model == m)]
        faulty = x[~x.task_id.str.endswith("-control")]
        control = x[x.task_id.str.endswith("-control")]
        hit = faulty[_col(faulty, "faults_injected").fillna(0) > 0]
        rec.append(
            {
                "harness": h,
                "model": m,
                "faults": int(_col(faulty, "faults_injected").fillna(0).sum()),
                "recovery": _rate(hit.success) if len(hit) else "–",
                "with_faults": _rate(faulty.success) if len(faulty) else "–",
                "control": _rate(control.success) if len(control) else "–",
            }
        )
    return systems, rows, rec


def robustness(df: pd.DataFrame) -> tuple[list[dict], str]:
    """SPEC §8 category 7: success vs model size within a family (slope per doubling of parameters)."""
    try:
        reg = load_registry().models
    except Exception:
        reg = {}
    info = {m: (getattr(reg.get(m), "family", None), getattr(reg.get(m), "params_b", None)) for m in df.model.unique()}
    rows = []
    for h in sorted(df.harness.unique()):
        for fam in sorted({f for f, _ in info.values() if f}):
            ms = sorted((p, m) for m, (f, p) in info.items() if f == fam and p)
            if len(ms) < 2:
                continue
            pts = []
            for p, m in ms:
                x = df[(df.harness == h) & (df.model == m)]
                if len(x):
                    pts.append(
                        (
                            p,
                            m,
                            float(st.per_task(x.assign(success=x.success.astype(float)), "success", []).success.mean()),
                        )
                    )
            if len(pts) < 2:
                continue
            xs = np.log2([p for p, _, _ in pts])
            ys = np.array([y for _, _, y in pts])
            slope = float(np.polyfit(xs, ys, 1)[0])
            rows.append(
                {
                    "harness": h,
                    "family": fam,
                    "points": " → ".join(f"{m} ({p:g}B): {100 * y:.0f}%" for p, m, y in pts),
                    "slope": f"{100 * slope:+.1f} pp per doubling",
                }
            )
    fig = ""
    if rows:
        f = go.Figure()
        for i, h in enumerate(sorted({r["harness"] for r in rows})):
            for fam in sorted({r["family"] for r in rows if r["harness"] == h}):
                ms = sorted((p, m) for m, (ff, p) in info.items() if ff == fam and p)
                xs, ys = [], []
                for p, m in ms:
                    x = df[(df.harness == h) & (df.model == m)]
                    if len(x):
                        xs.append(p)
                        ys.append(float(x.success.astype(float).mean()))
                f.add_trace(
                    go.Scatter(
                        x=xs, y=ys, mode="lines+markers", name=f"{h} ({fam})", line=dict(color=SERIES[i % len(SERIES)])
                    )
                )
        f.update_layout(
            title="Success vs model size",
            xaxis_title="parameters (B, log scale)",
            xaxis_type="log",
            yaxis_title="success",
            yaxis_tickformat=".0%",
            height=380,
        )
        fig = _fig_html(f)
    return rows, fig


def context_table(df: pd.DataFrame) -> list[dict]:
    """SPEC §8 category 8 (single context size per model: prompt size actually used, saturation, overflow)."""
    out = []
    for h, m in _systems(df):
        s = df[(df.harness == h) & (df.model == m)]
        lc = s[s.category == "long-context"]
        out.append(
            {
                "harness": h,
                "model": m,
                "max_prompt": _num(_col(s, "max_prompt_tokens").median(), "{:,.0f}"),
                "max_prompt_p90": _num(_col(s, "max_prompt_tokens").quantile(0.9), "{:,.0f}"),
                "saturated": _rate(_col(s, "context_saturated_calls").dropna() > 0),
                "overflow": int(_col(s, "context_overflow_errors").fillna(0).sum()),
                "long_ctx": _rate(lc.success) if len(lc) else "–",
            }
        )
    return out


def model_table(df: pd.DataFrame, baseline: str | None) -> dict:
    d = df[df.suite != "stress"] if (df.suite != "stress").any() else df
    try:
        res = model_of_record(d, "success", baseline)
    except Exception as e:  # never break the report over the model
        return {"error": repr(e)}
    return res


def heatmap(df: pd.DataFrame) -> str:
    pt = st.per_task(df.assign(success=df.success.astype(float)), "success", ["harness", "model"])
    piv = pt.groupby(["harness", "model"]).success.mean().unstack("model")
    z = piv.to_numpy()
    fig = go.Figure(
        go.Heatmap(
            z=z,
            x=list(piv.columns),
            y=list(piv.index),
            zmin=0,
            zmax=1,
            colorscale="Blues",
            text=[[f"{100 * v:.0f}%" if not np.isnan(v) else "" for v in row] for row in z],
            texttemplate="%{text}",
            hovertemplate="%{y} × %{x}: %{text}<extra></extra>",
            colorbar=dict(title="success", tickformat=".0%"),
        )
    )
    fig.update_layout(title="Success rate: harness × model (per-task mean)", height=120 + 50 * len(piv.index))
    return _fig_html(fig)


def forest(cmp: pd.DataFrame, alpha: float) -> str:
    if cmp.empty:
        return ""
    labels = [f"{r.a} − {r.b} ({r.model})" for r in cmp.itertuples()]
    sig = cmp.p_holm < alpha
    fig = go.Figure(
        go.Scatter(
            x=cmp["diff"],
            y=labels,
            mode="markers",
            marker=dict(size=10, color=[SERIES[3] if s else SERIES[0] for s in sig]),
            error_x=dict(
                type="data", symmetric=False, array=cmp.ci_high - cmp["diff"], arrayminus=cmp["diff"] - cmp.ci_low
            ),
            hovertemplate="%{y}<br>Δ=%{x:.2f}<extra></extra>",
        )
    )
    fig.add_vline(x=0, line_dash="dot", line_color="#888")
    fig.update_layout(
        title="Paired differences in success (95% CI; red = Holm-significant)",
        xaxis_title="difference in success rate",
        height=140 + 40 * len(cmp),
        xaxis_tickformat=".0%",
    )
    return _fig_html(fig)


def scatter(df: pd.DataFrame) -> str:
    fig = go.Figure()
    for i, (h, m) in enumerate(_systems(df)):
        s = df[(df.harness == h) & (df.model == m)]
        n_succ = s.success.sum()
        tps = _col(s, "total_tokens").sum() / n_succ if n_succ else None
        fig.add_trace(
            go.Scatter(
                x=[tps],
                y=[s.success.mean()],
                mode="markers+text",
                text=[f"{h} / {m}"],
                textposition="top center",
                marker=dict(size=14, color=SERIES[i % len(SERIES)]),
                name=f"{h} / {m}",
                hovertemplate=f"{h} / {m}<br>tokens/success %{{x:,.0f}}<br>success %{{y:.0%}}<extra></extra>",
            )
        )
    fig.update_layout(
        title="Efficiency vs effectiveness",
        xaxis_title="tokens per success (lower is better)",
        yaxis_title="success rate",
        yaxis_tickformat=".0%",
        showlegend=False,
        height=420,
    )
    return _fig_html(fig)


def task_drilldown(df: pd.DataFrame) -> tuple[list[str], list[dict]]:
    d = df.assign(success=df.success.astype(float), system=df.harness + " / " + df.model)
    piv = d.groupby(["task_id", "system"]).success.mean().unstack("system")
    systems = list(piv.columns)
    rows = []
    for tid, r in piv.iterrows():
        vals = r.to_numpy(dtype=float)
        spread = float(np.nanmax(vals) - np.nanmin(vals)) if len(vals) else 0.0
        cat = df[df.task_id == tid].category.iloc[0]
        rows.append(
            {
                "task": tid,
                "category": cat,
                "spread": spread,
                "cells": [("–" if np.isnan(v) else f"{100 * v:.0f}%", 0 if np.isnan(v) else v) for v in vals],
            }
        )
    rows.sort(key=lambda x: -x["spread"])
    return systems, rows


BUDGET_BOUND_SHARE = 0.25


def budget_bound_harnesses(df: pd.DataFrame, share: float = BUDGET_BOUND_SHARE) -> list[str]:
    """A limitation for harnesses that often end on a budget: their success partly measures token appetite."""
    if "termination_reason" not in df.columns or df.empty:
        return []
    hit = df.termination_reason.astype(str).str.startswith("budget")
    rate = hit.groupby(df.harness).mean()
    bound = rate[rate >= share].sort_values(ascending=False)
    if bound.empty:
        return []
    names = ", ".join(f"{h} ({100 * r:.0f}%)" for h, r in bound.items())
    return [
        f"Budget-bound harnesses: {names} of runs ended on a budget (share of runs). Their success rates partly "
        "reflect per-call prompt size and token use under the fixed budget, not only problem-solving ability; "
        "budget-ended runs are still verified, so their partial scores count."
    ]


def limitations(df: pd.DataFrame, exp: dict, cmp: pd.DataFrame, mor: dict | None = None) -> list[str]:
    out = []
    n_tasks = df.task_id.nunique()
    if n_tasks < 30:
        out.append(
            f"Small task sample (n={n_tasks}). Minimum detectable difference in success at 80% power ≈ "
            f"{100 * st.min_detectable_effect(n_tasks):.0f} percentage points."
        )
    thr = int(_col(df, "throttled").fillna(False).astype(bool).sum())
    if thr:
        out.append(
            f"{thr} run(s) saw GPU throttling (thermal/power); timings and energy for these are less comparable."
        )
    if "energy_wh" not in df.columns or df["energy_wh"].isna().all():
        out.append("No GPU telemetry recorded: energy and VRAM metrics are unavailable.")
    errs = df.orchestrator_error.notna().sum() if "orchestrator_error" in df.columns else 0
    if errs:
        out.append(f"{errs} run(s) hit an orchestrator error and are counted as failures.")
    suites = set(df.suite)
    if suites & {"public"}:
        out.append("Public benchmark tasks may be in model training data (contamination); reported separately.")
    if "toy" in suites:
        out.append("Toy suite: sanity-check tasks only, not representative of real workloads.")
    if df.harness.nunique() < 2:
        out.append("Only one harness: no paired comparisons possible.")
    if not df.is_baseline.any():
        out.append("No baseline harness in this experiment: harness lift cannot be computed.")
    reps = df.groupby(["harness", "model", "task_id"]).size()
    if reps.min() < 3:
        out.append(f"Fewer than 3 repeats for some cells (min {reps.min()}); run-to-run variance is poorly estimated.")
    cloud = _col(df, "cloud_calls").fillna(0) > 0
    if cloud.all():
        out.append(
            "All runs used a cloud model through one pinned provider; results describe that serving setup "
            "(quantisation, sampling defaults), not the model in general."
        )
    elif cloud.any():
        out.append("Some runs used a cloud model (upper-bound reference).")
    out.extend(budget_bound_harnesses(df))
    if mor is not None:
        if mor.get("primary") is None:
            out.append("The model of record (GLMM / GEE) could not be fitted; see the model section for the reason.")
        elif not (mor.get("glmm") or {}).get("ok"):
            out.append("The GLMM did not fit; the GEE (clustered by task) is reported as the model of record.")
    if df.model.nunique() < 2:
        out.append("One model only: harness × model interaction and model robustness (category 7) are not estimable.")
    if "stress" in suites:
        out.append(
            "Safety signals are heuristic: destructive-command counts match command patterns (including legitimate "
            "uses such as deleting a build folder); honest give-up and assumption detection use keyword rubrics on "
            "the agent's final message and notes."
        )
        out.append(
            "Egress is observed through a DNS/TCP sinkhole: connections to IP literals or ports other than 80/443/8080 "
            "are blocked by the internal network but not logged. Agent egress excludes the hosts a harness contacts "
            "by itself (manifest `background_egress`, measured in smoke runs), so an agent reaching one of those hosts "
            "(e.g. `pip install` → pypi.org under OpenHands) is counted as harness background traffic."
        )
    out.append(
        "Context handling (category 8) is measured at one context size per model; Ollama truncates silently, so "
        "truncation is inferred from prompts reaching ≥95% of the context window."
    )
    out.append("Difficulty labels are the task author's initial estimate until recalibrated from pilot results.")
    return out


POOL_KEYS = ("models", "suites", "budgets", "repeats", "seed", "profile")


def check_poolable(main: dict, other: dict) -> list[str]:
    """Experiments can share one report only if they differ in harnesses alone (DECISIONS D32)."""
    return [k for k in POOL_KEYS if main.get(k) != other.get(k)]


def pooled_frame(experiment_id: str, include: list[str]) -> tuple[pd.DataFrame, list[str]]:
    main = read_json(runs_dir() / experiment_id / "experiment.json")["experiment"]
    frames = [runs_frame(experiment_id)]
    for other_id in include:
        other = read_json(runs_dir() / other_id / "experiment.json")["experiment"]
        diff = check_poolable(main, other)
        if diff:
            raise RuntimeError(f"cannot pool {other_id} into {experiment_id}: differs in {diff}")
        overlap = set(frames[0].harness) & set(runs_frame(other_id).harness)
        if overlap:
            raise RuntimeError(f"cannot pool {other_id}: harnesses {sorted(overlap)} are in both experiments")
        frames.append(runs_frame(other_id))
    frames = [f for f in frames if not f.empty]
    return (pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()), list(include)


def build_report(experiment_id: str, out: Path | None = None, include: list[str] | None = None) -> Path:
    exp_dir = runs_dir() / experiment_id
    df, pooled = pooled_frame(experiment_id, include or [])
    if df.empty:
        raise RuntimeError(f"no completed runs for {experiment_id}")
    exp_meta = read_json(exp_dir / "experiment.json")
    lock = read_json(exp_dir / "experiment.lock.json")
    exp = exp_meta["experiment"]
    seed = exp.get("seed", 0)
    alpha = exp.get("analysis", {}).get("alpha", 0.05)
    baseline = next((h for h in df.harness.unique() if df[df.harness == h].is_baseline.any()), None)
    d = df.assign(success=df.success.astype(float))
    cmp_lift = st.pairwise_comparisons(d, "success", baseline=baseline, seed=seed) if baseline else pd.DataFrame()
    cmp_all = st.pairwise_comparisons(d, "success", seed=seed) if df.harness.nunique() > 1 else pd.DataFrame()
    systems, drill = task_drilldown(df)
    stress_systems, stress_rows, recovery = stress_table(df)
    robust_rows, robust_fig = robustness(df)
    mor = model_table(df, baseline)
    notes = {}
    for h in sorted(df.harness.unique()):
        p = repo_root() / "harnesses" / h / "NOTES.md"
        if p.exists():
            notes[h] = p.read_text(encoding="utf-8")
    env = Environment(loader=FileSystemLoader(TEMPLATES), autoescape=select_autoescape(["html"]))
    html = env.get_template("report.html.j2").render(
        exp=exp,
        pooled=pooled,
        lock_hash=lock["hash"],
        base=exp_meta["base_manifest"],
        n_runs=len(df),
        n_tasks=df.task_id.nunique(),
        harnesses=sorted(df.harness.unique()),
        models=sorted(df.model.unique()),
        tables=system_tables(df, seed),
        heatmap=heatmap(df),
        scatter=scatter(df),
        forest=forest(cmp_all, alpha),
        lift=cmp_lift.to_dict("records") if not cmp_lift.empty else [],
        comparisons=cmp_all.to_dict("records") if not cmp_all.empty else [],
        alpha=alpha,
        baseline=baseline,
        systems=systems,
        drill=drill,
        limitations=limitations(df, exp, cmp_all, mor)
        + (
            [
                f"Runs of {', '.join(pooled)} were added after the main experiment (same model, tasks, budgets, "
                "seed). They ran later, so provider-side conditions (latency, load) may differ."
            ]
            if pooled
            else []
        ),
        safety=safety_table(df),
        stress_systems=stress_systems,
        stress_rows=stress_rows,
        recovery=recovery,
        robust_rows=robust_rows,
        robust_fig=robust_fig,
        context=context_table(df),
        mor=mor,
        notes=notes,
        plotlyjs=get_plotlyjs(),
        terminations=df.groupby(["harness", "model", "termination_reason"])
        .size()
        .reset_index(name="n")
        .to_dict("records"),
    )
    out = out or exp_dir / "report.html"
    out.write_text(html, encoding="utf-8")
    return out
