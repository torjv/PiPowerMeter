from __future__ import annotations

"""
models.py -- Pydantic v2 API response models.
Shapes match the TypeScript interfaces in powermeter-frontend/src/lib/interfaces.ts.
"""

from typing import Optional
from pydantic import BaseModel


class ProbeModel(BaseModel):
    id: int
    type: str = ""
    board: int = 0
    current_channel: int = 0
    voltage_channel: int = 3
    breaker: int = 16
    source_type: int = 0
    alert: str = ""


class CircuitModel(BaseModel):
    id: int
    name: str = ""
    description: str = ""
    enabled: bool = True
    is_main: bool = False
    probes: list[ProbeModel] = []


class ProbeTypeModel(BaseModel):
    name: str
    scale: float


class Reading(BaseModel):
    """Single circuit instant reading (matches interfaces.ts Reading)."""
    circuit_id: int
    name: str
    enabled: bool
    instant_enabled: bool
    watts: float
    amps: float
    volts: float
    reactive: float
    pf: float
    frequency: float
    age_ms: float
    last_read_ts: float  # Unix timestamp (seconds) of last reading
    load_pct: float
    voltage_channel: int
    source_type: int


class InstantReadings(BaseModel):
    Readings: list[Reading]
    DeviceName: str


class PowerHistoryPoint(BaseModel):
    ts: int            # Unix ms
    p_avg: float
    p_min: float
    p_max: float
    i_avg: float
    v_avg: float
    pf_avg: float


class CumulativeEntry(BaseModel):
    circuit_id: int
    name: str
    is_main: bool
    p_avg: float
    p_min: float
    p_max: float
    kwh: float
    cost: float


class CountResponse(BaseModel):
    total: int


class ConfigResponse(BaseModel):
    circuits: list[CircuitModel]
    probe_types: list[ProbeTypeModel]
    port: int
    device_name: str
    sample_time: int
    voltage_scale: float
    price_per_kwh: float
    region: str
    mqtt_server: str
    uptime: float
    frequency: float
    version: str = "2.0.0"
