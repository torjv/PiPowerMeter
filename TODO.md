# PiPowerMeter TODO

Persistent task list for AI coding sessions. Updated as work progresses.

---

## Active Work

### Testing: New `configure.html`
- [x] Test new configure.html against live Pi (restart service, load page)
- [x] Verify circuit save (`POST /config`) works with `encodeObj` deep serialization
- [x] Verify system settings save (`POST /probeDef`) works
- [x] Verify TOML export format matches existing `config.toml`
- [x] Verify TOML and JSON import via `/restoreconfig`
- [x] Verify calibration sweep works from new page
- [x] Verify delete circuit / delete probe works

---

## Deferred

- [ ] Per-phase voltage summary panel (L1-L2, L2-L3, L1-L3)
- [ ] Run full calibration sweep on all 12 circuits
- [ ] Python/FastAPI backend rewrite
- [ ] TOML config as source of truth (replace SQLite Config table)
- [ ] Svelte frontend
- [ ] Remove debug.html once configure.html is proven complete

---

## Completed

- [x] Fixed IOD infinite reset loop in cs5463.js
- [x] Added _currentCircuit tracking + 5ms settle delay in SetCircuit()
- [x] Added decodeStatus() function in cs5463.js
- [x] 30-day reading retention / auto-pruning in database.js
- [x] Pruned database from 5.4GB/47M rows to 149MB/1.4M rows
- [x] Fixed voltageLines label in driver.js (0:"L3-L1" → 0:"L1-L3")
- [x] Created debug.html with realtime readings, diagnostics, system info
- [x] Added GET /debuglog endpoint (safe log tail reader)
- [x] Added POST /calibrate/setprobe endpoint
- [x] Added ReloadConfig() export to driver.js
- [x] Added invalidateCache() export to database.js
- [x] Built calibration sweep UI in debug.html
- [x] Added SourceType=3 (load, CT inverted) to reader.js — negates P/Q before load-only clamp
- [x] New `configure.html` — replaced old jQuery/Handlebars page with vanilla JS
  - Live Readings panel with PF diagnosis, total power, calibration checkboxes
  - Circuit Configuration panel with inline editing, correct dropdowns (VCh, SourceType=0-3, Breaker 6-200A)
  - Calibration Sweep panel with negative-P / SourceType=3 auto-detection
  - System Settings panel with all config keys + CT Sensor Definitions
  - Import/Export panel with TOML export, JSON export, inline TOML parser, file/text import
  - Server Log panel with configurable line count
- [x] Fixed breaker dropdown bugs from old configure.html (25A had value=20, 63A showed "60 Amp")
- [x] Fixed GET /log crash (ERR_HTTP_HEADERS_SENT) � replaced res.sendFile with safe fs.readFile pattern
- [x] Moved SourceType clamp from reader.js to driver.js; added P_Raw, I_Raw, Q_Raw columns to Readings table so raw and clamped values are stored side by side
