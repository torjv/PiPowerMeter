from __future__ import annotations

"""
CS5463 SPI driver — Python port of cs5463.js.
Uses kernel spidev + RPi.GPIO for register access.
Phase 1: basic power readings only (no ISR waveform capture).
Phase 2 waveform capture is in hardware/cs5463_ext/.
"""

import time
import logging
from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional

log = logging.getLogger(__name__)

# Guard import of hardware libs so the module loads on non-Pi dev machines
try:
    import spidev
    import RPi.GPIO as GPIO
    _HW_AVAILABLE = True
except ImportError:
    _HW_AVAILABLE = False
    log.warning("spidev / RPi.GPIO not available — CS5463 in stub mode")


# ---------------------------------------------------------------------------
# CS5463 register command bytes (from cs5463.js)
# ---------------------------------------------------------------------------
_CMD_RESET          = 0x80
_CMD_START_CONV     = 0xE8   # start continuous conversions
_CMD_HALT           = 0xA0   # halt conversions
_CMD_SYNC0          = 0xFE
_CMD_SYNC1          = 0xFF
_CMD_CLR_STATUS     = 0x5E
_REG_CONFIG         = 0x40   # write config register
_REG_CYCLE_COUNT    = 0x0A | 0x40  # write cycle count
_REG_STATUS_READ    = 0x1E
_REG_I_RMS          = 0x16
_REG_V_RMS          = 0x18
_REG_P_AVE          = 0x1A
_REG_Q_AVE          = 0x1E
_REG_S              = 0x20
_REG_EPSILON        = 0x24
_REG_I_PEAK         = 0x26
_REG_FREQ           = 0x22   # epsilon / frequency register


# ---------------------------------------------------------------------------
# GPIO pin assignments (WiringPi numbering, same as cs5463.js)
# ---------------------------------------------------------------------------
_MUX_PINS = [7, 8, 9, 10, 11, 30]  # A0-A5 for the CT mux

# Voltage channel select pins (V2.5 board: 2-bit select)
_VCHAN_PINS = [4, 5]  # VS-A (bit0), VS-B (bit1)


@dataclass
class ProbeResult:
    i_rms: float = 0.0
    v_rms: float = 0.0
    p_ave: float = 0.0
    q_ave: float = 0.0
    pf: float = 1.0
    freq: float = 50.0
    calculated_frequency: float = 50.0
    i_peak: float = 0.0
    ts: datetime = field(default_factory=datetime.now)


class CS5463:
    def __init__(self) -> None:
        self._spi: Optional["spidev.SpiDev"] = None
        self._sample_time: int = 1       # IC conversion cycles
        self._voltage_scale: float = 354.0

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def open(self, bus: int = 0, device: int = 0, speed: int = 2_000_000) -> None:
        if not _HW_AVAILABLE:
            raise RuntimeError("spidev not available on this platform")
        self._spi = spidev.SpiDev()
        self._spi.open(bus, device)
        self._spi.max_speed_hz = speed
        self._spi.mode = 0
        GPIO.setmode(GPIO.BCM)
        for pin in _MUX_PINS + _VCHAN_PINS:
            GPIO.setup(pin, GPIO.OUT, initial=GPIO.LOW)
        self._initialize()
        log.info("CS5463 opened on /dev/spidev%d.%d", bus, device)

    def close(self) -> None:
        if self._spi:
            self._send_cmd(_CMD_HALT)
            self._spi.close()
            self._spi = None
        if _HW_AVAILABLE:
            GPIO.cleanup()

    def set_config(self, sample_time: int, voltage_scale: float) -> None:
        self._sample_time = sample_time
        self._voltage_scale = voltage_scale

    # ------------------------------------------------------------------
    # Circuit / channel selection
    # ------------------------------------------------------------------

    def set_circuit(self, board: int, current_ch: int, voltage_ch: int) -> None:
        """Select mux channel (board + current input) and voltage input."""
        mux_addr = board * 16 + current_ch
        for bit, pin in enumerate(_MUX_PINS):
            GPIO.output(pin, GPIO.HIGH if (mux_addr >> bit) & 1 else GPIO.LOW)
        for bit, pin in enumerate(_VCHAN_PINS):
            GPIO.output(pin, GPIO.HIGH if (voltage_ch >> bit) & 1 else GPIO.LOW)
        # Brief settling time after mux switch
        time.sleep(0.005)

    # ------------------------------------------------------------------
    # Power reading
    # ------------------------------------------------------------------

    def read_power(self, i_factor: float, v_factor: float) -> Optional[ProbeResult]:
        if self._spi is None:
            return None
        ts = datetime.now()
        try:
            # Clear status, start a single conversion cycle
            self._send_cmd(_CMD_CLR_STATUS)
            self._send_cmd(_CMD_START_CONV)

            # Wait for conversion complete (DRDY bit in status register)
            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline:
                status = self._read_reg24(_REG_STATUS_READ)
                if status & 0x800000:  # DRDY
                    break
                time.sleep(0.001)
            else:
                log.warning("CS5463 conversion timeout")
                return None

            self._send_cmd(_CMD_HALT)

            i_raw  = self._read_reg24(_REG_I_RMS)
            v_raw  = self._read_reg24(_REG_V_RMS)
            p_raw  = self._read_reg24_signed(_REG_P_AVE)
            q_raw  = self._read_reg24_signed(_REG_Q_AVE)
            eps    = self._read_reg24(_REG_EPSILON)
            i_peak = self._read_reg24(_REG_I_PEAK)

            i_rms = (i_raw / 0xFFFFFF) * i_factor
            v_rms = (v_raw / 0xFFFFFF) * v_factor
            p_ave = (p_raw / 0x7FFFFF) * i_factor * v_factor
            q_ave = (q_raw / 0x7FFFFF) * i_factor * v_factor

            freq = (eps / 0x3FFFFF) * 4096 if eps else 50.0
            pf   = (p_ave / (i_rms * v_rms)) if (i_rms * v_rms) > 0.001 else 1.0
            pf   = max(-1.0, min(1.0, pf))

            return ProbeResult(
                i_rms=round(i_rms, 4),
                v_rms=round(v_rms, 2),
                p_ave=round(p_ave, 2),
                q_ave=round(q_ave, 2),
                pf=round(pf, 6),
                freq=round(freq, 2),
                calculated_frequency=round(freq, 2),
                i_peak=round((i_peak / 0xFFFFFF) * i_factor, 4),
                ts=ts,
            )
        except Exception as exc:
            log.error("CS5463 read_power error: %s", exc)
            return None

    # ------------------------------------------------------------------
    # Low-level SPI helpers
    # ------------------------------------------------------------------

    def _send_cmd(self, cmd: int) -> None:
        self._spi.xfer2([cmd])

    def _read_reg24(self, reg: int) -> int:
        resp = self._spi.xfer2([reg, 0, 0, 0])
        return (resp[1] << 16) | (resp[2] << 8) | resp[3]

    def _read_reg24_signed(self, reg: int) -> int:
        val = self._read_reg24(reg)
        if val >= 0x800000:
            val -= 0x1000000
        return val

    def _write_reg24(self, reg: int, value: int) -> None:
        self._spi.xfer2([
            reg | 0x40,
            (value >> 16) & 0xFF,
            (value >> 8)  & 0xFF,
            value         & 0xFF,
        ])

    def _initialize(self) -> None:
        # Hardware reset sequence from cs5463.js
        for _ in range(3):
            self._send_cmd(_CMD_SYNC1)
        self._send_cmd(_CMD_SYNC0)
        self._send_cmd(_CMD_RESET)
        time.sleep(0.02)
        # Set cycle count to 4000 (matches cs5463.js default)
        self._write_reg24(_REG_CYCLE_COUNT, 4000)
        # Config register: enable high-pass filter on I and V
        self._write_reg24(_REG_CONFIG, 0x000001)
        log.debug("CS5463 initialized")
