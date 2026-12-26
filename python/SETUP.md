# PiPowerMeter Python Backend — Setup Guide

This guide covers deploying the Python/FastAPI backend on a Raspberry Pi,
including TimescaleDB setup on a remote server, automated installation,
and switchover from the legacy Node.js backend.

---

## Prerequisites

### Raspberry Pi
- Raspberry Pi (any model with SPI), Raspberry Pi OS Bullseye or newer
- Python 3.11+: `python3 --version`
- SPI interface enabled (setup script handles this)
- Git: `sudo apt-get install -y git`
- Repo cloned to `/home/pi/app`

### Remote server (TimescaleDB)
- Linux server with Docker, or PostgreSQL 14+ with TimescaleDB extension
- Port 5432 reachable from the Pi

### Networking
- Pi and TimescaleDB server on the same LAN (or VPN)
- MQTT broker optional — meter works without it

---

## 1. Prepare config.json

```bash
cd /home/pi/app
nano python/config.json
```

Key fields to update:

```json
{
  "timescaledb": {
    "dsn": "postgresql://powermeter:CHANGE_ME@YOUR_SERVER_IP:5432/powermeter"
  },
  "mqtt": { "server": "YOUR_MQTT_BROKER_IP" },
  "voltage_scale": 354,
  "price_per_kwh": 0.10,
  "region": "nb-NO"
}
```

Leave circuits as-is — configure them via configure.html once the backend starts.

---

## 2. TimescaleDB Setup (Remote Server)

### Option A — Docker (recommended)

```bash
docker run -d \
  --name timescaledb \
  --restart unless-stopped \
  -p 5432:5432 \
  -e POSTGRES_PASSWORD=adminpassword \
  -v timescaledb_data:/var/lib/postgresql/data \
  timescale/timescaledb:latest-pg16
```

```bash
docker exec -it timescaledb psql -U postgres
```

```sql
CREATE DATABASE powermeter;
CREATE USER powermeter WITH PASSWORD 'CHANGE_ME';
GRANT ALL PRIVILEGES ON DATABASE powermeter TO powermeter;
\c powermeter
CREATE EXTENSION IF NOT EXISTS timescaledb;
GRANT ALL ON SCHEMA public TO powermeter;
\q
```

### Option B — Native PostgreSQL + TimescaleDB

Follow the official TimescaleDB install guide for your OS, then run the same SQL above.

### Allow remote connections

`postgresql.conf`:
```
listen_addresses = '*'
```

`pg_hba.conf` (add for Pi subnet):
```
host    powermeter    powermeter    192.168.2.0/24    scram-sha-256
```

```bash
sudo systemctl restart postgresql
# Docker: docker restart timescaledb
```

Test from Pi:
```bash
psql "postgresql://powermeter:CHANGE_ME@YOUR_SERVER_IP:5432/powermeter" -c "SELECT version();"
```

The backend creates the `readings` hypertable automatically on first start.

---

## 3. Automated Setup (Recommended)

```bash
cd /home/pi/app
git checkout python-rewrite
cd python
chmod +x setup.sh
./setup.sh
```

The script will:
1. Check Python 3.11+
2. Verify config.json DSN has been edited
3. Install system packages (python3-dev, libpq-dev)
4. Enable SPI in /boot/config.txt if needed
5. Create /home/pi/.venv and install pip dependencies
   *(may take 5-10 min — pydantic-core/asyncpg compile from source on ARM;
   piwheels.org pre-built wheels used where available)*
6. Smoke test on port 3002 with POWERMETER_MOCK=1
7. Install and enable `powermeter-python.service`
8. Optionally start Python backend on port 3001 for parallel testing

---

## 4. Manual Setup

### 4.1 Enable SPI

```bash
sudo raspi-config nonint do_spi 0
# or add dtparam=spi=on to /boot/config.txt
sudo reboot
```

Verify:
```bash
ls /dev/spidev*
# Expected: /dev/spidev0.0  /dev/spidev0.1
```

### 4.2 System packages

```bash
sudo apt-get update
sudo apt-get install -y python3-dev python3-venv python3-pip libpq-dev git
```

### 4.3 Virtual environment

```bash
python3 -m venv /home/pi/.venv
source /home/pi/.venv/bin/activate
cd /home/pi/app/python
pip install --extra-index-url https://www.piwheels.org/simple --prefer-binary \
    -r requirements.txt
```

> Compilation (pydantic-core Rust, asyncpg C) takes 5-10 min on Pi ARM.
> piwheels provides pre-built wheels for many packages.

If RPi.GPIO/spidev fail to build:
```bash
sudo apt-get install -y python3-rpi.gpio python3-spidev
```

### 4.4 Test with mock hardware

```bash
cd /home/pi/app/python
POWERMETER_MOCK=1 /home/pi/.venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 3002
```

- http://PI_IP:3002/instant — synthetic readings
- http://PI_IP:3002/ — configure.html

### 4.5 Install systemd service

```bash
sudo cp /home/pi/app/python/systemd/powermeter-python.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable powermeter-python.service
```

---

## 5. Migrate Config from Node.js

```bash
# 1. Export config from http://PI_IP:3000/ → Configure → Export Config
# 2. Run migration:
cd /home/pi/app/python
python3 migrate_config.py /path/to/exported_config.json config.json
```

Review `config.json` after migration — check circuit names, probe types, breaker values.

---

## 6. Parallel Testing

```bash
# Python on port 3001, Node.js stays on 3000
cd /home/pi/app/python
POWERMETER_MOCK=0 /home/pi/.venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 3001
```

Compare:
```bash
curl http://localhost:3000/instant | python3 -m json.tool
curl http://localhost:3001/instant | python3 -m json.tool
```

---

## 7. Switchover

```bash
sudo systemctl stop powermeter
sudo systemctl disable powermeter
sudo systemctl start powermeter-python
sudo systemctl status powermeter-python
```

For the Svelte frontend:
```bash
echo 'PUBLIC_API_URL=http://PI_IP:3000' > .env
npm run build
```

---

## 8. Verification

Note: configure.html uses the Python snake_case JSON API directly. It has been
transformed from the Node.js version and is **not** compatible with the old backend.

```bash
curl http://PI_IP:3000/instant
curl http://PI_IP:3000/state
curl http://PI_IP:3000/config

# Check TSDB is receiving data (after 30+ seconds)
psql "postgresql://powermeter:CHANGE_ME@SERVER:5432/powermeter" \
  -c "SELECT count(*), max(time) FROM readings;"

tail -f /home/pi/powermeter.log
sudo systemctl status powermeter-python
```

---

## 9. Troubleshooting

### Backend won't start
```bash
journalctl -u powermeter-python -n 50
POWERMETER_MOCK=1 /home/pi/.venv/bin/uvicorn app.main:app --port 3002
```

### /dev/spidev0.0 missing
```bash
grep spi /boot/config.txt   # add dtparam=spi=on if missing, then reboot
```

### TimescaleDB connection refused or unavailable

The backend starts without TSDB and queues readings in memory:
- Ring buffer holds 50k entries (~70 min at 1 reading/sec per enabled circuit)
- `flush_loop` retries connection every 30 seconds
- `/power` and `/cumulative` return HTTP 503 until TSDB connects
- `/instant` and `/state` always work from in-memory state

Check log for progress:
```bash
grep -E 'TimescaleDB|readings queued|flush' /home/pi/powermeter.log | tail -20
```

Network check:
```bash
nc -zv YOUR_SERVER_IP 5432
sudo ufw allow from 192.168.2.0/24 to any port 5432
```

### Wrong readings (zero or negative power)
- Check `voltage_scale` in config.json
- Check `source_type` per probe: 0=bidirectional, 1=clamp+, 2=clamp-
- Check GPIO/mux wiring

### Readings not flushing
```bash
grep "readings queued" /home/pi/powermeter.log | tail -5
```
If TSDB unreachable >70 min, the ring buffer (50k entries) drops oldest readings.

---

## 10. Updating

```bash
# Via API:
curl -X POST http://PI_IP:3000/update

# Manually:
cd /home/pi/app && git pull
cd python && pip install -r requirements.txt
sudo systemctl restart powermeter-python
```

---

## Directory Reference

```
/home/pi/app/python/
  app/
    main.py             FastAPI entry point
    config.py           Config models + load/save
    driver.py           Polling loop + ring buffer
    timescaledb.py      TSDB pool + queries
    models.py           Pydantic API response models
    hardware/
      cs5463.py         CS5463 SPI driver
      mock.py           Synthetic readings for dev
    routes/
      readings.py       /instant /power /state /cumulative /count
      configure.py      /config /probeDef /enabled /deleteCircuit ...
      system.py         /log /restart /update
  config.json           All configuration (edit this)
  requirements.txt      Python dependencies
  setup.sh              Automated installer (use --prefer-binary + piwheels)
  SETUP.md              This file
  systemd/
    powermeter-python.service

/home/pi/powermeter.log   Runtime log
/home/pi/.venv/           Python virtual environment
```
