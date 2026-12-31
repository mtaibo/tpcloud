"""Alfred: Miguel's assistant on Telegram, answered by Claude with his brain.

Only the owner's Telegram account is answered; anything else is dropped without a reply. Until the
owner's id is set (ALFRED_OWNER_ID), the bot answers nobody and only logs who wrote, so the owner
can read their own id from the log. Messages are handled one at a time, in order; the photos of one
album arrive as several messages and are handled together. Scheduled jobs (scheduler.py) wait in
the same line as messages, so Claude never writes two things at once."""

import asyncio
import logging
import signal
import time
from collections import deque
from datetime import datetime
from logging.handlers import RotatingFileHandler

from . import config, media, scheduler
from .agent import Agent
from .brain import Brain, BrainError
from .persona import TZ
from .telegram import MAX_DOWNLOAD, Telegram, TelegramError

log = logging.getLogger("alfred")

TYPING_EVERY = 4.5
ALBUM_WAIT = 1.5  # an album's photos arrive as separate messages within a moment
LONG_AUDIO = 45  # seconds; whisper on the Pi takes about twice as long as the audio
TICK = 30  # seconds between looks at the schedule
EVENTS_EVERY = 5 * 60  # seconds between reads of today's calendar
HELP = (
    "Soy Alfred. Escríbeme lo que necesites: texto, fotos, PDFs, documentos o audios.\n\n"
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
    def __init__(self, cfg: config.Config, telegram: Telegram, agent: Agent, brain: Brain | None = None,
                 jobs: list[scheduler.Job] | None = None):
        self.cfg = cfg
        self.tg = telegram
        self.agent = agent
        self.brain = brain
        self.jobs = scheduler.JOBS if jobs is None else jobs
        self.state = scheduler.State(cfg.data_dir)
        self.queued: set[str] = set()
        self.events: list = []
        self.events_read = (None, 0.0)  # (day, when)
        self.inbox: asyncio.Queue[dict] = asyncio.Queue()
        self.later: deque[dict] = deque()
        self.started = time.time()
        self.transcribe = media.Transcriber(cfg.whisper_bin, cfg.whisper_model)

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

    async def next_batch(self) -> list[dict]:
        msg = self.later.popleft() if self.later else await self.inbox.get()
        group = msg.get("media_group_id")
        if not group:
            return [msg]
        await asyncio.sleep(ALBUM_WAIT)
        batch = [msg]
        while not self.inbox.empty():
            m = self.inbox.get_nowait()
            (batch if m.get("media_group_id") == group else self.later).append(m)
        return batch

    async def work(self) -> None:
        while True:
            batch = await self.next_batch()
            if "job" in batch[0]:
                await self.run_job(batch[0]["job"])
                continue
            try:
                await self.handle(batch)
            except Exception:
                log.exception("couldn't handle a message")
                await self._say(batch[0]["chat"]["id"], "Algo se ha roto por dentro y no he podido responderte. Prueba otra vez en un momento.")

    # What Alfred says without being asked

    async def schedule(self) -> None:
        if self.cfg.owner_id is None:
            log.warning("no scheduled messages: ALFRED_OWNER_ID isn't set")
            return
        while True:
            try:
                await self.tick(datetime.now(TZ))
            except Exception:
                log.exception("the scheduler's tick failed")
            await asyncio.sleep(TICK)

    async def tick(self, now: datetime) -> None:
        for job in scheduler.due_jobs(self.jobs, self.state, now):
            if job.name not in self.queued:
                self.queued.add(job.name)
                log.info("scheduled job due: %s", job.name)
                await self.inbox.put({"job": job})
        for event in scheduler.due_reminders(await self._today(now), self.state, now):
            log.info("reminder: %s", event.id)
            self.state.remind(scheduler.reminder_key(event), now.date())
            await self._say(self.cfg.owner_id, scheduler.reminder_text(event, now))

    async def _today(self, now: datetime) -> list:
        """Today's events from the brain, read again every few minutes."""
        day, read = self.events_read
        if self.brain and (day != now.date() or time.time() - read >= EVENTS_EVERY):
            try:
                self.events = await self.brain.calendar(now.date())
            except BrainError as e:
                log.warning("couldn't read the calendar: %s", e)
            self.events_read = (now.date(), time.time())  # on failure too: try again in a while
        return self.events

    async def pass_on(self, answer) -> None:
        """A turn Claude Code ran on its own: its words go to Miguel instead of waiting in the stream."""
        if self.cfg.owner_id is not None and answer.text.strip(" .*`") != scheduler.NOTHING:
            await self._say(self.cfg.owner_id, answer.text)

    async def run_job(self, job: scheduler.Job) -> None:
        self.queued.discard(job.name)
        day = datetime.now(TZ).date()
        chat = self.cfg.owner_id
        try:
            answer = await self._with_typing(chat, self.agent.ask(scheduler.job_prompt(job), kind=f"job:{job.name}"))
        except Exception:
            log.exception("scheduled job failed: %s", job.name)
            self.state.tried(job.name, day, done=False)
            return
        text = answer.text.strip()
        if text and text.strip(" .*`") != scheduler.NOTHING:
            await self._say(chat, text)
        else:
            log.info("scheduled job %s: nothing to send", job.name)
        self.state.tried(job.name, day, done=True)

    async def handle(self, batch: list[dict] | dict) -> None:
        batch = batch if isinstance(batch, list) else [batch]
        msg = batch[0]
        chat = msg["chat"]["id"]
        text = next((t for m in batch if (t := (m.get("text") or m.get("caption") or "").strip())), "")
        items = [a for m in batch for a in media.attachments(m)]
        command = text.split()[0].split("@")[0].lower() if text.startswith("/") and not items else None
        if command in ("/start", "/ayuda", "/help"):
            await self._say(chat, HELP)
        elif command == "/nueva":
            await self.agent.reset()
            await self._say(chat, "Hecho, empezamos de cero. Lo importante sigue en el brain.")
        elif command == "/estado":
            hours = (time.time() - self.started) / 3600
            session = self.agent.sessions.current()
            await self._say(chat, f"Despierto desde hace {hours:.1f} h. Conversación: `{session[:8] if session else 'nueva'}`.")
        elif not text and not items:
            await self._say(chat, "Eso todavía no lo entiendo. Mándame texto, fotos, documentos o audios.")
        else:
            answer = await self._with_typing(chat, self._ask(text, items, chat))
            if answer.text:
                await self._say(chat, answer.text)
            files = media.take_outbox(self.cfg.work_dir)
            for f in files:
                try:
                    await self.tg.send_file(chat, f)
                except TelegramError as e:
                    log.error("couldn't send %s: %s", f.name, e)
                    await self._say(chat, f"No he podido enviarte `{f.name}`: {e}")
            if not answer.text and not files:
                await self._say(chat, "No he sabido qué responder a eso. ¿Me lo dices de otra forma?")

    async def _ask(self, text: str, items: list[media.Attachment], chat: int | None = None):
        """Saves what came with the message, transcribes what can be heard, then asks Claude."""
        work = self.cfg.work_dir
        sound = sum(a.duration for a in items if a.is_sound)
        if chat is not None and sound > LONG_AUDIO and self.transcribe.ready:
            length = f"{sound // 60} min {sound % 60:02d} s" if sound >= 60 else f"{sound} s"
            await self._say(chat, f"Lo escucho y te digo: son {length}, dame un momento.")
        for a in items:
            if a.size and a.size > MAX_DOWNLOAD:
                continue
            a.path = await self.tg.download(a.file_id, media.inbox_path(work, a.name))
            if a.is_sound and self.transcribe.ready:
                try:
                    a.transcript = await self.transcribe(a.path)
                except Exception as e:
                    log.warning("couldn't transcribe %s: %s", a.path.name, e)
        media.outbox(work)
        prompt = media.describe(items, work, text) if items else text
        return await self.agent.ask(prompt, kind="files" if items else "chat")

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
    log_to_file(cfg)
    tg = Telegram(cfg.telegram_token)
    agent = Agent(cfg)
    brain = Brain(cfg.brain_url, cfg.brain_token) if cfg.brain_url and cfg.brain_token else None
    alfred = Alfred(cfg, tg, agent, brain)
    agent.unsolicited = alfred.pass_on
    me = await tg.call("getMe")
    log.info("Alfred is up as @%s (owner %s)", me.get("username"), cfg.owner_id or "not set")

    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)
    tasks = [asyncio.create_task(alfred.poll()), asyncio.create_task(alfred.work()), asyncio.create_task(alfred.schedule())]
    await stop.wait()
    for t in tasks:
        t.cancel()
    await agent.close()
    await tg.close()
    if brain:
        await brain.close()


def log_to_file(cfg: config.Config) -> None:
    """Also into the data folder: the owner's account may not be able to read the system journal."""
    cfg.data_dir.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(cfg.data_dir / "alfred.log", maxBytes=1_000_000, backupCount=3)
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    logging.getLogger().addHandler(handler)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)  # its request lines carry the bot token
    asyncio.run(run())


if __name__ == "__main__":
    main()
