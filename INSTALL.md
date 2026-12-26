# PiPowerMeter — Installation Guide

From zero to a running power meter. Follow these steps in order.

---

## What You Need

### Hardware
- Raspberry Pi (any model with SPI headers)
- PiPowerMeter board connected to the Pi
- Current transformers (SCT-006, SCT-013, etc.) clamped to your circuits
- A voltage reference transformer connected to the board

### Network
- Pi connected to your LAN (Ethernet recommended)
- A server on the same network to run TimescaleDB (can be a NAS, desktop PC, or VM)
- SSH access to the Pi from your workstation

### Software (on the Pi)
- Raspberry Pi OS Bullseye or newer
- Python 3.11 or newer (`python3 --version`)
- Git (`sudo apt-get install -y git`)

---

## Step 1 — Set Up TimescaleDB (Remote Server)

TimescaleDB stores all your power readings. Set it up on a server that runs 24/7.

### Install with Docker (easiest)

Run this on your server (not the Pi):

```bash
docker run -d \
  --name timescaledb \
  --restart unless-stopped \
  -p 5432:5432 \
  -e POSTGRES_PASSWORD=admin \
  -v timescaledb_data:/var/lib/postgresql/data \
  timescale/timescaledb:latest-pg16
```

### Create the database and user

```bash
docker exec -it timescaledb psql -U postgres
```

Run these SQL commands:

```sql
CREATE DATABASE powermeter;
CREATE USER powermeter WITH PASSWORD 'choose-a-strong-password';
GRANT ALL PRIVILEGES ON DATABASE powermeter TO powermeter;
\c powermeter
CREATE EXTENSION IF NOT EXISTS timescaledb;
GRANT ALL ON SCHEMA public TO powermeter;
\q
```

### Allow the Pi to connect

Edit `pg_hba.conf` inside the container:

```bash
docker exec -it timescaledb bash
echo "host powermeter powermeter 0.0.0.0/0 scram-sha-256" >> /var/lib/postgresql/data/pg_hba.conf
echo "listen_addresses = '*'" >> /var/lib/postgresql/data/postgresql.conf
exit
docker restart timescaledb
```

### Test the connection from the Pi

```bash
psql "postgresql://powermeter:choose-a-strong-password@SERVER_IP:5432/powermeter" -c "SELECT version();"
```

If `psql` is not installed on the Pi: `sudo apt-get install -y postgresql-client`

---

## Step 2 — Clone the Repository on the Pi

SSH into the Pi and clone the repo:

```bash
ssh pi@powerpi
git clone https://github.com/YOUR_USERNAME/app.git /home/pi/app
cd /home/pi/app
git checkout python-rewrite
```

> If the repo is private, use a personal access token or set up SSH keys for GitHub first.

---

## Step 3 — Edit config.json

```bash
cd /home/pi/app/python
nano config.json
```

The minimum you must change:

```json
{
  "timescaledb": {
    "dsn": "postgresql://powermeter:choose-a-strong-password@SERVER_IP:5432/powermeter"
  },
  "voltage_scale": 354
}
```

| Setting         | What it means                                                    |
|-----------------|------------------------------------------------------------------|
| `dsn`           | Connection string to TimescaleDB — fill in your server IP and password |
| `voltage_scale` | Calibration for your voltage transformer. 354 is a common default |
| `price_per_kwh` | Your electricity price (optional, used for cost display)         |
| `region`        | Locale for number formatting, e.g. `nb-NO` or `en-US`           |

Leave `circuits` as-is for now — you will add them via the web UI after the backend starts.

---

## Step 4 — Run the Setup Script

```bash
cd /home/pi/app/python
chmod +x setup.sh
./setup.sh
```

The script will:
- Check Python version (3.11+ required)
- Verify your DSN has been edited
- Install required system packages
- Enable SPI on the Pi
- Create a Python virtual environment at `/home/pi/.venv`
- Install all Python dependencies
- Run a smoke test with mock hardware to verify the stack works
- Install and enable the `powermeter-python` systemd service

The script will prompt you before making system changes.

> **Note:** The `pip install` step may take **5–10 minutes** on the Raspberry Pi.
> Some packages (pydantic-core, asyncpg) compile from source. The script uses
> [piwheels.org](https://www.piwheels.org) pre-built ARM wheels where available
> to speed this up. You will see compilation output — this is normal.

---

## Step 5 — Start the Service

```bash
sudo systemctl start powermeter-python
sudo systemctl status powermeter-python
```

Check the log:

```bash
tail -f /home/pi/powermeter.log
```

You should see lines like:
```
INFO: Started polling loop
INFO: Flushing 12 readings to TimescaleDB
```

---

## Step 6 — Configure Your Circuits

Open a browser and go to:

```
http://powerpi:3000/
```

You will land on `configure.html`. Here you can:

1. **Add circuits** — name, breaker size, which board/channel each probe is on
2. **Set probe type** — select the SCT model that matches your current transformers
3. **Set source type** — `Bidirectional`, `Positive clamp`, or `Negative clamp`
4. **Enable circuits** — toggle on when configured
5. **Calibrate** — run the calibration wizard to set voltage channel per probe

Do this for every circuit you want to monitor.

---

## Step 7 — Verify Readings

```bash
# Live readings from all enabled circuits
curl http://powerpi:3000/instant | python3 -m json.tool

# System state (uptime, frequency, 24h energy)
curl http://powerpi:3000/state | python3 -m json.tool

# Check TimescaleDB is receiving data (after 30+ seconds)
psql "postgresql://powermeter:choose-a-strong-password@SERVER_IP:5432/powermeter" \
  -c "SELECT count(*), min(time), max(time) FROM readings;"
```

---

## Step 8 — (Optional) Migrate Config from Old Node.js Backend

If you have an existing Node.js PiPowerMeter install:

1. Open `http://powerpi:3000/` on the **old** backend
2. Go to **Configure → Export Config** and save the JSON file
3. Copy the file to the Pi, then run:

```bash
cd /home/pi/app/python
python3 migrate_config.py /path/to/exported_config.json config.json
```

4. Restart the service:

```bash
sudo systemctl restart powermeter-python
```

---

## Troubleshooting

### Service won't start

```bash
journalctl -u powermeter-python -n 50

# Test manually with mock hardware (no SPI needed):
cd /home/pi/app/python
POWERMETER_MOCK=1 /home/pi/.venv/bin/uvicorn app.main:app --port 3002
# then visit http://powerpi:3002/instant
```

### SPI device not found

```bash
ls /dev/spidev*
# If nothing shows up:
sudo raspi-config nonint do_spi 0
sudo reboot
```

### Cannot connect to TimescaleDB

The backend starts and serves readings even if TimescaleDB is unreachable.
Readings queue in memory (up to ~70 minutes at 1 reading/sec) and flush when
connectivity recovers. Check `GET /log` or `tail /home/pi/powermeter.log` for
`readings queued` messages. `/power` and `/cumulative` return HTTP 503 until connected.

```bash
# Test from the Pi:
nc -zv SERVER_IP 5432

# If refused, check the firewall on your server:
sudo ufw allow 5432/tcp
# or for specific subnet only:
sudo ufw allow from 192.168.2.0/24 to any port 5432
```

### Readings are zero or look wrong

- Check `voltage_scale` in config.json
- Check `source_type` for each probe in configure.html
  - `0` — bidirectional (can go positive or negative)
  - `1` — clamp to positive only (most loads)
  - `2` — clamp to negative only (e.g. solar export)
- Verify the current transformer is clamped correctly (direction matters)

---

## Quick Reference

| URL | Description |
|-----|-------------|
| `http://powerpi:3000/` | Configuration UI |
| `http://powerpi:3000/instant` | Live readings (JSON) |
| `http://powerpi:3000/state` | System state (JSON) |
| `http://powerpi:3000/log` | Backend log |

| Command | Description |
|---------|-------------|
| `sudo systemctl status powermeter-python` | Service status |
| `sudo systemctl restart powermeter-python` | Restart backend |
| `tail -f /home/pi/powermeter.log` | Live log |
| `curl -X POST http://powerpi:3000/update` | Pull latest code and restart |

