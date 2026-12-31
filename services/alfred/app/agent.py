"""Alfred's Claude session: Claude Code through the Agent SDK, with the brain and a work folder.

Tools: the brain (MCP); Read, Write, Edit, Glob and Grep, only inside the work folder (where the
files Miguel sends land); and Bash, only inside Claude Code's sandbox (bubblewrap): no network,
writes only to the work folder, the rest of the home folder unreadable, the Claude token hidden.
If the sandbox can't start, Bash doesn't run at all.

One continuing conversation, kept across restarts: its id is saved after every answer and resumed
at the next start. Claude runs isolated from whoever's account runs the service: no settings,
CLAUDE.md, hooks or MCP servers are read from disk, and its own sessions live in Alfred's data
folder. It signs in with the owner's Claude subscription (CLAUDE_CODE_OAUTH_TOKEN, from
`claude setup-token`)."""

import json
import logging
import os
import time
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
    env = {"CLAUDE_CONFIG_DIR": str(cfg.claude_dir), "SHELL": "/bin/bash"}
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
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.sessions = Sessions(cfg.data_dir)
        self._client: ClaudeSDKClient | None = None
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
        return self._client

    async def reset(self) -> None:
        """A new conversation from the next message (`/nueva`)."""
        await self.close()
        self.sessions.forget()

    async def ask(self, text: str, kind: str = "chat") -> Answer:
        client = await self._ensure()
        started = time.time()
        last: list[str] = []
        answer = Answer(text="")
        try:
            await client.query(persona.stamp(text))
            async for msg in client.receive_response():
                if isinstance(msg, AssistantMessage):
                    texts = [b.text.strip() for b in msg.content if isinstance(b, TextBlock) and b.text.strip()]
                    answer.tools += [b.name for b in msg.content if isinstance(b, ToolUseBlock)]
                    if texts:
                        last = texts
                elif isinstance(msg, ResultMessage):
                    answer.session_id = msg.session_id
                    answer.turns = msg.num_turns
                    answer.cost_usd = msg.total_cost_usd
                    answer.error = msg.is_error
        except Exception:
            # The CLI died or the connection broke: start clean next time, resuming the same session.
            await self.close()
            raise
        if answer.session_id:
            self.sessions.save(answer.session_id)
        # The answer is the last message with text; earlier ones are notes between tool calls.
        answer.text = "\n\n".join(last)
        self._record(kind, answer, time.time() - started)
        return answer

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
        if self._client is not None:
            try:
                await self._client.disconnect()
            except Exception:
                log.debug("disconnect failed", exc_info=True)
            self._client = None
