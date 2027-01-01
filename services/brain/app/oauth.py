"""OAuth 2.1 for MCP clients that sign in instead of taking a token (claude.ai, ChatGPT, Gemini…).

What the MCP authorization spec asks of a server: protected-resource metadata (RFC 9728) pointing
at this authorization server, its metadata (RFC 8414), clients registered dynamically (RFC 7591)
or identified by a metadata document at an https URL (Client ID Metadata Documents), the
authorization code flow with PKCE (S256 only), and short access tokens with rotating refresh
tokens. The consent screen is the panel's: the owner signs in to TPCloud as always, sees which app
is asking, and chooses its branches, whether it sees private notes and what it may write. That
choice is a grant like any other, shown and revoked in the panel.
"""

from __future__ import annotations

import base64
import hashlib
import ipaddress
import json
import os
import re
import socket
import sqlite3
import threading
import time
import urllib.parse
from dataclasses import dataclass

import httpx

from .grants import Grants

ACCESS_TTL = 3600
REFRESH_TTL = 90 * 86400
CODE_TTL = 600
REQUEST_TTL = 900
# Anyone on the Internet may register a client. One that never gets the owner's yes is gone after a
# day, and no more than this many wait at once, so registrations can't fill the disk.
UNUSED_CLIENT_TTL = 86400
UNUSED_CLIENTS_MAX = 2000
SCOPE = "brain"

SCHEMA = """
create table if not exists oauth_clients (
    client_id text primary key,
    name text not null,
    redirect_uris text not null,
    kind text not null,
    logo_uri text,
    client_uri text,
    created real not null,
    fetched real
);
create table if not exists oauth_requests (
    id text primary key,
    owner text not null,
    client_id text not null,
    redirect_uri text not null,
    state text,
    code_challenge text not null,
    resource text,
    created real not null
);
create table if not exists oauth_codes (
    hash text primary key,
    owner text not null,
    client_id text not null,
    grant_id text not null,
    redirect_uri text not null,
    code_challenge text not null,
    expires real not null
);
create table if not exists oauth_grants (
    owner text not null,
    client_id text not null,
    grant_id text not null,
    primary key (owner, client_id)
);
"""


class OAuthError(Exception):
    def __init__(self, error: str, description: str = "", status: int = 400):
        super().__init__(description or error)
        self.error = error
        self.description = description
        self.status = status

    def body(self) -> dict:
        out = {"error": self.error}
        if self.description:
            out["error_description"] = self.description
        return out


@dataclass
class Client:
    client_id: str
    name: str
    redirect_uris: list[str]
    kind: str
    logo_uri: str | None = None
    client_uri: str | None = None

    def public(self) -> dict:
        return {"client_id": self.client_id, "name": self.name, "redirect_uris": self.redirect_uris, "kind": self.kind,
                "logo_uri": self.logo_uri, "client_uri": self.client_uri}


def _rand(n: int = 32) -> str:
    return base64.urlsafe_b64encode(os.urandom(n)).decode().rstrip("=")


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def pkce_ok(verifier: str, challenge: str) -> bool:
    if not verifier or not (43 <= len(verifier) <= 128):
        return False
    digest = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    return digest == challenge


def redirect_allowed(uri: str) -> bool:
    """https anywhere; plain http only back to this computer (CLIs listen on localhost); and
    custom schemes of native apps (`cursor://…`), never javascript:/data:."""
    try:
        u = urllib.parse.urlsplit(uri)
    except ValueError:
        return False
    if u.fragment or not u.scheme:
        return False
    if u.scheme == "https":
        return bool(u.hostname)
    if u.scheme == "http":
        return u.hostname in ("localhost", "127.0.0.1", "::1")
    if u.scheme in ("javascript", "data", "file", "vbscript", "about", "blob", "ftp", "ws", "wss"):
        return False
    return bool(re.fullmatch(r"[a-z][a-z0-9+.-]{1,40}", u.scheme))


def kind_of(name: str, *urls: str) -> str:
    text = " ".join([name, *[u or "" for u in urls]]).lower()
    for key, kind in (("claude", "claude"), ("anthropic", "claude"), ("chatgpt", "chatgpt"), ("openai", "chatgpt"),
                      ("gemini", "gemini"), ("google", "gemini"), ("cursor", "cursor"), ("codex", "codex")):
        if key in text:
            return kind
    return "other"


# Where each known app sends the browser back after consent. An app's name is whatever whoever
# registered it wrote, so it's only taken at its word when it goes back to one of these.
KIND_HOSTS = {
    "claude": ("claude.ai", "claude.com", "anthropic.com"),
    "chatgpt": ("chatgpt.com", "openai.com"),
    "codex": ("chatgpt.com", "openai.com"),
    "gemini": ("google.com",),
    "cursor": ("cursor.com", "cursor.sh"),
}


def client_kind(name: str, client_uri: str, redirect_uri: str) -> tuple[str, str | None]:
    """What an app is, and what it only claims to be. An app named «Claude» that sends the code to
    another site is shown as an unknown app that claims to be Claude. Back to this computer (a CLI
    listening on localhost) or to a native app's own scheme, the name is trusted: only software on
    the owner's own device receives that code."""
    claimed = kind_of(name, client_uri, redirect_uri)
    if claimed == "other":
        return claimed, None
    u = urllib.parse.urlsplit(redirect_uri)
    if u.scheme not in ("http", "https"):
        return claimed, None
    host = (u.hostname or "").lower().rstrip(".")
    if u.scheme == "http" or any(host == h or host.endswith("." + h) for h in KIND_HOSTS.get(claimed, ())):
        return claimed, None
    return "other", claimed


def _public_host(host: str) -> bool:
    try:
        infos = socket.getaddrinfo(host, 443, proto=socket.IPPROTO_TCP)
    except OSError:
        return False
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
            ip = ip.ipv4_mapped
        if ip.is_private or ip in ipaddress.ip_network("100.64.0.0/10") or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast or ip.is_unspecified:
            return False
    return True


class OAuth:
    def __init__(self, grants: Grants, public_url: str):
        self.grants = grants
        self.db: sqlite3.Connection = grants.db
        self.lock: threading.RLock = grants.lock
        with self.lock:
            self.db.executescript(SCHEMA)
            if "used" not in {c[1] for c in self.db.execute("pragma table_info(oauth_clients)")}:
                self.db.execute("alter table oauth_clients add column used real")
                # Clients from before the column: the ones with a grant were used.
                self.db.execute("update oauth_clients set used = created where client_id in (select client_id from oauth_grants)")
            now = time.time()
            self.db.execute("delete from oauth_requests where created < ?", (now - REQUEST_TTL,))
            self.db.execute("delete from oauth_codes where expires < ?", (now,))
            self.db.commit()
        self.public_url = public_url.rstrip("/")
        self._registrations: dict[str, list[float]] = {}

    # ── addresses ──

    @property
    def issuer(self) -> str:
        return f"{self.public_url}/brain"

    @property
    def resource(self) -> str:
        return f"{self.public_url}/brain/mcp"

    @property
    def resource_metadata_url(self) -> str:
        return f"{self.issuer}/.well-known/oauth-protected-resource"

    def resource_metadata(self) -> dict:
        return {"resource": self.resource, "authorization_servers": [self.issuer], "scopes_supported": [SCOPE],
                "bearer_methods_supported": ["header"], "resource_name": "Brain"}

    def server_metadata(self) -> dict:
        i = self.issuer
        return {
            "issuer": i,
            "authorization_endpoint": f"{i}/oauth/authorize",
            "token_endpoint": f"{i}/oauth/token",
            "registration_endpoint": f"{i}/oauth/register",
            "revocation_endpoint": f"{i}/oauth/revoke",
            "response_types_supported": ["code"],
            "grant_types_supported": ["authorization_code", "refresh_token"],
            "code_challenge_methods_supported": ["S256"],
            "token_endpoint_auth_methods_supported": ["none"],
            "revocation_endpoint_auth_methods_supported": ["none"],
            "scopes_supported": [SCOPE],
            "client_id_metadata_document_supported": True,
            "authorization_response_iss_parameter_supported": True,
        }

    # ── clients ──

    def register(self, body: dict, ip: str | None) -> dict:
        """Dynamic client registration: public clients only (no secrets), checked redirect URIs."""
        now = time.time()
        key = ip or "?"
        self._registrations = {k: v for k, v in self._registrations.items() if v and v[-1] > now - 3600}
        recent = [t for t in self._registrations.get(key, []) if t > now - 3600]
        if len(recent) >= 30:
            raise OAuthError("invalid_client_metadata", "Too many registrations from this address; try later.", 429)
        with self.lock:
            self.db.execute("delete from oauth_clients where kind = 'registered' and used is null and created < ?",
                            (now - UNUSED_CLIENT_TTL,))
            self.db.commit()
            waiting = self.db.execute("select count(*) from oauth_clients where kind = 'registered' and used is null").fetchone()[0]
        if waiting >= UNUSED_CLIENTS_MAX:
            raise OAuthError("invalid_client_metadata", "Too many registrations waiting; try later.", 429)
        uris = body.get("redirect_uris")
        if not isinstance(uris, list) or not uris or len(uris) > 10:
            raise OAuthError("invalid_redirect_uri", "redirect_uris must list 1 to 10 addresses.")
        for u in uris:
            if not isinstance(u, str) or len(u) > 500 or not redirect_allowed(u):
                raise OAuthError("invalid_redirect_uri", f"Not an allowed redirect address: {u!r}")
        method = body.get("token_endpoint_auth_method", "none")
        if method != "none":
            raise OAuthError("invalid_client_metadata", "Only public clients (token_endpoint_auth_method none) are supported.")
        for gt in body.get("grant_types") or ["authorization_code"]:
            if gt not in ("authorization_code", "refresh_token"):
                raise OAuthError("invalid_client_metadata", f"Unsupported grant type {gt}.")
        name = str(body.get("client_name") or "An app")[:80]
        logo = body.get("logo_uri") if isinstance(body.get("logo_uri"), str) and body["logo_uri"].startswith("https://") else None
        site = body.get("client_uri") if isinstance(body.get("client_uri"), str) and body["client_uri"].startswith("https://") else None
        client_id = "c_" + _rand(18)
        with self.lock:
            self.db.execute("insert into oauth_clients (client_id, name, redirect_uris, kind, logo_uri, client_uri, created)"
                            " values (?,?,?,?,?,?,?)", (client_id, name, json.dumps(uris), "registered", logo, site, now))
            self.db.commit()
        recent.append(now)
        self._registrations[key] = recent
        return {"client_id": client_id, "client_id_issued_at": int(now), "client_name": name, "redirect_uris": uris,
                "token_endpoint_auth_method": "none", "grant_types": ["authorization_code", "refresh_token"],
                "response_types": ["code"], **({"logo_uri": logo} if logo else {}), **({"client_uri": site} if site else {})}

    def client(self, client_id: str) -> Client:
        if client_id.startswith("https://"):
            return self._document_client(client_id)
        with self.lock:
            r = self.db.execute("select * from oauth_clients where client_id = ?", (client_id,)).fetchone()
        if not r:
            raise OAuthError("invalid_client", "Unknown client.", 401)
        return Client(r["client_id"], r["name"], json.loads(r["redirect_uris"]), r["kind"], r["logo_uri"], r["client_uri"])

    def _document_client(self, url: str) -> Client:
        """A client identified by the URL of its metadata document: fetched (public hosts only,
        small, no redirects) and kept for an hour."""
        with self.lock:
            r = self.db.execute("select * from oauth_clients where client_id = ?", (url,)).fetchone()
        if r and r["fetched"] and r["fetched"] > time.time() - 3600:
            return Client(r["client_id"], r["name"], json.loads(r["redirect_uris"]), r["kind"], r["logo_uri"], r["client_uri"])
        u = urllib.parse.urlsplit(url)
        if u.scheme != "https" or not u.hostname or u.fragment or not u.path or u.path == "/":
            raise OAuthError("invalid_client", "A client id URL must be an https address with a path.", 401)
        if not _public_host(u.hostname):
            raise OAuthError("invalid_client", "The client's metadata must be on a public address.", 401)
        try:
            with httpx.Client(timeout=5.0, follow_redirects=False) as http:
                with http.stream("GET", url, headers={"Accept": "application/json"}) as resp:
                    if resp.status_code != 200:
                        raise ValueError(f"status {resp.status_code}")
                    chunks = []
                    total = 0
                    for chunk in resp.iter_bytes(8192):
                        total += len(chunk)
                        if total > 64 * 1024:
                            raise ValueError("document too large")
                        chunks.append(chunk)
                    doc = json.loads(b"".join(chunks).decode("utf-8"))
        except (httpx.HTTPError, ValueError) as e:
            raise OAuthError("invalid_client", f"Couldn't read the client's metadata ({e}).", 401)
        if not isinstance(doc, dict) or doc.get("client_id") != url:
            raise OAuthError("invalid_client", "The client's metadata doesn't name itself.", 401)
        uris = [x for x in doc.get("redirect_uris") or [] if isinstance(x, str) and redirect_allowed(x)]
        if not uris:
            raise OAuthError("invalid_client", "The client's metadata has no usable redirect address.", 401)
        name = str(doc.get("client_name") or u.hostname)[:80]
        logo = doc.get("logo_uri") if isinstance(doc.get("logo_uri"), str) and doc["logo_uri"].startswith("https://") else None
        site = doc.get("client_uri") if isinstance(doc.get("client_uri"), str) and doc["client_uri"].startswith("https://") else None
        with self.lock:
            self.db.execute("insert or replace into oauth_clients (client_id, name, redirect_uris, kind, logo_uri, client_uri,"
                            " created, fetched, used) values (?,?,?,?,?,?,?,?,?)",
                            (url, name, json.dumps(uris), "document", logo, site, time.time(), time.time(), time.time()))
            self.db.commit()
        return Client(url, name, uris, "document", logo, site)

    # ── authorization ──

    def start(self, owner: str, params: dict) -> str:
        """Check an authorization request and keep it for the consent screen. Returns its id.
        Errors before the redirect address is trusted are raised (shown, never redirected)."""
        client_id = params.get("client_id") or ""
        client = self.client(client_id)
        redirect_uri = params.get("redirect_uri") or (client.redirect_uris[0] if len(client.redirect_uris) == 1 else "")
        if redirect_uri not in client.redirect_uris:
            raise OAuthError("invalid_request", "This redirect address isn't one the app registered.")
        if params.get("response_type") != "code":
            raise OAuthError("unsupported_response_type", "Only the authorization code flow is supported.")
        if params.get("code_challenge_method") != "S256" or not params.get("code_challenge"):
            raise OAuthError("invalid_request", "PKCE with S256 is required.")
        resource = params.get("resource")
        if resource and resource.rstrip("/") != self.resource:
            raise OAuthError("invalid_target", f"This server only grants access to {self.resource}.")
        rid = "r_" + _rand(18)
        with self.lock:
            self.db.execute("insert into oauth_requests values (?,?,?,?,?,?,?,?)",
                            (rid, owner, client.client_id, redirect_uri, params.get("state"), params["code_challenge"],
                             resource, time.time()))
            self.db.commit()
        return rid

    def request(self, owner: str, rid: str) -> dict:
        with self.lock:
            r = self.db.execute("select * from oauth_requests where id = ? and owner = ?", (rid, owner)).fetchone()
        if not r or r["created"] < time.time() - REQUEST_TTL:
            raise OAuthError("invalid_request", "This sign-in request expired; start again from the app.", 404)
        client = self.client(r["client_id"])
        existing = self._grant_for(owner, client.client_id)
        g = self.grants.get(owner, existing) if existing else None
        kind, claims = client_kind(client.name, client.client_uri or "", r["redirect_uri"])
        return {"id": rid, "client": client.public(), "redirect_host": urllib.parse.urlsplit(r["redirect_uri"]).netloc
                or r["redirect_uri"].split(":", 1)[0], "kind": kind, "claims": claims,
                "existing": g.public() if g and g.active else None}

    def _grant_for(self, owner: str, client_id: str) -> str | None:
        with self.lock:
            r = self.db.execute("select grant_id from oauth_grants where owner = ? and client_id = ?", (owner, client_id)).fetchone()
        return r["grant_id"] if r else None

    def _take_request(self, owner: str, rid: str) -> sqlite3.Row:
        with self.lock:
            r = self.db.execute("select * from oauth_requests where id = ? and owner = ?", (rid, owner)).fetchone()
            self.db.execute("delete from oauth_requests where id = ?", (rid,))
            self.db.commit()
        if not r or r["created"] < time.time() - REQUEST_TTL:
            raise OAuthError("invalid_request", "This sign-in request expired; start again from the app.", 404)
        return r

    def _redirect(self, uri: str, params: dict) -> str:
        sep = "&" if urllib.parse.urlsplit(uri).query else "?"
        return uri + sep + urllib.parse.urlencode({k: v for k, v in params.items() if v is not None})

    def approve(self, owner: str, rid: str, settings: dict) -> str:
        """The owner said yes with these permissions: make (or update) the app's grant and send
        the app a code. Returns where to send the browser."""
        r = self._take_request(owner, rid)
        client = self.client(r["client_id"])
        kind, _ = client_kind(client.name, client.client_uri or "", r["redirect_uri"])
        fields = {k: settings.get(k) for k in ("allow", "deny", "ceiling", "write", "system")}
        name = (settings.get("name") or client.name).strip()[:80] or client.name
        existing = self._grant_for(owner, client.client_id)
        g = self.grants.get(owner, existing) if existing else None
        if g and g.active:
            g = self.grants.update(owner, g.id, name=name, **{k: v for k, v in fields.items() if v is not None})
        else:
            g = self.grants.create(owner, name, kind=kind, allow=fields["allow"], deny=fields["deny"],
                                   ceiling=fields["ceiling"] or "normal", write=fields["write"] or "none",
                                   system=bool(fields["system"]))
            with self.lock:
                self.db.execute("insert or replace into oauth_grants values (?,?,?)", (owner, client.client_id, g.id))
                self.db.commit()
        code = _rand(32)
        with self.lock:
            self.db.execute("update oauth_clients set used = ? where client_id = ? and used is null", (time.time(), client.client_id))
            self.db.execute("insert into oauth_codes values (?,?,?,?,?,?,?)",
                            (_hash(code), owner, client.client_id, g.id, r["redirect_uri"], r["code_challenge"],
                             time.time() + CODE_TTL))
            self.db.commit()
        self.grants.log(owner, g.id, "connect", [], f"OAuth: {client.name}")
        return self._redirect(r["redirect_uri"], {"code": code, "state": r["state"], "iss": self.issuer})

    def deny(self, owner: str, rid: str) -> str:
        r = self._take_request(owner, rid)
        return self._redirect(r["redirect_uri"], {"error": "access_denied", "state": r["state"], "iss": self.issuer})

    # ── tokens ──

    def token(self, form: dict) -> dict:
        grant_type = form.get("grant_type")
        client_id = form.get("client_id") or ""
        if grant_type == "authorization_code":
            code = form.get("code") or ""
            with self.lock:
                r = self.db.execute("select * from oauth_codes where hash = ?", (_hash(code),)).fetchone()
                self.db.execute("delete from oauth_codes where hash = ?", (_hash(code),))
                self.db.commit()
            if not r or r["expires"] < time.time():
                raise OAuthError("invalid_grant", "The code is unknown, used or expired.")
            if r["client_id"] != client_id:
                raise OAuthError("invalid_grant", "The code was issued to another client.")
            if (form.get("redirect_uri") or r["redirect_uri"]) != r["redirect_uri"]:
                raise OAuthError("invalid_grant", "redirect_uri doesn't match the authorization request.")
            if not pkce_ok(form.get("code_verifier") or "", r["code_challenge"]):
                raise OAuthError("invalid_grant", "PKCE verification failed.")
            resource = form.get("resource")
            if resource and resource.rstrip("/") != self.resource:
                raise OAuthError("invalid_target", f"This server only grants access to {self.resource}.")
            return self._issue(r["owner"], r["grant_id"], client_id, "f_" + _rand(12))
        if grant_type == "refresh_token":
            taken = self.grants.take_refresh(form.get("refresh_token") or "", client_id)
            if not taken:
                raise OAuthError("invalid_grant", "The refresh token is unknown, used, expired or revoked.")
            grant, family = taken
            return self._issue(grant.owner, grant.id, client_id, family or "f_" + _rand(12))
        raise OAuthError("unsupported_grant_type", "Use authorization_code or refresh_token.")

    def _issue(self, owner: str, grant_id: str, client_id: str, family: str) -> dict:
        try:
            access = self.grants.new_token(owner, grant_id, "access", ACCESS_TTL, client_id, family)
            refresh = self.grants.new_token(owner, grant_id, "refresh", REFRESH_TTL, client_id, family)
        except KeyError:
            raise OAuthError("invalid_grant", "This app's access was revoked.")
        return {"access_token": access, "token_type": "Bearer", "expires_in": ACCESS_TTL, "refresh_token": refresh,
                "scope": SCOPE}

    def revoke(self, token: str) -> None:
        if token:
            self.grants.revoke_token(token)

    def forget_client(self, owner: str, grant_id: str) -> None:
        with self.lock:
            self.db.execute("delete from oauth_grants where owner = ? and grant_id = ?", (owner, grant_id))
            self.db.commit()

    def client_of_grant(self, owner: str, grant_id: str) -> dict | None:
        with self.lock:
            r = self.db.execute("select client_id from oauth_grants where owner = ? and grant_id = ?", (owner, grant_id)).fetchone()
        if not r:
            return None
        try:
            return self.client(r["client_id"]).public()
        except OAuthError:
            return None
