# Python Backend Implementation Tracker

Branch: `python-rewrite`

## Status Key
- [ ] Not started
- [~] In progress
- [x] Done
- [!] Blocked / has issue

---

## Steps

- [x] **Step 1** -- Branch `python-rewrite` created; `python/` directory scaffolded
- [x] **Step 2** -- `config.py` + `config.json` -- JSON load/save + Pydantic models
- [x] **Step 3** -- `timescaledb.py` -- asyncpg pool, DDL, history queries, flush
- [x] **Step 4** -- `hardware/cs5463.py` -- spidev SPI driver (Phase 1, basic power)
- [x] **Step 5** -- `driver.py` -- polling loop, ring buffer, SourceType clamp, MQTT
- [x] **Step 6** -- `models.py` -- Pydantic v2 API response models
- [x] **Step 7** -- Route handlers (`readings.py`, `configure.py`, `system.py`)
- [x] **Step 8** -- `main.py` -- FastAPI app, lifespan, static files
- [x] **Step 9** -- Svelte `apiClient.ts` -- PUBLIC_API_URL env var (pending: apply on Pi)
- [x] **Step 10** -- `systemd/powermeter.service`
- [x] **Step 11** -- `migrate_config.py` -- old export JSON to new config.json
- [ ] **Step 12** -- AGENTS.md updated for new architecture

---

## Phase 2 (deferred)

- [ ] `hardware/cs5463_ext/` -- C extension for ISR waveform capture
- [ ] CS5490 UART driver
- [ ] Grafana dashboard
- [ ] Per-phase voltage summary panel

---

## Issues / Notes

- File writes on Windows G: drive require `python3 <<PYEOF ... PYEOF` heredoc pattern
  (Edit/Write tools get EPERM on this path; SSH to pi@powerpi avoids this entirely)
- `spidev` / `RPi.GPIO` not available on dev machine; use `POWERMETER_MOCK=1`
- cs5463.py register map is a direct port from cs5463.js -- verify timing on real Pi hardware

---

## First Run (off-Pi)

    cd python
    pip install fastapi uvicorn pydantic asyncpg aiomqtt  # minimal dev deps
    POWERMETER_MOCK=1 uvicorn app.main:app --port 3001 --reload

Key checks:
- GET /instant returns synthetic readings
- GET /config round-trips (edit circuit, save, fetch, verify)
- configure.html loads at /
- TimescaleDB flush logs every 30s

## On-Pi Deployment

    cd /home/pi/app
    git checkout python-rewrite
    python3 migrate_config.py old_export.json python/config.json
    cd python
    python3 -m venv /home/pi/.venv
    /home/pi/.venv/bin/pip install -r requirements.txt
    sudo cp systemd/powermeter.service /etc/systemd/system/
    sudo systemctl daemon-reload
    # Test on port 3001 first (Node.js stays on 3000)
    POWERMETER_MOCK=0 /home/pi/.venv/bin/uvicorn app.main:app --port 3001
    # When verified:
    sudo systemctl stop node-server
    sudo systemctl enable --now powermeter
