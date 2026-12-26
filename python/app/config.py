from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Optional
from pydantic import BaseModel, Field


# ---------------------------------------------------------------------------
# Sub-models
# ---------------------------------------------------------------------------

class AuthConfig(BaseModel):
    username: str = ""
    password: str = ""


class TimescaleConfig(BaseModel):
    dsn: str = "postgresql://user:pass@localhost:5432/powermeter"


class MqttConfig(BaseModel):
    server: str = ""   # host, host:port, or mqtt://host:port
    topic: str = "powermeter"  # base topic; messages published to <topic>/<circuit_id>


class TwilioConfig(BaseModel):
    text: str = ""
    account_sid: str = ""
    auth_token: str = ""
    number: str = ""


class ProbeTypeConfig(BaseModel):
    name: str
    scale: float


class BreakerTypeConfig(BaseModel):
    name: str              # e.g. "B16", "C20"
    amps: int              # rated current
    curve: str = "B"       # trip curve: B (3-5x), C (5-10x), D (10-20x)
    inrush_factor: float = 5.0  # expected max inrush multiplier


class ProbeConfig(BaseModel):
    id: int
    type: str = ""
    board: int = 0
    current_channel: int = 0
    voltage_channel: int = 3
    breaker: int = 16
    source_type: int = 0      # 0=bidirectional 1=load-only 2=source-only 3=load+CT-inverted
    alert: str = ""
    # Resolved scale factors (set by AppConfig after load, not stored in JSON)
    i_factor: float = 1.0
    v_factor: float = 1.0

    model_config = {"extra": "ignore"}


class CircuitConfig(BaseModel):
    id: int
    name: str = ""
    description: str = ""
    enabled: bool = True
    is_main: bool = False
    probes: list[ProbeConfig] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Root config
# ---------------------------------------------------------------------------

class AppConfig(BaseModel):
    model_config = {"extra": "ignore"}

    port: int = 3000
    device_name: str = ""
    sample_time: int = 1          # seconds per IC conversion cycle
    voltage_scale: float = 354.0  # hardware voltage scaling factor
    buffer_maxlen: int = 50_000   # in-memory reading ring buffer cap
    price_per_kwh: float = 0.10
    region: str = "nb-NO"
    auth: AuthConfig = Field(default_factory=AuthConfig)
    timescaledb: TimescaleConfig = Field(default_factory=TimescaleConfig)
    mqtt: MqttConfig = Field(default_factory=MqttConfig)
    twilio: TwilioConfig = Field(default_factory=TwilioConfig)
    probe_types: list[ProbeTypeConfig] = Field(default_factory=list)
    breaker_types: list[BreakerTypeConfig] = Field(default_factory=list)
    circuits: list[CircuitConfig] = Field(default_factory=list)

    def resolve_factors(self, voltage_scale: float | None = None) -> None:
        vs = voltage_scale if voltage_scale is not None else self.voltage_scale
        for circuit in self.circuits:
            for probe in circuit.probes:
                probe.v_factor = vs
                probe.i_factor = self.probe_type_scale(probe.type)

    def probe_type_scale(self, type_name: str) -> float:
        for pt in self.probe_types:
            if pt.name == type_name:
                return pt.scale
        return 1.0

    def circuit_by_id(self, circuit_id: int) -> Optional[CircuitConfig]:
        for c in self.circuits:
            if c.id == circuit_id:
                return c
        return None

    def all_probes(self) -> list[tuple[CircuitConfig, ProbeConfig]]:
        return [(c, p) for c in self.circuits for p in c.probes]


# ---------------------------------------------------------------------------
# Load / save
# ---------------------------------------------------------------------------

_CONFIG_PATH: Path = Path("config.json")


def set_config_path(path: str | Path) -> None:
    global _CONFIG_PATH
    _CONFIG_PATH = Path(path)


def load_config(path: str | Path | None = None) -> AppConfig:
    p = Path(path) if path else _CONFIG_PATH
    if not p.exists():
        return AppConfig()
    with open(p) as f:
        data = json.load(f)
    cfg = AppConfig(**data)
    cfg.resolve_factors()
    return cfg


def save_config(cfg: AppConfig, path: str | Path | None = None) -> None:
    """Atomic write: temp file then os.replace() to prevent corruption.
    Keeps one rolling backup (.json.bak) of the previous config."""
    p = Path(path) if path else _CONFIG_PATH
    tmp = p.with_suffix(".json.tmp")
    bak = p.with_suffix(".json.bak")
    # Exclude internal-only fields from persisted JSON
    data = cfg.model_dump(exclude={"circuits": {"__all__": {"probes": {"__all__": {"i_factor", "v_factor"}}}}})
    with open(tmp, "w") as f:
        json.dump(data, f, indent=2)
    if p.exists():
        import shutil
        shutil.copy2(p, bak)
    os.replace(tmp, p)
