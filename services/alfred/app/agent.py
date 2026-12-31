"""Alfred's Claude session: Claude Code through the Agent SDK, with the brain and a work folder.

Tools: the brain (MCP); Read, Write, Edit, Glob and Grep, only inside the work folder (where the
files Miguel sends land); and Bash, only inside Claude Code's sandbox (bubblewrap): no network,
writes only to the work folder, the rest of the home folder unreadable, the Claude token hidden.
If the sandbox can't start, Bash doesn't run at all.

One reader takes everything Claude Code sends, so no answer is ever left waiting in the stream: an
answer to a message goes back to whoever asked, and a turn nobody asked for (Claude Code starting
one on its own) goes to `unsolicited`, to be sent to Miguel, instead of being taken later as the
answer to his next message. Background shell tasks, which started such turns, are turned off.

One continuing conversation, kept across restarts: its id is saved after every answer and resumed
at the next start. Claude runs isolated from whoever's account runs the service: no settings,
CLAUDE.md, hooks or MCP servers are read from disk, and its own sessions live in Alfred's data
folder. It signs in with the owner's Claude subscription (CLAUDE_CODE_OAUTH_TOKEN, from
`claude setup-token`)."""

import asyncio
import json
import logging
import os
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path

from claude_agent_sdk import (
    AssistantMessage,
    ClaudeAgentOptions,
    ClaudeSDKClient,
    PermissionResultAllow,
    PermissionResultDeny,
    ResultMessage,
    TextBlock,
    ToolPermissionContext,
    ToolUseBlock,
)

from . import persona
from .config import Config

log = logging.getLogger("alfred.agent")

BRAIN = "brain"
FILE_TOOLS = ("Read", "Write", "Edit", "Glob", "Grep")
TOOLS = [*FILE_TOOLS, "Bash"]


@dataclass
class Answer:
    text: str
    session_id: str | None = None
    tools: list[str] = field(default_factory=list)
    turns: int = 0
    cost_usd: float | None = None
    error: bool = False


class Sessions:
    """Where the current conversation's id is kept."""

    def __init__(self, data_dir: Path):
        self._file = data_dir / "session.json"

    def current(self) -> str | None:
        try:
            return json.loads(self._file.read_text()).get("id") or None
        except (OSError, ValueError):
            return None

    def save(self, session_id: str) -> None:
        tmp = self._file.with_suffix(".tmp")
        tmp.write_text(json.dumps({"id": session_id, "saved": int(time.time())}))
        tmp.replace(self._file)

    def forget(self) -> None:
        self._file.unlink(missing_ok=True)


def inside(path: str, folder: Path) -> bool:
    """Whether a path a tool asked for (relative paths are the work folder's) stays in folder."""
    p = Path(path).expanduser()
    if not p.is_absolute():
        p = folder / p
    try:
        p.resolve().relative_to(folder.resolve())
        return True
    except ValueError:
        return False


def file_guard(work: Path):
    """Claude Code asks this for any tool call not allowed beforehand: file tools only inside the
    work folder, and nothing else."""

    async def check(tool: str, args: dict, _: ToolPermissionContext):
        if tool == "Bash":
            # Sandboxed commands usually pass without asking; one that wants out of the sandbox doesn't.
            if args.get("dangerouslyDisableSandbox"):
                return PermissionResultDeny(message="Commands only run inside the sandbox.")
            return PermissionResultAllow()
        if tool in FILE_TOOLS:
            paths = [args[k] for k in ("file_path", "path", "notebook_path") if isinstance(args.get(k), str)]
            if all(inside(p, work) for p in paths):
                return PermissionResultAllow()
            return PermissionResultDeny(message="Only files inside the work folder can be used.")
        return PermissionResultDeny(message=f"{tool} isn't available to Alfred.")

    return check


# Outside the home folder, what the owner's account reads but a command never needs: TPCloud's
# settings and logs (group `tpcloud`), the system's logs (group `adm`) and the disks' files. A message
# or file from someone else can steer Claude; it mustn't be able to read those into the answer.
PRIVATE = ("/var/lib/tpcloud", "/var/log", "/mnt", "/media", "/srv")


def sandbox(cfg: Config) -> dict:
    home = str(Path.home())
    return {
        "enabled": True,
        "failIfUnavailable": True,
        "autoAllowBashIfSandboxed": True,
        "allowUnsandboxedCommands": False,
        "network": {"allowedDomains": [], "strictAllowlist": True},
        "filesystem": {"denyRead": [home, *PRIVATE], "allowRead": [str(cfg.work_dir), *cfg.readable], "allowWrite": [str(cfg.work_dir)]},
        "credentials": {"envVars": [{"name": "CLAUDE_CODE_OAUTH_TOKEN", "mode": "deny"}]},
    }


def options(cfg: Config, resume: str | None) -> ClaudeAgentOptions:
    servers = {}
    if cfg.brain_url and cfg.brain_token:
        servers[BRAIN] = {"type": "http", "url": cfg.brain_url, "headers": {"Authorization": f"Bearer {cfg.brain_token}"}}
    # The sandbox hides the home folder, so the shell must live outside it.
    # No background shell tasks: their output starts a turn of its own after the answer is sent, and
    # a reminder belongs in the calendar anyway, where it survives a restart.
    env = {"CLAUDE_CONFIG_DIR": str(cfg.claude_dir), "SHELL": "/bin/bash", "CLAUDE_CODE_DISABLE_BACKGROUND_TASKS": "1"}
    token = os.getenv("CLAUDE_CODE_OAUTH_TOKEN_FILE")
    if token:
        env["CLAUDE_CODE_OAUTH_TOKEN"] = Path(token).read_text().strip()
    return ClaudeAgentOptions(
        system_prompt=persona.SYSTEM_PROMPT,
        tools=TOOLS,  # no web, no subagents
        mcp_servers=servers,
        strict_mcp_config=True,
        allowed_tools=[f"mcp__{BRAIN}"],
        can_use_tool=file_guard(cfg.work_dir),  # everything else is decided there
        sandbox=sandbox(cfg),
        setting_sources=[],
        cwd=str(cfg.work_dir),
        env=env,
        model=cfg.model,
        max_turns=cfg.max_turns,
        resume=resume,
    )


class Agent:
    def __init__(self, cfg: Config, unsolicited: Callable[[Answer], Awaitable[None]] | None = None):
        self.cfg = cfg
        self.sessions = Sessions(cfg.data_dir)
        self.unsolicited = unsolicited
        self._client: ClaudeSDKClient | None = None
        self._reader: asyncio.Task | None = None
        self._waiting: asyncio.Future | None = None  # the answer someone is waiting for
        self._waiting_kind = "chat"
        self._turn: Answer | None = None  # the turn being read
        self._turn_asked = False
        self._turn_started = 0.0
        self._last: list[str] = []
        self._cost_total = 0.0  # Claude Code reports the process's running total
        self._usage = cfg.data_dir / "usage.jsonl"
        for d in (cfg.data_dir, cfg.work_dir, cfg.work_dir / "outbox", cfg.claude_dir):
            d.mkdir(parents=True, exist_ok=True)

    async def _connect(self, resume: str | None) -> ClaudeSDKClient:
        client = ClaudeSDKClient(options(self.cfg, resume))
        await client.connect()
        return client

    async def _ensure(self) -> ClaudeSDKClient:
        if self._client is None:
            resume = self.sessions.current()
            try:
                self._client = await self._connect(resume)
            except Exception:
                if resume is None:
                    raise
                log.warning("couldn't resume session %s, starting a new one", resume, exc_info=True)
                self.sessions.forget()
                self._client = await self._connect(None)
            self._cost_total = 0.0
            self._turn = None
            self._reader = asyncio.create_task(self._read(self._client))
        return self._client

    async def reset(self) -> None:
        """A new conversation from the next message (`/nueva`)."""
        await self.close()
        self.sessions.forget()

    async def ask(self, text: str, kind: str = "chat") -> Answer:
        client = await self._ensure()
        loop = asyncio.get_running_loop()
        self._waiting = loop.create_future()
        self._waiting_kind = kind
        try:
            await client.query(persona.stamp(text))
            return await self._waiting
        except Exception:
            # The CLI died or the connection broke: start clean next time, resuming the same session.
            await self.close()
            raise
        finally:
            self._waiting = None

    async def _read(self, client: ClaudeSDKClient) -> None:
        try:
            async for msg in client.receive_messages():
                if self._turn is None:
                    # A turn starts. It answers the message being waited for, unless it began before
                    # that message was sent: Claude Code runs its turns one after another.
                    self._turn = Answer(text="")
                    self._turn_asked = self._waiting is not None and not self._waiting.done()
                    self._turn_started = time.time()
                    self._last = []
                await self._take(msg)
            raise ConnectionError("Claude Code stopped")
        except asyncio.CancelledError:
            raise
        except Exception as e:
            log.warning("reading from Claude Code ended: %s", e)
            if self._waiting is not None and not self._waiting.done():
                self._waiting.set_exception(e)
            self._client = None

    async def _take(self, msg) -> None:
        turn = self._turn
        if isinstance(msg, AssistantMessage):
            texts = [b.text.strip() for b in msg.content if isinstance(b, TextBlock) and b.text.strip()]
            turn.tools += [b.name for b in msg.content if isinstance(b, ToolUseBlock)]
            if texts:
                self._last = texts
            return
        if not isinstance(msg, ResultMessage):
            return
        turn.session_id = msg.session_id
        turn.turns = msg.num_turns
        turn.error = msg.is_error
        if msg.total_cost_usd is not None:
            turn.cost_usd = round(max(msg.total_cost_usd - self._cost_total, 0), 4)
            self._cost_total = msg.total_cost_usd
        # The answer is the last message with text; earlier ones are notes between tool calls.
        turn.text = "\n\n".join(self._last)
        self._turn = None
        if turn.session_id:
            self.sessions.save(turn.session_id)
        asked = self._turn_asked and self._waiting is not None and not self._waiting.done()
        self._record(self._waiting_kind if asked else "unsolicited", turn, time.time() - self._turn_started)
        if asked:
            self._waiting.set_result(turn)
        elif turn.text and self.unsolicited:
            log.info("Claude Code answered without being asked: passing it on")
            try:
                await self.unsolicited(turn)
            except Exception:
                log.exception("couldn't pass on an unsolicited answer")

    def _record(self, kind: str, a: Answer, seconds: float) -> None:
        """What each exchange cost, for the AI usage analysis (no message content)."""
        line = {"ts": int(time.time()), "kind": kind, "turns": a.turns, "seconds": round(seconds, 1),
                "cost_usd": a.cost_usd, "tools": a.tools, "error": a.error}
        try:
            with self._usage.open("a") as f:
                f.write(json.dumps(line) + "\n")
        except OSError:
            log.warning("couldn't write the usage log", exc_info=True)

    async def close(self) -> None:
        if self._reader is not None:
            self._reader.cancel()
            self._reader = None
        if self._client is not None:
            try:
                await self._client.disconnect()
            except Exception:
                log.debug("disconnect failed", exc_info=True)
            self._client = None
