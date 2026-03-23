from __future__ import annotations

"""routes/system.py -- /log /debuglog /powermeter.db /restart /update"""

import asyncio
import logging
import os
import signal
import subprocess
from pathlib import Path

from fastapi import APIRouter, Query
from fastapi.responses import PlainTextResponse

log = logging.getLogger(__name__)
router = APIRouter()

_LOG_FILE = Path.home() / "powermeter.log"


@router.get("/log", response_class=PlainTextResponse)
async def get_log():
    if not _LOG_FILE.exists():
        return ""
    return _LOG_FILE.read_text(errors="replace")


@router.get("/debuglog", response_class=PlainTextResponse)
async def get_debuglog(lines: int = Query(200)):
    if not _LOG_FILE.exists():
        return ""
    all_lines = _LOG_FILE.read_text(errors="replace").splitlines()
    return "\n".join(all_lines[-lines:])


@router.post("/restart")
async def restart():
    log.info("Restart requested via API")
    # systemd will restart the process
    os.kill(os.getpid(), signal.SIGTERM)
    return {"ok": True}


@router.post("/update")
async def update():
    log.info("Update requested via API")
    try:
        result = subprocess.run(
            ["git", "pull"],
            capture_output=True, text=True, cwd=Path(__file__).parent.parent.parent
        )
        pull_out = result.stdout + result.stderr
        result2 = subprocess.run(
            ["pip", "install", "-r", "requirements.txt"],
            capture_output=True, text=True,
            cwd=Path(__file__).parent.parent.parent,
        )
        pip_out = result2.stdout + result2.stderr
        return {"git": pull_out.strip(), "pip": pip_out.strip()}
    except Exception as exc:
        return {"error": str(exc)}
