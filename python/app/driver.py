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
        self._waveform_active: bool = False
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


def _parse_mqtt_server(server: str) -> tuple[str, int]:
    """Parse 'host', 'host:port', or 'scheme://host:port' into (host, port)."""
    s = server.strip()
    # Strip any scheme (mqtt://, http://, etc.)
    if "://" in s:
        s = s.split("://", 1)[1]
    # Strip any trailing path
    s = s.split("/")[0]
    if ":" in s:
        host, port_str = s.rsplit(":", 1)
        try:
            return host, int(port_str)
        except ValueError:
            pass
    return s, 1883


async def mqtt_publish(circuit, result, mqtt_cfg) -> None:
    server = mqtt_cfg.server if hasattr(mqtt_cfg, "server") else str(mqtt_cfg)
    if not server or result is None:
        return
    try:
        import aiomqtt
        host, port = _parse_mqtt_server(server)
        topic_base = (mqtt_cfg.topic if hasattr(mqtt_cfg, "topic") else "powermeter") or "powermeter"
        payload = json.dumps({
            "circuit_id": circuit.id, "name": circuit.name,
            "p": result.p_ave, "i": result.i_rms, "v": result.v_rms,
            "pf": result.pf, "f": result.freq,
        })
        async with aiomqtt.Client(host, port=port) as client:
            await client.publish(topic_base + "/" + str(circuit.id), payload)
    except Exception as exc:
        log.warning("MQTT publish failed (%s): %s", server, exc)


async def polling_loop(state: DriverState, hw, buf: ReadingBuffer, cfg: AppConfig) -> None:
    log.info("Polling loop started")
    cycle = 0
    while state.running:
        # Pause during ISR waveform capture so the SPI bus is free
        if state._waveform_active:
            await asyncio.sleep(0.05)
            continue
        try:
            circuit, probe = next_circuit(state, cfg)
            if circuit is None:
                await asyncio.sleep(1.0)
                continue
            hw.set_circuit(probe.board, probe.current_channel, probe.voltage_channel)
            result = await asyncio.to_thread(hw.read_power, probe.i_factor, probe.v_factor)
            if result is not None:
                cycle += 1
                if cycle <= 3:  # a few at startup, enough to spot bad readings
                    log.info("Circuit %d (%s): %.1fV %.4fA %.1fW %.3fHz",
                             circuit.id, circuit.name,
                             result.v_rms, result.i_rms, result.p_ave, result.freq)
            raw_p, raw_i, raw_q = apply_source_type_clamp(probe, result)
            state.update(circuit.id, result)
        except Exception as exc:
            log.error("Polling loop error: %s", exc, exc_info=True)
            await asyncio.sleep(1.0)
        if result is not None:
            await buf.append(BufferedReading(
                time=datetime.now(timezone.utc), circuit_id=circuit.id,
                i=result.i_rms, v=result.v_rms, p=result.p_ave, q=result.q_ave,
                pf=result.pf, f=result.freq, p_raw=raw_p, i_raw=raw_i, q_raw=raw_q,
            ))
        asyncio.create_task(mqtt_publish(circuit, result, cfg.mqtt))


async def capture_waveform(
    state: DriverState,
    hw,
    cfg: AppConfig,
    circuit_id: int,
    max_samples: int = 4000,
    timeout_ms: int = 1500,
):
    """Pause the polling loop, select the circuit, capture a waveform, resume.

    Returns a WaveformResult or None.  Raises ValueError for unknown circuit_id.
    """
    from .hardware.cs5463 import WaveformResult

    circuit = cfg.circuit_by_id(circuit_id)
    if circuit is None or not circuit.probes:
        raise ValueError(f"Circuit {circuit_id} not found or has no probes")
    probe = circuit.probes[0]

    state._waveform_active = True
    try:
        # Wait for any in-progress read_power() call to finish.
        # read_power() blocks for ~cfg.sample_time seconds; add 1.5 s margin.
        await asyncio.sleep(cfg.sample_time + 1.5)
        hw.set_circuit(probe.board, probe.current_channel, probe.voltage_channel)
        result: Optional[WaveformResult] = await asyncio.to_thread(
            hw.read_waveform,
            probe.i_factor,
            probe.v_factor,
            max_samples,
            timeout_ms,
        )
    finally:
        state._waveform_active = False

    return result


# Save in chunks, so a long backlog makes progress even on a slow connection
_FLUSH_CHUNK = 2_000


async def flush_pending(buf: ReadingBuffer, pool) -> int:
    """Save all unsaved readings; returns how many were saved."""
    from . import timescaledb as tsdb
    pending = await buf.get_unflushed()
    for start in range(0, len(pending), _FLUSH_CHUNK):
        chunk = pending[start:start + _FLUSH_CHUNK]
        rows = [
            {"time": r.time, "circuit_id": r.circuit_id,
             "i": r.i, "v": r.v, "p": r.p, "q": r.q, "pf": r.pf,
             "f": r.f, "p_raw": r.p_raw, "i_raw": r.i_raw, "q_raw": r.q_raw}
            for r in chunk
        ]
        await tsdb.flush_batch(pool, rows)
        await buf.mark_flushed(chunk)
    return len(pending)


async def flush_loop(buf: ReadingBuffer, app_state, dsn: str) -> None:
    """Save readings every 30 s. app_state.tsdb_pool is replaced on reconnect."""
    from . import timescaledb as tsdb
    log.info("Flush loop started (30s interval)")
    last_saved = time.monotonic()
    while True:
        await asyncio.sleep(30)
        try:
            if app_state.tsdb_pool is None:
                app_state.tsdb_pool = await tsdb.init_pool(dsn)
                log.info("TimescaleDB connection established")
            count = await flush_pending(buf, app_state.tsdb_pool)
            if count > 1_000:
                log.info("Saved a backlog of %d readings", count)
            last_saved = time.monotonic()
        except Exception as exc:
            pool, app_state.tsdb_pool = app_state.tsdb_pool, None
            if pool is not None:
                pool.terminate()  # reconnect next cycle
            count = buf.unflushed_count()
            log.warning("Readings not saved for %d min, %d queued: %s",
                        (time.monotonic() - last_saved) / 60, count,
                        str(exc) or type(exc).__name__)
            if count > 10_000:
                log.error("TSDB unreachable -- %d readings queued, oldest will drop", count)
