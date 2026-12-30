import base64
import hashlib
import ipaddress
import os
import uuid
from xml.sax.saxutils import escape
from functools import lru_cache
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException
from fastapi.responses import Response

from config import ADDRESSES, CA_CERT, LOCAL_ADDRESSES, MODULES, NETWORK_ID, NETWORK_NAME, VERSION
from routes.modules import external_modules

router = APIRouter(prefix="/auth")

# Bumped only when the card changes in a way older apps can't read.
CARD_VERSION = 1


def address_kind(url: str) -> str:
    """local (only reachable at home), tailscale or public, so an app knows which to try first."""
    if url in LOCAL_ADDRESSES:
        return "local"
    host = urlsplit(url).hostname or ""
    if host.endswith(".ts.net"):
        return "tailscale"
    if host.endswith(".local") or host == "localhost" or "." not in host:
        return "local"
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return "public"
    if ip in ipaddress.ip_network("100.64.0.0/10"):
        return "tailscale"
    return "local" if ip.is_private or ip.is_loopback or ip.is_link_local else "public"


def _ca_fingerprint(path: str) -> str | None:
    """SHA-256 of the CA certificate's DER bytes, the same value `openssl x509 -fingerprint`
    gives, as lowercase hex. The gateway makes the certificate after auth starts, so it's looked
    for on every call and read again only when it changes."""
    if not path:
        return None
    try:
        mtime = os.stat(path).st_mtime_ns
    except OSError:
        return None
    return _fingerprint_of(path, mtime)


@lru_cache(maxsize=4)
def _fingerprint_of(path: str, mtime: int) -> str | None:
    try:
        pem = open(path).read()
    except OSError:
        return None
    body = pem.split("-----BEGIN CERTIFICATE-----", 1)[-1].split("-----END CERTIFICATE-----", 1)[0]
    try:
        der = base64.b64decode("".join(body.split()), validate=True)
    except ValueError:
        return None
    return hashlib.sha256(der).hexdigest() if der else None


@router.get("/network")
def network_card():
    """What an app needs to add this network: who it is, where it answers and which certificate
    its local addresses use. Public: it's read before anyone signs in (also served at
    /.well-known/tpcloud)."""
    return {
        "tpcloud": CARD_VERSION,
        "id": NETWORK_ID,
        "name": NETWORK_NAME,
        "version": VERSION,
        "addresses": [{"url": url, "kind": address_kind(url)} for url in ADDRESSES],
        "modules": MODULES,
        # Installed external modules (name, title, icon, path): the apps show their cards.
        "external_modules": [{k: m[k] for k in ("name", "title", "icon", "tint", "path")} for m in external_modules(is_admin=False)],
        "ca_sha256": _ca_fingerprint(CA_CERT),
    }


@router.get("/network/ca.crt")
def network_ca():
    """The host's own certificate authority, for a browser at home to trust once. Public, like
    any CA certificate: it lets nobody in, it only lets devices check this host."""
    try:
        pem = open(CA_CERT).read() if CA_CERT else ""
    except OSError:
        pem = ""
    if "BEGIN CERTIFICATE" not in pem:
        raise HTTPException(status_code=404, detail="This network has no certificate of its own.")
    return Response(
        pem,
        media_type="application/x-x509-ca-cert",
        headers={"Content-Disposition": 'attachment; filename="tpcloud-ca.crt"'},
    )


def _ca_der() -> bytes | None:
    try:
        pem = open(CA_CERT).read() if CA_CERT else ""
    except OSError:
        return None
    if "BEGIN CERTIFICATE" not in pem:
        return None
    body = pem.split("-----BEGIN CERTIFICATE-----", 1)[1].split("-----END CERTIFICATE-----", 1)[0]
    try:
        return base64.b64decode("".join(body.split()), validate=True)
    except ValueError:
        return None


@router.get("/network/ca.mobileconfig")
def network_profile():
    """The same certificate as an Apple configuration profile: on an iPhone, iPad or Mac, one
    download and «Install» makes the browser trust this network's local addresses (the trust
    page at http://<name>.local offers it). Its ids come from the network and the certificate, so
    installing it again replaces the old one instead of piling up."""
    der = _ca_der()
    if not der:
        raise HTTPException(status_code=404, detail="This network has no certificate of its own.")
    fingerprint = hashlib.sha256(der).hexdigest()
    base = f"tpcloud:{NETWORK_ID or 'network'}"
    outer = uuid.uuid5(uuid.NAMESPACE_URL, base)
    inner = uuid.uuid5(uuid.NAMESPACE_URL, f"{base}:ca:{fingerprint}")
    name = escape(NETWORK_NAME or "TPCloud")
    ident = escape((NETWORK_ID or "network").replace("/", "-"))
    data = base64.b64encode(der).decode()
    profile = f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
	<key>PayloadContent</key>
	<array>
		<dict>
			<key>PayloadCertificateFileName</key>
			<string>tpcloud-ca.crt</string>
			<key>PayloadContent</key>
			<data>{data}</data>
			<key>PayloadDescription</key>
			<string>Lets this device open {name} securely at home.</string>
			<key>PayloadDisplayName</key>
			<string>{name}</string>
			<key>PayloadIdentifier</key>
			<string>tpcloud.{ident}.ca</string>
			<key>PayloadType</key>
			<string>com.apple.security.root</string>
			<key>PayloadUUID</key>
			<string>{str(inner).upper()}</string>
			<key>PayloadVersion</key>
			<integer>1</integer>
		</dict>
	</array>
	<key>PayloadDescription</key>
	<string>Trust {name}, your TPCloud, on this device: its pages at home open securely, without warnings.</string>
	<key>PayloadDisplayName</key>
	<string>TPCloud · {name}</string>
	<key>PayloadIdentifier</key>
	<string>tpcloud.{ident}</string>
	<key>PayloadRemovalDisallowed</key>
	<false/>
	<key>PayloadType</key>
	<string>Configuration</string>
	<key>PayloadUUID</key>
	<string>{str(outer).upper()}</string>
	<key>PayloadVersion</key>
	<integer>1</integer>
</dict>
</plist>
"""
    filename = "".join(c if c.isalnum() else "-" for c in (NETWORK_NAME or "tpcloud")).strip("-").lower() or "tpcloud"
    return Response(
        profile,
        media_type="application/x-apple-aspen-config",
        headers={"Content-Disposition": f'attachment; filename="{filename}.mobileconfig"', "Cache-Control": "no-store"},
    )


@router.get("/webauthn")
def webauthn_related_origins():
    """WebAuthn's related origins (also at /.well-known/webauthn): the network's addresses that may
    use passkeys made for RP_ID, e.g. cloud.local using cloud.example.com's. Browsers read it from
    the RP_ID's own host, so this one counts when RP_ID is this network's main address. Modules'
    own origins too (their pages sign with the same passkeys)."""
    from config import MODULE_ORIGINS, ORIGINS

    return {"origins": list(dict.fromkeys(ORIGINS + MODULE_ORIGINS))}
