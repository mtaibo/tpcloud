import os
from urllib.parse import urlsplit

# The one address every module is served from, e.g. https://cloud.example.com. Each module is a
# path under it (/login, /store, /home…), so the session cookie never has to leave this host.
PUBLIC_URL = os.environ["TPCLOUD_URL"].rstrip("/")

_url = urlsplit(PUBLIC_URL)
ORIGIN = f"{_url.scheme}://{_url.netloc}"

# Passkeys are bound to this. It may be a parent domain of the host (passkeys made back when
# every module had its own subdomain were registered for the bare domain), so it can be overridden.
RP_ID = os.environ.get("RP_ID") or _url.hostname
RP_NAME = os.environ.get("RP_NAME") or "TPCloud"

COOKIE_SECURE = _url.scheme == "https"


def cookie_name(base: str) -> str:
    """Every cookie auth sets goes through here. Under HTTPS, `__Host-` makes the browser refuse
    the cookie unless it is Secure, host-only (no Domain attribute) and on Path=/, so no other
    site or sibling subdomain (`*.example.com`) can plant or overwrite it."""
    return f"__Host-{base}" if COOKIE_SECURE else base


SESSION_COOKIE = cookie_name("tpcloud_session")

# Modules this server runs (store, home, admin…), so clients only show what's there.
MODULES = [m.strip() for m in os.environ.get("TPCLOUD_MODULES", "").split(",") if m.strip()]

# Looking up where a session signs in from sends its IP to ip-api.com, so it's opt-in.
GEOIP = os.environ.get("TPCLOUD_GEOIP") == "1"

# Where to go back to after signing in, kept in a short-lived cookie so the login page's address
# stays a plain /login.
NEXT_COOKIE = cookie_name("tpcloud_next")
# Ties a browser to the QR sign-in it's showing, so only that browser can collect the session.
QR_COOKIE = cookie_name("tpcloud_qr")
# Ties a browser to a cross-address session handoff it started (routes/handoff.py).
HANDOFF_COOKIE = cookie_name("tpcloud_handoff")
# Remembers that this browser has signed in on a local address before (routes/handoff.py).
LOCAL_SEEN_COOKIE = cookie_name("tpcloud_local_seen")

# The network this server is the host of, as /.well-known/tpcloud tells the apps. The id never
# changes once made (the `tpcloud` command writes it); the name is what people see.
NETWORK_ID = os.environ.get("TPCLOUD_NETWORK_ID", "")
NETWORK_NAME = os.environ.get("TPCLOUD_NETWORK_NAME") or _url.hostname or "TPCloud"
VERSION = os.environ.get("TPCLOUD_VERSION", "")
# Which local build this is (`tpcloud update --from`); empty for a release.
BUILD = os.environ.get("TPCLOUD_BUILD", "")

# Every address the network answers on (TPCLOUD_URL first), comma-separated: an app keeps them all
# and uses the fastest it can reach, e.g. the local one at home and the public one elsewhere.
ADDRESSES = list(dict.fromkeys(
    [PUBLIC_URL] + [a.strip().rstrip("/") for a in os.environ.get("TPCLOUD_ADDRESSES", "").split(",") if a.strip()]
))

# The host's own certificate authority (Caddy's, for local addresses), so apps can pin it.
CA_CERT = os.environ.get("TPCLOUD_CA_CERT", "")

# Passkeys belong to RP_ID's domain. Addresses under it use them directly; the others (cloud.local,
# *.ts.net) only through WebAuthn's related origins: the browser reads the list at
# https://<RP_ID>/.well-known/webauthn (served by the gateway when RP_ID is the main address's host,
# see /auth/webauthn) and lets those origins use the passkeys (Safari 18+, Chrome 128+). The browser
# decides which origin may ask; auth accepts any of the network's own.
ORIGINS = list(dict.fromkeys([ORIGIN] + [f"{urlsplit(a).scheme}://{urlsplit(a).netloc}" for a in ADDRESSES[1:]]))

# Modules served at an origin of their own (TPDot), which ask for the network's passkeys there:
# only for the browser's list. Auth's own sign-ins never happen at them.
MODULE_ORIGINS = [o.strip().rstrip("/") for o in os.environ.get("TPCLOUD_MODULE_ORIGINS", "").split(",") if o.strip()]

# Which of them are only reachable at home (the local site's names, whatever they look like:
# cloud.casa is as local as tphome.local), as the `tpcloud` command knows.
LOCAL_ADDRESSES = {a.strip().rstrip("/") for a in os.environ.get("TPCLOUD_LOCAL_ADDRESSES", "").split(",") if a.strip()}


def rp_id_for(host: str) -> str:
    """The name passkeys belong to: always RP_ID, one passkey per person and network. With a
    domain that's the domain (cloud.local signs in with it through a quick visit to the main
    address, see the login page); without one, the main address is the local name (cloud.local),
    so its passkeys are cloud.local's and work with no internet."""
    return RP_ID


def passkey_address_for(host: str) -> str | None:
    """Where passkeys are used when `host` can't use them itself (cloud.local on a network with a
    domain): the main address. None when they work right here."""
    host = (host or "").split(":")[0].strip(".").lower()
    if host == RP_ID or host.endswith("." + RP_ID):
        return None
    return ORIGIN
