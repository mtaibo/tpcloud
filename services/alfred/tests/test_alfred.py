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


def test_claude_gets_only_the_brain_and_nothing_from_disk(tmp_path):
    o = agent.options(cfg(tmp_path), resume="abc")
    assert o.tools == []
    assert o.allowed_tools == ["mcp__brain"]
    assert o.permission_mode == "dontAsk"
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
