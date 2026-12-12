"""TPCloud as hands: compact host/service/TPHome status and owner-approved actions.

Talks only to local loopback services (`AUTH_SERVICE_URL`, `STORE_SERVICE_URL`, `HOME_SERVICE_URL`)
and the supervisor's Unix socket (`TPCLOUD_STATE_DIR/run/control.sock`). Every side-effecting action
requested by an AI lands as a pending proposal in Brain → Requests and runs only once the owner
approves it.
"""

from __future__ import annotations

import json
import os
import socket
from pathlib import Path
from typing import Any

import httpx

AUTH_SERVICE_URL = os.getenv("AUTH_SERVICE_URL", "http://auth:8000").rstrip("/")
STORE_SERVICE_URL = os.getenv("STORE_SERVICE_URL", "").rstrip("/")
HOME_SERVICE_URL = os.getenv("HOME_SERVICE_URL", "").rstrip("/")
TPCLOUD_STATE_DIR = os.getenv("TPCLOUD_STATE_DIR", "")
BACKUP_STATUS = os.getenv("BRAIN_BACKUP_STATUS", "")
BACKUP_DIRS = [d for d in (os.getenv("BRAIN_BACKUP_DIR", ""), os.getenv("BRAIN_BACKUP_COPY", "")) if d]

ALLOWED_ACTIONS = {
    "backup": "Run a host backup now",
    "renew_ca": "Renew the host's local certificate authority",
    "scene": "Trigger a TPHome scene (target = scene id)",
}


def _control_socket() -> Path | None:
    if not TPCLOUD_STATE_DIR:
        return None
    p = Path(TPCLOUD_STATE_DIR) / "run" / "control.sock"
    return p if p.exists() else None


def control_call(op: str, payload: dict | None = None, timeout: float = 5.0) -> dict | None:
    """Send one JSON-line op to the tpcloud supervisor control socket, or None if unavailable."""
    sock_path = _control_socket()
    if sock_path is None:
        return None
    req = {"op": op, **(payload or {})}
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(timeout)
            s.connect(str(sock_path))
            s.sendall((json.dumps(req) + "\n").encode("utf-8"))
            chunks = []
            while True:
                part = s.recv(65536)
                if not part:
                    break
                chunks.append(part)
                if b"\n" in part:
                    break
        raw = b"".join(chunks).decode("utf-8", "replace").strip()
        return json.loads(raw) if raw else None
    except (OSError, ValueError):
        return None


def read_backup_status() -> dict | None:
    if not BACKUP_STATUS:
        return None
    try:
        with open(BACKUP_STATUS, encoding="utf-8") as f:
            b = json.load(f)
        return {
            "at": b.get("at"),
            "ok": b.get("ok"),
            "last_ok": b.get("last_ok"),
            "detail": b.get("detail"),
            "dirs": list(BACKUP_DIRS),
        }
    except (OSError, ValueError):
        return {"at": None, "ok": None, "last_ok": None, "detail": None, "dirs": list(BACKUP_DIRS)}


async def _probe_health(client: httpx.AsyncClient, url: str) -> bool:
    if not url:
        return False
    try:
        r = await client.get(url)
        return r.status_code < 500
    except httpx.HTTPError:
        return False


async def compact_status() -> dict[str, Any]:
    """Compact snapshot of the TPCloud host, services, backups and TPHome."""
    ctrl = control_call("overview")
    backup = read_backup_status()

    services: dict[str, bool] = {}
    home_summary: dict[str, Any] | None = None

    async with httpx.AsyncClient(timeout=3.0) as client:
        services["auth"] = await _probe_health(client, f"{AUTH_SERVICE_URL}/auth/network")
        if STORE_SERVICE_URL:
            services["store"] = await _probe_health(client, f"{STORE_SERVICE_URL}/api/health")
        if HOME_SERVICE_URL:
            services["home"] = await _probe_health(client, f"{HOME_SERVICE_URL}/api/devices")
            if services["home"]:
                home_summary = await _home_summary(client)

    version = ctrl.get("version") if isinstance(ctrl, dict) else None
    latest = ctrl.get("latest") if isinstance(ctrl, dict) else None
    update_available = latest if (latest and version and latest != version) else None

    return {
        "host": {
            "managed": ctrl is not None,
            "hostname": ctrl.get("hostname") if isinstance(ctrl, dict) else None,
            "version": version,
            "latest": latest,
            "update_available": update_available,
            "modules": ctrl.get("modules") if isinstance(ctrl, dict) else None,
            "disks": ctrl.get("disks") if isinstance(ctrl, dict) else None,
        },
        "version": version,
        "update_available": update_available,
        "services": services,
        "backup": backup,
        "home": home_summary,
    }


async def _home_summary(client: httpx.AsyncClient) -> dict[str, Any]:
    out: dict[str, Any] = {}
    try:
        r = await client.get(f"{HOME_SERVICE_URL}/api/devices")
        if r.status_code == 200:
            devs = r.json() if isinstance(r.json(), list) else r.json().get("devices", [])
            online = sum(1 for d in devs if (d.get("connection") or {}).get("online") is True)
            out["devices"] = {"total": len(devs), "online": online}
            out["firmware"] = _firmware_by_kind(devs)
            out["offline"] = sorted(str(d.get("id")) for d in devs if (d.get("connection") or {}).get("online") is not True)
    except (httpx.HTTPError, ValueError):
        pass
    try:
        r = await client.get(f"{HOME_SERVICE_URL}/api/lights")
        if r.status_code == 200:
            lights = r.json() if isinstance(r.json(), list) else r.json().get("lights", [])
            online = [l for l in lights if (l.get("connection") or {}).get("online") is True]
            lit = [l.get("name") or l.get("id") for l in online if (l.get("state") or {}).get("on") is True]
            out["lights"] = {"total": len(lights), "online": len(online), "on": lit}
    except (httpx.HTTPError, ValueError):
        pass
    try:
        r = await client.get(f"{HOME_SERVICE_URL}/api/scenes")
        if r.status_code == 200:
            scenes = r.json() if isinstance(r.json(), list) else r.json().get("scenes", [])
            out["scenes"] = [{"id": s.get("id"), "name": s.get("name")} for s in scenes[:12]]
    except (httpx.HTTPError, ValueError):
        pass
    return out


_KINDS = {"B": "blinds", "L": "lights", "S": "lights"}


def _firmware_by_kind(devs: list[dict]) -> dict[str, dict[str, list[str]]]:
    """{kind: {firmware version: [device ids]}} from TPHome's device list (ids start with B = blind, L/S = light)."""
    out: dict[str, dict[str, list[str]]] = {}
    for d in devs:
        did = str(d.get("id") or "")
        ver = str((d.get("hardware") or {}).get("firmware_version") or "unknown")
        kind = _KINDS.get(did[:1], "other")
        out.setdefault(kind, {}).setdefault(ver, []).append(did)
    for versions in out.values():
        for ids in versions.values():
            ids.sort()
    return out


def format_status_md(status: dict[str, Any]) -> str:
    h = status.get("host") or {}
    out = ["# TPCloud Host Status", ""]
    if h.get("managed"):
        ver = h.get("version") or "?"
        upd = f" (update available: **{h['update_available']}**)" if h.get("update_available") else " (up to date)"
        out.append(f"- **Host:** {h.get('hostname') or 'tpcloud'} · v{ver}{upd}")
        if h.get("modules"):
            out.append("- **Modules:** " + ", ".join(str(m) for m in h["modules"]))
    else:
        out.append("- **Host:** supervisor control socket not attached (Docker or dev mode).")

    svcs = status.get("services") or {}
    if svcs:
        parts = [f"{k}: {'ok' if v else 'DOWN'}" for k, v in svcs.items()]
        out.append("- **Services:** " + " · ".join(parts))

    b = status.get("backup")
    if b:
        dirs = b.get("dirs") or []
        state = "ok" if b.get("ok") is True else ("FAILED" if b.get("ok") is False else "unknown")
        out.append(f"- **Backup:** {state} · {len(dirs)} disk(s)" + (f" · {b['detail']}" if b.get("detail") else ""))

    home = status.get("home")
    if home:
        bits = []
        if "devices" in home:
            dv = home["devices"]
            bits.append(f"switches {dv['online']}/{dv['total']} online")
            if home.get("offline"):
                bits.append("offline: " + ", ".join(home["offline"][:10]))
        if "lights" in home:
            li = home["lights"]
            on_txt = (", ".join(li["on"][:6]) + ("…" if len(li["on"]) > 6 else "")) if li["on"] else "all off"
            bits.append(f"lights {li['online']}/{li['total']} online ({on_txt})")
        if bits:
            out.append("- **TPHome:** " + " · ".join(bits))
        for kind, versions in sorted((home.get("firmware") or {}).items()):
            parts = []
            for ver, ids in sorted(versions.items()):
                shown = ", ".join(ids) if len(ids) <= 4 else f"{len(ids)} devices"
                parts.append(f"{ver} ({shown})")
            out.append(f"- **Firmware {kind}:** " + " · ".join(parts))
        if home.get("scenes"):
            sc = ", ".join(f"{s['name']} (`{s['id']}`)" for s in home["scenes"])
            out.append(f"- **Scenes:** {sc}")

    return "\n".join(out)


async def execute_action(action: str, target: str | None = None) -> dict[str, Any]:
    """Execute one whitelisted, owner-approved action against the local host or TPHome."""
    action = (action or "").strip().lower()
    if action not in ALLOWED_ACTIONS:
        raise ValueError(f"Unknown action {action!r}. Allowed: {', '.join(ALLOWED_ACTIONS)}.")
    if action == "backup":
        res = control_call("backup")
        if not res or res.get("error"):
            raise RuntimeError((res or {}).get("error") or "Host control socket unavailable.")
        return {"action": "backup", "result": res}
    if action == "renew_ca":
        res = control_call("renew_ca")
        if not res or res.get("error"):
            raise RuntimeError((res or {}).get("error") or "Host control socket unavailable.")
        return {"action": "renew_ca", "result": res}
    if action == "scene":
        if not target or not str(target).strip().isdigit():
            raise ValueError("`scene` action requires a numeric scene id as `target`.")
        if not HOME_SERVICE_URL:
            raise RuntimeError("TPHome service is not enabled on this host.")
        sid = str(target).strip()
        async with httpx.AsyncClient(timeout=5.0) as client:
            r = await client.post(f"{HOME_SERVICE_URL}/api/scenes/{sid}/trigger")
            if r.status_code >= 400:
                raise RuntimeError(f"TPHome returned {r.status_code}: {r.text[:200]}")
            return {"action": "scene", "target": sid, "result": r.json() if r.content else {"ok": True}}
    raise ValueError(f"Unsupported action: {action}")
