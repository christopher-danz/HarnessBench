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


def _upsert(con: duckdb.DuckDBPyConnection, df: pd.DataFrame) -> None:
    con.register("incoming", df)
    exists = con.execute("select count(*) from information_schema.tables where table_name = ?", [TABLE]).fetchone()[0]
    if not exists:
        con.execute(f"create table {TABLE} as select * from incoming")
        return
    cols = {r[0] for r in con.execute(f"describe {TABLE}").fetchall()}
    for c in df.columns:
        if c not in cols:
            dtype = con.execute(f'select typeof("{c}") from incoming limit 1').fetchone()[0]
            con.execute(f'alter table {TABLE} add column "{c}" {dtype}')
    con.execute(f"delete from {TABLE} where (experiment_id, run_id) in (select experiment_id, run_id from incoming)")
    collist = ", ".join(f'"{c}"' for c in df.columns)
    con.execute(f"insert into {TABLE} ({collist}) select {collist} from incoming")


def append_run(db_path: Path, metrics: dict) -> None:
    with duckdb.connect(str(db_path)) as con:
        _upsert(con, _df([metrics]))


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
                _upsert(con, _df(rows))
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
