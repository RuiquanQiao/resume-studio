"""HTTP API and the Claude Code chat bridge (with a fake `claude`)."""
from __future__ import annotations

import base64
import json
import os
import shutil
import time
import urllib.parse
from pathlib import Path

import pytest

from conftest import calls

needs_tex = pytest.mark.skipif(not shutil.which("xelatex"), reason="xelatex not installed")


def test_state_and_item_update(server, data_file):
    code, s = server.req("GET", "/api/state")
    assert code == 200 and s["doc"]["entries"] and s["claude"]["available"]
    e = next(x for x in s["doc"]["entries"] if x["id"] == "EXP-003")
    e["location"] = "Harbour City"
    code, s2 = server.req("PUT", "/api/item", {"kind": "entry", "id": "EXP-003", "data": e, "base": s["hashes"]["entry"]["EXP-003"]})
    assert code == 200
    assert "location: Harbour City" in data_file.read_text(encoding="utf-8")
    # the same stale base now conflicts
    code, err = server.req("PUT", "/api/item", {"kind": "entry", "id": "EXP-003", "data": e, "base": s["hashes"]["entry"]["EXP-003"]})
    assert code == 409 and err["data"]["current"]["location"] == "Harbour City"


def test_entries_and_versions_lifecycle(server):
    code, r = server.req("POST", "/api/entries", {"section": "projects"})
    assert code == 200 and r["id"] == "EXP-006"
    code, r = server.req("POST", "/api/subsets", {"id": "RES-X", "copy_from": "RES-TECH-EN"})
    assert r["id"] == "RES-X"
    v = next(x for x in r["doc"]["subsets"] if x["id"] == "RES-X")
    assert v["entries"] and v["template"] == "classic"
    code, r = server.req("DELETE", "/api/entries/EXP-002")
    assert all("EXP-002" not in x.get("entries", []) for x in r["doc"]["subsets"])
    code, r = server.req("DELETE", "/api/subsets/RES-X")
    assert all(x["id"] != "RES-X" for x in r["doc"]["subsets"])
    code, r = server.req("DELETE", "/api/subsets/ALL")
    assert code == 400                                                  # ALL can't be deleted
    code, r = server.req("POST", "/api/entries/EXP-003/move", {"dir": 1})
    assert code == 200
    code, r = server.req("POST", "/api/subsets/ALL/render")
    assert code == 200 and r["subset"] == "ALL"


@needs_tex
def test_render_page_images_and_export(server, data_file):
    code, r = server.req("POST", "/api/subsets/RES-TECH-EN/render")
    assert code == 200 and r["ok"] and r["pages"] == 1
    if r["images"]:
        code, png = server.req("GET", "/api/subsets/RES-TECH-EN/page/1")
        assert code == 200 and png[:8] == b"\x89PNG\r\n\x1a\n"
    code, r = server.req("POST", "/api/subsets/RES-TECH-EN/export")
    assert r["ok"] and (data_file.parent / "exports" / "RES-TECH-EN.pdf").exists()


def test_reveal_refuses_paths_outside_data_folder(server):
    code, r = server.req("POST", "/api/reveal", {"path": "C:/Windows"})
    assert r["ok"] is False


def test_instance_identity(server, data_file):
    code, r = server.req("GET", "/api/instance")
    assert r["app"] == "resume-studio" and r["data"] == str(data_file.resolve())


# ---------------------------------------------------------------- chat
def _send(server, chat_id, text, **extra):
    return server.req("POST", f"/api/chats/{chat_id}/send", {"text": text, **extra})


def test_chat_is_a_real_resumed_session(server, data_file, fake_claude):
    code, chat = server.req("POST", "/api/chats")
    cid = chat["id"]
    code, r = _send(server, cid, "你好，帮我看看简历", subset_id="RES-TECH-EN", entry_id="EXP-002")
    assert code == 200
    server.wait_idle(cid)
    code, r = server.req("GET", f"/api/chats/{cid}")
    msgs = r["messages"]
    assert [m["role"] for m in msgs] == ["user", "assistant"]
    blocks = msgs[1]["blocks"]
    assert [b["type"] for b in blocks] == ["tool", "text"]           # tool step, then the reply
    assert blocks[0]["name"] == "Read" and blocks[0]["status"] == "done"
    assert blocks[1]["text"].count("好的，我看过了") == 1              # streamed text not duplicated
    sid = r["chat"]["session_id"]
    assert sid and r["chat"]["title"] in ("你好，帮我看看简历", "AI名 你好，帮我看看简历")   # its start, then the agent's name for it
    ctx_path = calls(fake_claude)[0]["argv"][calls(fake_claude)[0]["argv"].index("--append-system-prompt-file") + 1]
    ctx = open(ctx_path, encoding="utf-8").read()
    assert str(data_file.resolve()) in ctx and "RES-TECH-EN" in ctx and "EXP-002" in ctx

    _send(server, cid, "继续")
    server.wait_idle(cid)
    first, second = calls(fake_claude)
    assert "--resume" not in first["argv"]
    assert second["argv"][second["argv"].index("--resume") + 1] == sid
    for c in (first, second):
        argv = c["argv"]
        assert "--bare" not in argv and "--system-prompt" not in argv   # Claude Code's own brain stays
        assert "--append-system-prompt-file" in argv
        assert c["cwd"] == str(data_file.parent)                        # CLAUDE.md / skills of the data folder load
    assert first["stdin"] == "你好，帮我看看简历"                        # user's words untouched, no language forcing


def test_tool_rows_keep_what_claude_code_shows(server, fake_claude):
    """An edit keeps its old and new text (drawn as a diff), a command its whole text, a subagent its own
    steps, and a reply how long it took; output is kept well past the old 400 characters."""
    cid = server.req("POST", "/api/chats")[1]["id"]
    _send(server, cid, "SHOWCASE")
    server.wait_idle(cid)
    msg = server.req("GET", f"/api/chats/{cid}")[1]["messages"][1]
    tools = {b["id"]: b for b in msg["blocks"] if b["type"] == "tool"}
    edit = tools["toolu_s3"]["input"]["edits"][0]
    assert edit["old"].startswith("  - Built a tool") and "multi-stage AI agent" in edit["new"]
    assert tools["toolu_s4"]["input"]["lines"] == 31 and tools["toolu_s4"]["input"]["content"].startswith("# Notes")
    bash = tools["toolu_s5"]
    assert bash["input"]["command"].endswith("/report.xml") and len(bash["hint"]) == 160 < len(bash["input"]["command"])
    assert len(bash["result"]) > 400 and bash["result"].count("PASSED") > 30
    assert bash["result"].startswith("tests/e2e/test_ui.py::test_case_1 PASSED") and bash["result"].endswith("119 passed in 42.0s")
    agent = tools["toolu_s7"]
    assert agent["step_count"] == 3 and [s["name"] for s in agent["steps"]] == ["Glob", "Grep", "Read"]
    assert all(s["status"] == "done" for s in agent["steps"])
    assert not {"toolu_c1", "toolu_c2", "toolu_c3"} & set(tools)        # the subagent's steps stay under its row
    assert isinstance(msg["took"], (int, float)) and msg["took"] >= 0


def test_one_chat_knows_every_workspace_and_what_is_on_screen(server, data_file, fake_claude):
    """docs/LAYOUT.md: a chat started anywhere can update the tracker and drive the browser, and is told what the window shows."""
    code, chat = server.req("POST", "/api/chats")
    code, r = _send(server, chat["id"], "Xinghe 一面过了", subset_id="RES-TECH-EN", screen="the company 星河科技")
    assert code == 200
    server.wait_idle(chat["id"])
    argv = calls(fake_claude)[0]["argv"]
    ctx = open(argv[argv.index("--append-system-prompt-file") + 1], encoding="utf-8").read()
    assert "hunt.py" in ctx and "browser.py" in ctx and str(data_file.resolve()) in ctx
    assert "On screen right now: the company 星河科技" in ctx
    assert "The entry being edited" not in ctx   # none was open
    # on Windows it is told how to send Chinese so it isn't turned into "?", and the Python it runs speaks UTF-8
    assert ("Windows PowerShell hands text piped into a program" in ctx) == (os.name == "nt")
    assert calls(fake_claude)[0]["env"].get("PYTHONUTF8") == "1"


def test_a_question_from_the_resume_workspace_is_about_the_resume(server, data_file, fake_claude):
    """User, 2026-12-17: asked what a word in the resume meant, the chat searched the project folders as if the question
    were about a codebase. From the Resume workspace it is told the resume is on screen, and every chat is told to look
    a word up in the data file first and answer by entry and bullet."""
    cid = server.req("POST", "/api/chats")[1]["id"]
    _send(server, cid, "这个词是什么意思？", subset_id="RES-TECH-EN", ws="resume")
    server.wait_idle(cid)
    argv = calls(fake_claude)[0]["argv"]
    ctx = open(argv[argv.index("--append-system-prompt-file") + 1], encoding="utf-8").read()
    assert "On screen right now: the Resume workspace" in ctx and "PDF preview" in ctx
    assert "A hint, not the subject" in ctx                                 # what is on screen only hints
    assert "You are the assistant built into Resume Studio" in ctx and "Look in the user's own data first" in ctx
    assert "Speak only of what the user can see" in ctx and "`T3`" in ctx   # 2026-12-17: "T3" in a reply, never on screen


def _info(server, fresh: bool = False):
    """`fresh`: read anew after the test changed Claude Code's settings. The app reads them once at its start, in the
    background; on a slow machine (CI) that read finishes before the test's change and would be what comes back."""
    if fresh:
        server.req("GET", "/api/claude?refresh=1")
    for _ in range(100):
        code, r = server.req("GET", "/api/claude")
        if r["info"]:
            return r
        time.sleep(0.1)
    raise AssertionError(r)


def test_claude_info_lists_models_efforts_and_commands(server):
    r = _info(server)
    info = r["info"]
    names = [m["name"] for m in info["models"]]
    assert names == ["Opus 5.5", "Sonnet 5.5", "Fable 5.1", "Haiku 4.5"]          # the menu Claude Code shows
    fable = next(m for m in info["models"] if m["name"] == "Fable 5.1")
    assert fable["value"] == "claude-fable-5-1[1m]" and fable["tag"]               # the CLI's own id is used
    assert next(m for m in info["models"] if m["name"] == "Haiku 4.5")["efforts"] == []
    assert {m["name"] for m in info["more_models"]} == {"Sonnet 5", "Opus 5"}      # the CLI's aliases stay reachable
    assert info["default_model"]["name"] == "Sonnet 5"
    assert info["efforts"] == ["low", "medium", "high", "xhigh", "max"]
    cmds = {c["name"]: c for c in info["commands"]}
    assert "compact" in cmds and cmds["resume-studio"]["source"] == "user"
    assert info["account"]["plan"] == "Claude Pro" and r["modes"] == ["default", "acceptEdits", "plan", "auto"]


def test_more_models_are_listed_by_name_whichever_way_claude_code_says_it():
    """2026-12-30: 2.1.288 moved the name out of the description, and "More models" listed three "Best for everyday,
    complex tasks"."""
    from core.claude_info import normalize
    new = {"value": "claude-opus-4-8", "resolvedModel": "claude-opus-4-8", "displayName": "Opus 4.8", "description": "Best for everyday, complex tasks"}
    old = {"value": "claude-opus-4-7", "resolvedModel": "claude-opus-4-7", "displayName": "Opus", "description": "Opus 4.7 · Best for everyday, complex tasks"}
    bare = {"value": "claude-opus-4-6", "resolvedModel": "claude-opus-4-6", "displayName": "Opus", "description": "Opus 4.6"}
    more = normalize({"models": [new, old, bare]})["more_models"]
    assert [m["name"] for m in more] == ["Opus 4.8", "Opus 4.7", "Opus 4.6"]
    assert [m["desc"] for m in more[:2]] == ["Best for everyday, complex tasks"] * 2


def test_following_claude_code_names_the_model_its_settings_pick(server, tmp_path, monkeypatch):
    """Claude Code's answer names its built-in default; a model set in its settings is what runs, so the label says that."""
    (tmp_path / "cfg").mkdir()
    (tmp_path / "cfg" / "settings.json").write_text(json.dumps({"model": "opus"}), encoding="utf-8")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "cfg"))
    assert _info(server, fresh=True)["info"]["default_model"] == {"resolved": "claude-opus-5", "name": "Opus 5"}


def test_an_upgraded_plan_shows_although_the_sign_in_still_says_pro(server, tmp_path, monkeypatch):
    """Claude Code keeps reporting the plan stored at sign-in ("Claude Pro") after an upgrade to Max;
    its organization record in .claude.json has the new plan, and the panel shows that one."""
    (tmp_path / "cfg").mkdir()
    (tmp_path / "cfg" / ".claude.json").write_text(json.dumps({"oauthAccount": {
        "emailAddress": "test@example.com", "organizationType": "claude_max",
        "organizationRateLimitTier": "default_claude_max_5x"}}), encoding="utf-8-sig")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "cfg"))
    assert _info(server, fresh=True)["info"]["account"]["plan"] == "Claude Max 5x"


def test_the_plan_record_is_used_only_when_it_is_the_same_account(tmp_path):
    from core.claude_info import current_plan
    cfg = tmp_path / ".claude.json"
    acct = {"email": "a@x.com", "plan": "Claude Pro"}
    assert current_plan(acct, cfg) == "Claude Pro"                                   # no file: the CLI's answer
    cfg.write_text("{not json", encoding="utf-8")
    assert current_plan(acct, cfg) == "Claude Pro"                                   # unreadable: the CLI's answer
    rec = {"emailAddress": "b@x.com", "organizationType": "claude_max"}
    cfg.write_text(json.dumps({"oauthAccount": rec}), encoding="utf-8")
    assert current_plan(acct, cfg) == "Claude Pro"                                   # another account's record
    rec["emailAddress"] = "a@x.com"
    cfg.write_text(json.dumps({"oauthAccount": rec}), encoding="utf-8")
    assert current_plan(acct, cfg) == "Claude Max"                                   # no tier: no multiplier
    rec["organizationRateLimitTier"] = "default_claude_max_20x"
    cfg.write_text(json.dumps({"oauthAccount": rec}), encoding="utf-8")
    assert current_plan(acct, cfg) == "Claude Max 20x"
    rec["organizationType"] = "something_new"
    cfg.write_text(json.dumps({"oauthAccount": rec}), encoding="utf-8")
    assert current_plan(acct, cfg) == "Claude Pro"                                   # unknown kind: the CLI's answer


def test_chat_model_effort_and_mode(server, fake_claude):
    code, chat = server.req("POST", "/api/chats", {"model": "claude-opus-5-5", "effort": "high", "mode": "plan"})
    cid = chat["id"]
    assert (chat["model_choice"], chat["effort"], chat["mode"]) == ("claude-opus-5-5", "high", "plan")
    _send(server, cid, "hi")
    server.wait_idle(cid)
    argv = calls(fake_claude)[-1]["argv"]
    assert argv[argv.index("--model") + 1] == "claude-opus-5-5"
    assert argv[argv.index("--effort") + 1] == "high"
    assert argv[argv.index("--permission-mode") + 1] == "plan"
    assert "--permission-prompt-tool" in argv and "--permission-prompts" not in argv   # prompts reach the UI
    assert argv[argv.index("--input-format") + 1] == "stream-json"
    allowed = argv[argv.index("--allowedTools") + 1].split(",")
    assert "Edit" not in allowed and "Write" not in allowed                    # the mode decides edits, not a blanket allow

    code, meta = server.req("PUT", f"/api/chats/{cid}", {"model": None, "effort": None, "mode": None})   # follow the CLI
    assert code == 200 and meta["model_choice"] is None and meta["effort"] is None and meta["mode"] is None
    _send(server, cid, "again")
    server.wait_idle(cid)
    argv = calls(fake_claude)[-1]["argv"]
    assert "--model" not in argv and "--effort" not in argv and "--permission-mode" not in argv and "--resume" in argv

    for bad in ({"model": "--dangerous"}, {"model": "a&b"}, {"effort": "huge"}, {"mode": "bypassPermissions"}, {"title": "  "}):
        assert server.req("PUT", f"/api/chats/{cid}", bad)[0] == 400, bad
    assert server.req("PUT", f"/api/chats/{cid}", {"title": "改名了"})[1]["title"] == "改名了"
    assert server.req("PUT", "/api/chats/nope", {"model": "opus"})[0] == 404


def test_new_chat_defaults_live_in_app_prefs(server, data_file):
    """The last pick survives a restart on another port: the app's prefs keep it, Claude Code's settings don't change."""
    assert server.req("GET", "/api/claude")[1]["defaults"] is None
    code, r = server.req("PUT", "/api/chat-defaults", {"model": "sonnet", "effort": "high", "mode": None})
    picks = {"model": "sonnet", "effort": "high", "mode": None}
    assert code == 200 and r["defaults"] == {**picks, "agent": None, "by_agent": {"claude": picks}}
    prefs = json.loads((data_file.parent / "local" / "prefs.json").read_text(encoding="utf-8"))
    assert prefs["chat_defaults"] == {**picks, "agent": None, "by_agent": {"claude": picks}}
    assert server.req("GET", "/api/claude")[1]["defaults"]["model"] == "sonnet"
    assert server.req("PUT", "/api/chat-defaults", {"model": "a&b"})[0] == 400
    assert server.req("PUT", "/api/chat-defaults", {"model": None})[1]["defaults"]["model"] is None   # follow Claude Code again
    # the agent new chats start on is kept the same way, and a later model pick leaves it alone
    server.req("PUT", "/api/chat-defaults", {"model": "sonnet", "effort": "high", "mode": "auto"})
    assert server.req("PUT", "/api/chat-defaults", {"agent": "codex"})[1]["defaults"]["agent"] == "codex"
    d = server.req("PUT", "/api/chat-defaults", {"model": None, "effort": None})[1]["defaults"]
    assert d["agent"] == "codex"
    # switching agents doesn't wipe Claude Code's picks: they come back when the user returns to it
    assert d["by_agent"]["claude"] == {"model": "sonnet", "effort": "high", "mode": "auto"}
    assert server.req("GET", "/api/claude")[1]["agent"] == "codex"
    assert server.req("PUT", "/api/chat-defaults", {"agent": "nope"})[0] == 400


def _wait(cond, timeout=10, msg="condition"):
    end = time.time() + timeout
    while time.time() < end:
        v = cond()
        if v:
            return v
        time.sleep(0.05)
    raise AssertionError(msg)


def _pending(server, cid):
    def find():
        live = server.req("GET", f"/api/chats/{cid}")[1]["live"] or {}
        return next((b for b in live.get("blocks", []) if b["type"] == "ask" and b["status"] == "pending"), None)
    return _wait(find, msg="a pending card")


def _ctl(fake_claude):
    path = str(fake_claude) + ".ctl"
    try:
        return [json.loads(l) for l in open(path, encoding="utf-8") if l.strip()]
    except OSError:
        return []


def test_permission_card_allow_always_and_deny(server, fake_claude):
    code, chat = server.req("POST", "/api/chats")
    cid = chat["id"]
    _send(server, cid, "PERM write notes")
    ask = _pending(server, cid)
    assert ask["kind"] == "permission" and ask["tool"] == "Write" and ask["input"]["content"] == "hello\nworld"
    assert cid in server.req("GET", "/api/chats")[1]["waiting"]
    code, r = server.req("POST", f"/api/chats/{cid}/answer", {"request_id": ask["id"], "allow": True, "suggestion": 0})
    assert code == 200 and r["ask"]["status"] == "allowed"
    server.wait_idle(cid)
    answer = [c for c in _ctl(fake_claude) if "answer" in c][-1]["answer"]
    assert answer["behavior"] == "allow" and answer["updatedPermissions"][0]["mode"] == "acceptEdits"
    msgs = server.req("GET", f"/api/chats/{cid}")[1]["messages"]
    assert "已写入" in msgs[-1]["blocks"][-1]["text"]
    assert any(b["type"] == "ask" and b["status"] == "allowed" for b in msgs[-1]["blocks"])   # the card stays in the transcript
    assert server.req("GET", f"/api/chats/{cid}")[1]["chat"]["mode"] == "acceptEdits"        # "always" changed the mode

    _send(server, cid, "PERM again")
    ask = _pending(server, cid)
    server.req("POST", f"/api/chats/{cid}/answer", {"request_id": ask["id"], "allow": False, "message": "别写这个文件"})
    server.wait_idle(cid)
    answer = [c for c in _ctl(fake_claude) if "answer" in c][-1]["answer"]
    assert answer == {"behavior": "deny", "message": "别写这个文件"}
    assert server.req("POST", f"/api/chats/{cid}/answer", {"request_id": ask["id"], "allow": True})[0] == 409   # already over


def test_question_and_plan_cards(server, fake_claude):
    code, chat = server.req("POST", "/api/chats", {"mode": "plan"})
    cid = chat["id"]
    _send(server, cid, "QUESTION me")
    ask = _pending(server, cid)
    assert ask["kind"] == "question" and ask["input"]["questions"][0]["options"][1]["label"] == "Blue"
    server.req("POST", f"/api/chats/{cid}/answer", {"request_id": ask["id"], "answers": {"你喜欢哪个颜色？": "Blue"}})
    server.wait_idle(cid)
    assert "你选了 Blue" in server.req("GET", f"/api/chats/{cid}")[1]["messages"][-1]["blocks"][-1]["text"]

    _send(server, cid, "PLAN it")
    ask = _pending(server, cid)
    assert ask["kind"] == "plan" and "改第一条要点" in ask["input"]["plan"]
    server.req("POST", f"/api/chats/{cid}/answer", {"request_id": ask["id"], "approve": False, "feedback": "先只改措辞"})
    server.wait_idle(cid)
    assert "先只改措辞" in server.req("GET", f"/api/chats/{cid}")[1]["messages"][-1]["blocks"][-1]["text"]
    assert server.req("GET", f"/api/chats/{cid}")[1]["chat"]["mode"] == "plan"        # still planning

    _send(server, cid, "PLAN again")
    ask = _pending(server, cid)
    server.req("POST", f"/api/chats/{cid}/answer", {"request_id": ask["id"], "approve": True, "mode": "acceptEdits"})
    server.wait_idle(cid)
    answer = [c for c in _ctl(fake_claude) if "answer" in c][-1]["answer"]
    assert answer["behavior"] == "allow" and answer["updatedPermissions"] == [{"type": "setMode", "mode": "acceptEdits", "destination": "session"}]
    assert server.req("GET", f"/api/chats/{cid}")[1]["chat"]["mode"] == "acceptEdits"   # the next reply does not re-plan


def test_a_button_names_its_chat_and_a_typed_message_names_its_own(server, fake_claude):
    """A button's chat was named after the first 28 characters of its prompt (user, 2026-11-08): the button names
    it ("星河科技 添加"), an editor action is named by the server, a typed first message still by its start."""
    cid = server.req("POST", "/api/chats")[1]["id"]
    _send(server, cid, "Find out about 星河科技 and fill in all its fields: industry, strength, headquarters", title="星河科技 添加")
    server.wait_idle(cid)
    assert server.req("GET", f"/api/chats/{cid}")[1]["chat"]["title"] == "星河科技 添加"
    _send(server, cid, "继续", title="别的名字")
    server.wait_idle(cid)
    assert server.req("GET", f"/api/chats/{cid}")[1]["chat"]["title"] == "星河科技 添加"     # only the first message names it
    cid = server.req("POST", "/api/chats")[1]["id"]
    _send(server, cid, "", action="polish", entry_id="EXP-002", subset_id="RES-TECH-EN")
    server.wait_idle(cid)
    title = server.req("GET", f"/api/chats/{cid}")[1]["chat"]["title"]
    entry = next(e for e in server.req("GET", "/api/state")[1]["doc"]["entries"] if e["id"] == "EXP-002")
    name = entry["title"] if isinstance(entry["title"], str) else entry["title"].get("en") or next(iter(entry["title"].values()))
    assert title == f"{name} 润色"[:60]
    cid = server.req("POST", "/api/chats")[1]["id"]
    _send(server, cid, "   ", title="   ", attachments=[])                  # nothing to send: refused, still untitled
    _send(server, cid, "帮我看看这一段经历写得怎么样", title="  ")             # a blank title: the message names it
    server.wait_idle(cid)
    assert "帮我看看" in server.req("GET", f"/api/chats/{cid}")[1]["chat"]["title"]   # its start, or the agent's name from it


def _title_when(server, cid, want, timeout=15):
    end = time.time() + timeout
    while time.time() < end:
        got = server.req("GET", f"/api/chats/{cid}")[1]["chat"]["title"]
        if got == want:
            return got
        time.sleep(0.05)
    return server.req("GET", f"/api/chats/{cid}")[1]["chat"]["title"]


def test_a_typed_chat_is_named_by_its_agent(server, fake_claude):
    """Claude Code names only its interactive sessions, never a `-p` one (user, 2026-11-08: "a chat I start by
    typing should be named by the agent"): the app asks it once, on a small model, with no tools, nothing kept,
    in an empty folder; the message's start is the name meanwhile, and stays it when the ask fails."""
    cid = server.req("POST", "/api/chats")[1]["id"]
    _send(server, cid, "我投了字节的后端岗，下周一面，帮我准备一下项目经历怎么讲")
    assert _title_when(server, cid, "AI名 我投了字节的后端岗") == "AI名 我投了字节的后端岗"
    server.wait_idle(cid)
    ask = calls(fake_claude.with_name(fake_claude.name + ".title"))
    assert len(ask) == 1 and "我投了字节的后端岗" in ask[0]["prompt"]
    argv = ask[0]["argv"]
    assert argv[argv.index("--model") + 1] == "haiku" and "--no-session-persistence" in argv
    assert argv[argv.index("--tools") + 1] == "" and argv[argv.index("--max-turns") + 1] == "1"
    folder = Path(ask[0]["cwd"])
    assert folder.name == "naming" and folder.parent.name == ".cache" and not list(folder.iterdir())   # nothing left
    assert all("--output-format" not in c["argv"] or "stream-json" in c["argv"] for c in calls(fake_claude))   # the chat's own log: its reply only
    _send(server, cid, "继续")
    server.wait_idle(cid)
    assert len(calls(fake_claude.with_name(fake_claude.name + ".title"))) == 1        # named once, by its first message

    cid = server.req("POST", "/api/chats")[1]["id"]
    _send(server, cid, "NONAME 这一条起不了名")
    server.wait_idle(cid)
    time.sleep(0.5)
    assert server.req("GET", f"/api/chats/{cid}")[1]["chat"]["title"] == "NONAME 这一条起不了名"   # the ask failed: its start

    cid = server.req("POST", "/api/chats")[1]["id"]
    _send(server, cid, "LATETITLE 我自己会改名")
    server.req("PUT", f"/api/chats/{cid}", {"title": "我起的名字"})                      # renamed while the agent thinks
    time.sleep(2.2)
    assert server.req("GET", f"/api/chats/{cid}")[1]["chat"]["title"] == "我起的名字"     # the user's name stays
    server.wait_idle(cid)

    cid = server.req("POST", "/api/chats")[1]["id"]
    before = len(calls(fake_claude.with_name(fake_claude.name + ".title")))
    _send(server, cid, "Find out about 星河科技", title="星河科技 添加")
    server.wait_idle(cid)
    time.sleep(0.3)
    assert len(calls(fake_claude.with_name(fake_claude.name + ".title"))) == before    # a button's chat: named by the button


def test_queue_while_running_and_interrupt(server, fake_claude):
    code, chat = server.req("POST", "/api/chats")
    cid = chat["id"]
    _send(server, cid, "PERM first")                      # waits on a card, so the next one queues
    ask = _pending(server, cid)
    code, r = _send(server, cid, "第二条")
    assert code == 200 and r["queued"] is True
    code, r2 = _send(server, cid, "第三条")
    assert server.req("DELETE", f"/api/chats/{cid}/queue/{r2['id']}")[1]["ok"] is True   # changed my mind
    assert [q["msg"]["text"] for q in server.req("GET", f"/api/chats/{cid}")[1]["live"]["queue"]] == ["第二条"]
    assert _send(server, cid, "x", action="polish", entry_id="EXP-002")[0] == 409        # actions never queue
    server.req("POST", f"/api/chats/{cid}/answer", {"request_id": ask["id"], "allow": True})
    server.wait_idle(cid)
    msgs = server.req("GET", f"/api/chats/{cid}")[1]["messages"]
    assert [m["role"] for m in msgs] == ["user", "assistant", "user", "assistant"]
    assert msgs[2]["text"] == "第二条"
    texts = [c["stdin"] for c in calls(fake_claude)]
    assert texts == ["PERM first", "第二条"] and len({json.dumps(c["argv"]) for c in calls(fake_claude)}) == 1   # same process

    _send(server, cid, "SLOW please")
    time.sleep(0.5)
    server.req("POST", f"/api/chats/{cid}/cancel")
    server.wait_idle(cid, timeout=8)
    assert any(c.get("subtype") == "interrupt" for c in _ctl(fake_claude))               # a real interrupt, not a kill
    last = server.req("GET", f"/api/chats/{cid}")[1]["messages"][-1]
    assert last["cancelled"] is True and last["error"] is None


def test_attachments_images_inline_files_by_path(server, fake_claude, tmp_path):
    png = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"0" * 64).decode()
    doc_file = tmp_path / "旧简历.pdf"
    doc_file.write_bytes(b"%PDF-1.4 fake")
    code, chat = server.req("POST", "/api/chats")
    cid = chat["id"]
    code, r = _send(server, cid, "看看这些", attachments=[{"name": "截图.png", "data": "data:image/png;base64," + png},
                                                          {"name": "旧简历.pdf", "path": str(doc_file)}])
    assert code == 200
    server.wait_idle(cid)
    c = calls(fake_claude)[-1]
    assert c["content"] == ["text", "image"]                                   # the picture goes in the message
    assert str(doc_file).replace("\\", "/") in c["stdin"] and "Read" in c["stdin"]   # the PDF is read by path
    assert "--add-dir" in c["argv"]
    user = server.req("GET", f"/api/chats/{cid}")[1]["messages"][0]
    assert user["text"] == "看看这些" and [f["image"] for f in user["files"]] == [True, False]
    code, img = server.req("GET", f"/api/chats/{cid}/file?path=" + urllib.parse.quote(user["files"][0]["path"]))
    assert code == 200 and img.startswith(b"\x89PNG")
    assert server.req("GET", f"/api/chats/{cid}/file?path=" + urllib.parse.quote("C:/Windows/win.ini"))[0] == 404
    code, r = _send(server, cid, "", attachments=[{"name": "a.png", "data": "data:image/png;base64," + png}])
    assert code == 200                                                         # a picture alone is a message


def test_fork_tasks_context_and_slash_command(server, fake_claude):
    code, chat = server.req("POST", "/api/chats", {"effort": "low"})
    cid = chat["id"]
    _send(server, cid, "TASKS first")
    server.wait_idle(cid)
    r = server.req("GET", f"/api/chats/{cid}")[1]
    assert r["chat"]["tasks"] == [{"id": "1", "subject": "读取数据", "active": "", "status": "completed"},
                                  {"id": "2", "subject": "改写要点", "active": "", "status": "pending"}]
    assert r["chat"]["context"]["used"] == 47000 and r["chat"]["context"]["model"] == "fake-model" and r["chat"]["context"]["window"] == 200000
    assert server.req("GET", "/api/claude")[1]["limits"]["windows"]["seven_day"]["utilization"] == 0.34
    # a report that names no window shows the agent's own read instead of an empty card (2026-11-17, Codex at its limit)
    agent = server.req("GET", "/api/claude")[1]["agent"]
    server.inst.chats.limits[agent] = {"status": "allowed", "windows": {}}
    server.inst.agents.info(agent).data = {**(server.inst.agents.info(agent).data or {}),
                                              "limits": {"status": "rejected", "windows": {"five_hour": {"utilization": 1.0}}}}
    assert server.req("GET", "/api/claude")[1]["limits"]["windows"]["five_hour"]["utilization"] == 1.0
    _send(server, cid, "second")
    server.wait_idle(cid)
    msgs = server.req("GET", f"/api/chats/{cid}")[1]["messages"]
    sid = server.req("GET", f"/api/chats/{cid}")[1]["chat"]["session_id"]

    code, f = server.req("POST", f"/api/chats/{cid}/fork", {"index": 2})
    assert code == 200 and f["text"] == "second" and f["chat"]["effort"] == "low"
    new = f["chat"]["id"]
    assert len(server.req("GET", f"/api/chats/{new}")[1]["messages"]) == 2
    _send(server, new, "second, rewritten")
    server.wait_idle(new)
    argv = calls(fake_claude)[-1]["argv"]
    assert argv[argv.index("--resume") + 1] == sid and "--fork-session" in argv
    assert argv[argv.index("--resume-session-at") + 1] == msgs[1]["uuid"]
    meta = server.req("GET", f"/api/chats/{new}")[1]["chat"]
    assert meta["session_id"] != sid and not meta.get("fork")                # its own session from now on
    assert server.req("POST", f"/api/chats/{cid}/fork", {"index": 1})[0] == 400   # not from Claude's message

    # rewind: same chat, back to just before "second"; Claude Code continues from there
    code, r = server.req("POST", f"/api/chats/{cid}/rewind", {"index": 2})
    assert code == 200 and r["text"] == "second" and r["dropped"] == 2
    assert len(server.req("GET", f"/api/chats/{cid}")[1]["messages"]) == 2
    _send(server, cid, "second, again")
    server.wait_idle(cid)
    argv = calls(fake_claude)[-1]["argv"]
    assert argv[argv.index("--resume") + 1] == sid and argv[argv.index("--resume-session-at") + 1] == msgs[1]["uuid"]
    sid = server.req("GET", f"/api/chats/{cid}")[1]["chat"]["session_id"]
    assert sid and sid != argv[argv.index("--resume") + 1]                     # continues as its own session

    _send(server, cid, "/context")
    server.wait_idle(cid)
    last = server.req("GET", f"/api/chats/{cid}")[1]["messages"][-1]
    assert [b["text"] for b in last["blocks"] if b["type"] == "text"] == ["## Context Usage\n\n**Tokens:** 40k / 200k (20%)"]

    # /compact: the stream says only the size before it; Claude Code's own count, asked right after, says the new one
    _send(server, cid, "/compact")
    server.wait_idle(cid)
    ctx = server.req("GET", f"/api/chats/{cid}")[1]["chat"]["context"]
    assert ctx["used"] == 47000 and ctx["window"] == 200000 and not ctx.get("compacted")


def test_a_claude_code_that_cannot_count_its_context_still_gives_the_total(server, fake_claude, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_OLD", "1")
    cid = server.req("POST", "/api/chats")[1]["id"]
    _send(server, cid, "hello")
    server.wait_idle(cid)
    context = lambda: server.req("GET", f"/api/chats/{cid}")[1]["chat"]["context"]   # noqa: E731
    assert context() == {"used": 40130, "model": "fake-model", "window": 200000}
    # /compact: the new size is unknown until the next reply, never a window with no use
    _send(server, cid, "/compact")
    server.wait_idle(cid)
    assert context()["used"] is None and context()["compacted"] and context()["window"] == 200000
    _send(server, cid, "after compact")
    server.wait_idle(cid)
    assert context() == {"used": 40130, "model": "fake-model", "window": 200000}
    assert server.req("GET", f"/api/chats/{cid}/context")[0] == 502


def test_what_fills_the_context_is_asked_outside_the_conversation(server, fake_claude):
    """2026-12-30: "Details" sent /context into the chat, which answered with a page of tables. Claude Code tells it
    over its control channel: after every reply, and when asked, with no message sent and nothing kept."""
    cid = server.req("POST", "/api/chats")[1]["id"]
    _send(server, cid, "hello")
    server.wait_idle(cid)
    chat = server.req("GET", f"/api/chats/{cid}")[1]
    ctx = chat["chat"]["context"]
    assert ctx["used"] == 47000 and {p["name"]: p["tokens"] for p in ctx["parts"]}["Messages"] == 18100
    assert [p["kind"] for p in ctx["parts"]].count("deferred") == 1 and ctx["memory"][0]["path"].endswith("CLAUDE.md")
    said = len(calls(fake_claude))
    server.req("PUT", f"/api/chats/{cid}", {"model": "opus"})
    code, r = server.req("GET", f"/api/chats/{cid}/context")          # another model since: counted for that one
    assert code == 200 and r["context"]["for"] == "opus" and r["context"]["used"] == 47000
    after = server.req("GET", f"/api/chats/{cid}")[1]
    assert after["messages"] == chat["messages"] and after["chat"]["session_id"] == chat["chat"]["session_id"]
    assert len(calls(fake_claude)) == said                             # no message reached Claude Code
    # while a reply is on its way it is asked of that very process
    _send(server, cid, "SLOW please")
    time.sleep(0.5)
    code, r = server.req("GET", f"/api/chats/{cid}/context")
    assert code == 200 and r["context"]["used"] == 47000 and server.req("GET", f"/api/chats/{cid}")[1]["running"]
    server.req("POST", f"/api/chats/{cid}/cancel")
    server.wait_idle(cid)
    assert server.req("GET", "/api/chats/nope/context")[0] == 404


def test_asking_for_the_context_writes_nothing(server, fake_claude, monkeypatch):
    from core import claude_info
    cid = server.req("POST", "/api/chats")[1]["id"]
    _send(server, cid, "hello")
    server.wait_idle(cid)
    sid = server.req("GET", f"/api/chats/{cid}")[1]["chat"]["session_id"]
    seen = []
    monkeypatch.setattr(claude_info, "control", lambda cmd, cwd, timeout, request, env=None: seen.append((cmd, request)) or {})
    assert server.req("GET", f"/api/chats/{cid}/context")[1] == {"context": None}
    cmd, request = seen[0]
    assert "--no-session-persistence" in cmd and cmd[cmd.index("--resume") + 1] == sid and request == {"subtype": "get_context_usage"}


def test_chat_error_cancel_and_busy(server, fake_claude):
    code, chat = server.req("POST", "/api/chats")
    cid = chat["id"]
    _send(server, cid, "FAIL please")
    server.wait_idle(cid)
    code, r = server.req("GET", f"/api/chats/{cid}")
    assert "模拟的错误" in (r["messages"][-1]["error"] or "")

    _send(server, cid, "SLOW please")
    time.sleep(0.4)
    code, busy = _send(server, cid, "another")
    assert code == 200 and busy["queued"] is True                     # typed while busy: waits its turn
    server.req("POST", f"/api/chats/{cid}/cancel")                    # stopping takes the queue out too (given back: below)
    server.wait_idle(cid, timeout=10)
    code, r = server.req("GET", f"/api/chats/{cid}")
    assert r["messages"][-1]["cancelled"] is True
    assert [m.get("text") for m in r["messages"] if m["role"] == "user"][-1] == "SLOW please"


def test_polish_request_and_data_edit(server, data_file, fake_claude, monkeypatch):
    monkeypatch.setenv("FAKE_CLAUDE_EDIT", json.dumps({"file": str(data_file), "from": "Solo developer", "to": "Solo developer (polished)"}))
    code, chat = server.req("POST", "/api/chats")
    code, r = _send(server, chat["id"], "更简洁", polish=True, entry_id="EXP-002")
    assert "QuizLoom" in r["text"] and "更简洁" in r["text"] and "EXP-002" not in r["text"]
    server.wait_idle(chat["id"])
    assert "Solo developer (polished)" in data_file.read_text(encoding="utf-8")
    code, s = server.req("GET", "/api/state")
    e = next(x for x in s["doc"]["entries"] if x["id"] == "EXP-002")
    assert e["subtitle"]["en"] == "Solo developer (polished)"


def test_mock_interview_questions_follow_ups_and_answers(server, data_file, fake_claude):
    s = server.req("GET", "/api/state")[1]
    e = next(x for x in s["doc"]["entries"] if x["id"] == "EXP-002")
    e["interview"] = [{"q": "Why a multi-stage pipeline?", "a": "Because one prompt drifted.",
                       "follow_ups": [{"q": "How did you see it drift?", "a": ""}]}]
    server.req("PUT", "/api/item", {"kind": "entry", "id": "EXP-002", "data": e, "base": s["hashes"]["entry"]["EXP-002"]})
    code, chat = server.req("POST", "/api/chats")
    cid = chat["id"]
    send = lambda **b: server.req("POST", f"/api/chats/{cid}/send", {"subset_id": "RES-TECH-EN", "entry_id": "EXP-002", **b})  # noqa: E731

    code, r = send(action="mock", lang="zh", text="字节后端")
    assert code == 200 and "QuizLoom" in r["text"] and "`interview`" in r["text"] and "字节后端" in r["text"]
    assert "简体中文" in r["text"] and "【待补充" in r["text"]               # its language; never invent facts
    server.wait_idle(cid)
    code, r = send(action="probe", path=[0], lang="en")
    assert code == 200 and "Why a multi-stage pipeline?" in r["text"] and "interview[0]" in r["text"] and "follow_ups" in r["text"]
    server.wait_idle(cid)
    code, r = send(action="answer", path=[0, 0], lang="en")
    assert code == 200 and "How did you see it drift?" in r["text"] and "interview[0].follow_ups[0]" in r["text"]
    server.wait_idle(cid)
    assert send(action="probe", path=[3])[0] == 404                        # a question that isn't there
    assert send(action="answer", path="0")[0] == 404
    msgs = server.req("GET", f"/api/chats/{cid}")[1]["messages"]
    assert [m["meta"].get("action") for m in msgs if m["role"] == "user"] == ["mock", "probe", "answer"]

    from resume import model                                             # private: never on the resume
    doc = server.req("GET", "/api/state")[1]["doc"]
    assert "one prompt drifted" in json.dumps(doc) and "one prompt drifted" not in json.dumps(model.build_view(doc, model.get_subset(doc, "ALL")))


def test_bilingual_and_one_line_actions(server, data_file, fake_claude):
    s = server.req("GET", "/api/state")[1]
    e = next(x for x in s["doc"]["entries"] if x["id"] == "EXP-002")
    e["bullets"].append({"en": "Designed an evaluation harness that scores every generated question against the source paper and flags hallucinated facts before export"})
    server.req("PUT", "/api/item", {"kind": "entry", "id": "EXP-002", "data": e, "base": s["hashes"]["entry"]["EXP-002"]})
    code, chat = server.req("POST", "/api/chats")
    cid = chat["id"]
    send = lambda **b: server.req("POST", f"/api/chats/{cid}/send", {"subset_id": "RES-TECH-EN", **b})  # noqa: E731

    code, r = send(action="translate", entry_id="EXP-002", target="zh")
    assert code == 200
    t = r["text"]
    assert "简体中文 version" in t and "not a sentence-by-sentence translation" in t and "--lang zh" in t and "RES-TECH-EN" in t
    assert "''" in t                                                   # how to drop a bullet in one language
    server.wait_idle(cid)

    code, r = send(action="fit", entry_id="EXP-002", lang="en")
    assert code == 200 and "bullet 3 (" in r["text"] and "evaluation harness" in r["text"]
    server.wait_idle(cid)
    code, r = send(action="fit", entry_id="EXP-001", lang="en")
    assert code == 409                                                 # education: the range does not hold it

    code, r = send(action="batch_translate", target="zh")
    assert code == 200 and "QuizLoom" in r["text"]                   # the entry lacking Chinese is listed
    server.wait_idle(cid)
    code, r = send(action="batch_fit")
    assert code == 200 and "QuizLoom" in r["text"]
    server.wait_idle(cid)
    msgs = server.req("GET", f"/api/chats/{cid}")[1]["messages"]
    assert [m["meta"].get("action") for m in msgs if m["role"] == "user"] == ["translate", "fit", "batch_translate", "batch_fit"]
    code, r = send(action="nope")
    assert code == 400


def _unsent(q):
    """The texts of every chat.unsent event so far."""
    out = []
    while not q.empty():
        event, payload = q.get_nowait()
        if event == "chat.unsent":
            out += [m["text"] for m in json.loads(payload)["messages"]]
    return out


def test_queued_messages_come_back_when_the_reply_is_stopped_or_dies(server, fake_claude):
    """They were dropped without a word: not in the chat, the queue or the box (review, 2026-12-24)."""
    events = server.inst.app.bus.subscribe()
    cid = server.req("POST", "/api/chats")[1]["id"]
    _send(server, cid, "PERM first")
    _pending(server, cid)
    _send(server, cid, "第二条")
    server.req("POST", f"/api/chats/{cid}/cancel")
    server.wait_idle(cid)
    assert _unsent(events) == ["第二条"]

    _send(server, cid, "CRASH now")
    ask = _pending(server, cid)
    _send(server, cid, "第三条")
    server.req("POST", f"/api/chats/{cid}/answer", {"request_id": ask["id"], "allow": True})
    server.wait_idle(cid)
    assert _unsent(events) == ["第三条"]
    msgs = server.req("GET", f"/api/chats/{cid}")[1]["messages"]
    assert "boom" in msgs[-1]["error"] and [m["text"] for m in msgs if m["role"] == "user"] == ["PERM first", "CRASH now"]


def test_stop_before_the_agent_has_started_still_stops_it(server, fake_claude, monkeypatch):
    """Stop pressed right after sending did nothing: there was no process to interrupt yet."""
    import threading

    from core import drivers

    go, real = threading.Event(), drivers.subprocess.Popen

    class Slow(real):
        def __init__(self, *a, **k):
            if "stream-json" in a[0]:
                go.wait(10)
            super().__init__(*a, **k)
    monkeypatch.setattr(drivers.subprocess, "Popen", Slow)
    cid = server.req("POST", "/api/chats")[1]["id"]
    _send(server, cid, "SLOW please")
    server.req("POST", f"/api/chats/{cid}/cancel")
    go.set()
    server.wait_idle(cid, timeout=12)
    assert server.req("GET", f"/api/chats/{cid}")[1]["messages"][-1]["cancelled"] is True


def test_an_archived_chat_is_not_rewound(server, fake_claude):
    cid = server.req("POST", "/api/chats")[1]["id"]
    _send(server, cid, "hello")
    server.wait_idle(cid)
    server.inst.chats.store.update_meta(cid, archived=True)
    assert server.req("POST", f"/api/chats/{cid}/rewind", {"index": 0})[0] == 409
    assert len(server.req("GET", f"/api/chats/{cid}")[1]["messages"]) == 2


def test_a_long_name_is_kept_whole(server):
    cid = server.req("POST", "/api/chats")[1]["id"]
    name = "一个很长的名称" * 20
    assert server.req("PUT", f"/api/chats/{cid}", {"title": name})[1]["title"] == name


def test_chats_are_found_by_what_was_said(server):
    store = server.inst.chats.store
    a = store.create(title="A")["id"]
    b = store.create(title="B")["id"]
    store.save_messages(a, [{"role": "user", "text": "Shorten the\n  SECOND bullet, please"}])
    store.save_messages(b, [{"role": "assistant", "blocks": [{"type": "tool", "name": "Bash", "hint": "second"}, {"type": "text", "text": "x" * 90 + " margins " + "y" * 90}]}])
    find = lambda q: server.req("GET", "/api/chats/search?q=" + urllib.parse.quote(q))[1]["found"]
    assert find("the second bullet") == {a: "Shorten the SECOND bullet, please"}    # across a line break, in any case
    hit = find("margins")
    assert list(hit) == [b] and hit[b].startswith("…") and hit[b].endswith("…") and "margins" in hit[b]
    assert find("") == {} and find("nowhere") == {}
