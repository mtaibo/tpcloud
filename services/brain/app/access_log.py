"""What the access log keeps of a request: its method, its path with no query and no tokens, and its
status. Uvicorn writes the whole path with its query, and the service's log is readable by group
`tpcloud`: share links, calendar feeds, transfer links and home-route tokens (`?ht=`) were all there,
each one a way in for whoever read it."""

import logging
import re

# Paths whose next segment is itself the key: share, calendar, custody and transfer links.
_KEYED = re.compile(r"(/(?:files/t|cal|escrow/d|b|share|api/share|api/open)/)[^/?#]+")
# Any other segment that looks like a token: long, with letters and digits.
_TOKEN = re.compile(r"(?<=/)(?=[A-Za-z0-9_\-]*[0-9])(?=[A-Za-z0-9_\-]*[A-Za-z])[A-Za-z0-9_\-]{20,}")


def redact(path: str) -> str:
    path = path.split("?", 1)[0]
    path = _KEYED.sub(r"\1…", path)
    return _TOKEN.sub("…", path)


class _Redact(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple):
            record.args = tuple(redact(a) if isinstance(a, str) and a.startswith("/") else a for a in record.args)
        return True


def install() -> None:
    """On uvicorn's request lines (`uvicorn.access`) and its WebSocket ones (`uvicorn.error`)."""
    for name in ("uvicorn.access", "uvicorn.error"):
        logger = logging.getLogger(name)
        if not any(isinstance(f, _Redact) for f in logger.filters):
            logger.addFilter(_Redact())
