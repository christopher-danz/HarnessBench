"""Static, self-contained HTML report (SPEC §10)."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import plotly.io as pio
from jinja2 import Environment, FileSystemLoader, select_autoescape
from plotly.offline import get_plotlyjs

from hlab.config.loader import repo_root, runs_dir
from hlab.stats import core as st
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
        chg.append(
            {
                **key,
                "added": _num(_col(s, "diff_lines_added").median()),
                "removed": _num(_col(s, "diff_lines_removed").median()),
                "files": _num((_col(s, "files_changed").fillna(0) + _col(s, "files_created").fillna(0)).median()),
            }
        )
        inter.append({**key, "questions": int(_col(s, "questions_asked").fillna(0).sum())})
    return {
        "effectiveness": eff,
        "efficiency": effic,
        "resources": res,
        "reliability": rel,
        "change": chg,
        "interaction": inter,
    }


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


def limitations(df: pd.DataFrame, exp: dict, cmp: pd.DataFrame) -> list[str]:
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
    if (_col(df, "cloud_calls").fillna(0) > 0).any():
        out.append("Some runs used a cloud model (upper-bound reference).")
    return out


def build_report(experiment_id: str, out: Path | None = None) -> Path:
    exp_dir = runs_dir() / experiment_id
    df = runs_frame(experiment_id)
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
    notes = {}
    for h in sorted(df.harness.unique()):
        p = repo_root() / "harnesses" / h / "NOTES.md"
        if p.exists():
            notes[h] = p.read_text(encoding="utf-8")
    env = Environment(loader=FileSystemLoader(TEMPLATES), autoescape=select_autoescape(["html"]))
    html = env.get_template("report.html.j2").render(
        exp=exp,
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
        limitations=limitations(df, exp, cmp_all),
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
