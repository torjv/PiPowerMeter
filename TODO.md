# PiPowerMeter TODO

Persistent task list for AI coding sessions. Updated as work progresses.

---

## Active Work

*(none — see Next Up)*

---

## Next Up

- [x] Per-phase voltage summary panel (L1-L3, L2-L3, L1-L2 live voltages at top of configure.html)
- [ ] Run full calibration sweep on all 12 circuits and commit results
- [ ] Svelte frontend (`git/powermeter-frontend`) — wire to Python API, deploy on Pi
- [ ] Remove `debug.html` once `configure.html` is proven stable
- [x] `hardware/cs5463_ext/` — C extension for ISR waveform capture (Phase 2)

---

## Completed

### Python Backend (replaces Node.js)
- [x] Python/FastAPI backend rewrite — running on Pi as `powermeter.service`
- [x] `config.py` — Pydantic models, JSON load/save, atomic write + `.bak` rolling backup
  - `BreakerTypeConfig` model added (name, amps, curve B/C/D, inrush_factor)
  - `AppConfig.extra = "ignore"` so re-importing exported config doesn't fail
- [x] `hardware/cs5463.py` — spidev SPI driver
  - Fixed critical precision bug: `_read_reg24` filler bytes `0x00→0xFF` (chip was executing "read Config reg" on every filler byte, zeroing lower 2 bytes of all reads)
  - AFC enabled, epsilon pre-seeded to 50 Hz
- [x] `driver.py` — polling loop, ring buffer, SourceType clamp, MQTT
  - MQTT: configurable topic, server-string parser (strips scheme, splits host:port), WARNING-level logging on failure
- [x] `timescaledb.py` — asyncpg pool, DDL, history queries, flush loop
- [x] Route handlers: `readings.py`, `configure.py`, `system.py`
  - `/config` GET returns all fields incl. `auth`, `breaker_types`, `mqtt_topic`
  - `POST /probeDef` handles `probe_types`, `breaker_types`, `auth`, `mqtt` (nested or flat)

### configure.html (complete overhaul from Node.js version)
- [x] Live Readings panel — PF diagnosis, total power, per-circuit age
- [x] Circuit Configuration — inline editing, VCh/SourceType/Breaker dropdowns
- [x] Calibration Sweep — VCh sweep, negative-P / SourceType=3 auto-detection
- [x] System Settings — all config fields, CT sensor definitions, Breaker definitions
  - Voltage calibration helper: enter measured voltage → auto-calculates new scale
  - MQTT server + topic fields
  - Removed dead Node.js fields (Twilio, Backup DB, MQTT Options)
- [x] Import/Export — JSON download (proper blob), JSON/TOML text import
  - Removed TOML export (TOML was Node.js era)
  - Import normalises legacy capitalised keys (`Circuits`, `Probes`)
- [x] Fixed bugs: `probe_types` case mismatch, port NaN redirect, `mqtt_server` key mismatch

### Old Node.js work (historical)
- [x] Fixed IOD infinite reset loop in cs5463.js
- [x] 30-day reading retention / auto-pruning in database.js
- [x] Pruned database from 5.4 GB / 47 M rows → 149 MB / 1.4 M rows
- [x] Calibration sweep UI in debug.html
- [x] SourceType=3 (load, CT inverted) in reader.js
- [x] Moved SourceType clamp to driver.js; added P_Raw, I_Raw, Q_Raw columns

---

## Won't Do / Superseded

- ~~TOML config as source of truth~~ — replaced by JSON (simpler, works natively with Pydantic)
- ~~SQLite database~~ — replaced by TimescaleDB
