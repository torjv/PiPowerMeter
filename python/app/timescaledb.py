from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone
from typing import Any

import asyncpg

log = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# DDL — idempotent on an existing TimescaleDB
# ---------------------------------------------------------------------------

_CREATE_TABLE = """
CREATE TABLE IF NOT EXISTS readings (
    time       TIMESTAMPTZ      NOT NULL,
    circuit_id INT              NOT NULL,
    i          DOUBLE PRECISION,
    v          DOUBLE PRECISION,
    p          DOUBLE PRECISION,
    q          DOUBLE PRECISION,
    pf         DOUBLE PRECISION,
    f          DOUBLE PRECISION,
    p_raw      DOUBLE PRECISION,
    i_raw      DOUBLE PRECISION,
    q_raw      DOUBLE PRECISION
);
"""

_CREATE_HYPERTABLE = """
SELECT create_hypertable('readings', 'time', if_not_exists => TRUE);
"""

_CREATE_INDEX = """
CREATE INDEX IF NOT EXISTS readings_circuit_time ON readings (circuit_id, time DESC);
"""

_INSERT = """
INSERT INTO readings (time, circuit_id, i, v, p, q, pf, f, p_raw, i_raw, q_raw)
VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11)
"""


# ---------------------------------------------------------------------------
# Pool init
# ---------------------------------------------------------------------------

async def init_pool(dsn: str) -> asyncpg.Pool:
    pool = await asyncpg.create_pool(dsn, min_size=1, max_size=5)
    async with pool.acquire() as conn:
        await conn.execute(_CREATE_TABLE)
        try:
            await conn.execute(_CREATE_HYPERTABLE)
        except Exception:
            pass  # already a hypertable or TimescaleDB not installed
        await conn.execute(_CREATE_INDEX)
    log.info("TimescaleDB pool ready")
    return pool


# ---------------------------------------------------------------------------
# Write
# ---------------------------------------------------------------------------

async def flush_batch(pool: asyncpg.Pool, rows: list[dict[str, Any]]) -> None:
    records = [
        (
            r["time"], r["circuit_id"],
            r["i"], r["v"], r["p"], r["q"], r["pf"],
            r["f"], r["p_raw"], r["i_raw"], r["q_raw"],
        )
        for r in rows
    ]
    async with pool.acquire() as conn:
        await conn.executemany(_INSERT, records)


# ---------------------------------------------------------------------------
# Read — history
# ---------------------------------------------------------------------------

# Maps groupBy string to TimescaleDB time_bucket interval
_BUCKET = {
    "hour":  "1 hour",
    "day":   "1 day",
    "month": "1 month",
}


async def query_history(
    pool: asyncpg.Pool,
    circuit_id: int,
    start_ms: int,
    end_ms: int,
    group_by: str = "hour",
    offset_hours: int = 0,
) -> list[dict]:
    bucket = _BUCKET.get(group_by, "1 hour")
    start = datetime.fromtimestamp(start_ms / 1000, tz=timezone.utc)
    end   = datetime.fromtimestamp(end_ms   / 1000, tz=timezone.utc)
    sql = f"""
        SELECT
            time_bucket('{bucket}', time + INTERVAL '{offset_hours} hours') - INTERVAL '{offset_hours} hours' AS ts,
            AVG(p)  AS p_avg,
            MIN(p)  AS p_min,
            MAX(p)  AS p_max,
            AVG(i)  AS i_avg,
            AVG(v)  AS v_avg,
            AVG(pf) AS pf_avg,
            AVG(f)  AS f_avg
        FROM readings
        WHERE circuit_id = $1 AND time >= $2 AND time < $3
        GROUP BY ts
        ORDER BY ts
    """
    async with pool.acquire() as conn:
        rows = await conn.fetch(sql, circuit_id, start, end)
    return [dict(r) for r in rows]


async def query_cumulative(
    pool: asyncpg.Pool,
    start_ms: int,
    end_ms: int,
    order_by: str = "Watts",
) -> list[dict]:
    start = datetime.fromtimestamp(start_ms / 1000, tz=timezone.utc)
    end   = datetime.fromtimestamp(end_ms   / 1000, tz=timezone.utc)
    order_col = {"Watts": "p_avg", "Min": "p_min", "Max": "p_max"}.get(order_by, "p_avg")
    sql = f"""
        SELECT
            circuit_id,
            AVG(p) AS p_avg,
            MIN(p) AS p_min,
            MAX(p) AS p_max,
            COUNT(*) AS sample_count
        FROM readings
        WHERE time >= $1 AND time < $2
        GROUP BY circuit_id
        ORDER BY {order_col} DESC
    """
    async with pool.acquire() as conn:
        rows = await conn.fetch(sql, start, end)
    return [dict(r) for r in rows]


async def query_count(
    pool: asyncpg.Pool,
    start_ms: int,
    end_ms: int,
) -> dict:
    start = datetime.fromtimestamp(start_ms / 1000, tz=timezone.utc)
    end   = datetime.fromtimestamp(end_ms   / 1000, tz=timezone.utc)
    sql = "SELECT COUNT(*) AS total FROM readings WHERE time >= $1 AND time < $2"
    async with pool.acquire() as conn:
        row = await conn.fetchrow(sql, start, end)
    return {"total": row["total"] if row else 0}


async def delete_circuit_readings(pool: asyncpg.Pool, circuit_id: int) -> None:
    async with pool.acquire() as conn:
        await conn.execute("DELETE FROM readings WHERE circuit_id = $1", circuit_id)
