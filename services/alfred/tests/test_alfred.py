"""Alfred's tests: formatting for Telegram, who gets answered, the session kept across restarts and
the options Claude runs with. Neither Telegram nor Claude is called."""

import asyncio
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import agent, formatting, persona  # noqa: E402
from app.config import Config  # noqa: E402
from app.main import Alfred, owner_message  # noqa: E402

OWNER = 1234


def cfg(tmp: Path, **kw) -> Config:
    base = dict(telegram_token="t", owner_id=OWNER, brain_url="https://cloud.test/brain/mcp", brain_token="b",
                data_dir=tmp, model=None, max_turns=40)
    base.update(kw)
    return Config(**base)


def update(sender: int, chat_type: str = "private", text: str = "hola") -> dict:
    return {"update_id": 1, "message": {"from": {"id": sender}, "chat": {"id": sender, "type": chat_type}, "text": text}}


# Who gets answered

def test_only_the_owner_in_private_is_answered():
    assert owner_message(update(OWNER), OWNER)["text"] == "hola"
    assert owner_message(update(999), OWNER) is None
    assert owner_message(update(OWNER, "group"), OWNER) is None
    assert owner_message({"update_id": 2}, OWNER) is None


def test_nobody_is_answered_until_the_owner_is_set():
    assert owner_message(update(OWNER), None) is None


# Formatting

def test_markdown_becomes_telegram_html():
    out = formatting.to_html("**Hecho**, Miguel. Mira [esto](https://x.y/a) y `ls -a`.\n- uno\n- dos")
    assert out == '<b>Hecho</b>, Miguel. Mira <a href="https://x.y/a">esto</a> y <code>ls -a</code>.\n• uno\n• dos'


def test_html_in_the_text_is_escaped_and_code_left_alone():
    out = formatting.to_html("a <b> & c\n```\nif a < b and **x**:\n```")
    assert out.startswith("a &lt;b&gt; &amp; c")
    assert "<pre>if a &lt; b and **x**:</pre>" in out


def test_long_text_splits_under_the_limit_at_paragraphs():
    text = "\n\n".join(f"Párrafo {i} " + "palabra " * 60 for i in range(40))
    pieces = formatting.split(text)
    assert len(pieces) > 1
    assert all(len(formatting.to_html(p)) <= formatting.LIMIT for p in pieces)
    assert all(p.startswith("Párrafo") for p in pieces)
    assert "".join(pieces).replace(" ", "").replace("\n", "") == text.replace(" ", "").replace("\n", "")


def test_a_word_longer_than_a_piece_is_still_cut():
    assert [len(p) for p in formatting.split("x" * 9000, 4000)] == [4000, 4000, 1000]


# The time Claude gets with each message

def test_messages_carry_the_local_time():
    assert persona.stamp("hola", datetime(2026, 12, 30, 17, 5, tzinfo=persona.TZ)) == "[miércoles 2026-12-30 17:05]\nhola"


# Session and options

def test_session_survives_a_restart(tmp_path):
    s = agent.Sessions(tmp_path)
    assert s.current() is None
    s.save("abc")
    assert agent.Sessions(tmp_path).current() == "abc"
    s.forget()
    assert s.current() is None


def test_claude_reads_nothing_from_disk_and_only_the_brain_is_allowed_beforehand(tmp_path):
    o = agent.options(cfg(tmp_path), resume="abc")
    assert o.tools == ["Read", "Write", "Edit", "Glob", "Grep", "Bash"]
    assert o.allowed_tools == ["mcp__brain"]
    assert o.can_use_tool is not None and o.cwd == str(tmp_path / "work")
    assert o.setting_sources == [] and o.strict_mcp_config
    assert o.mcp_servers["brain"]["headers"]["Authorization"] == "Bearer b"
    assert o.env["CLAUDE_CONFIG_DIR"] == str(tmp_path / "claude")
    assert o.resume == "abc"


def test_without_a_brain_token_there_is_no_brain(tmp_path):
    assert agent.options(cfg(tmp_path, brain_token=""), None).mcp_servers == {}


# Commands

class FakeTelegram:
    def __init__(self):
        self.sent: list[str] = []

    async def send(self, chat, text, silent=False):
        self.sent.append(text)

    async def typing(self, chat):
        pass


class FakeAgent:
    def __init__(self, tmp):
        self.sessions = agent.Sessions(tmp)
        self.asked: list[str] = []
        self.resets = 0

    async def ask(self, text, kind="chat"):
        self.asked.append(text)
        return agent.Answer(text="Buenas, Miguel.")

    async def reset(self):
        self.resets += 1


def run(tmp_path, text):
    tg, ag = FakeTelegram(), FakeAgent(tmp_path)
    a = Alfred(cfg(tmp_path), tg, ag)
    asyncio.run(a.handle(update(OWNER, text=text)["message"]))
    return tg, ag


def test_text_goes_to_claude_and_the_answer_back(tmp_path):
    tg, ag = run(tmp_path, "¿qué tengo hoy?")
    assert ag.asked == ["¿qué tengo hoy?"] and tg.sent == ["Buenas, Miguel."]


def test_nueva_starts_a_new_conversation(tmp_path):
    tg, ag = run(tmp_path, "/nueva")
    assert ag.resets == 1 and ag.asked == []


def test_commands_never_reach_claude(tmp_path):
    for c in ("/start", "/estado", "/ayuda@alfred_bot"):
        tg, ag = run(tmp_path, c)
        assert ag.asked == [] and tg.sent


# Files

from app import media  # noqa: E402


def test_attachments_take_the_biggest_photo_and_every_kind():
    msg = {"photo": [{"file_id": "s", "file_size": 10}, {"file_id": "b", "file_size": 900}],
           "document": {"file_id": "d", "file_name": "../../etc/passwd", "file_size": 5, "mime_type": "text/plain"},
           "voice": {"file_id": "v", "file_size": 3}}
    found = {a.kind: a for a in media.attachments(msg)}
    assert found["photo"].file_id == "b"
    assert found["document"].name == "passwd"
    assert found["voice"].name == "voice.ogg" and found["voice"].is_sound


def test_names_never_leave_their_folder():
    assert media.safe_name("../../x/.ssh") == "ssh"
    assert media.safe_name("Factura enero (1).pdf") == "Factura enero _1_.pdf"
    assert media.safe_name("...") == "file"


def test_files_land_in_a_dated_inbox_without_overwriting(tmp_path):
    now = datetime(2026, 12, 31, 10, 5, 7, tzinfo=persona.TZ)
    first = media.inbox_path(tmp_path, "a.pdf", now)
    assert first == tmp_path / "inbox" / "2026-12-31" / "100507-a.pdf"
    first.parent.mkdir(parents=True)
    first.write_text("x")
    assert media.inbox_path(tmp_path, "a.pdf", now).name == "100507-a-2.pdf"


def test_claude_is_told_what_came_where_and_what_was_said(tmp_path):
    voice = media.Attachment("voice", "v", "voice.ogg", 3, path=tmp_path / "inbox" / "d" / "v.ogg", transcript="compra leche")
    big = media.Attachment("document", "d", "video.mov", 30_000_000)
    out = media.describe([voice, big], tmp_path, "")
    assert "[Miguel sent a voice note, saved at inbox/d/v.ogg]" in out
    assert "[Transcript: compra leche]" in out
    assert "over 20 MB" in out


def test_outbox_files_are_sent_once(tmp_path):
    box = media.outbox(tmp_path)
    (box / "resultado.pdf").write_text("x")
    assert [p.name for p in media.take_outbox(tmp_path)] == ["resultado.pdf"]
    assert media.take_outbox(tmp_path) == []


def test_file_tools_only_inside_the_work_folder(tmp_path):
    check = agent.file_guard(tmp_path)
    ok = asyncio.run(check("Read", {"file_path": "inbox/a.pdf"}, None))
    out = asyncio.run(check("Read", {"file_path": str(Path.home() / ".config/alfred/brain-token")}, None))
    climb = asyncio.run(check("Write", {"file_path": "outbox/../../x"}, None))
    web = asyncio.run(check("WebFetch", {"url": "https://x.y"}, None))
    bash = asyncio.run(check("Bash", {"command": "ls"}, None))
    escape = asyncio.run(check("Bash", {"command": "ls", "dangerouslyDisableSandbox": True}, None))
    assert ok.behavior == bash.behavior == "allow"
    assert out.behavior == climb.behavior == web.behavior == escape.behavior == "deny"


def test_bash_is_sandboxed_without_network_or_home(tmp_path):
    o = agent.options(cfg(tmp_path), None)
    sb = o.sandbox
    assert sb["enabled"] and sb["failIfUnavailable"] and not sb["allowUnsandboxedCommands"]
    assert sb["network"] == {"allowedDomains": [], "strictAllowlist": True}
    assert str(Path.home()) in sb["filesystem"]["denyRead"]
    assert sb["filesystem"]["allowWrite"] == [str(tmp_path / "work")]
    assert {"name": "CLAUDE_CODE_OAUTH_TOKEN", "mode": "deny"} in sb["credentials"]["envVars"]
    assert "WebFetch" not in o.tools and "Bash" in o.tools


class Downloads(FakeTelegram):
    def __init__(self):
        super().__init__()
        self.files: list[str] = []

    async def download(self, file_id, dest):
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(b"%PDF")
        return dest

    async def send_file(self, chat, path, caption=""):
        self.files.append(path.name)


def test_a_document_is_saved_shown_to_claude_and_the_result_sent_back(tmp_path):
    tg, ag = Downloads(), FakeAgent(tmp_path)
    c = cfg(tmp_path)
    a = Alfred(c, tg, ag)

    async def ask(text, kind="chat"):
        ag.asked.append(text)
        (c.work_dir / "outbox" / "rotado.pdf").write_text("x")
        return agent.Answer(text="Te lo devuelvo girado.")

    ag.ask = ask
    msg = {"chat": {"id": OWNER, "type": "private"}, "from": {"id": OWNER}, "caption": "gíralo",
           "document": {"file_id": "d", "file_name": "plano.pdf", "file_size": 4}}
    asyncio.run(a.handle([msg]))
    assert "[Miguel sent a file, saved at inbox/" in ag.asked[0] and ag.asked[0].endswith("gíralo")
    assert tg.sent == ["Te lo devuelvo girado."] and tg.files == ["rotado.pdf"]


def test_an_album_is_one_message(tmp_path):
    a = Alfred(cfg(tmp_path), FakeTelegram(), FakeAgent(tmp_path))

    async def go():
        for i in range(3):
            a.inbox.put_nowait({"media_group_id": "g", "i": i})
        a.inbox.put_nowait({"text": "otro"})
        return await a.next_batch(), await a.next_batch()

    album, other = asyncio.run(go())
    assert [m["i"] for m in album] == [0, 1, 2] and other == [{"text": "otro"}]
