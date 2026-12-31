"""From the Markdown Claude writes to the HTML subset Telegram shows, and into pieces Telegram accepts.

Telegram's HTML takes only a few tags (b, i, code, pre, a…) and refuses the whole message if one is
broken, so everything is escaped first and only well-formed pairs become tags. The caller sends the
plain text instead if Telegram still refuses."""

import html
import re

LIMIT = 4096
_PIECE = 3800  # room for the tags a piece gains when converted

_FENCE = re.compile(r"```[^\n`]*\n?(.*?)```", re.S)
_CODE = re.compile(r"`([^`\n]+)`")
_BOLD = re.compile(r"\*\*(?=\S)(.+?)(?<=\S)\*\*", re.S)
_ITALIC = re.compile(r"(?<![\w*])\*(?=\S)([^*\n]+?)(?<=\S)\*(?![\w*])")
_LINK = re.compile(r"\[([^\]\n]+)\]\((https?://[^\s)]+)\)")
_HEADING = re.compile(r"^#{1,6}\s+(.+)$", re.M)
_BULLET = re.compile(r"^(\s*)[-*]\s+", re.M)


def to_html(text: str) -> str:
    """Claude's Markdown as Telegram HTML. Code is kept aside so nothing inside it is touched."""
    kept: list[str] = []

    def keep(fragment: str) -> str:
        kept.append(fragment)
        return f"\x00{len(kept) - 1}\x00"

    text = _FENCE.sub(lambda m: keep(f"<pre>{html.escape(m.group(1).rstrip())}</pre>"), text)
    text = _CODE.sub(lambda m: keep(f"<code>{html.escape(m.group(1))}</code>"), text)
    text = html.escape(text, quote=False)
    text = _LINK.sub(lambda m: f'<a href="{html.escape(m.group(2))}">{m.group(1)}</a>', text)
    text = _HEADING.sub(r"<b>\1</b>", text)
    text = _BOLD.sub(r"<b>\1</b>", text)
    text = _ITALIC.sub(r"<i>\1</i>", text)
    text = _BULLET.sub(r"\1• ", text)
    return re.sub(r"\x00(\d+)\x00", lambda m: kept[int(m.group(1))], text)


def split(text: str, size: int = _PIECE) -> list[str]:
    """Pieces under Telegram's limit, cut at a blank line, then a line, then a space, never inside
    a code block when it can be helped."""
    pieces: list[str] = []
    rest = text.strip()
    while len(rest) > size:
        window = rest[:size]
        cut = -1
        for sep in ("\n\n", "\n", " "):
            at = window.rfind(sep)
            if at > size // 2 and window[:at].count("```") % 2 == 0:
                cut = at
                break
        if cut == -1:
            cut = window.rfind("\n") if window.rfind("\n") > size // 2 else size
        pieces.append(rest[:cut].rstrip())
        rest = rest[cut:].lstrip()
    if rest:
        pieces.append(rest)
    return pieces
