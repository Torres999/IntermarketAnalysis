from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Iterable, Iterator

from intermarket_analysis.config import DB_PATH, SERIES, SeriesSpec


def _utc_now_iso() -> str:
    return datetime.now(tz=timezone.utc).replace(microsecond=0).isoformat()


def init_db(db_path: Path = DB_PATH) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with connect(db_path) as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS series_meta (
                series_id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                source_url TEXT NOT NULL,
                unit TEXT NOT NULL DEFAULT '',
                asset_class TEXT NOT NULL DEFAULT '',
                compare_group TEXT NOT NULL DEFAULT '',
                spot_series_id TEXT,
                enabled INTEGER NOT NULL DEFAULT 1
            );
            CREATE TABLE IF NOT EXISTS observations (
                series_id TEXT NOT NULL,
                obs_date TEXT NOT NULL,
                value REAL NOT NULL,
                PRIMARY KEY (series_id, obs_date),
                FOREIGN KEY (series_id) REFERENCES series_meta(series_id)
            );
            CREATE TABLE IF NOT EXISTS crawl_state (
                series_id TEXT PRIMARY KEY,
                last_obs_date TEXT,
                last_success_at TEXT,
                last_error TEXT,
                FOREIGN KEY (series_id) REFERENCES series_meta(series_id)
            );
            CREATE TABLE IF NOT EXISTS series_revision (
                series_id TEXT PRIMARY KEY,
                revision TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_obs_series_date ON observations(series_id, obs_date);
            """
        )
        _migrate_series_meta_columns(conn)
        for spec in SERIES.values():
            conn.execute(
                """
                INSERT INTO series_meta (
                    series_id, name, source_url, unit,
                    asset_class, compare_group, spot_series_id, enabled
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(series_id) DO UPDATE SET
                    name = excluded.name,
                    source_url = excluded.source_url,
                    unit = excluded.unit,
                    asset_class = excluded.asset_class,
                    compare_group = excluded.compare_group,
                    spot_series_id = excluded.spot_series_id,
                    enabled = excluded.enabled
                """,
                (
                    spec.series_id,
                    spec.name,
                    spec.source_url,
                    spec.unit,
                    spec.asset_class,
                    spec.compare_group,
                    spec.spot_series_id,
                    1 if spec.enabled else 0,
                ),
            )
        _migrate_cn10y_yield_archive(conn)


def _migrate_series_meta_columns(conn: sqlite3.Connection) -> None:
    cols = {row[1] for row in conn.execute("PRAGMA table_info(series_meta)")}
    additions = {
        "asset_class": "TEXT NOT NULL DEFAULT ''",
        "compare_group": "TEXT NOT NULL DEFAULT ''",
        "spot_series_id": "TEXT",
        "enabled": "INTEGER NOT NULL DEFAULT 1",
    }
    for name, ddl in additions.items():
        if name not in cols:
            conn.execute(f"ALTER TABLE series_meta ADD COLUMN {name} {ddl}")


def _migrate_cn10y_yield_archive(conn: sqlite3.Connection) -> None:
    """One-time copy of legacy yield rows from cn10y into cn10y_yield."""
    row = conn.execute(
        "SELECT COUNT(*) AS c FROM observations WHERE series_id = 'cn10y_yield'"
    ).fetchone()
    if row and row["c"]:
        return
    conn.execute(
        """
        INSERT OR IGNORE INTO observations (series_id, obs_date, value)
        SELECT 'cn10y_yield', obs_date, value
        FROM observations
        WHERE series_id = 'cn10y' AND value < 15
        """
    )


@contextmanager
def connect(db_path: Path = DB_PATH) -> Iterator[sqlite3.Connection]:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def get_last_obs_date(series_id: str, db_path: Path = DB_PATH) -> date | None:
    with connect(db_path) as conn:
        row = conn.execute(
            "SELECT last_obs_date FROM crawl_state WHERE series_id = ?",
            (series_id,),
        ).fetchone()
        if row and row["last_obs_date"]:
            return date.fromisoformat(row["last_obs_date"])
        row = conn.execute(
            "SELECT MAX(obs_date) AS max_date FROM observations WHERE series_id = ?",
            (series_id,),
        ).fetchone()
        if row and row["max_date"]:
            return date.fromisoformat(row["max_date"])
    return None


def get_first_obs_date(series_id: str, db_path: Path = DB_PATH) -> date | None:
    with connect(db_path) as conn:
        row = conn.execute(
            "SELECT MIN(obs_date) AS min_date FROM observations WHERE series_id = ?",
            (series_id,),
        ).fetchone()
    return date.fromisoformat(row["min_date"]) if row and row["min_date"] else None


def get_series_revision(series_id: str, db_path: Path = DB_PATH) -> str | None:
    with connect(db_path) as conn:
        row = conn.execute(
            "SELECT revision FROM series_revision WHERE series_id = ?",
            (series_id,),
        ).fetchone()
    return row["revision"] if row else None


def set_series_revision(series_id: str, revision: str, db_path: Path = DB_PATH) -> None:
    with connect(db_path) as conn:
        conn.execute(
            """
            INSERT INTO series_revision (series_id, revision) VALUES (?, ?)
            ON CONFLICT(series_id) DO UPDATE SET revision = excluded.revision
            """,
            (series_id, revision),
        )


def upsert_observations(
    series_id: str,
    points: Iterable[tuple[date, float]],
    db_path: Path = DB_PATH,
    *,
    replace_existing: bool = False,
) -> int:
    rows = [(series_id, d.isoformat(), float(v)) for d, v in points]
    if not rows:
        return 0
    with connect(db_path) as conn:
        if replace_existing:
            conn.execute(
                "DELETE FROM observations WHERE series_id = ? AND obs_date <= ?",
                (series_id, max(r[1] for r in rows)),
            )
        conn.executemany(
            """
            INSERT INTO observations (series_id, obs_date, value)
            VALUES (?, ?, ?)
            ON CONFLICT(series_id, obs_date) DO UPDATE SET value = excluded.value
            """,
            rows,
        )
        max_date = max(r[1] for r in rows)
        conn.execute(
            """
            INSERT INTO crawl_state (series_id, last_obs_date, last_success_at, last_error)
            VALUES (?, ?, ?, NULL)
            ON CONFLICT(series_id) DO UPDATE SET
                last_obs_date = excluded.last_obs_date,
                last_success_at = excluded.last_success_at,
                last_error = NULL
            """,
            (series_id, max_date, _utc_now_iso()),
        )
    return len(rows)


def record_error(series_id: str, message: str, db_path: Path = DB_PATH) -> None:
    with connect(db_path) as conn:
        conn.execute(
            """
            INSERT INTO crawl_state (series_id, last_error, last_success_at)
            VALUES (?, ?, ?)
            ON CONFLICT(series_id) DO UPDATE SET last_error = excluded.last_error
            """,
            (series_id, message[:2000], _utc_now_iso()),
        )


def query_series(
    series_ids: list[str],
    start: date | None,
    end: date | None,
    db_path: Path = DB_PATH,
) -> dict[str, list[dict[str, object]]]:
    if not series_ids:
        return {}
    placeholders = ",".join("?" for _ in series_ids)
    clauses = [f"series_id IN ({placeholders})"]
    params: list[object] = list(series_ids)
    if start:
        clauses.append("obs_date >= ?")
        params.append(start.isoformat())
    if end:
        clauses.append("obs_date <= ?")
        params.append(end.isoformat())
    sql = f"""
        SELECT series_id, obs_date, value
        FROM observations
        WHERE {' AND '.join(clauses)}
        ORDER BY series_id, obs_date
    """
    out: dict[str, list[dict[str, object]]] = {sid: [] for sid in series_ids}
    with connect(db_path) as conn:
        for row in conn.execute(sql, params):
            out[row["series_id"]].append(
                {"date": row["obs_date"], "value": row["value"]}
            )
    return out


def clear_series_data(series_ids: list[str], db_path: Path = DB_PATH) -> None:
    if not series_ids:
        return
    placeholders = ",".join("?" for _ in series_ids)
    with connect(db_path) as conn:
        conn.execute(
            f"DELETE FROM observations WHERE series_id IN ({placeholders})",
            series_ids,
        )
        conn.execute(
            f"DELETE FROM crawl_state WHERE series_id IN ({placeholders})",
            series_ids,
        )


def list_series_meta(db_path: Path = DB_PATH) -> list[SeriesSpec]:
    _ = db_path
    return sorted(SERIES.values(), key=lambda s: s.series_id)
