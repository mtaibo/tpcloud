"""Machines: whether each computer is on, how it's being used and how it's doing.

Two sides. `/agent/*` is where the machines report (the gateway lets it through with no session): each
brings its own token, which can only send that machine's reports. `/api/*` is the panel's and the
command's, for admins."""

import os
import time
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, ValidationError

from . import access_log, host
from .auth import admin, recent_admin
from .report import Bye, Report
from .state import EVERY, LIVE_EVERY, state_of
from .store import Machine, Machines

HOST_ID = "host"
MAX_BODY = 64 * 1024
MAX_MACHINES = 50
LIVE_FOR = 12

machines = Machines(Path(os.getenv("DATA_DIR", "/app/data")))
_live_until = 0.0


@asynccontextmanager
async def lifespan(_: FastAPI):
    yield
    machines.save_all()


access_log.install()
app = FastAPI(title="Machines", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


@app.middleware("http")
async def refuse_cross_site_writes(request: Request, call_next):
    """The gateway checks it too: no change on behalf of a page from another site."""
    if request.method not in ("GET", "HEAD", "OPTIONS"):
        origin = request.headers.get("origin")
        site = request.headers.get("sec-fetch-site", "").lower()
        own = {urlsplit(os.getenv("TPCLOUD_URL", "")).netloc.lower(), request.headers.get("host", "").lower()} - {""}
        if (origin is not None and urlsplit(origin).netloc.lower() not in own) or site in ("cross-site", "same-site"):
            return JSONResponse({"detail": "Cross-site request refused"}, status_code=403)
    return await call_next(request)


# ── The machines ──

def _machine(request: Request) -> Machine:
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    m = machines.by_token(token.strip()) if scheme.lower() == "bearer" else None
    if not m:
        raise HTTPException(401, "This machine isn't registered here any more")
    return m


async def _body(request: Request, model):
    data = b""
    async for chunk in request.stream():
        data += chunk
        if len(data) > MAX_BODY:
            raise HTTPException(413, "Too long")
    try:
        return model.model_validate_json(data)
    except ValidationError:
        raise HTTPException(422, "That isn't a report")


@app.post("/agent/report")
async def agent_report(request: Request, m: Machine = Depends(_machine)):
    machines.reported(m, (await _body(request, Report)).model_dump())
    return {"next": LIVE_EVERY if time.monotonic() < _live_until else EVERY}


@app.post("/agent/bye")
async def agent_bye(request: Request, m: Machine = Depends(_machine)):
    machines.left(m, (await _body(request, Bye)).reason)
    return {"ok": True}


# ── Their owner ──

async def _view(m: Machine) -> dict:
    state, since = await state_of(m)
    return {"id": m.id, "name": m.name, "host": False, "state": state, "since": since, "seen": m.seen, "report": m.report or None}


async def _host_view() -> dict | None:
    report = await host.report()
    if not report:
        return None
    return {"id": HOST_ID, "name": report["hostname"] or "server", "host": True, "state": "on", "since": report["booted"], "seen": time.time(), "report": report}


@app.get("/api/machines")
async def list_machines(live: bool = False, _: dict = Depends(admin)):
    """Every machine, the server first. `live`: someone's looking, so they report more often."""
    global _live_until
    if live:
        _live_until = time.monotonic() + LIVE_FOR
    server = await _host_view()
    return ([server] if server else []) + [await _view(m) for m in machines.list()]


class NameIn(BaseModel):
    name: str = Field(min_length=1, max_length=60)


def _name(body: NameIn) -> str:
    name = " ".join(body.name.split())
    if not name or not name.isprintable():
        raise HTTPException(422, "It needs a name")
    return name


def _find(machine_id: str) -> Machine:
    m = machines.get(machine_id)
    if not m:
        raise HTTPException(404, "There's no such machine")
    return m


@app.post("/api/machines")
def add_machine(body: NameIn, user: dict = Depends(recent_admin)):
    """A new machine and its token (shown only now)."""
    if len(machines.list()) >= MAX_MACHINES:
        raise HTTPException(409, "There are too many machines: remove one first")
    m, token = machines.add(_name(body), user["email"])
    return {"id": m.id, "name": m.name, "token": token}


@app.patch("/api/machines/{machine_id}")
def rename_machine(machine_id: str, body: NameIn, _: dict = Depends(admin)):
    m = _find(machine_id)
    machines.rename(m, _name(body))
    return {"id": m.id, "name": m.name}


@app.delete("/api/machines/{machine_id}")
def remove_machine(machine_id: str, _: dict = Depends(recent_admin)):
    machines.remove(_find(machine_id))
    return {"ok": True}


@app.get("/api/health")
def health():
    return {"ok": True}
