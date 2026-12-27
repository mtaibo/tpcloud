"""The server itself, which needs no agent: its supervisor measures it when asked, over the control
socket (cli/src/control.rs), and this service's user may ask for nothing else."""

import asyncio
import json
import os
import time
from pathlib import Path

from .report import Report

SOCKET = Path(os.getenv("TPCLOUD_STATE_DIR", "/var/lib/tpcloud")) / "run/control.sock"
CACHE = 1.5
_last: tuple[float, dict | None] = (0, None)
_lock = asyncio.Lock()


async def _ask() -> dict | None:
    reader, writer = await asyncio.open_unix_connection(str(SOCKET), limit=256 * 1024)
    try:
        writer.write(b'{"op":"machine"}\n')
        await writer.drain()
        answer = json.loads(await reader.readline())
    finally:
        writer.close()
    if "error" in answer:
        return None
    return Report.model_validate(answer).model_dump()


async def report() -> dict | None:
    """Its report now, or None where no supervisor answers (Docker)."""
    global _last
    async with _lock:
        if time.monotonic() - _last[0] < CACHE:
            return _last[1]
        try:
            found = await asyncio.wait_for(_ask(), 6)
        except (OSError, ValueError, asyncio.TimeoutError):
            found = None
        _last = (time.monotonic(), found)
        return found
