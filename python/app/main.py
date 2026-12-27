from __future__ import annotations

"""main.py -- FastAPI application entry point."""

import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path

import asyncio
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from .config import load_config
from .driver import DriverState, ReadingBuffer, polling_loop, flush_loop, flush_pending
from . import timescaledb as tsdb

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
log = logging.getLogger(__name__)

_PUBLIC_DIR = Path(__file__).parent.parent.parent / "public"
_CONFIG_PATH = Path(__file__).parent.parent / "config.json"


@asynccontextmanager
async def lifespan(app: FastAPI):
    cfg = load_config(_CONFIG_PATH)
    log.info("Config loaded: %d circuits, port %d", len(cfg.circuits), cfg.port)

    try:
        pool = await tsdb.init_pool(cfg.timescaledb.dsn)
    except Exception as exc:
        log.warning("TimescaleDB unavailable at startup: %s -- readings will queue in memory", exc)
        pool = None

    buf = ReadingBuffer(maxlen=cfg.buffer_maxlen)

    use_mock = os.getenv("POWERMETER_MOCK", "0") == "1"
    if use_mock:
        from .hardware.mock import MockHW
        hw = MockHW()
    else:
        from .hardware.cs5463 import CS5463
        hw = CS5463()
    hw.open()

    state = DriverState(cfg)

    app.state.cfg = cfg
    app.state.tsdb_pool = pool
    app.state.buf = buf
    app.state.driver_state = state
    app.state.hw = hw

    tasks = [
        asyncio.create_task(polling_loop(state, hw, buf, cfg)),
        asyncio.create_task(flush_loop(buf, app.state, cfg.timescaledb.dsn)),
    ]

    log.info("PiPowerMeter Python backend started")
    yield

    log.info("Shutting down...")
    state.running = False
    for t in tasks:
        t.cancel()
    try:
        await asyncio.gather(*tasks, return_exceptions=True)
    except Exception:
        pass
    hw.close()
    pool = app.state.tsdb_pool
    if pool is not None:
        try:
            await asyncio.wait({asyncio.ensure_future(flush_pending(buf, pool))}, timeout=20)
        finally:
            pool.terminate()
    log.info("Shutdown complete")


app = FastAPI(title="PiPowerMeter", version="2.0.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

from .routes import readings, configure, system  # noqa: E402
app.include_router(readings.router)
app.include_router(configure.router)
app.include_router(system.router)

# Serve existing public/ files (configure.html, usage.html, etc.) at root
if _PUBLIC_DIR.exists():
    app.mount("/", StaticFiles(directory=str(_PUBLIC_DIR), html=True), name="static")
