"""An AI button works like a slash command, and the AI answers for the whole resume (user, 2026-12-17).

The chat showed a rewrite's whole prompt as the user's message ("我需要知道你那个最细节的提示词是怎么写的吗？"),
and the rewrite ended with "I didn't run the one-page check" while four bullets were too short ("不管是干哪一部分，
都要有全局思维，要负责"). Now the chat shows the button's subject and what the user typed; every chat is told it
answers for the whole resume; and the window checks the resume itself after a writing button."""
from __future__ import annotations

import shutil

import pytest

from conftest import calls
from resume import prompts

needs_tex = pytest.mark.skipif(not shutil.which("xelatex"), reason="xelatex not installed")


def _entry(server, eid):
    s = server.req("GET", "/api/state")[1]
    return s, next(x for x in s["doc"]["entries"] if x["id"] == eid)


def test_a_button_message_shows_its_subject_and_the_agent_gets_the_whole_prompt(server, fake_claude):
    chat = server.req("POST", "/api/chats")[1]
    code, r = server.req("POST", f"/api/chats/{chat['id']}/send",
                         {"action": "polish", "entry_id": "EXP-002", "subset_id": "RES-TECH-EN", "lang": "en", "text": "更简洁"})
    assert code == 200 and r["shown"] == "“QuizLoom”: 更简洁"
    server.wait_idle(chat["id"])
    first = server.req("GET", f"/api/chats/{chat['id']}")[1]["messages"][0]
    assert first["text"] == "“QuizLoom”: 更简洁" and first["meta"]["action"] == "polish"   # never the prompt
    sent = calls(fake_claude)[0]["stdin"]
    assert "resume-writing.md" in sent and "render.py" in sent and "更简洁" in sent          # the agent gets all of it


def test_a_button_with_nothing_typed_shows_only_its_subject(server, fake_claude):
    s, e = _entry(server, "EXP-002")
    e["interview"] = [{"q": "Why a multi-stage pipeline?", "a": "Because one prompt drifted."}]
    server.req("PUT", "/api/item", {"kind": "entry", "id": "EXP-002", "data": e, "base": s["hashes"]["entry"]["EXP-002"]})
    chat = server.req("POST", "/api/chats")[1]
    code, r = server.req("POST", f"/api/chats/{chat['id']}/send",
                         {"action": "probe", "entry_id": "EXP-002", "subset_id": "RES-TECH-EN", "path": [0], "lang": "en"})
    assert code == 200 and r["shown"] == "“QuizLoom” · Why a multi-stage pipeline?"
    server.wait_idle(chat["id"])
    chat = server.req("POST", "/api/chats")[1]
    code, r = server.req("POST", f"/api/chats/{chat['id']}/send", {"action": "translate", "entry_id": "EXP-002",
                                                                   "subset_id": "RES-TECH-EN", "target": "zh"})
    assert code == 200 and r["shown"] == "“QuizLoom” → 简体中文"
    server.wait_idle(chat["id"])


def test_every_chat_is_told_it_answers_for_the_whole_resume():
    ctx = prompts.ui_context("E:/x/resume.yaml", {"id": "RES-1", "lang": "en"}, None)
    assert "You answer for the whole resume" in ctx and "one page" in ctx and "Layout" in ctx
    assert "never end with \"I didn't check X\"" in ctx and "the window runs the same check itself" in ctx
    assert "prints the page count and every bullet out of the Layout range" in ctx


def test_a_button_prompt_is_short_and_asks_for_a_reply_in_the_interface_language():
    text = prompts.rewrite_message("Paper2Exam", ["zh", "en"], "RES-1", "E:/x/resume.yaml", "突出架构")
    assert len(text) < 2600, len(text)
    assert text.rstrip().endswith("Reply in 简体中文.") or text.rstrip().endswith("Reply in English.")
    assert "--lang zh" in text and "--lang en" in text and "one page" in text


@needs_tex
def test_the_window_checks_pages_and_bullets_after_a_writing_button(server):
    check = lambda **b: server.req("POST", "/api/subsets/RES-TECH-EN/check", b)  # noqa: E731
    code, r = check(langs=["en"], entries=[])
    assert code == 200 and r["ok"] is True and r["langs"][0]["pages"] == 1 and "一页" in r["say"]   # the suite speaks Chinese

    s, e = _entry(server, "EXP-002")
    e["bullets"][0] = {"en": "Built it"}                                 # far under the least of a line
    server.req("PUT", "/api/item", {"kind": "entry", "id": "EXP-002", "data": e, "base": s["hashes"]["entry"]["EXP-002"]})
    code, r = check(langs=["en"], entries=["EXP-002"])
    assert code == 200 and r["ok"] is False
    bad = r["langs"][0]["bullets"]
    assert 0 in [b["index"] for b in bad if b["short"]] and all(b["id"] == "EXP-002" for b in bad)
    assert "QuizLoom" in r["again"] and r["say"]
    assert check(langs=["en"], entries=["EXP-003"])[1]["langs"][0]["bullets"] == []  # another entry's: not this button's

    s = server.req("GET", "/api/state")[1]
    sub = next(x for x in s["doc"]["subsets"] if x["id"] == "RES-TECH-EN")
    sub.setdefault("layout", {})["font_size"] = 40                     # runs onto a second page
    put = server.req("PUT", "/api/item", {"kind": "subset", "id": "RES-TECH-EN", "data": sub, "base": s["hashes"]["subset"]["RES-TECH-EN"]})
    assert put[0] == 200, put
    code, r = check(langs=["en"], entries=[])
    assert code == 200 and r["ok"] is False and r["langs"][0]["over"] and r["langs"][0]["pages"] > 1
    assert str(r["langs"][0]["pages"]) in r["again"]
    assert server.req("POST", "/api/subsets/NOPE/check", {})[0] == 404
