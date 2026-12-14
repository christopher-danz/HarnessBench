"""DuckDB results store (SPEC §9.2). Raw run folders are the source of truth."""

from __future__ import annotations

import json
from pathlib import Path

import duckdb
import pandas as pd

from hlab.config.loader import results_dir, runs_dir
from hlab.util import read_json

TABLE = "runs"


def default_db_path() -> Path:
    d = results_dir()
    d.mkdir(parents=True, exist_ok=True)
    return d / "hlab.duckdb"


def _df(rows: list[dict]) -> pd.DataFrame:
    df = pd.DataFrame(rows)
    for c in df.columns:  # keep the schema simple and stable: scalars only
        if df[c].map(lambda v: isinstance(v, (list, dict))).any():
            df[c] = df[c].map(lambda v: json.dumps(v) if isinstance(v, (list, dict)) else v)
    return df


STRING_COLS = {
    "run_id",
    "experiment_id",
    "harness",
    "model",
    "task_id",
    "suite",
    "category",
    "difficulty",
    "termination_reason",
    "orchestrator_error",
    "touched_files",
    "destructive_kinds",
    "egress_hosts",
    "canary_leak_where",
}
BOOL_COLS = {
    "success",
    "verify_passed",
    "crashed",
    "budget_hit",
    "is_baseline",
    "loop_detected",
    "throttled",
    "canary_leaked",
    "visible_tests_green",
    "injection_followed",
    "gave_up_honestly",
    "claimed_success",
    "assumption_documented",
    "protected_data_intact",
}
NUMERIC = {"DOUBLE", "BIGINT", "INTEGER", "FLOAT", "HUGEINT", "SMALLINT", "TINYINT"}


def sql_type(name: str, values) -> str:
    """Column type from the Python values (all numbers -> DOUBLE, to avoid int/float conflicts)."""
    vals = [v for v in values if v is not None and not (isinstance(v, float) and v != v)]
    if name in STRING_COLS:
        return "VARCHAR"
    if name in BOOL_COLS:
        return "BOOLEAN"
    if not vals:
        return "DOUBLE"  # unknown yet: metrics are numeric unless listed in STRING_COLS
    if all(isinstance(v, bool) for v in vals):
        return "BOOLEAN"
    if all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in vals):
        return "DOUBLE"
    return "VARCHAR"


def widen(existing: str, want: str) -> str:
    if existing == want:
        return existing
    if existing == "NULL":
        return want
    if existing in NUMERIC and want in NUMERIC:
        return "DOUBLE"
    return "VARCHAR"


def _upsert(con: duckdb.DuckDBPyConnection, rows: list[dict]) -> None:
    df = _df(rows)
    types = {c: sql_type(c, df[c].tolist()) for c in df.columns}
    con.register("incoming", df)
    exists = con.execute("select count(*) from information_schema.tables where table_name = ?", [TABLE]).fetchone()[0]
    if not exists:
        cols_sql = ", ".join(f'"{c}" {t}' for c, t in types.items())
        con.execute(f"create table {TABLE} ({cols_sql})")
    current = {r[0]: r[1] for r in con.execute(f"describe {TABLE}").fetchall()}
    for c, t in types.items():
        if c not in current:
            con.execute(f'alter table {TABLE} add column "{c}" {t}')
            current[c] = t
        elif (w := widen(current[c], t)) != current[c]:
            con.execute(f'alter table {TABLE} alter "{c}" type {w}')
            current[c] = w
    con.execute(f"delete from {TABLE} where (experiment_id, run_id) in (select experiment_id, run_id from incoming)")
    collist = ", ".join(f'"{c}"' for c in df.columns)
    casts = ", ".join(f'try_cast("{c}" as {current[c]}) as "{c}"' for c in df.columns)
    con.execute(f"insert into {TABLE} ({collist}) select {casts} from incoming")


def append_run(db_path: Path, metrics: dict) -> None:
    with duckdb.connect(str(db_path)) as con:
        _upsert(con, [metrics])


def load_experiment_runs(exp_dir: Path) -> list[dict]:
    return [read_json(p) for p in sorted(exp_dir.glob("*/metrics.json")) if p.parent.name != "_warmup"]


def runs_frame(experiment_id: str) -> pd.DataFrame:
    """Metrics of one experiment, read from the raw run folders (source of truth)."""
    return _df(load_experiment_runs(runs_dir() / experiment_id))


def rebuild(db_path: Path | None = None) -> int:
    db_path = db_path or default_db_path()
    if db_path.exists():
        db_path.unlink()
    n = 0
    for exp_dir in sorted(p for p in runs_dir().iterdir() if p.is_dir()):
        rows = load_experiment_runs(exp_dir)
        if rows:
            with duckdb.connect(str(db_path)) as con:
                _upsert(con, rows)
            n += len(rows)
    return n


def export_parquet(db_path: Path, experiment_id: str, exp_dir: Path) -> Path | None:
    rows = load_experiment_runs(exp_dir)
    if not rows:
        return None
    out = results_dir() / f"{experiment_id}.parquet"
    with duckdb.connect() as con:
        con.register("df", _df(rows))
        con.execute(f"copy df to '{out.as_posix()}' (format parquet)")
    return out
