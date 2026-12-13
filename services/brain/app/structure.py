"""How every note is built: the header all notes carry and the sections each type needs.

The structure lives in the vault, in a YAML block of `manual/notes.md`, so the owner changes it like
any other note and every AI gets it in `overview`. The defaults below are only what a new brain
starts with (and what applies if that block is missing or broken).

Writes are checked against it: an AI can't create a note that skips it, nor break a note that
followed it. A note written before it existed is still accepted when changed, with a warning that
says what it lacks, so old notes get fixed as they're touched instead of all at once.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

import yaml

from . import notes as N

DEFAULT_YAML = """\
header: [title, type, summary]
types:
  project:
    use: The note of a project's folder (projects/<name>/<name>.md). Short and current; history goes elsewhere.
    sections: [What it is | Qué es, State | Estado, Next | Siguiente | Pendiente]
  architecture:
    use: How a project is built, to the detail. One per project, split by part if it grows.
    sections: [Overview | Visión general, Parts | Piezas | Components | Componentes]
  decision:
    use: One decision, why it was taken and what it changes.
    sections: [Context | Contexto, Decision | Decisión]
  guide:
    use: A page of the manual for AIs (manual/). Says when to read it in `use_when`.
    header: [title, type, summary, use_when]
  task:
    use: Something to do (tasks/). Written with `save_task`.
  monitor:
    use: Something the AI checks itself in the morning review and reports only when it matters (monitors/). Written with `save_monitor`.
    header: [title, type, summary, condition, urls]
    sections: [What to watch, Log]
  topic:
    use: A folder's note for anything that isn't a project, or an interest the owner thinks about.
  session:
    use: One saved conversation (`save_session`).
  person:
    use: Someone in the owner's life.
  profile:
    use: Who the owner is.
  journal:
    use: A dated entry (journal/YYYY/MM/).
    header: [title, type]
  source:
    use: Material brought in from elsewhere, distilled.
  note:
    use: Anything else.
"""


@dataclass
class Kind:
    name: str
    use: str = ""
    header: list[str] = field(default_factory=list)
    sections: list[list[str]] = field(default_factory=list)  # each: the accepted names of one section


@dataclass
class Structure:
    header: list[str]
    types: dict[str, Kind]

    def kind(self, name: str) -> Kind | None:
        return self.types.get(N.TYPE_ALIASES.get(name, name))

    def problems(self, note: N.Note) -> list[str]:
        """What a note lacks to follow the structure (empty when it's fine)."""
        out = []
        raw_type = str(note.meta.get("type", "")).strip().lower()
        kind = self.kind(raw_type) if raw_type else None
        if not raw_type:
            out.append(f"the header has no `type` (one of {', '.join(self.types)})")
        elif kind is None:
            out.append(f"`type: {raw_type}` isn't a known type (one of {', '.join(self.types)})")
        header = (kind.header if kind and kind.header else self.header)
        for key in header:
            if key == "type":
                continue
            if not str(note.meta.get(key) or "").strip():
                out.append(f"the header has no `{key}`")
        if kind:
            present = [h.lower() for h in _headings(note.body)]
            for names in kind.sections:
                if not any(any(h == n.lower() or h.startswith(n.lower() + " ") or h.startswith(n.lower() + ":")
                               for n in names) for h in present):
                    out.append(f"no `## {names[0]}` section" + (f" (or {' / '.join(names[1:])})" if names[1:] else ""))
        return out

    def describe(self) -> str:
        """The structure as text for the overview."""
        lines = [f"Header (YAML between `---` lines), always: {', '.join(f'`{k}`' for k in self.header)} "
                 "(`summary` is one line saying what the note is). Optional: `tags`, `status` (current, superseded, "
                 "draft), `superseded_by`, `sensitivity`, `sources`, `due`, `records` (fields of the numbers logged to this note "
                 "with `log`, e.g. `records: {kg: number, note: 'text?'}` (quote a type ending in ?, or one field per line)), `calendar` (the note is a calendar whose events `save_event` "
                 "writes, e.g. `calendar: {color: purple}`; made with `save_calendar`). The brain fills `id`, `created`, `updated`, `by`.",
                 "",
                 "Types, and the `##` sections each one must have:"]
        for k in self.types.values():
            extra = [h for h in k.header if h not in self.header]
            parts = [f"- `{k.name}`: {k.use}".rstrip()]
            if k.sections:
                parts.append(" Sections: " + " · ".join(names[0] for names in k.sections) + ".")
            if extra:
                parts.append(" Header also: " + ", ".join(f"`{h}`" for h in extra) + ".")
            lines.append("".join(parts))
        lines += ["", "Sections may be written in Spanish too (Qué es, Estado…). Anything else in the body is free."]
        return "\n".join(lines)


def _headings(body: str) -> list[str]:
    out, fence = [], False
    for line in body.split("\n"):
        if line.startswith("```"):
            fence = not fence
        if not fence:
            m = re.match(r"^##\s+(.+?)\s*#*\s*$", line)
            if m:
                out.append(m.group(1).strip())
    return out


def parse(text: str) -> Structure:
    data = yaml.safe_load(text) or {}
    if not isinstance(data, dict) or not isinstance(data.get("types"), dict):
        raise ValueError("no `types`")
    header = [str(h) for h in (data.get("header") or ["title", "type", "summary"])]
    types: dict[str, Kind] = {}
    for name, spec in data["types"].items():
        spec = spec if isinstance(spec, dict) else {}
        sections = []
        for item in spec.get("sections") or []:
            names = [n.strip() for n in str(item).split("|") if n.strip()]
            if names:
                sections.append(names)
        types[str(name)] = Kind(name=str(name), use=str(spec.get("use") or "").strip(),
                                header=[str(h) for h in spec.get("header") or []], sections=sections)
    return Structure(header=header, types=types)


DEFAULT = parse(DEFAULT_YAML)
_YAML_BLOCK = re.compile(r"```ya?ml\n(.*?)\n```", re.S)


def from_note(text: str | None) -> Structure:
    """The structure declared in `manual/notes.md` (its first YAML block), or the default."""
    if text:
        for m in _YAML_BLOCK.finditer(text):
            try:
                found = parse(m.group(1))
            except (ValueError, yaml.YAMLError):
                continue
            if found.types:
                return found
    return DEFAULT
