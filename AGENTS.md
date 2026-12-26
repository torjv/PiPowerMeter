# AGENTS.md - PiPowerMeter Codebase Guide for AI Coding Agents

This file documents the PiPowerMeter codebase for AI coding agents. Read it fully before making any changes. It describes what the project is, how it is structured, the key architectural decisions and constraints, and the pitfalls most likely to cause a silent breakage.

---

## Project Overview

PiPowerMeter is a standalone residential energy monitor running on a Raspberry Pi. It reads real-time power data from Cirrus Logic CS5463 or CS5490 energy-metering ICs, stores the data in a local SQLite database, and serves a jQuery/Flot web dashboard on port 3000.

This repository is a fork of crjens/PiPowerMeter, cloned from torjv/PiPowerMeter. The fork adds:
- Norwegian 3-phase IT grid support (hardcoded voltage channel names: L1-L2, L2-L3, L3-L1)
- Additional breaker sizes (up to 63 A)
- Updated GPIO pin assignments for the CS5490 hardware
- MQTT connection fixes (MqttOptions JSON parse disabled; options hardcoded to {})

There is **no build step**, **no test suite**, and **no transpilation**. Every file runs directly as CommonJS Node.js (v6-era callback style). Do not introduce async/await, ES modules, or a bundler without understanding the full impact.

---

## Repository Layout

```
server.js        Entry point. HTTP server (Express), auth middleware, all REST route handlers.
driver.js        Business logic. Manages the hardware polling loop, in-memory circuit state,
                 MQTT publishing, Twilio SMS alerts, and database coordination.
database.js      All SQLite access. Schema creation, migrations, queries, config cache.
reader.js        Child process. Hardware auto-detection, IC driver dispatch, probe reading loop.
cs5463.js        IC driver for CS5463 (SPI interface, PCB v2.2).
CS5490.js        IC driver for CS5490 (UART interface, PCB v4.0).
common.js        Monkey-patches Number.prototype.round(decimals) globally.
utils.js         Twilio SMS helper (InitializeTwilio, sendText) and network IP detection.
node-server.sh   SysVinit service script. Manages the forever process at boot.
setup.sh         One-shot OS setup: installs Node.js (via nvm), git, WiringPi, clones repo, npm install.
install.sh       npm postinstall hook: installs forever globally, registers node-server.sh as a service.
package.json     npm manifest. Node.js >= 0.10.28; postinstall runs install.sh.
config.json      Export artifact only. NOT read at startup.
config.toml      Export artifact only. NOT read at startup.
powermeter.db    SQLite database. Created automatically on first run.

public/
  usage.html       Home page. Pie chart of average watts by circuit (jQuery + Flot).
  usage.js         JS for usage.html. Calls /cumulative API.
  circuit.html     Per-circuit historical graph page.
  circuit.js       JS for circuit.html. Calls /power API.
  configure.html   Full configuration UI (circuits, probes, MQTT, Twilio, etc.).
  realtime.html    Live instantaneous readings table. Polls /instant every second.
  timepicker.js    Simple time range picker widget used by usage.html and circuit.html.
  powermeter.css   Shared stylesheet for all pages.
  images/          Static assets (favicon, etc.).

Documentation/   Hardware photos and UI screenshots. Not code.
Eagle/
  V2.2/          Original CS5463/SPI control board and input board design.
  V2.5/          Norwegian IT grid variant of V2.2. Same CS5463/SPI IC, but with remapped
                 multiplexer lines so voltage inputs measure phase-to-phase (L1-L2, L2-L3,
                 L3-L1) rather than phase-to-neutral. **This is the board in use on this
                 deployment.**
  V4.0/          CS5490/UART control board and input board design.
node_modules/    npm dependencies (do not edit).
```

---

## Architecture

### Process Model

The application runs as two Node.js processes:

1. **Parent process** (`server.js` + `driver.js`): HTTP server, business logic, database I/O, MQTT, Twilio.
2. **Child process** (`reader.js`): Forked by `driver.js` at startup via `child_process.fork`. Owns all hardware I/O. Communicates with the parent exclusively via `process.send` / `process.on`.

This isolation means a hardware crash does not kill the web server. **Never move hardware I/O into the parent process.** The child is killed with `sudo kill -9` during graceful shutdown.

### Message Protocol

Parent sends objects with an `Action` field:

| Action | Payload | Effect |
|--------|---------|--------|
| `Start` | `{ Configuration }` | Opens hardware device, sends back `Version` |
| `Stop` | — | Closes hardware device |
| `SetConfig` | `{ Config }` | Updates sample time / voltage scale in IC driver |
| `Read` | `{ CircuitId, Probes[] }` | Reads one circuit; sends back `Data` |

Child sends back:

| Field | Meaning |
|-------|---------|
| `Data` | Result of a Read operation (probes + samples) |
| `Version` | `{ HardwareVersion, DriverVersion }` sent once after `Start` |

### Hardware Auto-Detection

`reader.js` runs `gpio -1 read 22` (WiringPi pin 22) synchronously at startup. If the pin reads `1`, it loads `cs5463.js` (SPI). Otherwise it loads `CS5490.js` (UART). This is a physical pull-up on the PCB — it is not configurable in software.

**Known bug**: `pin22.stdout == 1` uses loose equality on a Buffer. On Node.js >= 10 this comparison is always `false` (Buffer != Number), so the CS5490 driver is always loaded regardless of hardware. Verify this matches the actual hardware before deploying to a different board.

### Polling Loop

`driver.js` maintains an index `_circuit` into the enabled-circuit list. Each call to `ReadNext()` sends one `Read` message to the child. When the child responds with `Data`, the parent processes it, saves to the database, publishes to MQTT, then immediately calls `ReadNext()` again. This is a tight sequential loop with no timer — throughput is limited by hardware read time (about 1 second per circuit at default `SampleTime=1`).

If no circuits are enabled, `ReadNext()` schedules itself with `setTimeout(..., 1000)`.

### Realtime Override Timer

When the `/instant` endpoint is polled or `/enabled` is called, `ResetRealtimeTimer()` arms a 30-second timeout. When it fires, all circuits' `InstantEnabled` flags are reset to their persisted `Enabled` values. This lets `realtime.html` temporarily enable extra circuits for live monitoring without permanently changing the polling configuration.

### Configuration

**All runtime configuration lives in the `Config` table of `powermeter.db`.**

`config.json` and `config.toml` are **not read at startup**. They exist only as export artifacts.

Default config values inserted on first run by `database.js`:

| Key | Default | Notes |
|-----|---------|-------|
| `Port` | `3000` | HTTP listen port |
| `SampleTime` | `1` | Seconds per measurement cycle |
| `DeviceName` | `""` | Friendly name shown in UI |
| `Price` | `0.1` | Cost per kWh |
| `Region` | `en-US` | Locale for number formatting |
| `VoltageScale` | `354` | Hardware voltage scaling factor |
| `Probes` | JSON array | Probe type definitions with current factors |
| `UserName` | — | Basic auth username (empty = no auth) |
| `Password` | — | Basic auth password |
| `MqttServer` | — | MQTT broker URL |
| `BackupDB` | — | Filesystem path for daily database backup |
| `Text` | — | Twilio destination phone number |
| `Twilio` | — | Twilio source phone number |
| `TwilioSID` | — | Twilio account SID |
| `TwilioAuthToken` | — | Twilio auth token |

The `Probes` config value is stored as a JSON string with SQLite-escaped single quotes and **parsed with `eval()`** in `database.js` line 847. Do not change this to `JSON.parse` without also fixing the stored format and the write path.

Config is cached in memory (`cachedConfig` / `strippedConfig` in `database.js`). Any write via `db.setConfig()` or `db.updateCircuits()` sets `cachedConfig = null` to bust the cache.

---

## Database Schema

File: `powermeter.db` (SQLite, created automatically on first run)

### Tables

**Config** — Key/value store for all runtime configuration.

```
Name TEXT PRIMARY KEY
Value TEXT
```

**Probes** — Physical current/voltage probe definitions.

```
id             INTEGER PRIMARY KEY
Type           TEXT     -- probe model name, e.g. SCT-013
Board          INT      -- multiplexer board index (0-7)
CurrentChannel INT      -- current input channel (0-15)
VoltageChannel INT      -- voltage input channel (0-5 on CS5490, 0-3 on CS5463)
Breaker        INT      -- breaker size in amps (for overload alerting)
Alert          TEXT     -- "minutes,watts" threshold string or NULL
SourceType     INT      -- 0=bidirectional, 1=load only, 2=source only
```

**Circuits** — Named logical circuits (each circuit references one or more probes).

```
id          INTEGER PRIMARY KEY
Name        TEXT
Description TEXT
Enabled     INT   -- 1 = included in polling loop
IsMain      INT   -- 1 = this is the mains/total circuit
Probes      TEXT  -- comma-separated list of Probe ids, e.g. "1,2"
```

**Readings** — Time-series power measurements (one row per circuit per sample cycle).

```
id        INTEGER PRIMARY KEY
CircuitId INT   REFERENCES Circuits(id)
I         REAL  -- RMS current (amps)
V         REAL  -- RMS voltage (volts)
P         REAL  -- real (active) power (watts)
Q         REAL  -- reactive power (VAR)
PF        REAL  -- power factor
Timestamp INT   -- Unix epoch seconds
Compacted INT   -- NULL = raw; 1 = hourly average (compacted)
F         REAL  -- line frequency (Hz)
```

Indexes on `Readings`:
- `Readings_Timestamp_CircuitId_P_idx` on `(Timestamp, CircuitId, P)`
- `Readings_CircuitId_Timestamp_P_idx` on `(CircuitId, Timestamp, P)`

### Schema Migration

`database.js` runs `pragma table_info()` on startup and adds missing columns via `ALTER TABLE`. Current migrations:
- Adds `Alert` column to `Probes` if the table has only 6 columns (schema version 1→2)
- Adds `SourceType` column to `Probes` if the table has only 7 columns (2→3)
- Adds `F` column to `Readings` if the table has only 9 columns (1→2)

If you add a column to a table, follow this exact pattern — check column count via `pragma table_info`, then `ALTER TABLE`. Do not use a separate migration tracking table.

### Database Write Lock

`db.lockWrites(true/false)` prevents concurrent inserts while the database file is being sent over HTTP (`GET /powermeter.db`) or copied to the backup path. Write operations queue behind `WaitForTable()` which polls every 100 ms.

---

## REST API

Base URL: `http://<device>:3000`

Authentication: HTTP Basic Auth, bypassed for `127.0.0.x` and when `UserName`/`Password` are empty in config.

| Method | Path | Description |
|--------|------|-------------|
| GET | `/` | Serves `public/usage.html` |
| GET | `/instant` | Live readings for all circuits |
| GET | `/waveform?circuitId=N` | Circuit object with last instantaneous samples |
| GET | `/power` | Historical power; params: `circuitId`, `start` (ms), `end` (ms), `groupBy` (hour/day/month), `offset` |
| GET | `/state?circuitId=N` | Current watts + last 24h kWh for one circuit |
| GET | `/cumulative` | Aggregate usage; params: `start` (ms), `end` (ms), `order` (Watts/Min/Max) |
| GET | `/config` | Full configuration JSON; add `?file=1` to download as `config.json` |
| GET | `/count` | Count compacted vs raw rows; params: `start`, `end` |
| GET | `/powermeter.db` | Download the raw SQLite file (write-locks DB during transfer) |
| GET | `/log` | Serve `~/nodejs.err.log` |
| GET | `/api/interface` | Returns `{"test":"hello"}` — stub from abandoned Svelte migration |
| POST | `/config` | Replace circuit configuration |
| POST | `/probeDef` | Replace probe type definitions and other config keys |
| POST | `/restoreconfig` | Full config restore from a previously exported JSON |
| POST | `/enabled` | Toggle circuit `InstantEnabled` flag (`circuitId` or `"all"`) |
| POST | `/deleteCircuit` | Delete a circuit and **all its readings** (permanent) |
| POST | `/deleteProbe` | Delete a probe and remove it from all circuits |
| POST | `/restart` | Trigger graceful process shutdown (forever will restart it) |
| POST | `/update` | `git pull & npm update & npm install` then graceful restart |

`/compact` is commented out (`server.js` lines 304–341). The compaction logic in `database.js` is fully implemented.

All timestamps sent as query parameters are **Unix epoch milliseconds** (`Date.getTime()`). Timestamps stored in the database are **Unix epoch seconds**.

---

## Frontend

The frontend is vanilla jQuery + Handlebars + Flot (charting). There is no bundler or transpiler. All JS is loaded directly from `<script>` tags. Do not introduce npm-managed frontend dependencies without adding a build step.

### Pages

- **`usage.html`** — Home page. Pie chart of average watts by circuit for a selectable time range. Uses `/cumulative` API.
- **`circuit.html`** — Per-circuit historical graph. Uses `/power` API. Supports hour/day/month grouping.
- **`configure.html`** — Full settings UI. Reads/writes circuits, probes, all config keys, MQTT, Twilio. Includes Google Tag Manager (GTM-57V732).
- **`realtime.html`** — Live readings table. Polls `/instant` every second. Shows volts, amps, watts, VAR, PF, frequency, load percentage, and voltage channel label. Uses `/enabled` API to control which circuits are active.

### Voltage Channel Labels (3-phase IT specific)

In `driver.js` `Readings()` (line 654), voltage channels are mapped to phase labels:

```js
const voltageLines = {0:"L1-L3", 1:"N/A", 2:"L2-L3", 3:"L1-L2"};
```

This is hardcoded for Norwegian 3-phase IT grid / PCB V2.5 convention. The mapping was confirmed from the V2.5 Eagle schematic netlist:

| VoltageChannel | Mux input | PCB net | Phase pair |
|---|---|---|---|
| 0 | IC2.X0 | VIN-3 / T3 | **L1-L3** |
| 1 | IC2.X1 | (not connected) | **N/A** |
| 2 | IC2.X2 | VIN-2 / T2 | **L2-L3** |
| 3 | IC2.X3 | VIN-1 / T1 | **L1-L2** |

GPIO4 = VS-A (bit 0), GPIO15/RXD = VS-B (bit 1). JP1 pin 4 is the shared AC reference for all three voltage transformers.

**Never assign VoltageChannel=1** — it is unconnected and will produce garbage readings.

If you need standard single-phase or a different 3-phase convention, this map must be changed.

---

## Key Code Patterns

### Callback-Only Async

Every async operation uses Node.js-style callbacks: `function(err, result)`. There are no Promises or async/await. Chains of async operations are written as nested callbacks or sequential recursive functions (see `ReplaceProbeDefConfiguration` in `driver.js` and `updateCircuits` in `database.js`). Follow this pattern when adding new async code.

### SQL Construction

SQL is built by string concatenation. The only sanitization is `String.prototype.escape()` defined in `database.js` line 247, which replaces single quotes with doubled single quotes. This is applied to string inputs but **not** to numeric inputs (which are interpolated directly). Do not introduce user-controlled numeric inputs into SQL without validation. Circuit IDs, probe IDs, and channel numbers are interpolated raw.

### In-Memory Circuit State

`driver.js` keeps the active circuit list in the module-level `configuration` object. After any database change to circuits or config, `loadConfiguration()` is called to reload from the database. The web server does not hold its own copy — it always calls through `driver.*` functions.

### cachedConfig

`database.js` caches the last `getCircuits()` result in `cachedConfig`. Cache is invalidated by setting `cachedConfig = null`. Any function that writes to `Circuits`, `Probes`, or `Config` must do this. Forgetting to invalidate will serve stale config to `/config` requests and to `loadConfiguration()`.

### WaitForTable

Database operations use `WaitForTable(tableName, callback)` which polls every 100 ms until the table is marked ready. Tables are marked ready after their `CREATE TABLE IF NOT EXISTS` and any migration `ALTER TABLE` statements complete. Do not call `db.all()` or `db.runSql()` directly without going through `WaitForTable` (or being inside a callback that already has).

### Number.prototype.round

`common.js` adds `.round(decimals)` to `Number.prototype`. This is used pervasively throughout `driver.js` and the IC driver files (e.g., `value.round(1)`). It must be required before any file that calls `.round()`.

---

## Hardware Details

### CS5463 (SPI — PCB v2.2 and v2.5)

- Native module: `require("cs5463")` (C++ addon, installed via `install.sh` symlink from `node_modules`)
- Interface: `/dev/spidev0.0` at 2 MHz
- GPIO numbering: WiringPi header pin numbers throughout
- ISR pin: header 18 (GPIO5) — interrupt from CS5463 on conversion complete
- Reset pin: header 22 (GPIO6)
- Multiplexer select pins: `channel0`–`channel3` (current), `voltage0`–`voltage1`, `board0`–`board2`, `disable`
- Voltage channel range: 0–3 (2-bit select)
- Key method: `cs5463.ReadCycleWithInterrupts(buffer)` — blocks until one conversion cycle completes
- **V2.2 vs V2.5**: The V2.5 board remaps the multiplexer voltage lines relative to V2.2 so that
  the three voltage channels measure phase-to-phase (L1-L2, L2-L3, L3-L1) for Norwegian IT grid
  use, rather than phase-to-neutral. The driver code (`cs5463.js`) is identical for both boards;
  the difference is purely in the PCB routing. The voltage channel labels in `driver.js:654`
  (`voltageLines`) reflect the V2.5 wiring and must be updated if moving back to V2.2.

### CS5490 (UART — PCB v4.0)

- Native module: `require("CS5490")` (C++ addon)
- Interface: `/dev/serial0`, starts at 600 baud, switches to 500000 baud after writing `SerialControl`
- GPIO numbering: BCM-style numbers in `OutputPins`; WiringPi-style numbers in `InputPins` (version detection pins)
- Hardware version: read from 4 GPIO input pins at startup, stored as a 4-bit binary string
- Voltage channel range: 0–5 (3-bit select; one more bit than CS5463)
- Key method: `cs5490.MeasureEnergy(buffer)` — blocks until one conversion cycle completes

### Probe Result Object

Both IC drivers return the same result shape from `ReadPower()`:

```js
{
  iRms: Number,                // RMS current (amps, scaled by iFactor)
  vRms: Number,                // RMS voltage (volts, scaled by vFactor)
  pAve: Number,                // Average real power (watts)
  qAve: Number,                // Average reactive power (VAR)
  pf: Number,                  // Power factor (-1 to 1)
  iPeak: Number,               // Peak current
  vPeak: Number,               // Peak voltage
  freq: Number,                // Frequency from IC epsilon register (Hz)
  CalculatedFrequency: Number, // Frequency calculated from zero crossings (Hz)
  iInst: Number[],             // Instantaneous current samples
  vInst: Number[],             // Instantaneous voltage samples
  tsInst: Number[],            // Sample timestamps (ms)
  tsZC: Number[],              // Zero-crossing timestamps (ms)
  ts: Date                     // Timestamp at start of measurement
}
```

`reader.js` discards results where `freq < 40` or `freq > 70`. It also zeroes out current/power fields based on SourceType:
- `SourceType=0`: bidirectional — raw values pass through
- `SourceType=1`: load only — if `pAve < 0`, zeroes out I, P, Q, sets PF=1.0
- `SourceType=2`: source only — if `pAve > 0`, zeroes out I, P, Q, sets PF=1.0
- `SourceType=3`: load with CT inverted — negates pAve and qAve first, then applies same clamp as SourceType=1

---

## MQTT

If `MqttServer` is set in config, `driver.js` publishes to these topics after each successful read:

```
PiPowerMeter/<circuitId>/Name
PiPowerMeter/<circuitId>/Voltage
PiPowerMeter/<circuitId>/Current
PiPowerMeter/<circuitId>/Watts
PiPowerMeter/<circuitId>/Vars
PiPowerMeter/<circuitId>/PowerFactor
PiPowerMeter/<circuitId>/Timestamp
PiPowerMeter/<circuitId>/Frequency
PiPowerMeter/<circuitId>/LastDayKwh   (only if available)
```

MQTT options (`MqttOptions` config key) are currently hardcoded to `{}` — the JSON parse is commented out (`driver.js` line 136). If you re-enable it, parse from `data.Configuration.MqttOptions`.

---

## Process Management

In production, the process is managed by a systemd service: `node-server.service`. Use `sudo systemctl restart node-server` to restart. The repository also contains `node-server.sh` (a SysVinit-style script) and `forever` is installed, but the active service manager on this deployment is systemd.

Log files:
- `~/powerpi.log` — stdout (all `console.log`)
- `~/nodejs.err.log` — stderr (all `console.error`); also served at `GET /log`

All `console.*` calls are wrapped at startup (in `server.js` lines 29–41) to prepend an ISO timestamp.

Graceful shutdown is triggered by `SIGTERM`, `SIGINT`, or `POST /restart`. It calls `driver.Stop()` (which `sudo kill -9`s the reader child), closes the HTTP server, then calls `process.exit()`. A 10-second hard timeout forces exit if connections do not close.

---

## Commented-Out Features

Do not remove these blocks. They are intentionally disabled but may be re-enabled:

- **`/compact` HTTP endpoint** (`server.js` lines 304–341): compacts old readings into hourly averages. The database function `db.compact()` is fully implemented in `database.js`.
- **Software update checker** (`driver.js` lines 16–84): polls GitHub API hourly; populates `softwareVersion` returned in `/config`. Currently commented out entirely.
- **Daily rollup SMS** (`driver.js` line 241): `scheduleNextRollupMessage()` call is commented out. The `sendRollupText()` and `db.rollup()` functions are fully implemented and would send a daily Twilio SMS with top-3 circuit energy usage at 16:00 UTC.
- **MqttOptions JSON parse** (`driver.js` line 136): disabled because malformed options were crashing MQTT initialization.

---

## Known Issues and Gotchas

1. **`eval()` in `database.js` line 847**: The `Probes` config value is parsed with `eval()`. This is intentional — the value uses SQLite-escaped single quotes (`''`) which `JSON.parse` would reject. Do not replace with `JSON.parse` unless you also migrate stored data and update the write path.

2. **Numeric SQL injection**: Probe channel numbers, board numbers, and circuit IDs are interpolated directly into SQL strings. They are validated at the API layer (e.g., `isNaN()` checks) but not parameterized. Be careful when adding new numeric parameters to SQL queries.

3. **`/api/interface` stub**: Returns `{"test":"hello"}`. This is a leftover from an abandoned Svelte frontend migration. Do not build on it.

4. **Google Analytics**: `server.js` line 71 injects `UA-64954808-1` as Express middleware. The old `configure.html` included GTM-57V732 (now removed in the vanilla JS rewrite). These are from the upstream fork and may not be appropriate for all deployments.

5. **`forever` vs systemd**: The service script (`node-server.sh`) uses `forever` (npm global) and is SysVinit-style. On this deployment the active service manager is systemd (`node-server.service`). Use `sudo systemctl restart node-server` to restart.

6. **Database `F` column not used in UI**: The `F` (frequency) column is stored and included in compaction averages, but no existing chart page displays frequency history.

7. **`deleteCircuit` is permanent**: `db.deleteCircuit()` deletes all `Readings` rows for that circuit. There is no soft-delete or archive step.

8. **`db.updateTotalRowCount` has a dormant bug**: Line 236 references `result` which is not defined in that scope. The callback will throw a `ReferenceError` if called with a callback argument. In practice it is always called without a callback, so the bug is dormant.

9. **`reader.js` pin 22 check**: `pin22.stdout == 1` uses loose equality on a Buffer. On Node.js >= 10 this comparison is always `false` (Buffer != Number), meaning the CS5490 driver is always loaded regardless of hardware. In practice on this deployment the hardware **is** CS5463 (confirmed by log: "Loading CS5463"), so the bug is harmless here. Verify this matches the actual hardware before deploying to a new board.

12. **IOD/VOD/TOD status bits after mux switch are transient, not hardware faults**: When the multiplexer switches to a new circuit, the CS5463 sigma-delta modulator briefly sees a floating/transitioning input and may set the IOD (current modulator oscillation) bit in the Status register. The datasheet explicitly notes these bits "may be 'falsely' triggered by very brief voltage spikes" and should not be confused with a DC overload. `cs5463.js` `ResetIfNeeded()` handles this by clearing the Status register and re-reading — if the bits clear, measurement proceeds normally. Only if the bits persist after the clear is a full hard reset performed. A 5 ms settling delay in `SetCircuit()` after the mux enable further reduces the occurrence of false IOD triggers.

10. **`config.json` / `config.toml` are not the source of truth**: These files are export snapshots. The live configuration is exclusively in `powermeter.db`. Editing them has no effect on a running system.

11. **`/update` uses `&` not `&&`**: `server.js` line 492 runs `git pull & npm update & npm install` — these run in parallel in the background, not sequentially. This is likely a bug; sequential execution with `&&` would be safer.

---

## Task Tracking

All TODOs are persisted in `TODO.md` at the repository root. AI agents **must** keep this file up to date as work progresses:

- When starting a task, move it to the Active section or mark it in-progress.
- When completing a task, move it to the Completed section with a short summary of what was done.
- When deferring a task, move it to the Deferred section with a reason.
- When new work items are discovered during a session, add them immediately.
- Update `TODO.md` continuously throughout the session, not just at the end. Every meaningful state change (task started, completed, new task found) should be reflected promptly.

This ensures progress is not lost across sessions and gives the user visibility into what has been done.

---

## What to Do Before Making Changes

1. Identify which layer your change touches: HTTP routing (`server.js`), business logic (`driver.js`), data access (`database.js`), or hardware (`reader.js` / `cs5463.js` / `CS5490.js`).
2. If touching the database schema, follow the `pragma table_info` migration pattern — check column count, then `ALTER TABLE`.
3. If touching config keys, update both the `INSERT OR IGNORE` default in `database.js` and any corresponding field in `configure.html`.
4. If adding a new REST endpoint, add it to `server.js` before the catch-all `app.get("*", ...)` handler (line 545).
5. If changing the `Readings()` output shape in `driver.js`, update `realtime.html` accordingly.
6. After any change to circuits or probes, verify `loadConfiguration()` is called so in-memory state is refreshed.
7. Any function that writes `Circuits`, `Probes`, or `Config` must set `cachedConfig = null`.
8. All new async code must use Node.js-style callbacks (`function(err, result)`). No Promises or async/await.
9. There is no test suite. Manually test against a running instance or review logic carefully.

---

## Python Backend Rewrite (branch: `python-rewrite`)

A modern Python/FastAPI backend is being developed in `python/`. The Node.js app
remains in the root and on `master`. The Python backend lives on the `python-rewrite`
branch and can run in parallel for testing before switchover.

### Key design differences from the Node.js version

| Concern | Node.js (master) | Python (python-rewrite) |
|---|---|---|
| Language | Node.js v6 callbacks | Python 3.11+ async/await |
| Config | SQLite `Config` table | `python/config.json` |
| Circuit/probe config | SQLite `Circuits` + `Probes` tables | `python/config.json` |
| Readings storage | SQLite `Readings` table (SD card) | TimescaleDB (remote) |
| SD card writes | ~12 rows/sec | Zero (readings in memory only) |
| Hardware driver | C++ native addon (`cs5463.js` wraps `.node`) | Python `spidev` + `RPi.GPIO` |
| Waveform capture | C++ ISR (fast, accurate) | Deferred (Phase 2 C extension) |
| Web framework | Express.js | FastAPI + uvicorn |

### Python directory layout

```
python/
  app/
    main.py              FastAPI app, lifespan (startup/shutdown), static files
    config.py            config.json load/save, Pydantic models for all config
    driver.py            Polling loop, ring buffer, SourceType clamp, MQTT
    timescaledb.py       asyncpg pool, TimescaleDB DDL + queries
    models.py            Pydantic v2 API response models
    hardware/
      cs5463.py          CS5463 SPI driver (spidev + RPi.GPIO) -- Phase 1 power reading
      mock.py            Synthetic readings for dev off-Pi (POWERMETER_MOCK=1)
      cs5463_ext/        Phase 2: C extension for ISR waveform capture (not yet built)
    routes/
      readings.py        GET /instant /power /state /cumulative /count /waveform
      configure.py       GET+POST /config /probeDef /restoreconfig /calibrate /enabled
                         POST /deleteCircuit /deleteProbe
      system.py          GET /log /debuglog  POST /restart /update
  config.json            All configuration (edit via configure.html, not by hand)
  migrate_config.py      Converts old Node.js export JSON to new config.json format
  requirements.txt       fastapi uvicorn asyncpg pydantic aiomqtt twilio spidev RPi.GPIO
  IMPLEMENTATION.md      Step-by-step deployment checklist
  systemd/
    powermeter.service   systemd unit for uvicorn
```

### SD card safety

The Python backend never writes measurement data to the SD card.
Readings go: hardware -> in-memory `ReadingBuffer` (deque, capped at 50k entries) ->
background flush every 30s -> TimescaleDB (remote). If TimescaleDB is unreachable,
readings queue in memory until it recovers. Prolonged outages drop oldest entries.

The SD card is only written when a user saves config changes via configure.html.

### Running off-Pi (development)

```bash
cd python
pip install fastapi uvicorn pydantic asyncpg aiomqtt
POWERMETER_MOCK=1 uvicorn app.main:app --port 3001 --reload
```

`POWERMETER_MOCK=1` activates `hardware/mock.py` which returns synthetic 230V/4.5A/0.98PF
readings. All API endpoints work normally without hardware.

### Migrating config from Node.js

```bash
# 1. Export from old system
# configure.html > Export > save as old_export.json

# 2. Convert
python3 migrate_config.py old_export.json python/config.json

# 3. Edit python/config.json: set timescaledb.dsn to your TimescaleDB DSN
```

### Deployment (on Pi)

```bash
git checkout python-rewrite
cd python
python3 -m venv /home/pi/.venv
/home/pi/.venv/bin/pip install -r requirements.txt
# Test on port 3001 while Node.js stays on 3000:
/home/pi/.venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 3001
# When verified:
sudo systemctl stop node-server
sudo cp systemd/powermeter.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now powermeter
```

### What NOT to change in the Python backend

- Do not add SQLite for readings -- the whole point is zero SD card writes for data.
- Do not change the REST API endpoint paths or response shapes -- the Svelte frontend
  and configure.html depend on them.
- Do not use synchronous I/O in the FastAPI async handlers -- use `asyncio.to_thread()`
  for any blocking call (including SPI reads).
- `config.json` is written atomically (temp file + os.replace). Do not use open(..., "w")
  directly -- use `save_config()` from `config.py`.
- Do not change POST request body field names or response field names. configure.html
  and any external consumers expect snake_case JSON (e.g. `circuit_id`, `probe_id`,
  `voltage_channel`). The old Node.js URL-encoded PascalCase names are gone.
- Do not write Python source files from Windows via SSHFS -- they may silently embed
  Windows-1252 bytes (e.g. `0x97` em-dash) which cause `SyntaxError` on the Pi.
  Use the SCP pattern instead (see *File Writes from Windows* below).

### API field names — snake_case JSON throughout

All Python backend endpoints use snake_case field names and JSON bodies.
There is no URL-encoded form data. Every POST sends `Content-Type: application/json`.

Key field mappings from old Node.js PascalCase to Python snake_case:

| Old (Node.js) | New (Python) |
|---|---|
| `config.Configuration` | `config` (top-level object) |
| `config.Circuits` | `config.circuits` |
| `config.Probes` | `config.probe_types` |
| `c.Name`, `c.IsMain`, `c.Enabled` | `c.name`, `c.is_main`, `c.enabled` |
| `p.Type`, `p.Board`, `p.SourceType` | `p.type`, `p.board`, `p.source_type` |
| `p.CurrentChannel`, `p.VoltageChannel` | `p.current_channel`, `p.voltage_channel` |
| `cfg.DeviceName`, `cfg.SampleTime` | `config.device_name`, `config.sample_time` |
| `cfg.VoltageScale`, `cfg.Price` | `config.voltage_scale`, `config.price_per_kwh` |

POST body fields:

| Endpoint | Old body | New body |
|---|---|---|
| `POST /config` | form-encoded `config[...]` | `{"circuits": [...]}` |
| `POST /deleteCircuit` | `circuitId=N` | `{"circuit_id": N}` |
| `POST /enabled` | `config[circuit]=N&config[enabled]=0` | `{"circuit": N, "enabled": 0}` |
| `POST /calibrate/setprobe` | `probeId=N&voltageChannel=V` | `{"probe_id": N, "voltage_channel": V}` |
| `POST /probeDef` | form-encoded settings | snake_case JSON object |

The `/instant` response includes `last_read_ts` (Unix timestamp seconds, float) per reading.
This replaces the old `reading.timestamp[0]` array-indexed approach.

### TimescaleDB startup resilience

The app starts normally even if TimescaleDB is unreachable at startup.
In `main.py` lifespan, `init_pool()` is called inside `try/except`:
- On success: `app.state.tsdb_pool` is an `asyncpg.Pool`
- On failure: `app.state.tsdb_pool = None`, warning logged

The `flush_loop` task (in `driver.py`) checks every 30 seconds:
1. If `pool is None`: attempts to reconnect. On success, proceeds to flush.
   On failure: logs warning with unflushed count, continues.
2. On flush error: sets `pool = None` to force reconnect next cycle.

Route handlers that need TSDB (e.g. `GET /power`, `GET /cumulative`) call `get_pool()`
which raises `HTTP 503` if the pool is `None`. `/instant` and `/state` work from
in-memory state only and never touch TSDB.

If TSDB is down for >70 minutes the ring buffer (50k entries at ~1 reading/sec) will
start dropping the oldest readings. A warning is logged at 10k unflushed.

### configure.html — Python-native API

`public/configure.html` has been transformed to use the Python API directly.
It is **not** the Node.js version. Key changes from the Node.js configure.html:
- All GET /config field references use snake_case (e.g. `config.circuits`, `c.is_main`)
- All POST requests send JSON, not URL-encoded form data
- `readCircuitTable()` returns snake_case objects with `parseInt()` on numeric fields
- `readSettings()` maps form fields to a snake_case object (no separate `probes` form encoding)
- Calibration uses `reading.last_read_ts` (not `reading.timestamp[0]`) and
  unwrapped scalars (`reading2.watts`, not `reading2.watts[0]`)

The transformation was applied by `memory/fix_configure.py` (stored in claude memory
directory). If you need to re-apply it, use the SCP pattern below.

### File writes from Windows (SCP pattern)

The Pi filesystem is mounted on Windows via SSHFS at `G:\`. The SSHFS driver returns
`EPERM` for the Write tool (O_CREAT), and writes via heredoc may embed Windows-1252
bytes that corrupt Python source files.

**Definitive file-write pattern for AI agents:**

```
1. Write the file locally with the Write tool (e.g. C:\Users\...\AppData\Local\Temp\fix.py)
2. scp the local file to the Pi:  scp /path/to/fix.py pi@powerpi:/tmp/
3. Run it:  ssh pi@powerpi "python3 /tmp/fix.py"
```

This avoids all heredoc quoting issues and guarantees pure UTF-8 content on the Pi.
When writing Python scripts that patch files, use `sq = chr(39)` instead of literal
single quotes inside strings to avoid escaping nightmares.
