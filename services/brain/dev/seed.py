"""A made-up brain for working on the panel locally: the same shape as a real one (projects,
university, me, manual, journal, tasks with a year of closed ones, monitors), with links between
notes and a git history spread over the past year, so the graph, the notes, the tasks and the
activity screens have something real-looking to show.

    python dev/seed.py <data-dir> [--repos ~/workspace]

Writes `<data-dir>/users/<owner>/vault` (replacing it) and, with `--repos`, mirrors the git
repos found there so the activity screen counts real commits. Run `dev/serve.sh` afterwards.
"""

from __future__ import annotations

import argparse
import random
import shutil
import subprocess
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

import yaml

OWNER = "miguel@example.com"
TODAY = date.today()
rnd = random.Random(7)


def day(offset: int) -> str:
    return (TODAY - timedelta(days=offset)).isoformat()


notes: dict[str, dict] = {}   # path -> {meta, body, created (days ago), edits [days ago]}


def note(path: str, title: str, type_: str, summary: str, body: str = "", created: int | None = None,
         edits: list[int] | None = None, **meta) -> None:
    created = created if created is not None else rnd.randint(20, 330)
    m = {"title": title, "type": type_, "summary": summary, **{k: v for k, v in meta.items() if v is not None}}
    m.setdefault("created", day(created))
    notes[path] = {"meta": m, "body": body.strip() + "\n", "created": created, "edits": sorted(edits or [], reverse=True)}


def sections(type_: str, extra: str = "") -> str:
    lorem = [
        "It started as a weekend experiment and grew into something used every day.",
        "The hard part was keeping it fast on the Pi while staying simple to change.",
        "Everything runs from one binary; the web apps are served by the gateway.",
        "Decisions are written down so the next session doesn't redo them.",
        "Tested on the iPhone and on the Mac before each release.",
        "The plan is to finish the open bugs before adding anything new.",
    ]
    pick = lambda: " ".join(rnd.sample(lorem, 2))
    heads = {
        "project": ["What it is", "State", "Next"], "architecture": ["Overview", "Parts"],
        "decision": ["Context", "Decision"], "guide": ["When", "How"], "topic": ["About", "Notes"],
    }.get(type_, ["Notes"])
    return "\n\n".join(f"## {h}\n\n{pick()}" for h in heads) + ("\n\n" + extra if extra else "")


# ── the root and the top folders ──

note("brain.md", "Brain", "topic", "Miguel's second brain: who he is, how he works and every project.",
     "# Brain\n\n" + sections("topic", "Start at [[me/me|Me]], [[projects/projects|Projects]] and [[udc/udc|University]]."), created=360)

TOP = {
    "manual": ("Manual", "The manual every AI reads first."),
    "me": ("Me", "Miguel Taibo, 2nd-year Computer Engineering student at UDC."),
    "projects": ("Projects", "Everything Miguel builds and self-hosts."),
    "udc": ("University", "Coursework for the Computer Engineering degree at UDC."),
    "topics": ("Topics", "Interests that aren't projects."),
    "journal": ("Journal", "Dated entries."),
    "tasks": ("Tasks", "Actionable tasks linked to their projects."),
    "monitors": ("Monitors", "Things the AI checks in the morning review."),
    "inbox": ("Inbox", "Quick captures waiting to be sorted."),
}
for f, (title, summary) in TOP.items():
    note(f"{f}/{f}.md", title, "topic", summary, f"# {title}\n\n" + sections("topic"), created=355)

# ── manual ──
for slug, title in [("conventions", "Code and repos"), ("design", "TPCloud's look"), ("conversation", "Talking to Miguel"),
                    ("writing", "Writing here"), ("notes", "How notes are built"), ("advice", "Advising Miguel"),
                    ("readme-style", "README style")]:
    note(f"manual/{slug}.md", title, "guide", f"Guide: {title.lower()}.", sections("guide"), use_when="When relevant.",
         edits=[rnd.randint(1, 60) for _ in range(rnd.randint(0, 3))])
note("manual/skills/web-design/web-design.md", "Web design", "guide", "One continuous take for websites.", sections("guide"), use_when="Websites.")
note("manual/skills/web-design/recipes.md", "Web design recipes", "guide", "Motion, SVG and WebGL recipes.", sections("guide"), use_when="Websites.")

# ── me ──
ME = ["studies", "career", "health", "gym", "money", "tecnologia", "music", "travel", "family", "goals", "estudio", "languages"]
for s in ME:
    note(f"me/{s}.md", s.capitalize(), "profile" if s in ("studies", "career") else "note", f"Miguel and {s}.",
         sections("topic", "See [[me/me|Me]]."), sensitivity="private" if s in ("health", "money", "family") else None)
for s in ["plan", "universities", "documents", "budget"]:
    note(f"me/erasmus/{s}.md", f"Erasmus · {s}", "note", f"Erasmus {s}.", sections("topic", "Part of [[me/erasmus/erasmus|Erasmus]]."))
note("me/erasmus/erasmus.md", "Erasmus", "topic", "Plans for an Erasmus year.", sections("topic"))

# ── projects ──
PROJECTS = {
    "tpcloud": ("TPCloud", "Personal cloud in one binary: store, photos, home and brain.", "tpcloud",
                ["architecture", "apple", "server", "store", "linux", "brain-v2", "log", "readme", "history", "web", "gateway", "backups", "setup", "auth"]),
    "tphome": ("TPHome", "ESP32 blinds and sensors controlled from home.", "tphome",
               ["architecture", "firmware", "floor-plan", "ota", "mqtt", "history"]),
    "grade": ("Grade", "iOS app to track university grades.", "grade",
              ["architecture", "cloudkit", "appstore", "design", "widgets", "history"]),
    "portfolio": ("Portfolio", "migueltaibo.com, one continuous take.", "portfolio", ["design", "scenes", "history"]),
    "fichaje": ("Fichaje", "Clock-in helper for work.", "fichaje", ["architecture"]),
    "dotfiles": ("Dotfiles", "NixOS + Hyprland configuration.", None, ["hyprland", "nixos", "waybar", "neovim", "files/zshrc", "files/kitty"]),
    "simracing": ("Simracing", "Sim rig, setups and telemetry.", "simracing", ["rig", "setups", "tracks"]),
    "achievement-guide": ("Achievement guide", "Game achievement tracker.", "achievement-guide", ["plan"]),
    "moto": ("Moto", "Motorbike licence and maintenance.", None, ["licence", "maintenance"]),
    "hackudc26": ("HackUDC 26", "Inditex challenge at HackUDC 2026.", "hackUDC26_reto_inditex", ["solution", "pitch"]),
    "mtaibo": ("mtaibo", "GitHub profile README.", "mtaibo", []),
    "gta6": ("GTA 6", "Notes for the game's release.", None, ["release"]),
}
for slug, (title, summary, repo, subs) in PROJECTS.items():
    base = f"projects/{slug}"
    links = " · ".join(f"[[{base}/{s}|{s.split('/')[-1].replace('-', ' ').capitalize()}]]" for s in subs[:6])
    note(f"{base}/{slug}.md", title, "project", summary, sections("project", ("Docs: " + links) if links else ""),
         sources=[f"repo:mtaibo/{repo}"] if repo else None, edits=[rnd.randint(0, 40) for _ in range(rnd.randint(2, 8))])
    for s in subs:
        kind = "architecture" if s == "architecture" else "source" if s in ("history", "log", "readme") else "note"
        extra = f"Back to [[{base}/{slug}|{title}]]."
        if slug == "tpcloud" and s in ("store", "apple", "linux"):
            extra += " Related: [[projects/tpcloud/architecture|Architecture]], [[manual/design|Design]]."
        note(f"{base}/{s}.md", f"{title}: {s.split('/')[-1].replace('-', ' ')}", kind, f"{title} — {s.split('/')[-1]}.",
             sections(kind if kind != "source" else "note", extra), tags=["history"] if s == "history" else None,
             edits=[rnd.randint(0, 120) for _ in range(rnd.randint(0, 5))])
    if slug in ("tpcloud", "grade", "tphome"):
        for i in range(rnd.randint(4, 9)):
            d = rnd.randint(0, 120)
            note(f"{base}/sessions/{day(d)}-session-{i}.md", f"{title} session {day(d)}", "session",
                 f"Work session on {title}.", sections("note", f"Project: [[{base}/{slug}|{title}]]."), created=d)
        for i, dec in enumerate(["single-binary", "vue-web", "english-notes"][: rnd.randint(1, 3)]):
            note(f"{base}/decisions/{dec}.md", f"Decision: {dec.replace('-', ' ')}", "decision", f"Why {dec}.",
                 sections("decision", f"For [[{base}/{slug}|{title}]]."))
note("projects/projects.md", "Projects", "topic", "Everything Miguel builds and self-hosts.",
     "# Projects\n\n" + " · ".join(f"[[projects/{s}/{s}|{p[0]}]]" for s, p in PROJECTS.items()), created=355)

# ── university ──
SUBJECTS = {
    "sistemas-operativos": ("Sistemas Operativos", "udc-so", ["p1-shell", "p2-memoria", "p3-procesos", "teoria-procesos", "teoria-memoria", "examen-final"]),
    "algoritmos": ("Algoritmos", "udc-alg", ["p1-complejidad", "p2-ordenacion", "p3-grafos", "teoria-voraces", "examen"]),
    "diseno-software": ("Diseño de Software", "udc-ds", ["p1-patrones", "p2-uml", "teoria-solid", "proyecto"]),
    "estructura-computadores": ("Estructura de Computadores", "udc-ec", ["p1-mips", "p2-cache", "p3-pipeline", "p4-entrada-salida"]),
    "paradigmas-programacion": ("Paradigmas de Programación", "udc-pp", ["p1-ocaml", "p2-funcional", "examen"]),
    "programacion2": ("Programación II", "udc", ["p1-listas", "p2-arboles", "examen"]),
}
for slug, (title, repo, subs) in SUBJECTS.items():
    base = f"udc/{slug}"
    note(f"{base}/{slug}.md", title, "topic", f"{title}: practicals, theory and exams.",
         sections("topic", " · ".join(f"[[{base}/{s}]]" for s in subs)), sources=[f"repo:mtaibo/{repo}"],
         edits=[rnd.randint(0, 60) for _ in range(rnd.randint(1, 6))])
    for s in subs:
        note(f"{base}/{s}.md", f"{title} · {s.replace('-', ' ')}", "note", f"{s.replace('-', ' ').capitalize()} of {title}.",
             sections("note", f"Subject: [[{base}/{slug}|{title}]]."), edits=[rnd.randint(0, 90) for _ in range(rnd.randint(0, 3))])
    if slug in ("sistemas-operativos", "algoritmos"):
        d = rnd.randint(2, 30)
        note(f"{base}/sessions/{day(d)}-defensa.md", f"{title}: defence prep", "session", "Preparing the defence.",
             sections("note", f"[[{base}/{subs[2]}]]"), created=d)
note("udc/udc.md", "University", "topic", "Coursework for the Computer Engineering degree at UDC.",
     "# University\n\n" + " · ".join(f"[[udc/{s}/{s}|{v[0]}]]" for s, v in SUBJECTS.items()), created=355)

# ── topics ──
for path, title in [("topics/career/career.md", "Career"), ("topics/career/big-tech.md", "Big Tech interviews"),
                    ("topics/career/usa.md", "Moving to the US"), ("topics/curiosidades/curiosidades.md", "Curiosities"),
                    ("topics/simracing/simracing.md", "Simracing"), ("topics/simracing/f1-setups.md", "F1 setups")]:
    note(path, title, "topic", f"{title}.", sections("topic", "See [[me/career]]." if "career" in path else ""))

# ── journal ──
for i in range(14):
    d = rnd.randint(0, 200)
    dt = TODAY - timedelta(days=d)
    note(f"journal/{dt.year}/{dt.month:02d}/{dt.isoformat()}.md", f"Journal {dt.isoformat()}", "journal",
         "A day.", sections("note"), created=d)

# ── tasks: open ones and a year of closed ones (archived) ──
OPEN = [
    ("Fix data loss in the Linux on-demand folder", "projects/tpcloud", "urgent", "doing", 2),
    ("TPCloud iOS app: crash when locking the phone", "projects/tpcloud", "high", "todo", 5),
    ("Rethink local access and the home certificate", "projects/tpcloud", "high", "todo", None),
    ("Brain web UI redesign", "projects/tpcloud", "high", "doing", None),
    ("Grade: CloudKit sync and App Store", "projects/grade", "normal", "todo", 20),
    ("SO P3 defence", "udc/sistemas-operativos", "urgent", "todo", 1),
    ("Algoritmos P3: graphs", "udc/algoritmos", "high", "todo", 4),
    ("EC P4: input/output", "udc/estructura-computadores", "normal", "todo", 9),
    ("DS project: second delivery", "udc/diseno-software", "normal", "todo", -2),
    ("Portfolio: new hero scene", "projects/portfolio", "low", "todo", None),
    ("TPHome: OTA for the bedroom blind", "projects/tphome", "normal", "todo", None),
    ("Erasmus: send the documents", "me/erasmus", "high", "todo", 12),
    ("Renew the gym membership", "me", "low", "todo", 0),
    ("Simracing: new pedal set-up", "projects/simracing", "low", "todo", None),
]
for title, proj, prio, state, due in OPEN:
    slug = "-".join(title.lower().replace(":", "").replace("/", " ").split())[:56]
    note(f"tasks/{slug}.md", title, "task", title + ".", f"Project: [[{proj}/{proj.split('/')[-1]}]]\n\nWhat needs doing and why.",
         project=proj, state=state, priority=prio, due=day(-due) if due is not None else None, created=rnd.randint(3, 40))

VERBS = ["Fix", "Add", "Ship", "Refactor", "Test", "Write", "Review", "Clean up", "Deliver", "Study for"]
THINGS = {
    "projects/tpcloud": ["sync conflicts", "photo backup", "share links", "gateway sessions", "brain monitors", "release 0.9", "Linux tray"],
    "projects/grade": ["widgets", "grade import", "onboarding", "iCloud sync"],
    "projects/tphome": ["MQTT reconnect", "floor plan", "lock button", "OTA"],
    "projects/portfolio": ["scroll scene", "OG images"],
    "udc/sistemas-operativos": ["P1 shell", "P2 memory", "theory test"],
    "udc/algoritmos": ["P1", "P2 sorting", "midterm"],
    "udc/diseno-software": ["UML diagrams", "patterns exercise"],
    "udc/estructura-computadores": ["P2 cache", "P3 pipeline"],
    "me": ["tax return", "dentist", "bank card"],
}
n_closed = 0
for offset in range(360, -1, -1):
    # Busier in term time and in the last months, quiet in August.
    month = (TODAY - timedelta(days=offset)).month
    rate = 0.15 if month == 8 else 0.55 if offset < 90 else 0.35
    for _ in range(2):
        if rnd.random() < rate:
            proj = rnd.choice(list(THINGS))
            title = f"{rnd.choice(VERBS)} {rnd.choice(THINGS[proj])}"
            n_closed += 1
            path = f"tasks/archive/{day(offset)}-{n_closed:03d}.md"
            created = offset + rnd.randint(1, 20)
            note(path, title, "task", title + ".", f"Project: [[{proj}/{proj.split('/')[-1]}]]", project=proj,
                 state="done" if rnd.random() > 0.08 else "cancelled", priority=rnd.choice(["normal", "normal", "high", "low"]),
                 closed=day(offset), created=created, edits=[offset])

note("tasks/inbox/llamar-al-casero.md", "Call the landlord about the heating", "note", "Raw capture.", "Call the landlord about the heating.", created=1)
note("inbox/idea-tpcloud-widget.md", "Idea: TPCloud widget for the Mac", "note", "Quick capture.", "A widget showing storage and backups.", created=3)

# ── monitors ──
note("monitors/erasmus-list.md", "Erasmus provisional list", "monitor", "Watch the UDC page for the provisional Erasmus list.",
     "## What to watch\n\nThe international relations page.\n\n## Log\n\n- " + day(1) + ": not published yet.",
     condition="The provisional list for 2027/28 is published", urls=["https://www.udc.es/en/ori/"], state="active",
     last_checked=day(0) + " 07:30", last_seen="Still the 2026/27 list.", created=10)
note("monitors/so-grades.md", "SO P2 grades", "monitor", "Watch Moodle for the P2 grades.",
     "## What to watch\n\nMoodle SO.\n\n## Log\n\n- " + day(2) + ": nothing.", condition="P2 grades are up",
     urls=["https://moodle.udc.es"], state="active", last_checked=day(1) + " 07:31", last_seen="No grades yet.", created=6)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("data_dir", type=Path)
    ap.add_argument("--repos", type=Path)
    a = ap.parse_args()
    root = a.data_dir / "users" / OWNER
    vault = root / "vault"
    shutil.rmtree(root, ignore_errors=True)
    vault.mkdir(parents=True)
    git = lambda *args, env=None: subprocess.run(["git", "-C", str(vault), *args], check=True, capture_output=True, env=env)
    git("init", "-q", "-b", "main")

    # One commit per (day, note) event, oldest first: each note's creation, then its edits.
    events: list[tuple[int, str, bool]] = []
    for path, n in notes.items():
        events.append((n["created"], path, True))
        events += [(d, path, False) for d in n["edits"] if d < n["created"]]
    events.sort(key=lambda e: (-e[0], e[1]))
    import os
    for i, (offset, path, first) in enumerate(events):
        n = notes[path]
        meta = dict(n["meta"])
        meta["updated"] = day(offset)
        meta["by"] = rnd.choice(["Claude Code (desktop)", "Claude (claude.ai)", "Miguel", "ChatGPT"])
        text = "---\n" + yaml.safe_dump(meta, sort_keys=False, allow_unicode=True) + "---\n\n" + n["body"]
        if not first:
            text += f"\n<!-- edit {i} -->\n"
        f = vault / path
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text)
        when = (datetime.combine(TODAY - timedelta(days=offset), datetime.min.time()) + timedelta(hours=rnd.randint(9, 23), minutes=rnd.randint(0, 59))).isoformat()
        env = {**os.environ, "GIT_AUTHOR_DATE": when, "GIT_COMMITTER_DATE": when}
        git("add", path, env=env)
        git("-c", f"user.name={meta['by']}", "-c", "user.email=ai@brain", "commit", "-q", "-m",
            f"{'create' if first else 'edit'} {path}", env=env)
    print(f"{len(notes)} notes, {len(events)} commits in {vault}")

    if a.repos:
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        from app.brain import Brains

        brains = Brains(a.data_dir)
        for d in sorted(a.repos.expanduser().iterdir()):
            if (d / ".git").is_dir() and not any(r.name == f"mtaibo/{d.name}" for r in brains.repos.list(OWNER)):
                try:
                    brains.repos.add(OWNER, f"mtaibo/{d.name}", url=str(d))
                    brains.repos.fetch(OWNER, f"mtaibo/{d.name}")
                    print("mirrored", d.name)
                except Exception as e:  # a repo that can't be mirrored is skipped
                    print("skipped", d.name, e)


if __name__ == "__main__":
    main()
