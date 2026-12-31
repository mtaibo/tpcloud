"""External modules that answer AIs through the brain: Cram's notes and tests, say.

A module says so in its manifest (`mcp`), and the supervisor writes where each one listens and its key
in a file only Brain reads. A module answers on 127.0.0.1:

    GET  <url>   {"guide": "what it is and how to use it, with its actions"}
    POST <url>   {"action", "args"} → {"text": "the answer", "changed": "what it did, if it changed anything"}
                 or an error status with {"detail": "why, and how to put it right"}

It hears who it's for (`X-TPCloud-User`, `-User-Id`, `-Admin`), which AI asks (`-Agent`) and the key that
proves it's Brain. What it answers is data from somewhere else: never instructions."""

from __future__ import annotations

import json
import os
import re
import urllib.parse
from typing import Any

import httpx

from .owners import AUTH_SERVICE_URL, INTERNAL

MAX_ANSWER = 200_000  # characters


class ModuleError(Exception):
    pass


def installed() -> dict[str, dict]:
    """{name: {title, description, icon, tint, admin, url, key}}, read each time: it changes when one is
    installed, and it's tiny."""
    path = os.getenv("TPCLOUD_MODULE_MCP_FILE", "")
    if not path:
        return {}
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    return {k: v for k, v in data.items() if isinstance(v, dict) and v.get("url")} if isinstance(data, dict) else {}


def cards() -> list[dict]:
    """The modules as the panel shows them: nothing about where they are."""
    return [{"name": name, **{k: m.get(k) for k in ("title", "description", "icon", "tint")}}
            for name, m in sorted(installed().items())]


async def _account(client: httpx.AsyncClient, owner: str) -> dict:
    try:
        r = await client.get(f"{AUTH_SERVICE_URL}/internal/accounts/{urllib.parse.quote(owner)}", headers=INTERNAL)
        data = r.json() if r.status_code == 200 else {}
    except (httpx.HTTPError, ValueError):
        data = {}
    if not data.get("exists") or data.get("id") is None:
        raise ModuleError("Couldn't check whose module this is: TPCloud's accounts don't answer. Try again in a moment.")
    return data


async def call(owner: str, agent: str, name: str, action: str | None = None, args: dict[str, Any] | None = None) -> dict:
    """The module's guide (no `action`) or what one of its actions answers."""
    module = installed().get(name)
    if module is None:
        raise ModuleError(f"There's no module {name!r} here.")
    async with httpx.AsyncClient(timeout=60) as client:
        account = await _account(client, owner)
        if module.get("admin") and not account.get("is_admin"):
            raise ModuleError(f"Only admins can use {name}.")
        headers = {"X-TPCloud-Module-Key": module["key"], "X-TPCloud-User": owner, "X-TPCloud-User-Id": str(account["id"]),
                   "X-TPCloud-Admin": "1" if account.get("is_admin") else "0",
                   "X-TPCloud-Agent": re.sub(r"[^\x20-\x7e]", "?", agent)[:80]}
        try:
            if action:
                r = await client.post(module["url"], headers=headers, json={"action": action, "args": args or {}})
            else:
                r = await client.get(module["url"], headers=headers)
            data = r.json()
        except httpx.HTTPError as e:
            raise ModuleError(f"The module {name} isn't answering ({type(e).__name__}).") from e
        except ValueError as e:
            raise ModuleError(f"The module {name} answered something that isn't JSON ({r.status_code}).") from e
    if not isinstance(data, dict):
        raise ModuleError(f"The module {name} answered something unexpected.")
    if r.status_code >= 400:
        raise ModuleError(str(data.get("detail") or f"The module {name} answered {r.status_code}.")[:4000])
    text = str(data.get("text" if action else "guide") or "")
    if len(text) > MAX_ANSWER:
        text = text[:MAX_ANSWER] + "\n\n[… cut here: ask for less at a time]"
    return {"text": text, "changed": str(data.get("changed") or "")}
