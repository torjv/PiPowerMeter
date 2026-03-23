from __future__ import annotations

"""driver.py -- polling loop, in-memory state, ring buffer, SourceType clamping, MQTT."""

import asyncio
import json
import logging
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Optional

from .config import AppConfig, CircuitConfig, ProbeConfig
from .hardware.cs5463 import ProbeResult

log = logging.getLogger(__name__)


@dataclass
class BufferedReading:
    time: datetime
    circuit_id: int
    i: float
    v: float
    p: float
    q: float
    pf: float
    f: float
    p_raw: float
    i_raw: float
    q_raw: float
    flushed: bool = field(default=False, compare=False, repr=False)


class ReadingBuffer:
    def __init__(self, maxlen: int = 50_000) -> None:
        self._buf: deque[BufferedReading] = deque(maxlen=maxlen)
        self._lock = asyncio.Lock()

    async def append(self, r: BufferedReading) -> None:
        async with self._lock:
            self._buf.append(r)

    async def get_unflushed(self) -> list[BufferedReading]:
        async with self._lock:
            return [r for r in self._buf if not r.flushed]

    async def mark_flushed(self, readings: list[BufferedReading]) -> None:
        async with self._lock:
            for r in readings:
                r.flushed = True

    def unflushed_count(self) -> int:
        return sum(1 for r in self._buf if not r.flushed)


@dataclass
class CircuitSnapshot:
    circuit_id: int
    name: str
    result: Optional[ProbeResult]
    instant_enabled: bool
    age_ms: float = 0.0
    last_ts: float = field(default_factory=time.monotonic)


class DriverState:
    def __init__(self, cfg: AppConfig) -> None:
        self.running: bool = True
        self._lock = asyncio.Lock()
        self._snapshots: dict[int, CircuitSnapshot] = {}
        self._circuit_index: int = 0
        self._frequency: float = 0.0
        self._start_time: float = time.monotonic()
        self._load_circuits(cfg)

    def _load_circuits(self, cfg: AppConfig) -> None:
        for circuit in cfg.circuits:
            existing = self._snapshots.get(circuit.id)
            self._snapshots[circuit.id] = CircuitSnapshot(
                circuit_id=circuit.id,
                name=circuit.name,
                result=existing.result if existing else None,
                instant_enabled=circuit.enabled,
            )

    async def reload(self, cfg: AppConfig) -> None:
        async with self._lock:
            self._load_circuits(cfg)

    def update(self, circuit_id: int, result: Optional[ProbeResult]) -> None:
        if circuit_id in self._snapshots:
            snap = self._snapshots[circuit_id]
            snap.result = result
            snap.age_ms = 0.0
            snap.last_ts = time.monotonic()
            if result:
                self._frequency = result.freq

    def get_snapshot(self, circuit_id: int) -> Optional[CircuitSnapshot]:
        return self._snapshots.get(circuit_id)

    def all_snapshots(self) -> list[CircuitSnapshot]:
        now = time.monotonic()
        for s in self._snapshots.values():
            s.age_ms = (now - s.last_ts) * 1000
        return list(self._snapshots.values())

    @property
    def frequency(self) -> float:
        return self._frequency

    @property
    def uptime_seconds(self) -> float:
        return time.monotonic() - self._start_time

    def set_instant_enabled(self, circuit_id: int, enabled: bool) -> None:
        if circuit_id in self._snapshots:
            self._snapshots[circuit_id].instant_enabled = enabled

    def reset_all_instant_enabled(self, cfg: AppConfig) -> None:
        for c in cfg.circuits:
            if c.id in self._snapshots:
                self._snapshots[c.id].instant_enabled = c.enabled


def apply_source_type_clamp(
    probe: ProbeConfig,
    result: Optional[ProbeResult],
) -> tuple[float, float, float]:
    """Apply SourceType clamping in-place. Returns (raw_p, raw_i, raw_q)."""
    if result is None:
        return (0.0, 0.0, 0.0)

    raw_p = result.p_ave
    raw_i = result.i_rms
    raw_q = result.q_ave

    if probe.source_type == 3:
        result.p_ave = -result.p_ave
        result.q_ave = -result.q_ave
        raw_p = result.p_ave
        raw_q = result.q_ave
        if result.p_ave < 0.0:
            result.i_rms = 0.0; result.p_ave = 0.0; result.q_ave = 0.0
            result.pf = 1.0; result.i_peak = 0.0
    elif (probe.source_type == 1 and result.p_ave < 0.0) or (
             probe.source_type == 2 and result.p_ave > 0.0):
        result.i_rms = 0.0; result.p_ave = 0.0; result.q_ave = 0.0
        result.pf = 1.0; result.i_peak = 0.0

    return (raw_p, raw_i, raw_q)


def next_circuit(
    state: DriverState,
    cfg: AppConfig,
) -> tuple[Optional[CircuitConfig], Optional[ProbeConfig]]:
    enabled = [c for c in cfg.circuits if c.enabled and c.probes]
    if not enabled:
        return (None, None)
    circuit = enabled[state._circuit_index % len(enabled)]
    state._circuit_index = (state._circuit_index + 1) % len(enabled)
    return (circuit, circuit.probes[0])


async def mqtt_publish(circuit, result, mqtt_server: str) -> None:
    if not mqtt_server or result is None:
        return
    try:
        import aiomqtt
        payload = json.dumps({
            "circuit_id": circuit.id, "name": circuit.name,
            "p": result.p_ave, "i": result.i_rms, "v": result.v_rms,
            "pf": result.pf, "f": result.freq,
        })
        async with aiomqtt.Client(mqtt_server) as client:
            await client.publish("powermeter/" + str(circuit.id), payload)
    except Exception as exc:
        log.debug("MQTT publish failed: %s", exc)


async def polling_loop(state: DriverState, hw, buf: ReadingBuffer, cfg: AppConfig) -> None:
    log.info("Polling loop started")
    while state.running:
        circuit, probe = next_circuit(state, cfg)
        if circuit is None:
            await asyncio.sleep(1.0)
            continue
        hw.set_circuit(probe.board, probe.current_channel, probe.voltage_channel)
        result = await asyncio.to_thread(hw.read_power, probe.i_factor, probe.v_factor)
        if result is not None and not (40 <= result.freq <= 70):
            result = None
        raw_p, raw_i, raw_q = apply_source_type_clamp(probe, result)
        state.update(circuit.id, result)
        if result is not None:
            await buf.append(BufferedReading(
                time=datetime.now(timezone.utc), circuit_id=circuit.id,
                i=result.i_rms, v=result.v_rms, p=result.p_ave, q=result.q_ave,
                pf=result.pf, f=result.freq, p_raw=raw_p, i_raw=raw_i, q_raw=raw_q,
            ))
        asyncio.create_task(mqtt_publish(circuit, result, cfg.mqtt.server))


async def flush_loop(buf: ReadingBuffer, pool, dsn: str) -> None:
    from . import timescaledb as tsdb
    log.info("Flush loop started (30s interval)")
    while True:
        await asyncio.sleep(30)

        # Try to (re)connect if we have no pool
        if pool is None:
            try:
                pool = await tsdb.init_pool(dsn)
                log.info("TimescaleDB connection established")
            except Exception as exc:
                log.warning("TimescaleDB not reachable, %d readings queued: %s",
                            buf.unflushed_count(), exc)
                continue

        pending = await buf.get_unflushed()
        if not pending:
            continue
        try:
            rows = [
                {"time": r.time, "circuit_id": r.circuit_id,
                 "i": r.i, "v": r.v, "p": r.p, "q": r.q, "pf": r.pf,
                 "f": r.f, "p_raw": r.p_raw, "i_raw": r.i_raw, "q_raw": r.q_raw}
                for r in pending
            ]
            await tsdb.flush_batch(pool, rows)
            await buf.mark_flushed(pending)
            log.info("Flushed %d readings to TimescaleDB", len(pending))
        except Exception as exc:
            pool = None  # force reconnect next cycle
            count = buf.unflushed_count()
            log.warning("TSDB flush failed (%d queued): %s", count, exc)
            if count > 10_000:
                log.error("TSDB unreachable -- %d readings queued, oldest will drop", count)
