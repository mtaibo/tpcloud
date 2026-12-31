"""Alfred: Miguel's assistant on Telegram, answered by Claude with his brain.

Only the owner's Telegram account is answered; anything else is dropped without a reply. Until the
owner's id is set (ALFRED_OWNER_ID), the bot answers nobody and only logs who wrote, so the owner
can read their own id from the log. Messages are handled one at a time, in order."""

import asyncio
import logging
import signal
import time

from . import config
from .agent import Agent
from .telegram import Telegram, TelegramError

log = logging.getLogger("alfred")

TYPING_EVERY = 4.5
HELP = (
    "Soy Alfred. Escríbeme lo que necesites.\n\n"
    "/nueva empieza una conversación nueva\n"
    "/estado cómo estoy"
)


def owner_message(update: dict, owner_id: int | None) -> dict | None:
    """The update's message if it's a private text message from the owner; None otherwise."""
    msg = update.get("message")
    if not msg:
        return None
    sender = (msg.get("from") or {}).get("id")
    chat = msg.get("chat") or {}
    if owner_id is None:
        log.info("message from Telegram user %s ignored: ALFRED_OWNER_ID isn't set yet", sender)
        return None
    if sender != owner_id or chat.get("type") != "private":
        log.warning("message from Telegram user %s (chat %s) ignored: not the owner", sender, chat.get("type"))
        return None
    return msg


class Alfred:
    def __init__(self, cfg: config.Config, telegram: Telegram, agent: Agent):
        self.cfg = cfg
        self.tg = telegram
        self.agent = agent
        self.inbox: asyncio.Queue[dict] = asyncio.Queue()
        self.started = time.time()

    async def poll(self) -> None:
        offset = None
        while True:
            try:
                for update in await self.tg.updates(offset):
                    offset = update["update_id"] + 1
                    msg = owner_message(update, self.cfg.owner_id)
                    if msg:
                        await self.inbox.put(msg)
            except TelegramError as e:
                log.warning("polling failed: %s", e)
                await asyncio.sleep(5)

    async def work(self) -> None:
        while True:
            msg = await self.inbox.get()
            try:
                await self.handle(msg)
            except Exception:
                log.exception("couldn't handle a message")
                await self._say(msg["chat"]["id"], "Algo se ha roto por dentro y no he podido responderte. Prueba otra vez en un momento.")

    async def handle(self, msg: dict) -> None:
        chat = msg["chat"]["id"]
        text = (msg.get("text") or msg.get("caption") or "").strip()
        command = text.split()[0].split("@")[0].lower() if text.startswith("/") else None
        if command in ("/start", "/ayuda", "/help"):
            await self._say(chat, HELP)
        elif command == "/nueva":
            await self.agent.reset()
            await self._say(chat, "Hecho, empezamos de cero. Lo importante sigue en el brain.")
        elif command == "/estado":
            hours = (time.time() - self.started) / 3600
            session = self.agent.sessions.current()
            await self._say(chat, f"Despierto desde hace {hours:.1f} h. Conversación: `{session[:8] if session else 'nueva'}`.")
        elif not text:
            await self._say(chat, "De momento solo entiendo texto. Fotos, PDFs y audios llegan pronto.")
        else:
            answer = await self._with_typing(chat, self.agent.ask(text))
            await self._say(chat, answer.text or "No he sabido qué responder a eso. ¿Me lo dices de otra forma?")

    async def _with_typing(self, chat: int, job):
        task = asyncio.ensure_future(job)
        while not task.done():
            await self.tg.typing(chat)
            await asyncio.wait({task}, timeout=TYPING_EVERY)
        return task.result()

    async def _say(self, chat: int, text: str) -> None:
        try:
            await self.tg.send(chat, text)
        except TelegramError as e:
            log.error("couldn't send a message: %s", e)


async def run() -> None:
    cfg = config.load()
    if not (cfg.brain_url and cfg.brain_token):
        log.warning("BRAIN_MCP_URL or BRAIN_TOKEN missing: Alfred runs without the brain")
    tg = Telegram(cfg.telegram_token)
    agent = Agent(cfg)
    alfred = Alfred(cfg, tg, agent)
    me = await tg.call("getMe")
    log.info("Alfred is up as @%s (owner %s)", me.get("username"), cfg.owner_id or "not set")

    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)
    tasks = [asyncio.create_task(alfred.poll()), asyncio.create_task(alfred.work())]
    await stop.wait()
    for t in tasks:
        t.cancel()
    await agent.close()
    await tg.close()


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)  # its request lines carry the bot token
    asyncio.run(run())


if __name__ == "__main__":
    main()
