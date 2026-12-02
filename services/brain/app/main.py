"""Brain's API: the panel's REST endpoints (the owner, signed in to TPCloud) and the MCP server
(AIs, with a grant's token).

Behind the gateway: /brain/api/* → /api/* (session checked by the gateway and again here),
/brain/mcp → /mcp (no gateway check: MCP clients bring their own token).
"""

from __future__ import annotations

import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse, PlainTextResponse
from pydantic import BaseModel, Field

from . import mcp_server
from .access import Access
from .auth import get_current_user
from .brain import Brains, BrainError, Conflict, Denied, NotFound
from .vault import VaultError

DATA_DIR = Path(os.getenv("DATA_DIR", "/data"))
MAX_IMPORT = 200 * 1024 * 1024

brains = Brains(DATA_DIR)
mcp = mcp_server.build(brains)
mcp_app = mcp_server.http_app(mcp)


@asynccontextmanager
async def lifespan(app: FastAPI):
    async with mcp.session_manager.run():
        yield


app = FastAPI(title="Brain API", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.mount("/mcp", mcp_server.RequireToken(mcp_app, brains))
app.add_middleware(mcp_server.ExactPath)


@app.exception_handler(BrainError)
async def brain_error(request: Request, exc: BrainError):
    status = 404 if isinstance(exc, NotFound) else 403 if isinstance(exc, Denied) else 409 if isinstance(exc, Conflict) else 400
    body = {"detail": str(exc)}
    if isinstance(exc, Conflict):
        body |= {"current": exc.current, "version": exc.version}
    return JSONResponse(body, status_code=status)


@app.exception_handler(VaultError)
async def vault_error(request: Request, exc: VaultError):
    return JSONResponse({"detail": str(exc)}, status_code=400)


async def owner(request: Request) -> Access:
    user = await get_current_user(request)
    ip = request.headers.get("x-forwarded-for", "").split(",")[0].strip() or None
    return Access(owner=user["email"], ip=ip)


def brain_of(access: Access):
    return brains.get(access.owner)


@app.get("/api/health")
def health():
    return {"ok": True}


# ── notes ──

@app.get("/api/overview", response_class=PlainTextResponse)
def overview(access: Access = Depends(owner)):
    return brain_of(access).overview(access)


@app.get("/api/tree")
def tree(access: Access = Depends(owner)):
    return brain_of(access).tree(access)


@app.get("/api/graph")
def graph(access: Access = Depends(owner)):
    return brain_of(access).graph(access)


@app.get("/api/list")
def list_branch(branch: str = "", access: Access = Depends(owner)):
    return brain_of(access).list(access, branch)


@app.get("/api/note")
def read_note(path: str, access: Access = Depends(owner)):
    return brain_of(access).read(access, path)


class NoteIn(BaseModel):
    path: str
    content: str
    version: str | None = None
    message: str | None = None


@app.put("/api/note")
def write_note(body: NoteIn, access: Access = Depends(owner)):
    return brain_of(access).write(access, body.path, body.content, body.version, body.message).__dict__


@app.delete("/api/note")
def delete_note(path: str, version: str | None = None, access: Access = Depends(owner)):
    return {"commit": brain_of(access).delete(access, path, version)}


@app.get("/api/search")
def search(q: str, branch: str | None = None, type: str | None = None, limit: int = 20,
           access: Access = Depends(owner)):
    return brain_of(access).search(access, q, branch, type, None, limit)


@app.get("/api/context", response_class=PlainTextResponse)
def context(branch: str = "", budget: int = 30000, access: Access = Depends(owner)):
    return brain_of(access).context(access, branch, budget)


# ── history ──

@app.get("/api/history")
def history(path: str | None = None, limit: int = 50, access: Access = Depends(owner)):
    return brain_of(access).history(access, path, limit)


@app.get("/api/revision", response_class=PlainTextResponse)
def revision(rev: str, path: str, access: Access = Depends(owner)):
    return brain_of(access).read_at(access, rev, path)


class RevertIn(BaseModel):
    path: str
    rev: str


@app.post("/api/revert")
def revert(body: RevertIn, access: Access = Depends(owner)):
    return brain_of(access).revert(access, body.path, body.rev).__dict__


@app.post("/api/import")
async def import_history(request: Request, access: Access = Depends(owner)):
    """Start a new brain from a git bundle (`git bundle create x.bundle --all`), history and all:
    as the request body, or as the `file` field of a form (what `tpcloud brain import` sends)."""
    if request.headers.get("content-type", "").startswith("multipart/form-data"):
        form = await request.form()
        upload = form.get("file")
        data = await upload.read() if upload is not None and hasattr(upload, "read") else b""
    else:
        data = await request.body()
    if not data or len(data) > MAX_IMPORT:
        raise HTTPException(400, "Send a git bundle of at most 200 MB as the request body.")
    brain = brain_of(access)
    commits = brain.vault.import_bundle(data)
    brain.index.sync()
    return {"commits": commits, "notes": len(brain.vault.files())}


# ── grants (which AI sees what) ──

class GrantIn(BaseModel):
    name: str
    kind: str = "other"
    allow: list[str] | None = None
    deny: list[str] | None = None
    ceiling: str = "normal"
    write: str = "none"
    system: bool = False
    share: bool = False
    expires: float | None = None


class GrantPatch(BaseModel):
    name: str | None = None
    allow: list[str] | None = None
    deny: list[str] | None = None
    ceiling: str | None = None
    write: str | None = None
    system: bool | None = None
    share: bool | None = None
    expires: float | None = Field(default=None)


@app.get("/api/grants")
def list_grants(access: Access = Depends(owner)):
    return [g.public() | {"tokens": brains.grants.tokens(access.owner, g.id)} for g in brains.grants.list(access.owner)]


@app.post("/api/grants")
def create_grant(body: GrantIn, access: Access = Depends(owner)):
    """A new grant and its first token (shown only now)."""
    try:
        g = brains.grants.create(access.owner, body.name, kind=body.kind, allow=body.allow, deny=body.deny,
                                 ceiling=body.ceiling, write=body.write, system=body.system, share=body.share,
                                 expires=body.expires)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return g.public() | {"token": brains.grants.new_token(access.owner, g.id)}


@app.patch("/api/grants/{grant_id}")
def update_grant(grant_id: str, body: GrantPatch, access: Access = Depends(owner)):
    try:
        g = brains.grants.update(access.owner, grant_id, **body.model_dump(exclude_unset=True))
    except KeyError:
        raise HTTPException(404, "No such grant.")
    except ValueError as e:
        raise HTTPException(400, str(e))
    return g.public()


@app.delete("/api/grants/{grant_id}")
def revoke_grant(grant_id: str, access: Access = Depends(owner)):
    if not brains.grants.get(access.owner, grant_id):
        raise HTTPException(404, "No such grant.")
    brains.grants.revoke(access.owner, grant_id)
    return {"revoked": grant_id}


@app.post("/api/grants/{grant_id}/tokens")
def new_token(grant_id: str, access: Access = Depends(owner)):
    try:
        return {"token": brains.grants.new_token(access.owner, grant_id)}
    except KeyError:
        raise HTTPException(404, "No such active grant.")


@app.get("/api/activity")
def activity(grant: str | None = None, limit: int = Query(200, le=1000), access: Access = Depends(owner)):
    return brains.grants.activity(access.owner, grant, limit)


# ── proposals ──

@app.get("/api/proposals")
def proposals(status: str | None = "pending", access: Access = Depends(owner)):
    return brains.grants.proposals(access.owner, status or None)


class AcceptIn(BaseModel):
    content: str | None = None


@app.post("/api/proposals/{pid}/accept")
def accept(pid: str, body: AcceptIn | None = None, access: Access = Depends(owner)):
    return brain_of(access).accept(access, pid, body.content if body else None).__dict__


@app.post("/api/proposals/{pid}/reject")
def reject(pid: str, access: Access = Depends(owner)):
    brain_of(access).reject(access, pid)
    return {"rejected": pid}
