"""TPCloud Auth service.

Security contract & checklist for adding/changing features:
  - Brain note: `projects/tpcloud/auth-security`
  - Enforcement: `services/auth/tests/test_auth_invariants.py` (every route MUST be registered in
    the route-policy matrix there, or CI fails).
  - Primitives: `security.py` (passwords, TOTP, tokens, cookies, CSRF, limiters, URL guards).
  - Access tiers: `dependencies.py` (never roll ad-hoc session lookups in routes).
"""

import asyncio
from contextlib import asynccontextmanager
from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse
from sqlmodel import Session as DBSession, select
from database import engine, init_db
from dependencies import require_internal_service
from models import User
from sessions import delete_expired_sessions
from routes.passkey import router as passkey_router
from routes.account import router as account_router
from routes.admin import router as admin_router
from routes.password_auth import router as password_router
from routes.totp import router as totp_router
from routes.flow import router as flow_router
from routes.qr import router as qr_router
from routes.network import router as network_router
from routes.handoff import router as handoff_router
from routes.reauth import router as reauth_router
from routes.modules import router as modules_router
import access_log
import body_limit
import lockout
import home_ip
from config import LOCAL_ADDRESSES, ORIGINS
from security import cross_site

# Expired sessions are deleted at startup and then every hour.
EXPIRED_SESSIONS_SWEEP_SECONDS = 3600


def _sweep_expired_sessions() -> None:
    with DBSession(engine) as db:
        deleted = delete_expired_sessions(db)
    if deleted:
        print(f"Deleted {deleted} expired sessions", flush=True)


async def _sweep_forever() -> None:
    while True:
        await asyncio.sleep(EXPIRED_SESSIONS_SWEEP_SECONDS)
        try:
            await asyncio.to_thread(_sweep_expired_sessions)
        except Exception as e:  # a failed sweep waits for the next one, it never takes auth down
            print(f"Expired sessions sweep failed: {e}", flush=True)


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    _sweep_expired_sessions()
    # Only a network that answers at home needs to know its public address (see home_ip.py).
    if LOCAL_ADDRESSES:
        home_ip.start()
    sweeper = asyncio.create_task(_sweep_forever())
    yield
    sweeper.cancel()

access_log.install()
app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


@app.exception_handler(lockout.Locked)
async def _locked(request, exc: lockout.Locked):
    return lockout.locked_response(exc)


app.include_router(passkey_router)
app.include_router(account_router)
app.include_router(admin_router)
app.include_router(password_router)
app.include_router(totp_router)
app.include_router(flow_router)
app.include_router(qr_router)
app.include_router(network_router)
app.include_router(handoff_router)
app.include_router(reauth_router)
app.include_router(modules_router)

# Sign-in is reached by anyone before any check, and every body here is a small JSON one read
# whole: 256 KB at most (a passkey's attestation is a few KB). Inside the middleware below, so
# the refusal reaches FastAPI as it is rather than inside another task.
app.add_middleware(body_limit.BodyLimit, limit=256 * 1024)


@app.middleware("http")
async def refuse_cross_site_writes(request: Request, call_next):
    """No change is made on behalf of a page from another site, nor from another subdomain of this
    one: SameSite=Lax cookies still go with a same-site subdomain's requests, so a flaw in any of
    them would otherwise act here as whoever is signed in (approve a sign-in, change settings…)."""
    if cross_site(request, ORIGINS):
        return JSONResponse({"detail": "Cross-site request refused"}, status_code=403)
    return await call_next(request)

@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/internal/accounts/{email}")
def account_exists(email: str, _internal: None = Depends(require_internal_service)):
    """For other services on this machine (Brain): whether an account still exists, so the grants
    and tokens of a deleted one stop working, and who it is for an external module it calls. Outside /auth on purpose: the gateway only forwards
    /auth/*, and anything that came through a proxy is refused."""
    with DBSession(engine) as db:
        user = db.exec(select(User).where(User.email == email.strip().lower())).first()
        if user is None:
            return {"exists": False}
        return {"exists": True, "id": user.id, "is_admin": user.is_admin}
