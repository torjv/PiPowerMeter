from __future__ import annotations

"""
CS5463 SPI driver — Python port of cs5463.js.
Uses kernel spidev + RPi.GPIO for register access.
Phase 1: basic power readings only (no ISR waveform capture).
Phase 2 waveform capture is in hardware/cs5463_ext/.
"""

import math
import sys
import time
import logging
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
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

# Guard import of C extension for ISR waveform capture
_EXT_DIR = Path(__file__).parent / "cs5463_ext"
if str(_EXT_DIR) not in sys.path:
    sys.path.insert(0, str(_EXT_DIR))
try:
    import cs5463_isr as _isr
    _ISR_AVAILABLE = True
except ImportError:
    _ISR_AVAILABLE = False
    log.info("cs5463_isr extension not built — waveform capture unavailable")


# ---------------------------------------------------------------------------
# CS5463 register command bytes (from cs5463.js)
# ---------------------------------------------------------------------------
_CMD_RESET          = 0x80
_CMD_START_CONV     = 0xE8   # start continuous conversions
_CMD_HALT           = 0xA0   # halt conversions
_CMD_SYNC0          = 0xFE
_CMD_SYNC1          = 0xFF
_REG_STATUS_WRITE   = 0x1E   # write Status (addr 15): _write_reg24 adds 0x40 → 0x5E
_REG_CONFIG         = 0x40   # write config register
_REG_CYCLE_COUNT    = 0x0A | 0x40  # write cycle count
_REG_STATUS_READ    = 0x1E
_REG_I_RMS          = 0x16
_REG_V_RMS          = 0x18
_REG_P_AVE          = 0x14   # RealPower (reg 10): 10<<1=0x14
_REG_Q_AVE          = 0x28   # AveReactivePower (reg 20): 20<<1=0x28
_REG_S              = 0x32   # ApparentPower (reg 25): 25<<1=0x32
_REG_EPSILON        = 0x1A   # Epsilon/frequency (reg 13): 13<<1=0x1A
_REG_I_PEAK         = 0x2C   # PeakCurrent (reg 22): 22<<1=0x2C
_REG_FREQ           = 0x1A   # alias for epsilon register


# ---------------------------------------------------------------------------
# GPIO pin assignments — BCM numbering (GPIO.BCM mode)
# Derived from cs5463.js OutputPins (WiringPi physical/header numbers)
# converted to BCM via standard Pi header map:
#   physical 11→BCM17  12→BCM18  13→BCM27  15→BCM22  (channel0-3)
#   physical 16→BCM23  8→BCM14   5→BCM3            (board0-2)
#   physical  7→BCM4   10→BCM15                    (voltage0-1)
# ---------------------------------------------------------------------------
_MUX_PINS = [17, 18, 27, 22, 23, 14, 3]  # channel0-3 (bits 0-3), board0-2 (bits 4-6)

# Voltage channel select pins (V2.5 board: 2-bit select)
_VCHAN_PINS = [4, 15]  # VS-A / voltage0 (bit0), VS-B / voltage1 (bit1)

# Mux disable pin (physical 3, SDA1 with a pull-up): HIGH = all inputs off.
# Must be driven LOW or every circuit reads about 0 V.
_MUX_DISABLE_PIN = 2

# CS5463 hardware reset pin (active-low, 10kΩ pullup to 3.3V on V2.5 board)
_RESET_PIN = 25  # BCM25 → X1.GPIO25 → IC3.RESET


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


@dataclass
class WaveformResult:
    """Raw instantaneous samples from ISR capture.

    i_raw / v_raw: signed 24-bit integers from CS5463 InstCurrent / InstVoltage
    ts_ns: monotonic nanosecond timestamps for each sample
    i_factor / v_factor: scale factors from the probe config
    sample_rate_hz: estimated sample rate derived from timestamps
    """
    i_raw: list
    v_raw: list
    ts_ns: list
    i_factor: float
    v_factor: float
    sample_rate_hz: float = 0.0
    n_samples: int = 0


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
        self._spi.bits_per_word = 8
        self._spi.lsbfirst = False
        GPIO.setmode(GPIO.BCM)
        GPIO.setwarnings(False)  # suppress "channel already in use" on restart
        for pin in _MUX_PINS + _VCHAN_PINS:
            GPIO.setup(pin, GPIO.OUT, initial=GPIO.LOW)
        GPIO.setup(_MUX_DISABLE_PIN, GPIO.OUT, initial=GPIO.LOW)
        # Hardware reset pulse: drive RESET LOW then HIGH (matches cs5463.js DigitalPulse)
        GPIO.setup(_RESET_PIN, GPIO.OUT, initial=GPIO.HIGH)
        GPIO.output(_RESET_PIN, GPIO.LOW)
        time.sleep(0.1)   # 100 ms asserted (matches JS)
        GPIO.output(_RESET_PIN, GPIO.HIGH)
        time.sleep(0.5)   # 500 ms recovery before SPI (matches JS)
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
        GPIO.output(_MUX_DISABLE_PIN, GPIO.HIGH)  # off while switching (matches cs5463.js)
        for bit, pin in enumerate(_MUX_PINS):
            GPIO.output(pin, GPIO.HIGH if (mux_addr >> bit) & 1 else GPIO.LOW)
        for bit, pin in enumerate(_VCHAN_PINS):
            GPIO.output(pin, GPIO.HIGH if (voltage_ch >> bit) & 1 else GPIO.LOW)
        GPIO.output(_MUX_DISABLE_PIN, GPIO.LOW)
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
            # Clear DRDY in Status register (full 4-byte write, bit 23 = DRDY)
            self._write_reg24(_REG_STATUS_WRITE, 0x800000)
            self._send_cmd(_CMD_START_CONV)

            # Wait for conversion complete (DRDY bit in status register)
            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline:
                status = self._read_reg24(_REG_STATUS_READ)
                if status & 0x800000:  # DRDY is bit7 of MSB byte → bit23 of 24-bit value (matches C++ VerifyCycleCompleted: rx[1]&0x80)
                    break
                time.sleep(0.001)
            else:
                log.warning("CS5463 conversion timeout (last status=0x%06X)", status)
                return None

            self._send_cmd(_CMD_HALT)

            i_raw  = self._read_reg24(_REG_I_RMS)
            v_raw  = self._read_reg24(_REG_V_RMS)
            p_raw  = self._read_reg24_signed(_REG_P_AVE)
            q_raw  = self._read_reg24_signed(_REG_Q_AVE)
            eps    = self._read_reg24(_REG_EPSILON)
            i_peak = self._read_reg24_signed(_REG_I_PEAK)
            log.debug("raw: i=0x%06X v=0x%06X p=0x%06X eps=0x%06X status=0x%06X",
                      i_raw, v_raw, p_raw, eps, status)

            i_rms = (i_raw / 0xFFFFFF) * i_factor
            v_rms = (v_raw / 0xFFFFFF) * v_factor
            p_ave = (p_raw / 0x7FFFFF) * i_factor * v_factor
            q_ave = (q_raw / 0x7FFFFF) * i_factor * v_factor

            freq = (eps / 0x800000) * 4000 if eps else 50.0
            pf   = (p_ave / (i_rms * v_rms)) if (i_rms * v_rms) > 0.001 else 1.0
            pf   = max(-1.0, min(1.0, pf))
            log.debug("eps=0x%06X -> freq=%.4f Hz", eps, freq)

            return ProbeResult(
                i_rms=round(i_rms, 4),
                v_rms=round(v_rms, 2),
                p_ave=round(p_ave, 2),
                q_ave=round(q_ave, 2),
                pf=round(pf, 6),
                freq=round(freq, 3),
                calculated_frequency=round(freq, 3),
                i_peak=round(abs((i_peak / 0x7FFFFF) * i_factor), 4),
                ts=ts,
            )
        except AttributeError:
            return None  # SPI closed during read (shutdown race)
        except Exception as exc:
            log.error("CS5463 read_power error: %s", exc)
            return None

    # ------------------------------------------------------------------
    # ISR waveform capture (Phase 2 — requires cs5463_isr C extension)
    # ------------------------------------------------------------------

    def read_waveform(
        self,
        i_factor: float,
        v_factor: float,
        max_samples: int = 4000,
        timeout_ms: int = 3000,
        spi_dev: str = "/dev/spidev0.0",
        spi_speed: int = 2_000_000,
    ) -> Optional[WaveformResult]:
        """Capture one full conversion cycle of instantaneous I/V samples.

        Opens a second SPI file descriptor for exclusive ISR use (the main
        spidev handle is paused by the caller via DriverState._waveform_active).
        Returns WaveformResult or None on error/timeout.
        """
        if not _ISR_AVAILABLE:
            log.warning("cs5463_isr extension not available")
            return None
        try:
            _isr.init(spi_dev, spi_speed)
            try:
                i_raw, v_raw, ts_ns = _isr.read_waveform(max_samples, timeout_ms)
            finally:
                _isr.close()

            n = len(i_raw)
            if n < 2:
                log.warning("Waveform capture returned only %d samples", n)
                return None

            # Estimate sample rate from timestamps
            dt_s = (ts_ns[-1] - ts_ns[0]) / 1e9
            rate = (n - 1) / dt_s if dt_s > 0 else 0.0

            return WaveformResult(
                i_raw=i_raw,
                v_raw=v_raw,
                ts_ns=ts_ns,
                i_factor=i_factor,
                v_factor=v_factor,
                sample_rate_hz=round(rate, 1),
                n_samples=n,
            )
        except Exception as exc:
            log.error("read_waveform error: %s", exc)
            return None

    # ------------------------------------------------------------------
    # Low-level SPI helpers
    # ------------------------------------------------------------------

    def _send_cmd(self, cmd: int) -> None:
        self._spi.xfer2([cmd])

    def _read_reg24(self, reg: int) -> int:
        resp = self._spi.xfer2([reg, 0xFF, 0xFF, 0xFF])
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
        # SPI sync sequence as single 4-byte transaction (matches cs5463.js 'FFFFFFFE')
        self._spi.xfer2([0xFF, 0xFF, 0xFF, 0xFE])
        self._send_cmd(_CMD_RESET)
        # Wait for DRDY to confirm chip is alive after software reset (default status=0x800001)
        deadline = time.monotonic() + 5.0
        status = 0
        while time.monotonic() < deadline:
            status = self._read_reg24(_REG_STATUS_READ)
            if status & 0x800000:
                break
            time.sleep(0.01)
        else:
            log.warning("CS5463 did not assert DRDY after reset (status=0x%06X)", status)
        # Set cycle count to 4000 (matches cs5463.js default)
        self._write_reg24(_REG_CYCLE_COUNT, 4000)
        # Config register: K=1 (clock divider, default), no other bits needed
        self._write_reg24(_REG_CONFIG, 0x000001)
        # Mode register: IHPF=bit6, VHPF=bit5, AFC=bit0 (matches cs5463.js Mode="000061")
        # AFC auto-measures line frequency and updates the epsilon register each cycle.
        # Without AFC, epsilon stays at reset default 0x10000 → 31.25 Hz (fails frequency filter).
        self._write_reg24(0x24, 0x000061)
        # Pre-seed epsilon to 50 Hz so first conversion passes the frequency filter.
        # epsilon_raw = round(f_line / 4000 * 0x800000) = round(50/4000 * 8388608) = 0x019999
        # AFC will refine this to the actual line frequency after the first cycle.
        self._write_reg24(_REG_EPSILON, 0x019999)
        log.debug("CS5463 initialized (post-reset status=0x%06X)", status)
