from __future__ import annotations

"""routes/readings.py -- /instant /power /state /cumulative /count /waveform"""

import logging
import time
from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from ..config import AppConfig, CircuitConfig
from ..driver import DriverState, ReadingBuffer
from ..models import (
    CumulativeEntry, CountResponse, InstantReadings,
    PowerHistoryPoint, Reading,
)
from .. import timescaledb as tsdb

log = logging.getLogger(__name__)
router = APIRouter()


# ---------------------------------------------------------------------------
# Dependency helpers
# ---------------------------------------------------------------------------

def get_state(request: Request) -> DriverState:
    return request.app.state.driver_state

def get_cfg(request: Request) -> AppConfig:
    return request.app.state.cfg

def get_pool(request: Request):
    pool = request.app.state.tsdb_pool
    if pool is None:
        from fastapi import HTTPException
        raise HTTPException(503, detail="TimescaleDB not available")
    return pool

def get_buf(request: Request) -> ReadingBuffer:
    return request.app.state.buf


# ---------------------------------------------------------------------------
# /instant
# ---------------------------------------------------------------------------

@router.get("/instant", response_model=InstantReadings)
async def instant(state: DriverState = Depends(get_state), cfg: AppConfig = Depends(get_cfg)):
    snapshots = state.all_snapshots()
    readings: list[Reading] = []
    for snap in snapshots:
        circuit = cfg.circuit_by_id(snap.circuit_id)
        if circuit is None:
            continue
        probe = circuit.probes[0] if circuit.probes else None
        r = snap.result
        readings.append(Reading(
            circuit_id=snap.circuit_id,
            name=snap.name,
            enabled=circuit.enabled,
            instant_enabled=snap.instant_enabled,
            watts=round(r.p_ave, 2) if r else 0.0,
            amps=round(r.i_rms, 4) if r else 0.0,
            volts=round(r.v_rms, 2) if r else 0.0,
            reactive=round(r.q_ave, 2) if r else 0.0,
            pf=round(r.pf, 4) if r else 1.0,
            frequency=round(r.freq, 2) if r else 0.0,
            age_ms=snap.age_ms,
            load_pct=round((r.i_rms / probe.breaker) * 100, 1) if (r and probe and probe.breaker) else 0.0,
            voltage_channel=probe.voltage_channel if probe else 0,
            source_type=probe.source_type if probe else 0,
            last_read_ts=time.time() - snap.age_ms / 1000.0,
        ))
    return InstantReadings(Readings=readings, DeviceName=cfg.device_name)


# ---------------------------------------------------------------------------
# /power
# ---------------------------------------------------------------------------

@router.get("/power")
async def power(
    circuitId: int = Query(...),
    start: int = Query(...),
    end: int = Query(...),
    groupBy: str = Query("hour"),
    offset: int = Query(0),
    pool=Depends(get_pool),
):
    rows = await tsdb.query_history(pool, circuitId, start, end, groupBy, offset)
    return [
        PowerHistoryPoint(
            ts=int(r["ts"].timestamp() * 1000),
            p_avg=round(r["p_avg"] or 0, 2),
            p_min=round(r["p_min"] or 0, 2),
            p_max=round(r["p_max"] or 0, 2),
            i_avg=round(r["i_avg"] or 0, 4),
            v_avg=round(r["v_avg"] or 0, 2),
            pf_avg=round(r["pf_avg"] or 1, 4),
        )
        for r in rows
    ]


# ---------------------------------------------------------------------------
# /state
# ---------------------------------------------------------------------------

@router.get("/state")
async def state(
    circuitId: int = Query(...),
    driver_state: DriverState = Depends(get_state),
    pool=Depends(get_pool),
):
    snap = driver_state.get_snapshot(circuitId)
    current_watts = snap.result.p_ave if snap and snap.result else 0.0

    now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
    day_ms = 86_400_000
    rows = await tsdb.query_history(pool, circuitId, now_ms - day_ms, now_ms, "day")
    avg_watts = rows[0]["p_avg"] if rows else 0.0
    kwh_24h = round((avg_watts / 1000) * 24, 3) if avg_watts else 0.0

    return {"current": round(current_watts, 2), "last24Kwh": kwh_24h}


# ---------------------------------------------------------------------------
# /cumulative
# ---------------------------------------------------------------------------

@router.get("/cumulative")
async def cumulative(
    start: int = Query(...),
    end: int = Query(...),
    order: str = Query("Watts"),
    pool=Depends(get_pool),
    cfg: AppConfig = Depends(get_cfg),
):
    rows = await tsdb.query_cumulative(pool, start, end, order)
    duration_hours = (end - start) / 3_600_000
    result = []
    for row in rows:
        circuit = cfg.circuit_by_id(row["circuit_id"])
        name = circuit.name if circuit else str(row["circuit_id"])
        is_main = circuit.is_main if circuit else False
        avg_w = row["p_avg"] or 0.0
        kwh = round((avg_w / 1000) * duration_hours, 3)
        result.append(CumulativeEntry(
            circuit_id=row["circuit_id"],
            name=name,
            is_main=is_main,
            p_avg=round(avg_w, 2),
            p_min=round(row["p_min"] or 0, 2),
            p_max=round(row["p_max"] or 0, 2),
            kwh=kwh,
            cost=round(kwh * cfg.price_per_kwh, 4),
        ))
    return result


# ---------------------------------------------------------------------------
# /count
# ---------------------------------------------------------------------------

@router.get("/count", response_model=CountResponse)
async def count(
    start: int = Query(...),
    end: int = Query(...),
    pool=Depends(get_pool),
):
    return await tsdb.query_count(pool, start, end)


# ---------------------------------------------------------------------------
# /waveform (Phase 2 -- ISR waveform capture via cs5463_isr C extension)
# ---------------------------------------------------------------------------

def get_hw(request: Request):
    return request.app.state.hw


@router.get("/waveform")
async def waveform(
    circuitId: int = Query(...),
    maxSamples: int = Query(4000, ge=1, le=4000),
    timeoutMs: int = Query(3000, ge=500, le=10000),
    state: DriverState = Depends(get_state),
    cfg: AppConfig = Depends(get_cfg),
    hw=Depends(get_hw),
):
    from ..driver import capture_waveform
    from ..hardware.cs5463 import _ISR_AVAILABLE

    if not _ISR_AVAILABLE:
        raise HTTPException(status_code=503, detail="cs5463_isr extension not built — run app/python/app/hardware/cs5463_ext/build.sh on the Pi")

    try:
        result = await capture_waveform(state, hw, cfg, circuitId, maxSamples, timeoutMs)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc))

    if result is None:
        raise HTTPException(status_code=504, detail="Waveform capture timed out or failed")

    # Convert raw 24-bit integers to physical units for the response
    i_scale = result.i_factor / 0x7FFFFF
    v_scale = result.v_factor / 0x7FFFFF
    return {
        "circuit_id": circuitId,
        "n_samples": result.n_samples,
        "sample_rate_hz": result.sample_rate_hz,
        "i_factor": result.i_factor,
        "v_factor": result.v_factor,
        "i_raw": result.i_raw,
        "v_raw": result.v_raw,
        "ts_ns": result.ts_ns,
        # Physical values (amps / volts) scaled from raw
        "i_phys": [round(x * i_scale, 5) for x in result.i_raw],
        "v_phys": [round(x * v_scale, 3) for x in result.v_raw],
    }
