from __future__ import annotations

"""
Mock hardware driver — returns synthetic readings for dev/test off-Pi.
Activated with POWERMETER_MOCK=1 environment variable.
Implements the same interface as CS5463.
"""

import math
import time
import logging
from datetime import datetime
from typing import Optional

from .cs5463 import ProbeResult

log = logging.getLogger(__name__)

_t0 = time.monotonic()


class MockHW:
    def __init__(self) -> None:
        self._circuit_index: int = 0
        log.info("MockHW active — synthetic 230V / 4.5A / 0.98 PF readings")

    def open(self, **kwargs) -> None:
        pass

    def close(self) -> None:
        pass

    def set_config(self, sample_time: int, voltage_scale: float) -> None:
        pass

    def set_circuit(self, board: int, current_ch: int, voltage_ch: int) -> None:
        self._circuit_index = current_ch

    def read_power(self, i_factor: float, v_factor: float) -> Optional[ProbeResult]:
        t = time.monotonic() - _t0
        # Vary slightly by circuit to make readings distinguishable
        offset = self._circuit_index * 0.3
        v_rms  = 230.0 + 2.0 * math.sin(t * 0.1 + offset)
        i_rms  = 4.5   + 0.2 * math.sin(t * 0.07 + offset)
        pf     = 0.98
        p_ave  = v_rms * i_rms * pf
        q_ave  = v_rms * i_rms * math.sqrt(max(0, 1 - pf**2))
        return ProbeResult(
            i_rms=round(i_rms, 4),
            v_rms=round(v_rms, 2),
            p_ave=round(p_ave, 2),
            q_ave=round(q_ave, 2),
            pf=pf,
            freq=50.0,
            calculated_frequency=50.0,
            i_peak=round(i_rms * math.sqrt(2), 4),
            ts=datetime.now(),
        )
