#!/usr/bin/env bash
# =============================================================================
# setup.sh -- PiPowerMeter Python backend installer
# Run as the 'pi' user on the Raspberry Pi:
#   cd /home/pi/app/python && bash setup.sh
# =============================================================================
set -euo pipefail

VENV="/home/pi/.venv"
APP_DIR="$(cd "$(dirname "$0")" && pwd)"   # .../app/python
SERVICE_NAME="powermeter"
SERVICE_FILE="$APP_DIR/systemd/powermeter.service"
INSTALLED_SERVICE="/etc/systemd/system/$SERVICE_NAME.service"
OLD_SERVICE="node-server"

# Colours
RED='\033[0;31m'; GREEN='\033[0;32m'; YELLOW='\033[1;33m'; CYAN='\033[0;36m'; NC='\033[0m'
info()    { echo -e "${CYAN}[INFO]${NC}  $*"; }
ok()      { echo -e "${GREEN}[ OK ]${NC}  $*"; }
warn()    { echo -e "${YELLOW}[WARN]${NC}  $*"; }
error()   { echo -e "${RED}[ERR ]${NC}  $*"; exit 1; }

# =============================================================================
# 1. Pre-flight checks
# =============================================================================
info "=== PiPowerMeter Python backend setup ==="
info "App directory: $APP_DIR"

# Must run as pi (not root)
[[ "$(whoami)" != "root" ]] || error "Run as 'pi', not root. Use sudo only where prompted."

# Python 3.11+
if ! command -v python3 &>/dev/null; then
    error "python3 not found. Install with: sudo apt install python3"
fi
PY_VER=$(python3 -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')")
PY_MAJOR=$(echo "$PY_VER" | cut -d. -f1)
PY_MINOR=$(echo "$PY_VER" | cut -d. -f2)
if [[ "$PY_MAJOR" -lt 3 ]] || { [[ "$PY_MAJOR" -eq 3 ]] && [[ "$PY_MINOR" -lt 11 ]]; }; then
    warn "Python $PY_VER detected. Python 3.11+ is recommended."
    warn "Install with: sudo apt install python3.11 python3.11-venv"
    read -rp "Continue anyway? [y/N] " yn; [[ "$yn" == [yY] ]] || exit 1
fi
ok "Python $PY_VER"

# config.json exists and has been edited
CONFIG="$APP_DIR/config.json"
if [[ ! -f "$CONFIG" ]]; then
    error "config.json not found at $CONFIG. Copy and edit the template first."
fi
if python3 -c "
import json, sys
cfg = json.load(open('$CONFIG'))
dsn = cfg.get('timescaledb', {}).get('dsn', '')
if 'user:pass@homeserver' in dsn:
    sys.exit(1)
" 2>/dev/null; then
    ok "config.json present"
else
    warn "config.json still has the placeholder TimescaleDB DSN."
    warn "Edit $CONFIG and set timescaledb.dsn before proceeding."
    echo ""
    echo "  Example DSN:  postgresql://pi:secret@192.168.2.10:5432/powermeter"
    echo ""
    read -rp "Continue anyway (TimescaleDB writes will fail until fixed)? [y/N] " yn
    [[ "$yn" == [yY] ]] || exit 1
fi

# =============================================================================
# 2. System packages
# =============================================================================
info "Installing system packages..."
sudo apt-get update -qq
sudo apt-get install -y -qq \
    python3-venv python3-dev \
    python3-spidev python3-rpi.gpio \
    build-essential git
ok "System packages installed"

# =============================================================================
# 3. Enable SPI interface
# =============================================================================
info "Enabling SPI interface..."
if ! ls /dev/spidev* &>/dev/null; then
    sudo raspi-config nonint do_spi 0
    ok "SPI enabled (reboot may be required)"
else
    ok "SPI already enabled"
fi

# =============================================================================
# 4. Python virtual environment
# =============================================================================
info "Setting up virtualenv at $VENV ..."
python3 -m venv --system-site-packages "$VENV"
ok "Virtualenv created"

info "Installing Python dependencies (may take 5-10 min on Pi — some packages compile from source)..."
"$VENV/bin/pip" install --upgrade pip
"$VENV/bin/pip" install --prefer-binary --extra-index-url https://www.piwheels.org/simple -r "$APP_DIR/requirements.txt"
ok "Python packages installed"

# Verify key imports
"$VENV/bin/python3" -c "import fastapi, asyncpg, pydantic" || \
    error "Core packages failed to import. Check requirements.txt."
ok "Core imports verified"

# =============================================================================
# 5. Smoke test (mock mode, port 3002)
# =============================================================================
info "Running smoke test on port 3002 (mock mode, 5 seconds)..."
cd "$APP_DIR"
POWERMETER_MOCK=1 "$VENV/bin/uvicorn" app.main:app --host 127.0.0.1 --port 3002 \
    --log-level warning &
SERVER_PID=$!
sleep 3

STATUS=$(curl -s -o /dev/null -w "%{http_code}" http://127.0.0.1:3002/instant 2>/dev/null || echo "000")
kill $SERVER_PID 2>/dev/null; wait $SERVER_PID 2>/dev/null || true

if [[ "$STATUS" == "200" ]]; then
    ok "Smoke test passed (GET /instant -> HTTP 200)"
else
    warn "Smoke test: GET /instant returned HTTP $STATUS"
    warn "Check logs above. You can still proceed and debug manually."
fi

# =============================================================================
# 6. Install systemd service
# =============================================================================
info "Installing systemd service..."
sudo cp "$SERVICE_FILE" "$INSTALLED_SERVICE"
sudo sed -i "s|/home/pi/app/python|$APP_DIR|g" "$INSTALLED_SERVICE"
sudo sed -i "s|/home/pi/.venv|$VENV|g" "$INSTALLED_SERVICE"
sudo systemctl daemon-reload
ok "Service file installed at $INSTALLED_SERVICE"
sudo install -m 644 "$APP_DIR/systemd/powermeter.logrotate" /etc/logrotate.d/powermeter
ok "Log rotation installed"

# =============================================================================
# 7. Test on port 3001 alongside Node.js
# =============================================================================
echo ""
echo -e "${CYAN}=====================================================${NC}"
echo -e "${CYAN} Parallel test (optional but recommended)${NC}"
echo -e "${CYAN}=====================================================${NC}"
echo ""
echo "The Python backend can run on port 3001 while Node.js stays on 3000."
echo "This lets you verify readings match before switching over."
echo ""
read -rp "Start Python backend on port 3001 now for parallel testing? [y/N] " yn
if [[ "$yn" == [yY] ]]; then
    info "Starting Python backend on port 3001... (Ctrl-C to stop)"
    cd "$APP_DIR"
    exec "$VENV/bin/uvicorn" app.main:app --host 0.0.0.0 --port 3001 \
        --log-config /dev/null
fi

# =============================================================================
# 8. Switchover prompt
# =============================================================================
echo ""
echo -e "${CYAN}=====================================================${NC}"
echo -e "${CYAN} Switchover${NC}"
echo -e "${CYAN}=====================================================${NC}"
echo ""
echo "When ready to switch from Node.js to Python backend:"
echo ""
echo "  sudo systemctl stop $OLD_SERVICE"
echo "  sudo systemctl disable $OLD_SERVICE"
echo "  sudo systemctl enable --now $SERVICE_NAME"
echo ""
echo "To switch back if needed:"
echo "  sudo systemctl stop $SERVICE_NAME"
echo "  sudo systemctl start $OLD_SERVICE"
echo ""
echo -e "${GREEN}Setup complete.${NC}"
echo "See IMPLEMENTATION.md for the full deployment checklist."
