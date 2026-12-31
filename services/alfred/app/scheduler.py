"""What Alfred says without being asked: fixed jobs at set times (the morning summary, the deadline
warning, the night close) and reminders from the brain's calendar.

Fixed jobs are written by Claude in the same conversation as the chat, so when Miguel answers one,
Claude knows what he's answering. Reminders don't need Claude: the scheduler reads today's events
from the brain every few minutes and sends the ones due.

Nothing is lost when the Pi was off or the service restarted: a job whose time has passed today runs
late while it still makes sense (its `grace`), and what was already sent is kept on disk so it never
goes twice. A job that fails is tried again a few times within its grace."""

import json
import logging
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path

from .brain import Event
from .persona import TZ

log = logging.getLogger("alfred.scheduler")

DAILY = frozenset(range(7))
NOTHING = "NADA"  # a job's answer that means: nothing worth sending
RETRY_AFTER = 5 * 60
TRIES = 3
REMIND_LATE = timedelta(minutes=20)  # a reminder found later than this after its time is dropped
# Minutes of warning before an event outside the routine, by kind; others are announced at their time.
LEAD = {"appointment": 30, "medical": 45, "exam": 60, "class": 15, "travel": 60, "social": 30}
ROUTINE = "Rutina"  # the routine's checkpoints are a job of their own (phase 3), not reminders


@dataclass(frozen=True)
class Job:
    name: str
    at: str  # "HH:MM", local time
    prompt: str
    days: frozenset[int] = DAILY  # 0 = Monday
    grace: int = 60  # minutes it may still run late

    def due(self, now: datetime) -> datetime | None:
        """Today's time for this job if it should be running now."""
        if now.weekday() not in self.days:
            return None
        h, m = map(int, self.at.split(":"))
        when = now.replace(hour=h, minute=m, second=0, microsecond=0)
        return when if when <= now < when + timedelta(minutes=self.grace) else None


_SCHEDULED = "[Scheduled message: {name}. Miguel didn't write this; your answer is sent to him as is.]\n"

JOBS = [
    Job("morning summary", "07:30", grace=180, prompt=(
        "Write Miguel's morning summary for today. From the brain: today's calendar (`calendar`), urgent "
        "and due or overdue tasks (`tasks`), tasks waiting to be verified (`tasks(state='to_check')`: "
        "check the ones you can and close the clear ones, with the evidence), the monitors (report only "
        "what matters) and last night's sleep and latest weigh-in if they are logged. Open with a greeting "
        "that fits how he slept. Then what matters today, most important first: 5 to 8 short lines, no "
        "headings. On Sundays keep it light.")),
    Job("deadline warning", "19:46", grace=120, prompt=(
        "Look for what is due in the next 48 hours: tasks with a due date, exams and deliveries in the "
        "calendar. If there is something he should prepare for tonight or tomorrow, warn him in 2 to 4 "
        f"lines. If there is nothing worth warning about, answer exactly {NOTHING} and nothing else.")),
    Job("night close", "22:30", grace=90, prompt=(
        "Night close. In 2 to 4 lines: a quick look at how today went against the calendar (only what is "
        "worth saying), then ask him for today's screen time and his last meal, so you can log them when "
        "he answers.")),
]


class State:
    """What already went out, kept on disk across restarts."""

    def __init__(self, data_dir: Path):
        self._file = data_dir / "scheduler.json"
        try:
            self._data = json.loads(self._file.read_text())
        except (OSError, ValueError):
            self._data = {}
        self._data.setdefault("jobs", {})
        self._data.setdefault("reminders", {})

    def _save(self) -> None:
        tmp = self._file.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._data, indent=1))
        tmp.replace(self._file)

    def should_run(self, job: str, day: date, now: float | None = None) -> bool:
        s = self._data["jobs"].get(job, {})
        if s.get("day") != day.isoformat():
            return True
        if s.get("done") or s.get("tries", 0) >= TRIES:
            return False
        return (now or time.time()) - s.get("tried", 0) >= RETRY_AFTER

    def tried(self, job: str, day: date, done: bool, now: float | None = None) -> None:
        s = self._data["jobs"].get(job, {})
        tries = s.get("tries", 0) + 1 if s.get("day") == day.isoformat() else 1
        self._data["jobs"][job] = {"day": day.isoformat(), "tries": tries, "done": done, "tried": now or time.time()}
        self._save()

    def reminded(self, key: str) -> bool:
        return key in self._data["reminders"]

    def remind(self, key: str, day: date) -> None:
        self._data["reminders"][key] = day.isoformat()
        cutoff = (day - timedelta(days=3)).isoformat()  # old ones are no longer needed
        self._data["reminders"] = {k: d for k, d in self._data["reminders"].items() if d >= cutoff}
        self._save()


def due_jobs(jobs: list[Job], state: State, now: datetime) -> list[Job]:
    return [j for j in jobs if j.due(now) and state.should_run(j.name, now.date())]


def job_prompt(job: Job) -> str:
    return _SCHEDULED.format(name=job.name) + job.prompt


def lead(event: Event) -> timedelta:
    return timedelta(minutes=LEAD.get(event.kind, 0))


def reminder_key(event: Event) -> str:
    return f"{event.id}@{event.day.isoformat()}" if "@" not in event.id else event.id


def due_reminders(events: list[Event], state: State, now: datetime) -> list[Event]:
    """Events outside the routine whose warning time has come and that weren't announced yet."""
    out = []
    for e in events:
        if e.calendar == ROUTINE or e.starts is None or state.reminded(reminder_key(e)):
            continue
        when = e.starts.replace(tzinfo=TZ) - lead(e)
        if when <= now < when + REMIND_LATE:
            out.append(e)
    return out


def reminder_text(e: Event, now: datetime) -> str:
    place = f" en {e.location}" if e.location else ""
    minutes = round((e.starts.replace(tzinfo=TZ) - now).total_seconds() / 60)
    if minutes <= 1:
        return f"⏰ **{e.title}**{place}, ahora."
    return f"⏰ **{e.title}**{place} a las {e.start:%H:%M}, dentro de {minutes} min."
