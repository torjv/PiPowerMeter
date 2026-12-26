from __future__ import annotations

"""routes/configure.py -- /config /probeDef /restoreconfig /calibrate /enabled /deleteCircuit /deleteProbe"""

import logging
from typing import Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from ..config import AppConfig, CircuitConfig, ProbeConfig, ProbeTypeConfig, BreakerTypeConfig, load_config, save_config
from ..driver import DriverState
from ..models import ConfigResponse, CircuitModel, ProbeModel, ProbeTypeModel
from .. import timescaledb as tsdb

log = logging.getLogger(__name__)
router = APIRouter()


def get_state(request: Request) -> DriverState:
    return request.app.state.driver_state

def get_cfg(request: Request) -> AppConfig:
    return request.app.state.cfg

def get_pool(request: Request):
    return request.app.state.tsdb_pool


def _cfg_response(cfg: AppConfig, state: DriverState) -> dict:
    return {
        "circuits": [c.model_dump(exclude={"probes": {"__all__": {"i_factor", "v_factor"}}}) for c in cfg.circuits],
        "probe_types": [pt.model_dump() for pt in cfg.probe_types],
        "breaker_types": [bt.model_dump() for bt in cfg.breaker_types],
        "port": cfg.port,
        "device_name": cfg.device_name,
        "sample_time": cfg.sample_time,
        "voltage_scale": cfg.voltage_scale,
        "price_per_kwh": cfg.price_per_kwh,
        "region": cfg.region,
        "auth": {"username": cfg.auth.username, "password": cfg.auth.password},
        "mqtt_server": cfg.mqtt.server,
        "mqtt_topic": cfg.mqtt.topic,
        "uptime": round(state.uptime_seconds, 1),
        "frequency": round(state.frequency, 2),
        "version": "2.0.0",
    }


@router.get("/config")
async def get_config(
    cfg: AppConfig = Depends(get_cfg),
    state: DriverState = Depends(get_state),
):
    return _cfg_response(cfg, state)


@router.post("/config")
async def post_config(
    request: Request,
    cfg: AppConfig = Depends(get_cfg),
    state: DriverState = Depends(get_state),
):
    body = await request.json()
    circuits_data = body.get("circuits", [])
    cfg.circuits = [CircuitConfig(**c) for c in circuits_data]
    cfg.resolve_factors()
    save_config(cfg)
    await state.reload(cfg)
    request.app.state.cfg = cfg
    return {"ok": True}


@router.post("/probeDef")
async def post_probe_def(
    request: Request,
    cfg: AppConfig = Depends(get_cfg),
    state: DriverState = Depends(get_state),
):
    body = await request.json()
    if "probe_types" in body:
        cfg.probe_types = [ProbeTypeConfig(**pt) for pt in body["probe_types"]]
    if "breaker_types" in body:
        cfg.breaker_types = [BreakerTypeConfig(**bt) for bt in body["breaker_types"]]
    for key in ("port", "device_name", "sample_time", "voltage_scale",
                "price_per_kwh", "region"):
        if key in body:
            setattr(cfg, key, body[key])
    if "mqtt" in body:
        cfg.mqtt.server = body["mqtt"].get("server", cfg.mqtt.server)
        cfg.mqtt.topic = body["mqtt"].get("topic", cfg.mqtt.topic)
    elif "mqtt_server" in body:
        cfg.mqtt.server = body["mqtt_server"]
        if "mqtt_topic" in body:
            cfg.mqtt.topic = body["mqtt_topic"]
    if "auth" in body:
        cfg.auth.username = body["auth"].get("username", cfg.auth.username)
        cfg.auth.password = body["auth"].get("password", cfg.auth.password)
    cfg.resolve_factors()
    save_config(cfg)
    await state.reload(cfg)
    request.app.state.cfg = cfg
    return {"ok": True}


@router.post("/restoreconfig")
async def restore_config(
    request: Request,
    state: DriverState = Depends(get_state),
):
    body = await request.json()
    new_cfg = AppConfig(**body)
    new_cfg.resolve_factors()
    save_config(new_cfg)
    await state.reload(new_cfg)
    request.app.state.cfg = new_cfg
    return {"ok": True}


@router.post("/calibrate/setprobe")
async def calibrate_set_probe(
    request: Request,
    cfg: AppConfig = Depends(get_cfg),
    state: DriverState = Depends(get_state),
):
    body = await request.json()
    probe_id = int(body["probe_id"])
    for circuit in cfg.circuits:
        for probe in circuit.probes:
            if probe.id == probe_id:
                if "voltage_channel" in body:
                    probe.voltage_channel = int(body["voltage_channel"])
                if "source_type" in body:
                    probe.source_type = int(body["source_type"])
    cfg.resolve_factors()
    save_config(cfg)
    await state.reload(cfg)
    request.app.state.cfg = cfg
    return {"ok": True}


@router.post("/enabled")
async def set_enabled(
    request: Request,
    state: DriverState = Depends(get_state),
    cfg: AppConfig = Depends(get_cfg),
):
    body = await request.json()
    circuit_id = body.get("circuit")
    enabled = body.get("enabled")
    if circuit_id is None:
        state.reset_all_instant_enabled(cfg)
    else:
        state.set_instant_enabled(int(circuit_id), bool(enabled))
    return {"ok": True}


@router.post("/deleteCircuit")
async def delete_circuit(
    request: Request,
    cfg: AppConfig = Depends(get_cfg),
    state: DriverState = Depends(get_state),
    pool=Depends(get_pool),
):
    body = await request.json()
    circuit_id = int(body["circuit_id"])
    cfg.circuits = [c for c in cfg.circuits if c.id != circuit_id]
    save_config(cfg)
    await state.reload(cfg)
    request.app.state.cfg = cfg
    if pool is not None:
        await tsdb.delete_circuit_readings(pool, circuit_id)
    return {"ok": True}


@router.post("/deleteProbe")
async def delete_probe(
    request: Request,
    cfg: AppConfig = Depends(get_cfg),
    state: DriverState = Depends(get_state),
):
    body = await request.json()
    probe_id = int(body["probeId"])
    for circuit in cfg.circuits:
        circuit.probes = [p for p in circuit.probes if p.id != probe_id]
    save_config(cfg)
    await state.reload(cfg)
    request.app.state.cfg = cfg
    return {"ok": True}
