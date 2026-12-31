"""The few calls of Telegram's Bot API that Alfred needs, by long polling: the Pi asks Telegram for new
messages, so no port is open and nothing depends on the tunnel."""

import logging
from typing import Any

import httpx

from . import formatting

log = logging.getLogger("alfred.telegram")

POLL_SECONDS = 50


class TelegramError(Exception):
    pass


class Telegram:
    def __init__(self, token: str, client: httpx.AsyncClient | None = None):
        self._base = f"https://api.telegram.org/bot{token}"
        self._http = client or httpx.AsyncClient(timeout=httpx.Timeout(POLL_SECONDS + 15))

    async def call(self, method: str, **params: Any) -> Any:
        try:
            r = await self._http.post(f"{self._base}/{method}", json=params)
        except httpx.HTTPError as e:
            # The URL carries the token: never let it reach a log.
            raise TelegramError(f"{method}: {type(e).__name__}") from None
        body = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
        if not body.get("ok"):
            raise TelegramError(f"{method}: {r.status_code} {body.get('description', '')}".strip())
        return body["result"]

    async def updates(self, offset: int | None) -> list[dict]:
        params: dict[str, Any] = {"timeout": POLL_SECONDS, "allowed_updates": ["message"]}
        if offset is not None:
            params["offset"] = offset
        return await self.call("getUpdates", **params)

    async def typing(self, chat_id: int) -> None:
        try:
            await self.call("sendChatAction", chat_id=chat_id, action="typing")
        except TelegramError:
            pass

    async def send(self, chat_id: int, text: str, silent: bool = False) -> None:
        """Sends Claude's Markdown as formatted pieces; a piece Telegram refuses goes as plain text."""
        for piece in formatting.split(text):
            try:
                await self.call(
                    "sendMessage", chat_id=chat_id, text=formatting.to_html(piece), parse_mode="HTML",
                    disable_notification=silent, link_preview_options={"is_disabled": True},
                )
            except TelegramError as e:
                log.warning("formatted message refused (%s), sending it plain", e)
                await self.call("sendMessage", chat_id=chat_id, text=piece[: formatting.LIMIT],
                                disable_notification=silent)

    async def close(self) -> None:
        await self._http.aclose()
