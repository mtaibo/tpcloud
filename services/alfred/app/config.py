"""Alfred's settings, all from the environment (the service's env file or systemd credentials).

Secrets can come as a value (`X`) or as a file (`X_FILE`, as systemd's LoadCredential hands them),
so they never need to sit in a unit file."""

import os
from dataclasses import dataclass
from pathlib import Path


def _secret(name: str) -> str:
    path = os.getenv(f"{name}_FILE")
    if path:
        return Path(path).read_text().strip()
    return os.getenv(name, "").strip()


@dataclass(frozen=True)
class Config:
    telegram_token: str
    owner_id: int | None
    brain_url: str
    brain_token: str
    data_dir: Path
    model: str | None
    max_turns: int
    whisper_bin: str | None = None
    whisper_model: str | None = None
    readable: tuple[str, ...] = ()

    @property
    def work_dir(self) -> Path:
        return self.data_dir / "work"

    @property
    def claude_dir(self) -> Path:
        return self.data_dir / "claude"


def load() -> Config:
    owner = os.getenv("ALFRED_OWNER_ID", "").strip()
    token = _secret("TELEGRAM_TOKEN")
    if not token:
        raise SystemExit("TELEGRAM_TOKEN (or TELEGRAM_TOKEN_FILE) is missing")
    return Config(
        telegram_token=token,
        owner_id=int(owner) if owner else None,
        brain_url=os.getenv("BRAIN_MCP_URL", "").strip(),
        brain_token=_secret("BRAIN_TOKEN"),
        data_dir=Path(os.getenv("DATA_DIR", "/app/data")),
        model=os.getenv("ALFRED_MODEL", "").strip() or None,
        max_turns=int(os.getenv("ALFRED_MAX_TURNS", "40")),
        whisper_bin=os.getenv("WHISPER_BIN", "").strip() or None,
        whisper_model=os.getenv("WHISPER_MODEL", "").strip() or None,
        # Folders sandboxed commands may still read inside the home folder (its Python, its tools).
        readable=tuple(p for p in os.getenv("ALFRED_READABLE", "").split(":") if p),
    )
