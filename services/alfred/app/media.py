"""What Miguel sends besides text: photos, documents (PDFs and the rest), voice notes, audio and video.

Each file is saved in the work folder (`inbox/<date>/`) and Claude is told where, so it opens it
with its own tools (Read sees images and PDFs). Voice notes and audio are transcribed on the Pi
with whisper.cpp first, so Claude gets the words; the original stays for editing. Files Claude
leaves in `outbox/` are sent back to Miguel after its answer."""

import asyncio
import logging
import os
import re
import shutil
import tempfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .persona import TZ

log = logging.getLogger("alfred.media")

TRANSCRIBE_TIMEOUT = 15 * 60


@dataclass
class Attachment:
    kind: str  # photo, document, voice, audio, video, video_note
    file_id: str
    name: str
    size: int | None
    mime: str | None = None
    duration: int = 0
    path: Path | None = None
    transcript: str | None = None

    @property
    def is_sound(self) -> bool:
        return self.kind in ("voice", "audio", "video", "video_note")


_EXT = {"photo": ".jpg", "voice": ".ogg", "video_note": ".mp4", "video": ".mp4", "audio": ".mp3"}


def safe_name(name: str) -> str:
    """A file name that can't climb out of its folder or hide."""
    name = Path(name.replace("\\", "/")).name
    name = re.sub(r"[^\w.\- ]+", "_", name, flags=re.UNICODE).strip(" .")
    return name[:120] or "file"


def attachments(msg: dict) -> list[Attachment]:
    found = []
    if msg.get("photo"):
        best = max(msg["photo"], key=lambda p: p.get("file_size") or p.get("width", 0) * p.get("height", 0))
        found.append(Attachment("photo", best["file_id"], f"foto{_EXT['photo']}", best.get("file_size"), "image/jpeg"))
    for kind in ("document", "voice", "audio", "video", "video_note"):
        item = msg.get(kind)
        if item:
            name = item.get("file_name") or f"{kind}{_EXT.get(kind, '')}"
            found.append(Attachment(kind, item["file_id"], safe_name(name), item.get("file_size"), item.get("mime_type"),
                                    int(item.get("duration") or 0)))
    return found


def inbox_path(work: Path, name: str, now: datetime | None = None) -> Path:
    now = now or datetime.now(TZ)
    folder = work / "inbox" / f"{now:%Y-%m-%d}"
    stem, ext = os.path.splitext(name)
    path = folder / f"{now:%H%M%S}-{stem}{ext}"
    n = 2
    while path.exists():
        path = folder / f"{now:%H%M%S}-{stem}-{n}{ext}"
        n += 1
    return path


class Transcriber:
    """whisper.cpp on the Pi: ffmpeg turns the audio into what whisper reads, whisper writes the text."""

    def __init__(self, whisper: str | None, model: str | None, ffmpeg: str | None = None):
        self.whisper = whisper or shutil.which("whisper-cli")
        self.ffmpeg = ffmpeg or shutil.which("ffmpeg")
        self.model = model

    @property
    def ready(self) -> bool:
        return bool(self.whisper and self.ffmpeg and self.model and Path(self.model).exists())

    async def __call__(self, audio: Path) -> str:
        if not self.ready:
            raise RuntimeError("transcription isn't set up (whisper-cli, ffmpeg or the model is missing)")
        with tempfile.TemporaryDirectory(prefix="alfred-") as tmp:
            wav = Path(tmp) / "audio.wav"
            await _run([self.ffmpeg, "-nostdin", "-loglevel", "error", "-i", str(audio), "-ar", "16000", "-ac", "1", str(wav)])
            out = await _run([self.whisper, "-m", self.model, "-f", str(wav), "-l", "auto", "-t", str(os.cpu_count() or 4),
                              "-nt", "-np"])
        return " ".join(line.strip() for line in out.splitlines() if line.strip())


async def _run(cmd: list[str]) -> str:
    proc = await asyncio.create_subprocess_exec(*cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    try:
        out, err = await asyncio.wait_for(proc.communicate(), TRANSCRIBE_TIMEOUT)
    except asyncio.TimeoutError:
        proc.kill()
        raise RuntimeError(f"{Path(cmd[0]).name} took too long") from None
    if proc.returncode:
        raise RuntimeError(f"{Path(cmd[0]).name} failed: {err.decode(errors='replace').strip()[-300:]}")
    return out.decode(errors="replace")


def describe(items: list[Attachment], work: Path, text: str) -> str:
    """The message Claude gets: what came, where it is, the transcripts, then Miguel's own words."""
    lines = []
    for a in items:
        where = a.path.relative_to(work) if a.path else None
        label = {"photo": "a photo", "document": "a file", "voice": "a voice note", "audio": "an audio file",
                 "video": "a video", "video_note": "a video note"}[a.kind]
        if where is None:
            lines.append(f"[Miguel sent {label} ({a.name}) that couldn't be downloaded: it is over 20 MB]")
            continue
        lines.append(f"[Miguel sent {label}, saved at {where}]")
        if a.is_sound:
            if a.transcript:
                lines.append(f"[Transcript: {a.transcript}]")
            elif a.transcript == "":
                lines.append("[Transcript: no speech was heard]")
            else:
                lines.append("[It couldn't be transcribed]")
    if text:
        lines.append(text)
    elif all(a.kind == "voice" for a in items):
        lines.append("(The voice note is his message.)")
    return "\n".join(lines)


def outbox(work: Path) -> Path:
    path = work / "outbox"
    path.mkdir(parents=True, exist_ok=True)
    return path


def take_outbox(work: Path) -> list[Path]:
    """Files waiting to be sent, moved to `sent/` so each goes once."""
    box = outbox(work)
    sent = work / "sent" / f"{datetime.now(TZ):%Y-%m-%d}"
    files = []
    for f in sorted(p for p in box.iterdir() if p.is_file() and not p.is_symlink()):
        sent.mkdir(parents=True, exist_ok=True)
        dest = sent / f.name
        n = 2
        while dest.exists():
            dest = sent / f"{f.stem}-{n}{f.suffix}"
            n += 1
        f.replace(dest)
        files.append(dest)
    return files
