"""Brain's API: the panel's REST endpoints (the owner, signed in to TPCloud) and the MCP server
(AIs, with a grant's token).

Behind the gateway: /brain/api/* → /api/* (session checked by the gateway and again here),
/brain/mcp → /mcp (no gateway check: MCP clients bring their own token).
"""

from __future__ import annotations

import os
from contextlib import asynccontextmanager
from pathlib import Path

import asyncio
import hashlib
import json
import time
import urllib.parse

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse, Response
from pydantic import BaseModel, Field

from . import access_log, body_limit, branchfiles as BF, host, mcp_server, modules, orchestrator, owners
from . import notes as N
from .access import Access
from .auth import client_ip, get_current_user
from .brain import Brains, BrainError, Conflict, Denied, NotFound, _is_task_inbox, _is_task_row, _UNSET
from .grade import GRADE_CAL_ID, GradeError
from .oauth import OAuth, OAuthError
from .sources import MAX_DOWNLOAD, MAX_UPLOAD, SourceConflict, SourceError, SourceTooBig, clean_store_file_path
from .vault import VaultError

DATA_DIR = Path(os.getenv("DATA_DIR", "/data"))
MAX_IMPORT = 200 * 1024 * 1024

PUBLIC_URL = os.getenv("TPCLOUD_URL", "").rstrip("/") or "http://localhost"
BACKUP_STATUS = os.getenv("BRAIN_BACKUP_STATUS", "")
BACKUP_DIRS = [d for d in (os.getenv("BRAIN_BACKUP_DIR", ""), os.getenv("BRAIN_BACKUP_COPY", "")) if d]

brains = Brains(DATA_DIR)
oauth = OAuth(brains.grants, PUBLIC_URL)
mcp = mcp_server.build(brains, PUBLIC_URL)
mcp_app = mcp_server.http_app(mcp)


async def tidy_tasks_forever():
    """Archive closed tasks after a few days and delete them after a month, checked every hour."""
    await asyncio.sleep(30)
    while True:
        try:
            await asyncio.to_thread(brains.tidy_all)
        except Exception:  # noqa: BLE001 - housekeeping must never take the service down
            pass
        await asyncio.sleep(3600)


@asynccontextmanager
async def lifespan(app: FastAPI):
    fresh = asyncio.create_task(brains.repos.keep_fresh())
    tidy = asyncio.create_task(tidy_tasks_forever())
    async with mcp.session_manager.run():
        yield
    fresh.cancel()
    tidy.cancel()


access_log.install()
app = FastAPI(title="Brain API", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.mount("/mcp", mcp_server.RequireToken(mcp_app, brains, lambda: oauth.resource_metadata_url))
app.add_middleware(mcp_server.ExactPath)


# The routes anyone on the Internet reaches before any check (OAuth's token, registration and
# revocation, custody deposits) read their body whole: 64 KB at most.
_PUBLIC_POSTS = ("/oauth/token", "/oauth/register", "/oauth/revoke", "/escrow/")
app.add_middleware(body_limit.BodyLimit, limit=64 * 1024, applies=lambda scope: scope["path"].startswith(_PUBLIC_POSTS))

_UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
_CSRF_COOKIE_PREFIXES = ("/api/", "/oauth/authorize")


def _brain_allowed_origin(request: Request, origin: str) -> bool:
    origin = origin.rstrip("/").lower()
    allowed: set[str] = set()
    p = urllib.parse.urlsplit(PUBLIC_URL)
    if p.scheme and p.netloc:
        allowed.add(f"{p.scheme}://{p.netloc}".lower())
    host_hdr = (request.headers.get("host") or "").strip().lower()
    if host_hdr:
        allowed.add(f"https://{host_hdr}")
        allowed.add(f"http://{host_hdr}")
    return origin in allowed


@app.middleware("http")
async def refuse_cross_site_writes(request: Request, call_next):
    """Defense-in-depth CSRF protection for cookie-authenticated Brain routes (`/api/*` and
    `/oauth/authorize`): blocks cross-site and same-site-subdomain state-changing browser requests.
    Bearer-only endpoints (`/mcp`, `/oauth/token`, `/files/upload`, etc.) never accept cookies."""
    if request.method in _UNSAFE_METHODS and request.url.path.startswith(_CSRF_COOKIE_PREFIXES):
        origin = request.headers.get("origin")
        if origin is not None:
            if not _brain_allowed_origin(request, origin):
                return JSONResponse({"detail": "Cross-site request refused"}, status_code=403)
        elif request.headers.get("sec-fetch-site", "").lower() in ("cross-site", "same-site"):
            return JSONResponse({"detail": "Cross-site request refused"}, status_code=403)
    return await call_next(request)


@app.exception_handler(BrainError)
async def brain_error(request: Request, exc: BrainError):
    status = 404 if isinstance(exc, NotFound) else 403 if isinstance(exc, Denied) else 409 if isinstance(exc, Conflict) else 400
    body = {"detail": str(exc)}
    if isinstance(exc, Conflict):
        body |= {"current": exc.current, "version": exc.version}
    return JSONResponse(body, status_code=status)


@app.exception_handler(OAuthError)
async def oauth_error(request: Request, exc: OAuthError):
    return JSONResponse(exc.body(), status_code=exc.status, headers={"Cache-Control": "no-store"})


@app.exception_handler(SourceError)
async def source_error(request: Request, exc: SourceError):
    if isinstance(exc, SourceConflict):
        status = 409
    elif isinstance(exc, SourceTooBig) or "too big" in str(exc).lower():
        status = 413
    elif str(exc).startswith(("Not found", "No ")):
        status = 404
    else:
        status = 400
    return JSONResponse({"detail": str(exc)}, status_code=status)


@app.exception_handler(VaultError)
async def vault_error(request: Request, exc: VaultError):
    return JSONResponse({"detail": str(exc)}, status_code=400)


@app.exception_handler(GradeError)
async def grade_error(request: Request, exc: GradeError):
    return JSONResponse({"detail": str(exc)}, status_code=400)


async def owner(request: Request) -> Access:
    user = await get_current_user(request)
    # A home-route token stands in for a session only to fetch photos and files at home: never the brain.
    if user.get("home"):
        raise HTTPException(401, "Not authenticated")
    return Access(owner=user["email"], ip=client_ip(request))


async def recent_owner(request: Request) -> Access:
    """`owner`, who also proved who they are a few minutes ago (TPCloud's step-up, /auth/reauth):
    for what gives an AI lasting access (a grant, a token, an app's consent, more access, a host
    action). A stolen session alone can't mint itself a key that outlives it."""
    try:
        user = await get_current_user(request, fresh=True)
    except TypeError:
        user = await get_current_user(request)
    if user.get("home"):
        raise HTTPException(401, "Not authenticated")
    if not user.get("recent_auth"):
        raise HTTPException(403, "reauth_required")
    return Access(owner=user["email"], ip=client_ip(request))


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


@app.get("/api/task-context", response_class=PlainTextResponse)
def task_context_api(task: str, project: str | None = None, mode: str | None = None, budget: int = 6000,
                     access: Access = Depends(owner)):
    try:
        return orchestrator.task_context(brain_of(access), access, task, project, mode, budget, brains.repos)
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.get("/api/changes")
def changes_api(since: str | None = None, branch: str | None = None, limit: int = 50,
                access: Access = Depends(owner)):
    if not since:
        raise HTTPException(400, "Pass `since` as an ISO date, ISO datetime or vault commit hash.")
    try:
        return orchestrator.changes_since(brain_of(access), access, since=since, branch=branch,
                                          limit=limit, repos_service=brains.repos)
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.get("/api/events")
async def events_api(since: str | None = None, access: Access = Depends(owner)):
    st = await host.compact_status()
    return orchestrator.build_events(brain_of(access), access, since=since,
                                     backup_info=host.read_backup_status(), host_info=st,
                                     repos_service=brains.repos)


@app.get("/api/metrics")
def metrics_api(days: int = 30, grant: str | None = None, access: Access = Depends(owner)):
    return brains.grants.metrics_summary(access.owner, days=days, grant_id=grant)


@app.get("/api/host-status")
async def host_status_api(access: Access = Depends(owner)):
    return await host.compact_status()


# ── tasks and task inbox ──

class TaskIn(BaseModel):
    title: str
    body: str = ""
    project: str | None = None
    state: str = "todo"
    priority: str = "normal"
    due: str | None = None
    tags: list[str] | None = None
    summary: str | None = None
    path: str | None = None
    version: str | None = None
    inbox_note: str | None = None
    message: str | None = None
    check: str | None = None
    start: str | None = None


class TaskPatch(BaseModel):
    path: str
    state: str | None = None
    priority: str | None = None
    due: str | None = None
    project: str | None = None
    title: str | None = None
    summary: str | None = None
    body: str | None = None
    tags: list[str] | None = None
    version: str | None = None
    message: str | None = None
    check: str | None = None
    start: str | None = None


class TaskCaptureIn(BaseModel):
    text: str
    title: str | None = None


@app.get("/api/tasks")
def list_tasks(state: str | None = None, project: str | None = None, include_inbox: bool = True,
               access: Access = Depends(owner)):
    return brain_of(access).tasks_list(access, state, project, include_inbox)


@app.post("/api/tasks")
def create_task(body: TaskIn, access: Access = Depends(owner)):
    return brain_of(access).save_task(
        access, body.title, body.body, body.project, body.state, body.priority,
        body.due, body.tags, body.summary, body.path, body.version, body.inbox_note, body.message,
        check=body.check, start=body.start if "start" in body.model_fields_set else _UNSET,
    )


@app.patch("/api/tasks")
def patch_task(body: TaskPatch, access: Access = Depends(owner)):
    data = body.model_dump(exclude_unset=True)
    return brain_of(access).update_task(
        access,
        body.path,
        state=data.get("state"),
        priority=data.get("priority"),
        due=data["due"] if "due" in data else _UNSET,
        project=data["project"] if "project" in data else _UNSET,
        title=data.get("title"),
        summary=data.get("summary"),
        body=data.get("body"),
        tags=data["tags"] if "tags" in data else _UNSET,
        version=data.get("version"),
        message=data.get("message"),
        check=data["check"] if "check" in data else _UNSET,
        start=data["start"] if "start" in data else _UNSET,
    ).__dict__


@app.post("/api/tasks/inbox")
def capture_task(body: TaskCaptureIn, access: Access = Depends(owner)):
    return brain_of(access).capture_task(access, body.text, body.title).__dict__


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
async def import_history(request: Request, access: Access = Depends(recent_owner)):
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
    files: list[str] | None = None
    files_write: list[str] | None = None
    files_delete: list[str] | None = None
    repos: list[str] | None = None
    albums: list[str] | None = None
    custody: bool = False
    grade: str = "none"
    modules: list[str] | None = None


class GrantPatch(BaseModel):
    name: str | None = None
    allow: list[str] | None = None
    deny: list[str] | None = None
    ceiling: str | None = None
    write: str | None = None
    system: bool | None = None
    share: bool | None = None
    expires: float | None = Field(default=None)
    files: list[str] | None = None
    files_write: list[str] | None = None
    files_delete: list[str] | None = None
    repos: list[str] | None = None
    deletes: list[str] | None = None
    albums: list[str] | None = None
    custody: bool | None = None
    grade: str | None = None
    modules: list[str] | None = None


@app.get("/api/grants")
def list_grants(access: Access = Depends(owner)):
    return [g.public() | {"tokens": brains.grants.tokens(access.owner, g.id), "elevations": brains.grants.elevations(g.id),
                          "client": oauth.client_of_grant(access.owner, g.id)}
            for g in brains.grants.list(access.owner)]


@app.post("/api/grants")
def create_grant(body: GrantIn, access: Access = Depends(recent_owner)):
    """A new grant and its first token (shown only now)."""
    try:
        g = brains.grants.create(access.owner, body.name, kind=body.kind, allow=body.allow, deny=body.deny,
                                 ceiling=body.ceiling, write=body.write, system=body.system, share=body.share,
                                 expires=body.expires, files=body.files, files_write=body.files_write,
                                 files_delete=body.files_delete, repos=body.repos, albums=body.albums,
                                 custody=body.custody, grade=body.grade, modules=body.modules)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return g.public() | {"token": brains.grants.new_token(access.owner, g.id)}


@app.patch("/api/grants/{grant_id}")
def update_grant(grant_id: str, body: GrantPatch, access: Access = Depends(recent_owner)):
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
    oauth.forget_client(access.owner, grant_id)
    return {"revoked": grant_id}


@app.post("/api/grants/{grant_id}/tokens")
def new_token(grant_id: str, access: Access = Depends(recent_owner)):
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
    names = {g.id: g.name for g in brains.grants.list(access.owner)}
    out = []
    for p in brains.grants.proposals(access.owner, status or None):
        p = dict(p) | {"grant_name": names.get(p["grant_id"])}
        if p["kind"] == "edit":
            p["current"] = brain_of(access).vault.read(p["path"])
        out.append(p)
    return out


class AcceptIn(BaseModel):
    content: str | None = None


@app.post("/api/proposals/{pid}/accept")
def accept(pid: str, body: AcceptIn | None = None, access: Access = Depends(owner)):
    return brain_of(access).accept(access, pid, body.content if body else None).__dict__


@app.post("/api/proposals/{pid}/reject")
def reject(pid: str, access: Access = Depends(owner)):
    brain_of(access).reject(access, pid)
    return {"rejected": pid}


# ── OAuth: how apps sign in instead of taking a token ──
# Public (no session at the gateway): the metadata, registration, token and revocation endpoints.
# /oauth/authorize goes through the gateway's session check like the panel, so the owner is
# signed in when the consent screen shows.

@app.get("/.well-known/oauth-protected-resource")
@app.get("/.well-known/oauth-protected-resource/mcp")
def protected_resource():
    return JSONResponse(oauth.resource_metadata(), headers={"Access-Control-Allow-Origin": "*"})


@app.get("/.well-known/oauth-authorization-server")
@app.get("/.well-known/openid-configuration")
def authorization_server():
    return JSONResponse(oauth.server_metadata(), headers={"Access-Control-Allow-Origin": "*"})


@app.post("/oauth/register", status_code=201)
async def register(request: Request):
    try:
        body = await request.json()
    except ValueError:
        raise OAuthError("invalid_client_metadata", "Send the client's metadata as JSON.")
    if not isinstance(body, dict):
        raise OAuthError("invalid_client_metadata", "Send the client's metadata as JSON.")
    return JSONResponse(oauth.register(body, client_ip(request)), status_code=201,
                        headers={"Cache-Control": "no-store", "Access-Control-Allow-Origin": "*"})




@app.get("/oauth/authorize")
async def authorize(request: Request, access: Access = Depends(owner)):
    try:
        rid = oauth.start(access.owner, dict(request.query_params))
    except OAuthError as e:
        return HTMLResponse(_error_page(e.description or e.error), status_code=400)
    return RedirectResponse(f"/brain/connect?r={urllib.parse.quote(rid)}", status_code=302)


def _error_page(message: str) -> str:
    import html
    return ("<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width'>"
            "<title>Brain</title><body style='font:16px -apple-system,system-ui,sans-serif;max-width:32rem;margin:15vh auto;"
            "padding:0 1rem;color:#1d1d1f'><h1 style='font-size:1.4rem'>This app can't connect</h1>"
            f"<p>{html.escape(message)}</p><p><a href='/brain/'>Open Brain</a></p>")


@app.post("/oauth/token")
async def token(request: Request):
    form = dict(await request.form())
    return JSONResponse(oauth.token({k: str(v) for k, v in form.items()}),
                        headers={"Cache-Control": "no-store", "Pragma": "no-cache", "Access-Control-Allow-Origin": "*"})


@app.post("/oauth/revoke")
async def revoke(request: Request):
    form = dict(await request.form())
    oauth.revoke(str(form.get("token") or ""))
    return JSONResponse({}, headers={"Access-Control-Allow-Origin": "*"})


@app.get("/api/oauth/requests/{rid}")
def oauth_request(rid: str, access: Access = Depends(owner)):
    return oauth.request(access.owner, rid)


class ConsentIn(BaseModel):
    name: str | None = None
    allow: list[str] | None = None
    deny: list[str] | None = None
    ceiling: str = "normal"
    write: str = "append"
    system: bool = False


@app.post("/api/oauth/requests/{rid}/approve")
def oauth_approve(rid: str, body: ConsentIn, access: Access = Depends(recent_owner)):
    try:
        return {"redirect": oauth.approve(access.owner, rid, body.model_dump())}
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.post("/api/oauth/requests/{rid}/deny")
def oauth_deny(rid: str, access: Access = Depends(owner)):
    return {"redirect": oauth.deny(access.owner, rid)}


# ── requests for more access, and the extra permissions they gave ──

class DecideIn(BaseModel):
    # For access requests: how long the permission lasts. "hour", "day" or "forever".
    duration: str = "hour"
    content: str | None = None


DURATIONS = {"hour": 3600, "day": 86400, "week": 7 * 86400, "forever": None}


@app.post("/api/requests/{pid}/approve")
async def approve_request(pid: str, body: DecideIn, access: Access = Depends(recent_owner)):
    p = brains.grants.proposal(access.owner, pid)
    if not p or p["status"] != "pending":
        raise HTTPException(404, "No pending request with that id.")
    if p["kind"] == "action":
        spec = json.loads(p["content"])
        try:
            result = await host.execute_action(spec.get("action", ""), spec.get("target"))
        except (ValueError, RuntimeError) as e:
            raise HTTPException(400, str(e))
        brains.grants.decide(access.owner, pid, "accepted")
        brains.grants.log(access.owner, p["grant_id"], "action_executed", [], p["path"])
        return {"accepted": pid, "executed": result}
    if p["kind"] != "access":
        return brain_of(access).accept(access, pid, body.content).__dict__
    if body.duration not in DURATIONS:
        raise HTTPException(400, f"duration is one of {', '.join(DURATIONS)}")
    want = json.loads(p["content"])
    try:
        brains.grants.elevate(access.owner, p["grant_id"], want["kind"], want["value"], DURATIONS[body.duration],
                              p["reason"])
    except KeyError:
        raise HTTPException(409, "That AI's access was revoked meanwhile.")
    brains.grants.decide(access.owner, pid, "accepted")
    brains.grants.log(access.owner, p["grant_id"], "access_given", [], f"{p['path']} for {body.duration}")
    return {"accepted": pid, "duration": body.duration}


@app.get("/api/grants/{grant_id}/elevations")
def elevations(grant_id: str, access: Access = Depends(owner)):
    if not brains.grants.get(access.owner, grant_id):
        raise HTTPException(404, "No such grant.")
    return brains.grants.elevations(grant_id)


@app.delete("/api/elevations/{eid}")
def drop_elevation(eid: str, access: Access = Depends(owner)):
    brains.grants.drop_elevation(access.owner, eid)
    return {"removed": eid}


# ── the state of it all, for the panel's first screen ──

@app.get("/api/status")
def status(access: Access = Depends(owner)):
    brain = brain_of(access)
    vault = brain.vault
    head = vault.history(limit=1)
    size = 0
    for dirpath, _, filenames in os.walk(vault.root):
        for f in filenames:
            try:
                size += os.path.getsize(os.path.join(dirpath, f))
            except OSError:
                pass
    commits = sum(1 for _ in vault.repo.get_walker(include=[vault.head().encode()])) if vault.head() else 0
    rows = brain.index.all()
    by_sens: dict[str, int] = {}
    for r in rows:
        by_sens[r["sensitivity"]] = by_sens.get(r["sensitivity"], 0) + 1
    backup = None
    if BACKUP_STATUS:
        try:
            with open(BACKUP_STATUS) as f:
                b = json.load(f)
            backup = {"at": b.get("at"), "ok": b.get("ok"), "last_ok": b.get("last_ok"), "detail": b.get("detail"),
                      "dirs": BACKUP_DIRS}
        except (OSError, ValueError):
            backup = {"at": None, "ok": None, "dirs": BACKUP_DIRS}
    grants = [g for g in brains.grants.list(access.owner) if g.active]
    tasks_open = sum(1 for r in rows if _is_task_row(r) and r["status"] != "superseded" and (r["task_state"] or "todo") in ("todo", "doing"))
    tasks_inbox = sum(1 for r in rows if _is_task_inbox(r["path"]) and r["status"] != "superseded")
    return {
        "owner": access.owner,
        "notes": len(rows),
        "by_sensitivity": by_sens,
        "commits": commits,
        "size": size,
        "last_change": head[0].__dict__ if head else None,
        "stored_at": str(vault.root),
        "backup": backup,
        "connections": len(grants),
        "pending": len(brains.grants.proposals(access.owner)),
        "tasks_open": tasks_open,
        "tasks_inbox": tasks_inbox,
        "mcp_url": oauth.resource,
        "now": time.time(),
    }


# ── sources: the owner's Store files and git repos ──

@app.get("/api/sources")
def sources(access: Access = Depends(owner)):
    return {
        "files": brains.files.available,
        "github_token": bool(brains.repos.token(access.owner)),
        "repos": [r.__dict__ for r in brains.repos.list(access.owner)],
    }


class TokenIn(BaseModel):
    token: str | None = None


@app.put("/api/sources/github-token")
def github_token(body: TokenIn, access: Access = Depends(recent_owner)):
    brains.repos.set_token(access.owner, body.token)
    return {"github_token": bool(body.token)}


class RepoIn(BaseModel):
    name: str
    url: str | None = None


@app.post("/api/sources/repos")
async def add_repo(body: RepoIn, access: Access = Depends(owner)):
    brains.repos.add(access.owner, body.name.strip(), body.url)
    asyncio.create_task(asyncio.to_thread(brains.repos.fetch, access.owner, body.name.strip()))
    return {"added": body.name}


@app.post("/api/sources/discover")
async def discover(access: Access = Depends(owner)):
    names = await brains.repos.discover(access.owner)
    known = {r.name for r in brains.repos.list(access.owner)}
    for n in names:
        if n not in known:
            brains.repos.add(access.owner, n)
    return {"found": names, "added": [n for n in names if n not in known]}


@app.delete("/api/sources/repos/{name:path}")
def remove_repo(name: str, access: Access = Depends(owner)):
    brains.repos.remove(access.owner, name)
    return {"removed": name}


@app.post("/api/sources/repos/{name:path}/refresh")
async def refresh_repo(name: str, access: Access = Depends(owner)):
    await asyncio.to_thread(brains.repos.fetch, access.owner, name)
    return next((r.__dict__ for r in brains.repos.list(access.owner) if r.name == name), {})


@app.get("/api/repos/{name:path}/browse")
def repo_browse(name: str, path: str = "", ref: str | None = None, access: Access = Depends(owner)):
    return brains.repos.browse(access.owner, name, path, ref)


@app.get("/api/repos/{name:path}/log")
def repo_log(name: str, path: str | None = None, limit: int = 50, access: Access = Depends(owner)):
    return brains.repos.log(access.owner, name, path, limit)


@app.get("/api/files/list")
async def files_list(path: str = "", access: Access = Depends(owner)):
    return await brains.files.list(access.owner, path)


@app.get("/api/modules")
def external_modules(access: Access = Depends(owner)):
    """The external modules AIs can use through the brain, to pick which ones an access may."""
    return modules.cards()


@app.get("/api/photo-albums")
async def photo_albums(access: Access = Depends(owner)):
    """The owner's photo albums, to pick which ones an AI may put photos in."""
    try:
        return [{"id": a["id"], "name": a["name"], "count": a.get("count", 0), "hides_from_library": a.get("hides_from_library", False)}
                for a in await brains.files.albums(access.owner) if a.get("kind") != "favorites"]
    except SourceError:
        return []


@app.get("/api/files/search")
async def files_search(q: str, path: str = "", access: Access = Depends(owner)):
    return await brains.files.search(access.owner, q, path)


class HiddenIn(BaseModel):
    path: str
    hidden: bool


class PurposeIn(BaseModel):
    path: str
    purpose: str


class FolderIn(BaseModel):
    branch: str
    folder: str
    linked: bool = True


@app.get("/api/branch-files")
async def branch_files(branch: str = "", access: Access = Depends(owner)):
    """A branch's Store folders and every file in them, with what each is for and whether it's hidden."""
    brain = brain_of(access)
    links = [l for l in brain.branch_folders(access, branch) if l["branch"] == branch.strip("/")]
    hidden = brain.hidden.list(access.owner)
    notes = brain.file_notes(access)
    files = []
    for folder in dict.fromkeys(l["folder"] for l in links):
        try:
            entries = await brains.files.walk(access.owner, folder)
        except SourceError as e:
            raise HTTPException(502, str(e))
        for e in entries:
            files.append({**e, "folder": folder, "purpose": notes.get(e["path"].strip("/"), ""),
                          "hidden": any(BF.under(e["path"], h) for h in hidden)})
    return {"branch": branch.strip("/"), "folders": [{"folder": l["folder"], "note": l["note"]} for l in links],
            "files": files, "hidden": [h for h in hidden if any(BF.under(h, l["folder"]) for l in links)]}


@app.put("/api/files/hidden")
def set_hidden(body: HiddenIn, access: Access = Depends(owner)):
    brain = brain_of(access)
    try:
        brain.hidden.set(access.owner, body.path, body.hidden)
    except ValueError as e:
        raise HTTPException(400, str(e))
    if body.hidden:
        brain.forget_file(access, body.path)
    return {"ok": True}


@app.put("/api/files/purpose")
def set_purpose(body: PurposeIn, access: Access = Depends(owner)):
    return brain_of(access).describe_file(access, body.path, body.purpose).__dict__


@app.put("/api/branch-folders")
def set_branch_folder(body: FolderIn, access: Access = Depends(owner)):
    return brain_of(access).link_folder(access, body.branch, body.folder, body.linked).__dict__


# ── AI binary transfer to/from Store (grant-authenticated, bypasses gateway session like /mcp) ──

async def _grant_access(request: Request) -> tuple[Access, object]:
    auth = request.headers.get("authorization", "")
    token = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
    grant = brains.grants.by_token(token)
    if grant is None or not await owners.exists(grant.owner):
        raise HTTPException(
            401,
            "Valid Brain grant token required.",
            headers={"WWW-Authenticate": f'Bearer realm="brain", resource_metadata="{oauth.resource_metadata_url}"'},
        )
    access = Access(owner=grant.owner, grant=grant, ip=client_ip(request))
    return access, brains.get(grant.owner)


@app.post("/files/upload")
async def grant_upload_file(
    request: Request,
    path: str = Query(default=""),
    overwrite: bool = Query(default=False),
    mtime: float | None = Query(default=None),
    purpose: str | None = Query(default=None),
):
    """Upload a binary file into the owner's Store using a Brain grant Bearer token.

    Accepts either `multipart/form-data` (field `file`, plus optional form fields `path`,
    `overwrite`, `mtime`, `purpose`; if `path` ends with `/`, the uploaded filename is appended)
    or a raw binary body with `?path=<Store destination>`. Scoped by the grant's `files_write`
    patterns and capped at MAX_UPLOAD (50 MB).
    """
    access, brain = await _grant_access(request)
    ctype = (request.headers.get("content-type") or "").lower()
    raw_cl = request.headers.get("content-length")
    if raw_cl and raw_cl.isdigit() and int(raw_cl) > MAX_UPLOAD + (1024 * 1024 if ctype.startswith("multipart/form-data") else 0):
        raise HTTPException(413, f"File is too big (max {MAX_UPLOAD // (1024 * 1024)} MB).")

    target = path
    do_overwrite = overwrite
    file_mtime = mtime
    file_purpose = purpose

    if ctype.startswith("multipart/form-data"):
        form = await request.form()
        upload = form.get("file")
        if upload is None or not hasattr(upload, "read"):
            raise HTTPException(400, "Send the file in the `file` multipart field.")
        if not target and form.get("path"):
            target = str(form.get("path"))
        if not do_overwrite and form.get("overwrite") is not None:
            do_overwrite = str(form.get("overwrite")).strip().lower() in ("1", "true", "yes")
        if file_mtime is None and form.get("mtime") not in (None, ""):
            try:
                file_mtime = float(str(form.get("mtime")))
            except ValueError:
                raise HTTPException(400, "mtime must be a Unix timestamp.")
        if not file_purpose and form.get("purpose"):
            file_purpose = str(form.get("purpose"))
        fname = Path(getattr(upload, "filename", "") or "").name
        if target.strip().endswith("/"):
            if not fname:
                raise HTTPException(400, "Give a filename in `path` or the uploaded file.")
            target = target.strip() + fname
        elif not target.strip() and fname:
            target = fname
        clean, _, _ = clean_store_file_path(target)
        if not brain.file_write_allowed(access, clean):
            top = clean.rsplit("/", 1)[0] if "/" in clean else clean
            raise Denied(f"Your access doesn't let you upload to `store:{clean}` "
                         f"(ask with `request_access(what='files_write', value='{top}/**')`).")
        buf = bytearray()
        while chunk := await upload.read(1024 * 1024):
            if len(buf) + len(chunk) > MAX_UPLOAD:
                raise HTTPException(413, f"File is too big (max {MAX_UPLOAD // (1024 * 1024)} MB).")
            buf.extend(chunk)
        data = bytes(buf)
    else:
        clean, _, _ = clean_store_file_path(target)
        if not brain.file_write_allowed(access, clean):
            top = clean.rsplit("/", 1)[0] if "/" in clean else clean
            raise Denied(f"Your access doesn't let you upload to `store:{clean}` "
                         f"(ask with `request_access(what='files_write', value='{top}/**')`).")
        buf = bytearray()
        async for chunk in request.stream():
            if len(buf) + len(chunk) > MAX_UPLOAD:
                raise HTTPException(413, f"File is too big (max {MAX_UPLOAD // (1024 * 1024)} MB).")
            buf.extend(chunk)
        data = bytes(buf)

    return await _save_upload(access, brain, clean, data, do_overwrite, file_mtime, file_purpose)


async def _save_upload(access: Access, brain, clean: str, data: bytes, overwrite: bool,
                       mtime: float | None, purpose: str | None) -> dict:
    """Store one uploaded file (already checked against the grant), log it and describe it."""
    res = await brains.files.upload(access.owner, clean, data, mtime=mtime, overwrite=overwrite)
    brain._log(access, "file_upload", [f"store:{res['path']}"],
               f"{res['size']} B" + (" (replaced)" if res["overwritten"] else ""))
    out = {
        "path": res["path"],
        "store_path": f"store:{res['path']}",
        "size": res["size"],
        "sha256": hashlib.sha256(data).hexdigest(),
        "overwritten": res["overwritten"],
        "described": False,
    }
    if purpose and purpose.strip():
        try:
            brain.describe_file(access, res["path"], purpose)
            out["described"] = True
        except BrainError as e:
            out["describe_error"] = str(e)
    return out


@app.get("/files/download")
async def grant_download_file(
    request: Request,
    path: str = Query(default=""),
):
    """Download a binary file from the owner's Store using a Brain grant Bearer token.

    Returns the raw file bytes with `Content-Type`, `Content-Disposition`, `Content-Length`
    and `X-SHA256` headers. Scoped by the grant's readable Store folders (`files`, `files_write`,
    `files_delete`, or linked branch folders; never hidden files) and capped at MAX_DOWNLOAD (50 MB).
    """
    access, brain = await _grant_access(request)
    clean, _, _ = clean_store_file_path(path)
    if not brain.file_allowed(access, clean, is_dir=False):
        top = clean.rsplit("/", 1)[0] if "/" in clean else clean
        raise Denied(f"Your access doesn't let you read `store:{clean}` "
                     f"(ask with `request_access(what='files', value='{top}/**')`).")
    data, info = await brains.files.download(access.owner, clean, max_bytes=MAX_DOWNLOAD)
    brain._log(access, "file_download", [f"store:{info['path']}"], f"{info['size']} B")
    return Response(content=data, media_type=info["mime_type"], headers=_file_headers(info["name"], info["size"], info["sha256"]))


MAX_LIST_FILES = 5000


async def _readable_files(access: Access, brain, clean: str, entry: dict, links=None, hidden=None,
                          limit: int = MAX_LIST_FILES) -> tuple[list[dict], bool]:
    """Every file under `clean` (or the file itself) this access may read, all the way down, each with
    its path inside the folder: what `/files/list` lists and a folder's download link zips."""
    links = links if links is not None else brain.branch_folders(access)
    hidden = hidden if hidden is not None else brain.hidden.list(access.owner)
    name = clean.rsplit("/", 1)[-1]
    if entry["type"] != "directory":
        if not brain.file_allowed(access, clean, False, links, hidden):
            return [], False
        return [{"path": clean, "rel": name, "size": entry.get("size"), "modified": entry.get("modified")}], False
    files: list[dict] = []
    truncated = False
    todo = [clean]
    while todo:
        current = todo.pop(0)
        try:
            entries = await brains.files.list(access.owner, current)
        except SourceError:
            continue
        for e in entries:
            if str(e["name"]).startswith("."):
                continue
            is_dir = e["type"] == "directory"
            if not brain.file_allowed(access, e["path"], is_dir, links, hidden):
                continue
            if is_dir:
                todo.append(e["path"])
            elif len(files) >= limit:
                truncated = True
            else:
                files.append({"path": e["path"], "rel": e["path"][len(clean) + 1:],
                              "size": e.get("size"), "modified": e.get("modified")})
    return files, truncated


@app.get("/files/list")
async def grant_list_files(
    request: Request,
    path: str = Query(default=""),
):
    """Every file a Brain grant may download under a Store path, with a Bearer token: the folder's
    tree walked all the way down (or the file itself), each with its path inside the folder. What
    `tpcloud brain download` fetches; hidden files and folders the grant can't read are left out."""
    access, brain = await _grant_access(request)
    raw = (path or "").strip()
    raw = raw[len("store:"):] if raw.startswith("store:") else raw
    if not raw.strip("/"):
        raise HTTPException(400, "Give a Store file or folder, e.g. 'UDC/Q3/SO'.")
    clean, folder, name = clean_store_file_path(raw)
    links = brain.branch_folders(access)
    hidden = brain.hidden.list(access.owner)
    if not (brain.file_allowed(access, clean, False, links, hidden) or brain.file_allowed(access, clean, True, links, hidden)):
        top = clean.rsplit("/", 1)[0] if "/" in clean else clean
        raise Denied(f"Your access doesn't let you read `store:{clean}` "
                     f"(ask with `request_access(what='files', value='{top}/**')`).")
    entry = next((e for e in await brains.files.list(access.owner, folder) if e["name"] == name), None)
    if entry is None:
        raise HTTPException(404, f"Not found: `store:{clean}`.")
    if entry["type"] != "directory" and not brain.file_allowed(access, clean, False, links, hidden):
        raise Denied(f"Your access doesn't let you read `store:{clean}`.")
    files, truncated = await _readable_files(access, brain, clean, entry, links, hidden)
    brain._log(access, "files_list", [f"store:{clean}"], f"{len(files)} files")
    return {"path": clean, "type": "folder" if entry["type"] == "directory" else "file",
            "files": files, "truncated": truncated, "max_size": MAX_DOWNLOAD}


# ── one-time transfer links (`download_file` / `upload_file`): the bytes skip the model ──

MAX_ZIP = 500 * 1024 * 1024


async def _link_access(link) -> tuple[Access, object]:
    """The grant behind a link as it stands now: a revoked grant's (or a deleted account's) links stop
    working at once."""
    grant = brains.grants.current(link.owner, link.grant_id)
    if grant is None or not await owners.exists(link.owner):
        raise HTTPException(403, "The access that made this link no longer exists.")
    return Access(owner=link.owner, grant=grant), brains.get(link.owner)


def _take_link(token: str, mode: str):
    from .transfers import LinkError

    try:
        return brains.transfers.take(token, mode)
    except LinkError as e:
        raise HTTPException(410 if "expired" in str(e) or "used" in str(e) else 404, str(e)) from None


@app.get("/files/t/{token}")
async def link_download(token: str):
    """A download link: the file's bytes (with `X-SHA256`), or a folder as a zip with a SHA256SUMS
    inside. Permissions are checked again now, as the grant stands."""
    link = _take_link(token, "download")
    access, brain = await _link_access(link)
    clean, folder, name = clean_store_file_path(link.path)
    entry = next((e for e in await brains.files.list(access.owner, folder) if e["name"] == name), None)
    if entry is None:
        raise HTTPException(404, f"Not found: `store:{clean}`.")
    if entry["type"] != "directory":
        if not brain.file_allowed(access, clean):
            raise Denied(f"Your access doesn't let you read `store:{clean}`.")
        data, info = await brains.files.download(access.owner, clean, max_bytes=MAX_DOWNLOAD)
        brain._log(access, "file_download", [f"store:{info['path']}"], f"{info['size']} B (link)")
        return Response(content=data, media_type=info["mime_type"], headers=_file_headers(info["name"], info["size"], info["sha256"]))
    files, truncated = await _readable_files(access, brain, clean, entry)
    if not files:
        raise HTTPException(404, f"Nothing in `store:{clean}` your access can read.")
    from fastapi.responses import StreamingResponse

    return StreamingResponse(_zip_stream(access, brain, clean, name, files, truncated), media_type="application/zip",
                             headers={"Content-Disposition": _file_headers(f"{name}.zip", 0, "")["Content-Disposition"],
                                      "Cache-Control": "no-store", "X-Files": str(len(files))})


class _ZipSink:
    """Where zipfile writes as it goes: what's written is handed out and dropped (no seeking, so zipfile
    puts each file's size after its data), so a folder streams with one file in memory at a time."""

    def __init__(self):
        self.buf = bytearray()
        self.pos = 0

    def write(self, data) -> int:
        self.buf += data
        self.pos += len(data)
        return len(data)

    def tell(self) -> int:
        return self.pos

    def flush(self) -> None:
        pass

    def take(self) -> bytes:
        out = bytes(self.buf)
        self.buf.clear()
        return out


async def _zip_stream(access: Access, brain, clean: str, name: str, files: list[dict], truncated: bool):
    """A folder as a zip, sent while it's made: the first bytes leave at once (a proxy in front gives up on
    an answer that takes minutes to start), each file read from Store only when its turn comes."""
    import zipfile

    sink = _ZipSink()
    sums, skipped, total = [], [], 0
    with zipfile.ZipFile(sink, "w", compression=zipfile.ZIP_STORED, allowZip64=True) as z:
        for f in files:
            if (f.get("size") or 0) > MAX_DOWNLOAD:
                skipped.append(f"{f['rel']}: bigger than {MAX_DOWNLOAD >> 20} MB")
                continue
            if total + (f.get("size") or 0) > MAX_ZIP:
                skipped.append(f"{f['rel']}: the zip reached {MAX_ZIP >> 20} MB")
                continue
            try:
                data, info = await brains.files.download(access.owner, f["path"], max_bytes=MAX_DOWNLOAD)
            except SourceError as e:
                skipped.append(f"{f['rel']}: {e}")
                continue
            z.writestr(f"{name}/{f['rel']}", data)
            total += len(data)
            sums.append(f"{info['sha256']}  {f['rel']}")
            yield sink.take()
        z.writestr(f"{name}/SHA256SUMS", "\n".join(sums) + "\n")
        if skipped or truncated:
            z.writestr(f"{name}/NOT-INCLUDED.txt",
                       "\n".join(skipped + (["(more files than one zip takes)"] if truncated else [])) + "\n")
    yield sink.take()
    brain._log(access, "file_download", [f"store:{clean}/"], f"{len(sums)} files, {total} B (zip link)")


@app.api_route("/files/t/{token}", methods=["PUT", "POST"])
async def link_upload(token: str, request: Request, name: str = Query(default=""), mtime: float | None = Query(default=None)):
    """An upload link: the raw body (or a multipart `file`) becomes the file the link names. A folder
    link takes any number of files until it expires, each named by `?name=` (a path inside the folder)
    or by the multipart filename."""
    link = _take_link(token, "upload")
    try:
        access, brain = await _link_access(link)
        ctype = (request.headers.get("content-type") or "").lower()
        raw_cl = request.headers.get("content-length")
        if raw_cl and raw_cl.isdigit() and int(raw_cl) > MAX_UPLOAD + (1024 * 1024 if ctype.startswith("multipart/form-data") else 0):
            raise HTTPException(413, f"File is too big (max {MAX_UPLOAD >> 20} MB).")
        buf = bytearray()
        fname = ""
        if ctype.startswith("multipart/form-data"):
            form = await request.form()
            upload = form.get("file")
            if upload is None or not hasattr(upload, "read"):
                raise HTTPException(400, "Send the file in the `file` multipart field (curl -F file=@name).")
            fname = Path(getattr(upload, "filename", "") or "").name
            while chunk := await upload.read(1024 * 1024):
                if len(buf) + len(chunk) > MAX_UPLOAD:
                    raise HTTPException(413, f"File is too big (max {MAX_UPLOAD >> 20} MB).")
                buf.extend(chunk)
        else:
            async for chunk in request.stream():
                if len(buf) + len(chunk) > MAX_UPLOAD:
                    raise HTTPException(413, f"File is too big (max {MAX_UPLOAD >> 20} MB).")
                buf.extend(chunk)
        if link.folder:
            rel = (name or fname).strip().strip("/")
            if not rel:
                raise HTTPException(400, "This link is for a folder: name the file with `?name=<file>` or send it as multipart.")
            target = f"{link.path}/{rel}" if link.path else rel
        else:
            target = link.path
        clean, _, _ = clean_store_file_path(target)
        if link.folder and not clean.startswith(link.path.strip("/") + "/"):
            raise HTTPException(400, "The file must go inside the link's folder.")
        if not brain.file_write_allowed(access, clean):
            raise Denied(f"Your access doesn't let you upload to `store:{clean}`.")
        return await _save_upload(access, brain, clean, bytes(buf), link.overwrite, mtime, link.purpose)
    except BaseException:
        if not link.folder:
            brains.transfers.release(link)  # a failed one-file upload can be tried again with the same link
        raise


def _file_headers(name: str, size: int, sha: str) -> dict:
    ascii_name = name.encode("ascii", "replace").decode("ascii").replace('"', "_")
    return {
        "Content-Disposition": f'attachment; filename="{ascii_name}"; filename*=UTF-8\'\'{urllib.parse.quote(name)}',
        "Content-Length": str(size),
        "X-SHA256": sha,
        "X-Content-Type-Options": "nosniff",
        "Cache-Control": "no-store",
    }


# ── share links (public) and their management ──

@app.get("/b/{token}", response_class=PlainTextResponse)
async def open_link(token: str, request: Request):
    if brains.shares.limited(client_ip(request)):
        raise HTTPException(429, "Too many requests.")
    found = brains.shares.find(token)
    if not found or not await owners.exists(found[0].owner):
        raise HTTPException(404, "This link doesn't exist, expired or was revoked.")
    share, snapshot = found
    text = brains.get(share.owner).share_pack(share, snapshot)
    brains.grants.log(share.owner, None, "share_view", [share.branch], f"{share.code} · {client_ip(request) or ''}")
    return PlainTextResponse(text, media_type="text/markdown; charset=utf-8",
                             headers={"X-Robots-Tag": "noindex, nofollow", "Cache-Control": "no-store"})


class ShareIn(BaseModel):
    branch: str
    title: str | None = None
    intro: str = ""
    days: float | None = None
    max_views: int | None = None
    frozen: bool = False


@app.get("/api/shares")
def list_shares(access: Access = Depends(owner)):
    return [s.public() for s in brains.shares.list(access.owner)]


@app.get("/api/shares/preview", response_class=PlainTextResponse)
def preview_share(branch: str, intro: str = "", access: Access = Depends(owner)):
    from .shares import Share
    fake = Share("preview", access.owner, "PREVIEW", branch.strip("/"), "", intro, time.time(), None, None, 0, None, None, False)
    return brain_of(access).share_pack(fake)


@app.post("/api/shares")
def create_share(body: ShareIn, access: Access = Depends(recent_owner)):
    brain = brain_of(access)
    branch = body.branch.strip("/")
    if branch:
        brain.list(access, branch)  # refuses a branch that doesn't exist
    from .shares import Share
    snapshot = None
    if body.frozen:
        fake = Share("x", access.owner, "x", branch, "", body.intro, time.time(), None, None, 0, None, None, False)
        snapshot = brain.share_pack(fake)
    expires = time.time() + body.days * 86400 if body.days else None
    title = (body.title or brain._title_of(branch)).strip()
    share, token = brains.shares.create(access.owner, branch, title, body.intro, expires, body.max_views, snapshot)
    return share.public() | {"url": f"{PUBLIC_URL}/share/b/{token}", "token": token}


@app.delete("/api/shares/{sid}")
def revoke_share(sid: str, access: Access = Depends(owner)):
    brains.shares.revoke(access.owner, sid)
    return {"revoked": sid}


# ── the local copy and the AI tools on each computer ──

@app.get("/api/export")
def export(access: Access = Depends(owner)):
    return brain_of(access).export(access)


@app.get("/api/agent-instructions", response_class=PlainTextResponse)
def agent_instructions(access: Access = Depends(owner)):
    return brain_of(access).agent_instructions()


# ── the panel's first screen: everything at a glance ──

_activity_cache: dict[tuple[str, str], tuple[float, dict]] = {}


def _repo_activity(owner_: str, name: str) -> dict | None:
    """Last commit and commits per week (12 weeks) of a mirrored repo, cached 10 minutes."""
    hit = _activity_cache.get((owner_, name))
    if hit and hit[0] > time.time():
        return hit[1]
    try:
        log = brains.repos.log(owner_, name, None, 400)
    except Exception:
        return None
    weeks = [0] * 12
    now = time.time()
    for c in log:
        t = time.mktime(time.strptime(c["date"], "%Y-%m-%d"))
        w = int((now - t) // (7 * 86400))
        if 0 <= w < 12:
            weeks[11 - w] += 1
    out = {"repo": name, "last": log[0] if log else None, "weeks": weeks, "total": len(log)}
    _activity_cache[(owner_, name)] = (time.time() + 600, out)
    return out


@app.get("/api/dashboard")
def dashboard(access: Access = Depends(owner)):
    brain = brain_of(access)
    rows = brain.index.all()
    by_path = {r["path"]: r for r in rows}
    mirrored = {r.name for r in brains.repos.list(access.owner) if r.head}
    groups = []
    for parent in ("projects", "udc"):
        for r in rows:
            parts = r["path"].split("/")
            if len(parts) != 3 or parts[0] != parent or parts[2] != parts[1] + ".md":
                continue
            folder = f"{parts[0]}/{parts[1]}"
            inside = [x for x in rows if x["path"].startswith(folder + "/")]
            sources = json.loads(r["sources"] or "[]")
            repo = next((s[5:] for s in sources if s.startswith("repo:")), None)
            groups.append({
                "kind": parent, "path": folder, "title": r["title"], "summary": r["summary"], "notes": len(inside),
                "updated": max((x["updated"] or "" for x in inside), default=""),
                "sources": sources, "activity": _repo_activity(access.owner, repo) if repo in mirrored else None,
            })
    groups.sort(key=lambda g: ((g["activity"] or {}).get("last") or {}).get("date") or g["updated"] or "", reverse=True)
    t_data = brain.tasks_list(access, state="open", include_inbox=True, hide_waiting=True)
    return {
        "status": status(access),
        "upcoming": brain.upcoming(access, 30),
        "tasks": t_data["tasks"][:8],
        "tasks_counts": t_data["counts"],
        "groups": groups,
        "recent": [r.__dict__ for r in brain.vault.history(limit=14)],
        "ais": [{"id": g.id, "name": g.name, "kind": g.kind, "last_used": g.last_used} for g in brains.grants.list(access.owner) if g.active],
        "inbox": sum(1 for r in rows if r["path"].startswith("inbox/") and not N.is_folder_note(r["path"]) and r["status"] != "superseded"),
        "me": by_path.get(N.folder_note("me"))["summary"] if by_path.get(N.folder_note("me")) else None,
    }


# ── records: numbers attached to a note (the panel's charts; HealthKit later) ──

class RecordIn(BaseModel):
    note: str | None = None
    data: dict | None = None
    at: str | None = None
    key: str | None = None      # its id where it came from (a HealthKit sample's UUID): adding is idempotent
    source: str | None = None   # who logged it, when it's the owner's own device (e.g. "HealthKit")


def _fields_json(fields) -> list[dict]:
    return [{"name": f.name, "type": f.type, "optional": f.optional, "choices": list(f.choices), "spec": f.spec}
            for f in fields]


@app.get("/api/records")
def records_series(access: Access = Depends(owner)):
    """Every note with records: its fields, how many entries and the latest."""
    return brain_of(access).series(access)


@app.get("/api/records/entries")
def records_entries(note: str, since: str | None = None, until: str | None = None, group: str | None = None,
                    limit: int = Query(200, ge=1, le=500), access: Access = Depends(owner)):
    res = brain_of(access).record_list(access, note, since, until, group, limit)
    return res | {"fields": _fields_json(res["fields"])}


@app.post("/api/records")
def records_add(body: RecordIn, access: Access = Depends(owner)):
    res = brain_of(access).log_record(access, body.note, body.data, body.at, key=body.key, source=body.source)
    return {"path": res["path"], "entry": res["entry"], "action": res["action"]}


@app.delete("/api/records/by-key")
def records_delete_by_key(note: str, key: str, source: str | None = None, access: Access = Depends(owner)):
    """The source deletes what it sent (a weight removed in the Health app): by its own key. Absent is fine."""
    res = brain_of(access).log_record(access, note, None, None, key=key, source=source, delete=True)
    return {"path": res["path"], "entry": res["entry"], "action": res["action"]}


@app.patch("/api/records/{record_id}")
def records_correct(record_id: str, body: RecordIn, access: Access = Depends(owner)):
    res = brain_of(access).log_record(access, None, body.data, body.at, record_id)
    return {"path": res["path"], "entry": res["entry"]}


@app.delete("/api/records/{record_id}")
def records_delete(record_id: str, access: Access = Depends(owner)):
    res = brain_of(access).log_record(access, None, None, None, record_id, delete=True)
    return {"path": res["path"], "entry": res["entry"]}


@app.get("/api/records/changes")
def records_changes(note: str, limit: int = Query(50, ge=1, le=200), access: Access = Depends(owner)):
    return brain_of(access).record_changes(access, note, limit)


@app.post("/api/records/changes/{change_id}/undo")
def records_undo(change_id: int, access: Access = Depends(owner)):
    return brain_of(access).undo_record_change(access, change_id)


# ── calendar: events in calendars that are notes (the panel's Calendar screen, the .ics feed) ──

class EventIn(BaseModel):
    calendar: str | None = None
    title: str | None = None
    start: str | None = None
    end: str | None = None
    all_day: bool | None = None
    kind: str | None = None
    location: str | None = None
    notes: str | None = None
    checkpoint: bool | None = None
    repeat: dict | None = None
    scope: str | None = None


def _event_changes(body: EventIn) -> dict:
    return body.model_dump(exclude_unset=True, exclude={"calendar", "scope"})


@app.get("/api/calendars")
def calendars_list(access: Access = Depends(owner)):
    return brain_of(access).calendars(access)


class CalendarIn(BaseModel):
    title: str | None = None
    color: str | None = None
    private: bool | None = None
    path: str | None = None


@app.post("/api/calendars")
def calendars_new(body: CalendarIn, access: Access = Depends(owner)):
    return brain_of(access).create_calendar(access, body.title or "", body.color or "blue", bool(body.private))


@app.patch("/api/calendars")
def calendars_change(body: CalendarIn, access: Access = Depends(owner)):
    return brain_of(access).update_calendar(access, body.path or "", body.title, body.color, body.private)


@app.get("/api/calendar")
async def calendar_view(start: str | None = None, days: int = Query(7, ge=1, le=62), access: Access = Depends(owner)):
    if brains.grade.is_configured(access.owner):
        try:
            await brains.grade.fetch(access.owner)
        except GradeError:
            pass
    return brain_of(access).calendar_view(access, start, days)


@app.post("/api/calendar/events")
async def calendar_add(body: EventIn, access: Access = Depends(owner)):
    if (body.calendar or "").strip().lower() in ("grade", "grade:"):
        return await brains.grade.save_calendar_event(access.owner, None, _event_changes(body), body.scope)
    return brain_of(access).save_event(access, None, body.calendar, _event_changes(body))


@app.patch("/api/calendar/events/{event_id:path}")
async def calendar_change(event_id: str, body: EventIn, access: Access = Depends(owner)):
    if event_id.startswith(("gr_d_", "gr_c_")):
        return await brains.grade.save_calendar_event(access.owner, event_id, _event_changes(body), body.scope)
    return brain_of(access).save_event(access, event_id, body.calendar, _event_changes(body), body.scope)


@app.delete("/api/calendar/events/{event_id:path}")
async def calendar_delete(event_id: str, scope: str | None = None, access: Access = Depends(owner)):
    if event_id.startswith(("gr_d_", "gr_c_")):
        return await brains.grade.save_calendar_event(access.owner, event_id, None, scope, delete=True)
    return brain_of(access).save_event(access, event_id, None, None, scope, delete=True)


@app.get("/api/calendar/changes")
def calendar_changes(limit: int = Query(50, ge=1, le=200), access: Access = Depends(owner)):
    return brain_of(access).calendar_changes(access, limit)


@app.post("/api/calendar/changes/{change_id}/undo")
def calendar_undo(change_id: int, access: Access = Depends(owner)):
    try:
        return brain_of(access).undo_calendar_change(access, change_id)
    except KeyError:
        raise HTTPException(404, "No such change.")


class FeedIn(BaseModel):
    name: str = "TPCloud"
    calendars: list[str] = []   # note ids; empty = every Brain calendar (Grade only if included)
    include_grade: bool = False


def _feed_links(token: str) -> dict:
    url = f"{PUBLIC_URL}/brain/cal/{token}.ics"
    return {"url": url, "webcal": "webcal://" + url.split("://", 1)[-1]}


@app.get("/api/calendar/feeds")
def calendar_feeds(access: Access = Depends(owner)):
    return [f.__dict__ for f in brain_of(access).calendar.feeds(access.owner)]


@app.post("/api/calendar/feeds")
def calendar_feed_new(body: FeedIn, access: Access = Depends(recent_owner)):
    """A private subscription link (shown only now): whoever has it sees those calendars."""
    cals = list(body.calendars or [])
    if body.include_grade and GRADE_CAL_ID not in cals:
        cals = (["*", GRADE_CAL_ID] if not cals else [*cals, GRADE_CAL_ID])
    feed, token = brain_of(access).calendar.new_feed(access.owner, body.name, cals)
    return feed.__dict__ | _feed_links(token)


@app.delete("/api/calendar/feeds/{feed_id}")
def calendar_feed_revoke(feed_id: str, access: Access = Depends(owner)):
    brain_of(access).calendar.revoke_feed(access.owner, feed_id)
    return {"revoked": feed_id}


@app.api_route("/cal/{name}", methods=["GET", "HEAD", "OPTIONS"])
async def calendar_feed(name: str, request: Request):
    """The feed itself, for Apple Calendar and the like (they can't sign in: the link is the key).
    Calendar apps check a link before subscribing (HEAD or OPTIONS first): both are answered."""
    if request.method == "OPTIONS":
        return PlainTextResponse("", headers={"Allow": "GET, HEAD, OPTIONS"})
    token = name.removesuffix(".ics")
    probe = brains.get_feed(token)
    if probe is None or not await owners.exists(probe[0]):
        raise HTTPException(404, "No such calendar.")
    owner_, feed = probe
    if GRADE_CAL_ID in (feed.calendars or []) and brains.grade.is_configured(owner_):
        try:
            await brains.grade.fetch(owner_)
        except GradeError:
            pass
    body = brains.get(owner_).feed_ics(feed)
    headers = {"Cache-Control": "no-cache", "Content-Disposition": 'inline; filename="calendar.ics"'}
    if request.method == "HEAD":
        return PlainTextResponse("", media_type="text/calendar; charset=utf-8", headers=headers | {"Content-Length": str(len(body.encode()))})
    return PlainTextResponse(body, media_type="text/calendar; charset=utf-8", headers=headers)


# ── Grade integration (personal token kept server-side; never exposed to AIs) ──

class GradeIn(BaseModel):
    token: str | None = None
    url: str | None = None


@app.get("/api/grade")
def grade_status(access: Access = Depends(owner)):
    return brains.grade.status(access.owner)


@app.put("/api/grade")
async def grade_save(body: GradeIn, access: Access = Depends(recent_owner)):
    was_configured = brains.grade.is_configured(access.owner)
    brains.grade.configure(access.owner, body.token, body.url)
    try:
        await brains.grade.fetch(access.owner, force=True)
    except GradeError as e:
        if "rejected" in str(e).lower() and not was_configured:
            brains.grade.disconnect(access.owner)
            raise HTTPException(400, str(e))
    return brains.grade.status(access.owner)


@app.post("/api/grade/sync")
async def grade_sync(access: Access = Depends(owner)):
    if not brains.grade.is_configured(access.owner):
        raise HTTPException(400, "Grade isn't connected yet.")
    try:
        await brains.grade.fetch(access.owner, force=True)
    except GradeError:
        pass
    return brains.grade.status(access.owner)


@app.delete("/api/grade")
def grade_disconnect(access: Access = Depends(recent_owner)):
    brains.grade.disconnect(access.owner)
    return {"disconnected": True}


# ── custody: codes kept from the owner (no endpoint here ever returns one) ──

class EscrowIn(BaseModel):
    name: str
    title: str = ""
    about: str = ""


def _escrow_errors(fn):
    from .escrow import EscrowError

    try:
        return fn()
    except EscrowError as e:
        raise HTTPException(400, str(e))


@app.get("/api/escrow")
def escrow_list(access: Access = Depends(owner)):
    from .escrow import PER_DAY, WAIT

    return {"items": brains.escrow.items(access.owner), "requests": brains.escrow.requests(access.owner, 50),
            "wait_minutes": WAIT // 60, "per_day": PER_DAY // 3600,
            "custodians": [g.name for g in brains.grants.list(access.owner) if g.active and g.custody]}


@app.post("/api/escrow")
def escrow_create(body: EscrowIn, access: Access = Depends(owner)):
    return _escrow_errors(lambda: brains.escrow.create(access.owner, body.name, body.title, body.about))


@app.post("/api/escrow/{name}/deposit")
def escrow_deposit_link(name: str, access: Access = Depends(recent_owner)):
    """A one-time link for someone else to type the code in (valid 24 h)."""
    token = _escrow_errors(lambda: brains.escrow.deposit_link(access.owner, name))
    return {"url": f"{PUBLIC_URL}/brain/escrow/d/{token}", "expires_hours": 24}


@app.delete("/api/escrow/{name}")
def escrow_delete(name: str, access: Access = Depends(recent_owner)):
    _escrow_errors(lambda: brains.escrow.delete(access.owner, name))
    return {"deleted": name}


@app.post("/api/escrow/requests/{request_id}/refuse")
def escrow_refuse(request_id: str, access: Access = Depends(owner)):
    brains.escrow.refuse(access.owner, request_id, "cancelled by the owner")
    return {"refused": request_id}


_DEPOSIT_PAGE = """<!doctype html><html lang="es"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex"><title>Guardar un código</title><style>
:root{{color-scheme:light dark;--bg:#f2f2f7;--cell:#fff;--label:#000;--l2:rgba(60,60,67,.6);--accent:#007aff;--red:#ff3b30}}
@media (prefers-color-scheme:dark){{:root{{--bg:#000;--cell:#1c1c1e;--label:#fff;--l2:rgba(235,235,245,.6);--accent:#0a84ff;--red:#ff453a}}}}
body{{margin:0;min-height:100dvh;display:grid;place-items:center;background:var(--bg);color:var(--label);font:17px/1.4 -apple-system,BlinkMacSystemFont,"SF Pro Text",Inter,system-ui,sans-serif}}
main{{width:min(400px,100% - 32px);background:var(--cell);border-radius:26px;padding:26px 22px;box-sizing:border-box}}
h1{{font-size:22px;margin:0 0 8px}}p{{color:var(--l2);font-size:15px;margin:0 0 18px}}
label{{display:block;font-size:13px;font-weight:600;color:var(--l2);margin:0 0 6px}}
input{{width:100%;box-sizing:border-box;font:600 28px ui-monospace,"SF Mono",Menlo,monospace;letter-spacing:.3em;text-align:center;padding:12px;border:0;border-radius:14px;background:var(--bg);color:var(--label);margin:0 0 14px;-webkit-text-security:disc}}
button{{width:100%;height:50px;border:0;border-radius:999px;background:var(--accent);color:#fff;font:600 17px inherit;font-family:inherit}}
.err{{color:var(--red)}}</style></head><body><main>{body}</main></body></html>"""


def _deposit_html(body: str) -> HTMLResponse:
    return HTMLResponse(_DEPOSIT_PAGE.format(body=body), headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})


@app.get("/escrow/d/{token}")
def escrow_deposit_page(token: str):
    item = brains.escrow.deposit_target(token)
    if item is None:
        return _deposit_html("<h1>Enlace no válido</h1><p>Ya se usó o ha caducado. Pide uno nuevo.</p>")
    import html

    return _deposit_html(
        f"<h1>{html.escape(item['title'])}</h1><p>Escribe el código que acabas de poner. Se guarda sin que nadie lo vea "
        f"aquí, y este enlace deja de funcionar al usarlo.</p><form method=post>"
        f"<label for=a>Código</label><input id=a name=code inputmode=numeric autocomplete=off required minlength=4 maxlength=64>"
        f"<label for=b>Otra vez</label><input id=b name=again inputmode=numeric autocomplete=off required minlength=4 maxlength=64>"
        f"<button type=submit>Guardar</button></form>")


@app.post("/escrow/d/{token}")
async def escrow_deposit(token: str, request: Request):
    from .escrow import EscrowError

    form = urllib.parse.parse_qs((await request.body()).decode(errors="replace"))
    code, again = (form.get("code") or [""])[0].strip(), (form.get("again") or [""])[0].strip()
    if code != again:
        return _deposit_html("<h1>No coinciden</h1><p class=err>Los dos códigos son distintos. Vuelve atrás y escríbelo otra vez.</p>")
    try:
        brains.escrow.deposit(token, code)
    except EscrowError as e:
        import html
        return _deposit_html(f"<h1>No se guardó</h1><p class=err>{html.escape(str(e))}</p>")
    return _deposit_html("<h1>Guardado</h1><p>El código está a salvo. Este enlace ya no sirve; puedes cerrar la página.</p>")


# ── monitors and activity (the panel's Tasks and Activity screens) ──

@app.get("/api/monitors")
def monitors_api(state: str | None = "all", access: Access = Depends(owner)):
    return brain_of(access).monitors_list(access, state)


_tracking_cache: dict[str, tuple[float, dict]] = {}


@app.get("/api/tracking")
def tracking(access: Access = Depends(owner)):
    """A year of work, day by day: commits in the mirrored repos, tasks closed and notes written, plus the
    totals per repo and per project or subject. Cached 10 minutes (walking every repo's history)."""
    hit = _tracking_cache.get(access.owner)
    if hit and hit[0] > time.time():
        return hit[1]
    brain = brain_of(access)
    since = time.time() - 371 * 86400
    days: dict[str, dict] = {}

    def bump(d: str, key: str, n: int = 1) -> None:
        days.setdefault(d, {"commits": 0, "tasks": 0, "notes": 0})[key] += n

    repos = []
    for r in brains.repos.list(access.owner):
        if not r.head:
            continue
        try:
            a = brains.repos.daily(access.owner, r.name, since)
        except Exception:
            continue
        for d, n in a["days"].items():
            bump(d, "commits", n)
        repos.append({"name": r.name, "total": a["total"], "year": sum(a["days"].values()), "last": a["last"],
                      "days": a["days"]})
    repos.sort(key=lambda x: (x["year"], x["total"]), reverse=True)

    rows = brain.index.all()
    # Closed tasks are archived and then deleted (DELETE_AFTER_DAYS), so the year's count comes from the
    # history too: every done task still here, plus every one a commit removed, by its `closed` date.
    # A task moved into the archive shows up twice (removed and still here): counted once by name.
    closed: dict[tuple[str, str], str] = {}

    def saw_task(path: str, text: str) -> None:
        meta = N.parse(path, text).meta
        when = str(meta.get("closed") or "")[:10]
        if meta.get("state") == "done" and when:
            closed.setdefault((path.rsplit("/", 1)[-1], when), N.normalize_project(meta.get("project")) or "")

    for r in rows:
        if _is_task_row(r) and r["task_state"] == "done":
            saw_task(r["path"], brain.vault.read(r["path"]) or "")
    head = brain.vault.head()
    if head:
        repo = brain.vault.repo
        for entry in repo.get_walker(include=[head.encode()]):
            c = entry.commit
            if c.author_time < since:
                break
            bump(time.strftime("%Y-%m-%d", time.localtime(c.author_time)), "notes")
            if len(c.parents) != 1:
                continue
            for ch in entry.changes():
                if ch.type == "delete" and ch.old.path.startswith(b"tasks/") and ch.old.path.endswith(b".md"):
                    path = ch.old.path.decode("utf-8", "replace")
                    if not _is_task_inbox(path) and not N.is_folder_note(path):
                        saw_task(path, repo[ch.old.sha].data.decode("utf-8", "replace"))
    closed_by_project: dict[str, list[str]] = {}
    for (_, when), project in closed.items():
        if when >= time.strftime("%Y-%m-%d", time.localtime(since)):
            bump(when, "tasks")
        closed_by_project.setdefault(project, []).append(when)

    by_repo = {x["name"]: x for x in repos}
    groups = []
    for parent in ("projects", "udc"):
        for r in rows:
            parts = r["path"].split("/")
            if len(parts) != 3 or parts[0] != parent or parts[2] != parts[1] + ".md":
                continue
            folder = f"{parts[0]}/{parts[1]}"
            repo = next((s[5:] for s in json.loads(r["sources"] or "[]") if s.startswith("repo:")), None)
            ra = by_repo.get(repo)
            done = [d for p, ds in closed_by_project.items() if p == folder or p.startswith(folder + "/") for d in ds]
            groups.append({
                "kind": parent, "path": folder, "title": r["title"], "summary": r["summary"],
                "notes": sum(1 for x in rows if x["path"].startswith(folder + "/")),
                "updated": max((x["updated"] or "" for x in rows if x["path"].startswith(folder + "/")), default=""),
                "repo": repo if ra else None, "commits_year": ra["year"] if ra else 0, "commits": ra["total"] if ra else 0,
                "last": ra["last"] if ra else None, "days": ra["days"] if ra else {},
                "tasks_done": len(done), "tasks_open": sum(1 for x in rows if _is_task_row(x) and x["project"] and (x["project"] == folder or x["project"].startswith(folder + "/")) and (x["task_state"] or "todo") in ("todo", "doing")),
            })
    out = {"days": days, "repos": [{k: v for k, v in x.items()} for x in repos], "groups": groups,
           "notes": len(rows), "today": time.strftime("%Y-%m-%d")}
    _tracking_cache[access.owner] = (time.time() + 600, out)
    return out
