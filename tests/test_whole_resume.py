"""An AI button works like a slash command, and the AI answers for the whole resume (2026-12-17).

The chat showed a rewrite's whole prompt as the user's message (of no use to someone who clicked a button),
and the rewrite ended with "I didn't run the one-page check" while four bullets were too short (whatever part is worked
on, the whole resume must stay right). Now the chat shows the button's subject and what the user typed; every chat is told it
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
    assert "prints the page count, every bullet out of the Layout range" in ctx and "subtitle and tech line" in ctx


def test_a_button_prompt_is_short_and_asks_for_a_reply_in_the_interface_language():
    text = prompts.rewrite_message("QuizLoom", ["zh", "en"], "RES-1", "E:/x/resume.yaml", "突出架构")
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


# ---------------------------------------------------------------- the subtitle and tech line
# (2026-12-17: the subtitle and the tech keywords share one line, no shorter than 70% of it and never past it)

def _put_entry(server, eid, **fields):
    s, e = _entry(server, eid)
    e.update(fields)
    code, r = server.req("PUT", "/api/item", {"kind": "entry", "id": eid, "data": e, "base": s["hashes"]["entry"][eid]})
    assert code == 200, r


def _meta(server, eid, lang="en"):
    code, r = server.req("POST", "/api/subsets/RES-TECH-EN/measure", {"lang": lang})
    assert code == 200 and r["ok"], r
    return r["meta"].get(eid) or {}


@needs_tex
@pytest.mark.parametrize("template", ["classic", "modern", "timeline"])
def test_every_template_measures_the_line_with_the_tech_keywords(server, template):
    s = server.req("GET", "/api/state")[1]
    sub = next(x for x in s["doc"]["subsets"] if x["id"] == "RES-TECH-EN")
    sub["template"] = template
    assert server.req("PUT", "/api/item", {"kind": "subset", "id": "RES-TECH-EN", "data": sub,
                                           "base": s["hashes"]["subset"]["RES-TECH-EN"]})[0] == 200
    m = _meta(server, "EXP-002")                                  # QuizLoom: Next.js, Prisma, SQLite
    assert m["tech"]["n"] == 1 and 0 < m["tech"]["fill"] < 1
    if template != "classic":
        assert m["sub"]["n"] == 1                                 # the title line, with the subtitle and dates


@needs_tex
def test_the_check_flags_a_subtitle_and_tech_line_too_short_or_onto_a_second_line(server):
    check = lambda eid: server.req("POST", "/api/subsets/RES-TECH-EN/check", {"langs": ["en"], "entries": [eid]})[1]  # noqa: E731
    r = check("EXP-002")                                          # "Solo developer | Next.js, Prisma, SQLite": short
    line = [x for x in r["langs"][0]["meta"] if x["kind"] == "tech"]
    assert r["ok"] is False and line and line[0]["short"] and line[0]["id"] == "EXP-002"
    assert "QuizLoom" in r["again"] and "副标题与技术关键词行" in r["again"]

    _put_entry(server, "EXP-002", subtitle={"en": "Solo developer and maintainer of the whole product", "zh": "独立开发"},
               tech=["Next.js", "Prisma", "SQLite", "PostgreSQL", "Playwright", "Tailwind CSS", "Docker", "Vitest"])
    line = [x for x in check("EXP-002")["langs"][0]["meta"] if x["kind"] == "tech"]
    assert line and not line[0]["short"] and (line[0]["lines"] > 1 or line[0]["fill"] > 1)   # runs past one line

    _put_entry(server, "EXP-002", subtitle={"en": "Solo developer and maintainer", "zh": "独立开发"},
               tech=["Next.js", "Prisma", "SQLite", "PostgreSQL", "Playwright", "Tailwind CSS"])
    m = _meta(server, "EXP-002")["tech"]
    assert m["n"] == 1 and m["fill"] >= 0.7, m                   # within 70–100%: not flagged
    assert not [x for x in check("EXP-002")["langs"][0]["meta"] if x["kind"] == "tech"]


@needs_tex
def test_a_short_education_subtitle_beside_the_title_is_fine(server):
    s = server.req("GET", "/api/state")[1]
    sub = next(x for x in s["doc"]["subsets"] if x["id"] == "RES-TECH-EN")
    sub["template"] = "modern"
    server.req("PUT", "/api/item", {"kind": "subset", "id": "RES-TECH-EN", "data": sub, "base": s["hashes"]["subset"]["RES-TECH-EN"]})
    flagged = server.req("POST", "/api/subsets/RES-TECH-EN/check", {"langs": ["en"], "entries": None})[1]["langs"][0]["meta"]
    assert not [x for x in flagged if x["kind"] != "tech"]        # only the tech line has a least


def test_the_fit_button_also_brings_the_subtitle_and_tech_line_into_range():
    text = prompts.fit_message("QuizLoom", "en", "RES-1", "E:/x/resume.yaml", [],
                               [{"kind": "tech", "short": True, "lines": 1, "fill": 0.41}])
    assert "subtitle and tech keywords" in text and "41%" in text and "no trivial keywords as filler" in text


@needs_tex
def test_the_range_holds_experience_and_projects_never_education_unless_switched_on(server):
    # (2026-12-17: the length range holds internships, work and projects only; education and the like are not held to it)
    code, r = server.req("POST", "/api/subsets/RES-TECH-EN/measure", {"lang": "en"})
    assert "EXP-001" not in r["lines"] and "EXP-001" not in r["meta"]     # education: not held, not flagged
    assert "EXP-002" in r["lines"] and "EXP-002" in r["meta"]             # a project: held
    _put_entry(server, "EXP-001", bullets=[{"en": "GPA 6.5", "zh": "GPA 6.5"}])   # far under 70%: still fine
    c = server.req("POST", "/api/subsets/RES-TECH-EN/check", {"langs": ["en"], "entries": ["EXP-001"]})[1]
    assert c["ok"] is True, c

    s = server.req("GET", "/api/state")[1]
    secs = s["doc"]["sections"]
    next(x for x in secs if x["id"] == "education")["fit"] = True             # the section's own switch wins
    assert server.req("PUT", "/api/item", {"kind": "sections", "data": secs, "base": s["hashes"]["sections"]})[0] == 200
    r = server.req("POST", "/api/subsets/RES-TECH-EN/measure", {"lang": "en"})[1]
    assert "EXP-001" in r["lines"]
    assert server.req("POST", "/api/subsets/RES-TECH-EN/check", {"langs": ["en"], "entries": ["EXP-001"]})[1]["ok"] is False
