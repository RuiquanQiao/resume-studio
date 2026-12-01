"""Chats on the other agents: Codex (app-server), Pi (rpc) and the ACP ones (Qwen Code, DeepSeek Harness),
each against tests/fake_agents.py. The same chat API and cards as Claude Code; the agent is picked per chat."""
from __future__ import annotations

import json
import os
import time

import pytest

from core import agents
from core.i18n import t


def test_an_agents_error_output_reads_as_a_terminal_shows_it(monkeypatch):
    """A crash's stderr in the chat: no colour codes (a Python traceback came in full of \\x1b[35m), and text in the
    computer's code page (GBK on a Chinese Windows) read in it, not as replacement characters."""
    import locale
    from core.drivers import stderr_text

    tb = b'Traceback (most recent call last):\r\n  File \x1b[35m"fake.py"\x1b[0m, line \x1b[35m255\x1b[0m\r\n\x1b[1;31mKeyError\x1b[0m: \x1b]8;;x\x07x'
    assert stderr_text(tb) == 'Traceback (most recent call last):\n  File "fake.py", line 255\nKeyError: x'
    monkeypatch.setattr(locale, "getpreferredencoding", lambda do_setlocale=True: "gbk")
    assert stderr_text("找不到命令 claude".encode("gbk")) == "找不到命令 claude"
    assert stderr_text("错误：已用完".encode("utf-8")) == "错误：已用完"


def test_login_opens_the_agents_own_sign_in_in_a_terminal_window(monkeypatch):
    """`/login` typed in the chat reached `claude -p`, which answered "/login isn't available in this environment"
    (2026-11-24): the sign-in now opens in a terminal window of its own (`claude auth login`), one that stays open."""
    import subprocess
    monkeypatch.setattr(agents.Agent, "command", lambda self: [r"C:\Users\o'brien\npm\claude.CMD"])
    started = []
    monkeypatch.setattr(subprocess, "Popen", lambda args, **kw: started.append((args, kw)))
    claude = agents.get("claude")
    args = agents.open_login(claude)
    assert started and started[0][0] == args
    if os.name == "nt":
        assert args[0] == "powershell.exe" and "-NoExit" in args
        # an apostrophe in the path is doubled inside PowerShell's literal string
        assert args[-1] == r"& 'C:\Users\o''brien\npm\claude.CMD' 'auth' 'login'"
        assert started[0][1]["creationflags"] & subprocess.CREATE_NEW_CONSOLE
    else:
        assert args == [r"C:\Users\o'brien\npm\claude.CMD", "auth", "login"]
    # Codex signs in by `codex login`; Pi and Qwen Code by their own menu, so the tool itself opens
    assert agents.login_command(agents.get("codex"))[-1].endswith("'login'" if os.name == "nt" else "login")
    assert not agents.login_command(agents.get("pi"))[-1].endswith("'login'")
    # a key in a file signs DeepSeek Harness in: no terminal for it
    with pytest.raises(ValueError):
        agents.login_command(agents.get("dsh"))
    assert agents.public(claude)["can_login"] and not agents.public(agents.get("dsh"))["can_login"]


def test_login_endpoint_opens_the_terminal_and_says_why_it_cannot(server, monkeypatch):
    opened = []
    monkeypatch.setattr(agents, "open_login", lambda a: opened.append(a.id) or ["x"])
    assert server.req("POST", "/api/agents/claude/login", {}) == (200, {"ok": True})
    assert opened == ["claude"]
    st, r = server.req("POST", "/api/agents/dsh/login", {})   # no command signs it in: how to, in words
    assert st == 409 and "DEEPSEEK_API_KEY" in str(r) and opened == ["claude"]

    def missing(a):
        raise FileNotFoundError(a.exe)
    monkeypatch.setattr(agents, "open_login", missing)
    st, r = server.req("POST", "/api/agents/codex/login", {})
    assert st == 404 and "codex" in str(r)


def test_codex_uses_provider_turn_start_time():
    from types import SimpleNamespace
    from core.chat import Turn
    from core.drivers import CodexDriver

    events = []
    runner = SimpleNamespace(_emit=lambda *a, **kw: events.append((a, kw)))
    turn = Turn("clock")
    turn.state = {"rpc": SimpleNamespace(dispatch=lambda msg: False), "thread": "main"}
    driver = CodexDriver(agents.get("codex"))
    local_start = turn.started_at
    for value in (None, 0, True, "invalid"):
        driver.handle(runner, turn, {"method": "turn/started", "params": {"threadId": "main", "turn": {"startedAt": value}}})
        assert turn.started_at == local_start
    driver.handle(runner, turn, {"method": "turn/started", "params": {"threadId": "child", "turn": {"startedAt": 123}}})
    assert turn.started_at == local_start
    driver.handle(runner, turn, {"method": "turn/started", "params": {"threadId": "main", "turn": {"startedAt": 1700000000}}})
    assert turn.started_at == 1700000000
    assert events[-1][1]["started_at"] == 1700000000


@pytest.fixture
def agent_log(tmp_path, monkeypatch):
    log = tmp_path / "agents.jsonl"
    monkeypatch.setenv("FAKE_AGENT_LOG", str(log))
    return log


def lines(log):
    """The fake agents' log. A line still being written (no newline yet) is left for the next look: reading it
    half-written failed `_wait` loops now and then (2026-11-04)."""
    if not log.exists():
        return []
    text = log.read_text(encoding="utf-8")
    whole = text if text.endswith("\n") else text[:text.rfind("\n") + 1]
    return [json.loads(x) for x in whole.splitlines() if x.strip()]


def sent(log, method=None, kind=None):
    """What the app wrote to the agent (JSON-RPC methods, or Pi's command types)."""
    out = [x["in"] for x in lines(log) if "in" in x]
    if method:
        out = [m for m in out if m.get("method") == method]
    if kind:
        out = [m for m in out if m.get("type") == kind]
    return out


def _wait(cond, timeout=10, msg="condition"):
    end = time.time() + timeout
    while time.time() < end:
        v = cond()
        if v:
            return v
        time.sleep(0.05)
    raise AssertionError(msg)


def new_chat(server, agent, **extra):
    code, chat = server.req("POST", "/api/chats", {"agent": agent, **extra})
    assert code == 200 and chat["agent"] == agent
    return chat["id"]


def say(server, cid, text, **extra):
    code, r = server.req("POST", f"/api/chats/{cid}/send", {"text": text, **extra})
    assert code == 200, r
    return r


def reply(server, cid):
    server.wait_idle(cid)
    msgs = server.req("GET", f"/api/chats/{cid}")[1]["messages"]
    return msgs[-1]


def text(msg):
    return "".join(b["text"] for b in msg["blocks"] if b["type"] == "text")


def pending(server, cid):
    def find():
        live = server.req("GET", f"/api/chats/{cid}")[1]["live"] or {}
        return next((b for b in live.get("blocks", []) if b["type"] == "ask" and b["status"] == "pending"), None)
    return _wait(find, msg="a pending card")


def test_every_agent_is_listed_with_how_to_get_it(server):
    code, r = server.req("GET", "/api/claude?agent=codex")
    assert code == 200 and r["agent"] == "codex" and r["available"]
    ids = [a["id"] for a in r["agents"]]
    assert ids == ["claude", "codex", "qwen", "pi", "dsh"]
    for a in r["agents"]:
        assert a["installed"] and a["install"].startswith("npm install -g ") and a["login"]
    assert r["modes"] and {m["id"] for m in r["modes"]} == {"plan", "default", "acceptEdits", "auto"}


def test_codex_info_models_efforts_account(server):
    code, r = server.req("GET", "/api/claude?agent=codex&refresh=1")
    info = r["info"]
    assert [m["value"] for m in info["models"]] == ["gpt-fake-1", "gpt-fake-2"]
    assert info["models"][0]["efforts"] == ["low", "medium", "high"] and info["models"][1]["efforts"] == []
    assert info["default_model"]["resolved"] == "gpt-fake-1"
    assert info["account"]["email"] == "me@example.com" and info["signed_in"] is True
    assert r["limits"]["windows"]["seven_day"]["utilization"] == 0.05
    assert (server.inst.studio.store.cache_dir / "agent-codex.json").exists()


def test_a_missing_agent_says_how_to_install_it(server, monkeypatch):
    monkeypatch.setenv("STUDIO_PI_CMD", "")
    monkeypatch.setattr("shutil.which", lambda name: None)
    monkeypatch.setattr("core.agents._WHICH", {})   # forget what earlier tests found on PATH
    r = server.req("GET", "/api/claude?agent=pi")[1]
    assert r["available"] is False
    pi = next(a for a in r["agents"] if a["id"] == "pi")
    assert not pi["installed"] and "pi-coding-agent" in pi["install"]
    cid = new_chat(server, "pi")
    code, err = server.req("POST", f"/api/chats/{cid}/send", {"text": "hi"})
    assert code == 409 and "pi" in err["error"]


def test_codex_chat_resumes_its_thread(server, agent_log, data_file):
    cid = new_chat(server, "codex", model="gpt-fake-2", effort="high", mode="acceptEdits")
    say(server, cid, "你好 codex")
    m = reply(server, cid)
    assert text(m) == "codex heard: 你好 codex" and m["uuid"].startswith("turn-")
    meta = server.req("GET", f"/api/chats/{cid}")[1]["chat"]
    assert meta["session_id"].startswith("t-") and meta["context"] == {"used": 1234, "window": 258400, "model": "gpt-fake-2"}
    start = sent(agent_log, "thread/start")[0]["params"]
    assert start["cwd"] == str(data_file.parent) and start["model"] == "gpt-fake-2"
    assert start["approvalPolicy"] == "on-request" and start["sandbox"] == "workspace-write"
    assert "resume.yaml" in start["developerInstructions"]          # the window's note goes in Codex's instructions slot
    turn = sent(agent_log, "turn/start")[0]["params"]
    assert turn["effort"] == "high" and turn["input"][0] == {"type": "text", "text": "你好 codex"}
    # the chat's own process; another agent's background probe may have started first and be line 0
    assert any(x["argv"][-1] == "app-server" for x in lines(agent_log) if "argv" in x)

    say(server, cid, "again")
    assert text(reply(server, cid)) == "codex heard: again"
    resume = sent(agent_log, "thread/resume")[0]["params"]
    assert resume["threadId"] == meta["session_id"]
    assert server.req("GET", "/api/claude?agent=codex")[1]["limits"]["windows"]["five_hour"]["utilization"] == 0.12


def test_codex_can_never_change_the_apps_code(server, agent_log):
    """User, 2026-11-14: Codex, asked to adjust a track, edited the app's source. The window answers Codex's
    approvals itself: a change to the code is declined (and the chat says so), one to the app's data accepted,
    and the reviewer is always the window, never Codex's own auto-reviewer."""
    root = server.inst.chats.guard.root
    cid = new_chat(server, "codex", mode="auto")
    say(server, cid, f"EDIT:{root / 'web' / 'app.js'}")
    m = reply(server, cid)
    assert text(m).startswith('edit="decline"')
    assert any(b["type"] == "note" and "app.js" in b["text"] for b in m["blocks"])
    steer = sent(agent_log, "turn/steer")
    assert steer and "read-only" in steer[-1]["params"]["input"][0]["text"]
    start = sent(agent_log, "thread/start")[-1]["params"]
    assert start["approvalsReviewer"] == "user" and start["config"]["sandbox_workspace_write"]["network_access"] is True
    assert not any(server.inst.chats.guard.contains_code(d) for d in start["config"]["sandbox_workspace_write"]["writable_roots"])
    assert "read-only" in start["developerInstructions"]
    say(server, cid, f"EDIT:{root / '.cache' / 'scratch.yaml'}")
    assert text(reply(server, cid)).startswith('edit="accept"')


def test_a_typed_codex_chat_is_named_by_codex(server, agent_log):
    """The chat's own agent names it: Codex in its one-shot mode (`exec`), nothing kept, the answer read from -o."""
    cid = new_chat(server, "codex")
    say(server, cid, "帮我看看为什么简历超出一页")
    reply(server, cid)
    end = time.time() + 15
    while time.time() < end and server.req("GET", f"/api/chats/{cid}")[1]["chat"]["title"] != "AI名 帮我看看为什么简历超":
        time.sleep(0.05)
    assert server.req("GET", f"/api/chats/{cid}")[1]["chat"]["title"] == "AI名 帮我看看为什么简历超"
    ask = lines(agent_log.with_name(agent_log.name + ".title"))
    assert len(ask) == 1 and ask[0]["argv"][1] == "exec" and "--ephemeral" in ask[0]["argv"]
    assert "-s" in ask[0]["argv"] and ask[0]["argv"][ask[0]["argv"].index("-s") + 1] == "read-only"


def test_an_agent_without_a_one_shot_mode_keeps_the_message_start(server, agent_log):
    cid = new_chat(server, "qwen")
    say(server, cid, "帮我改一下自我介绍")
    reply(server, cid)
    time.sleep(0.5)
    assert server.req("GET", f"/api/chats/{cid}")[1]["chat"]["title"] == "帮我改一下自我介绍"


def test_reply_start_time_resets_after_queue_wait(server):
    cid = new_chat(server, "codex")
    say(server, cid, "QUESTION")
    ask = pending(server, cid)
    initial = server.req("GET", f"/api/chats/{cid}")[1]["live"]["started_at"]
    say(server, cid, "SLOW")
    turn = server.inst.chats.turns[cid]
    turn.queue[0]["msg"]["at"] = initial - 600
    server.req("POST", f"/api/chats/{cid}/answer", {"request_id": ask["id"], "answers": {"Which colour?": "Blue"}})
    _wait(lambda: not turn.queue, msg="queued reply started")
    live = server.req("GET", f"/api/chats/{cid}")[1]["live"]
    assert initial <= live["started_at"] <= time.time()
    assert time.time() - live["started_at"] < 5
    server.req("POST", f"/api/chats/{cid}/cancel")
    server.wait_idle(cid)


def test_codex_approval_card_and_question(server, agent_log):
    cid = new_chat(server, "codex")
    say(server, cid, "PERM please")
    ask = pending(server, cid)
    assert ask["kind"] == "permission" and ask["tool"] == "Bash" and ask["input"]["command"] == "echo hi"
    assert ask["suggestions"] == [{"type": "session"}]
    code, r = server.req("POST", f"/api/chats/{cid}/answer", {"request_id": ask["id"], "allow": True, "suggestion": 0})
    assert code == 200 and r["ask"]["status"] == "allowed"
    m = reply(server, cid)
    assert text(m).startswith('decision="acceptForSession"')
    tool = next(b for b in m["blocks"] if b["type"] == "tool")
    assert tool["name"] == "Bash" and tool["status"] == "done" and tool["hint"] == "echo hi"

    say(server, cid, "PERM again")
    ask = pending(server, cid)
    server.req("POST", f"/api/chats/{cid}/answer", {"request_id": ask["id"], "allow": False, "message": "use dir instead"})
    m = reply(server, cid)
    assert text(m).startswith('decision="decline"')
    steer = sent(agent_log, "turn/steer")[0]["params"]
    assert steer["input"][0]["text"] == "use dir instead"           # what to do instead reaches the running turn

    say(server, cid, "QUESTION")
    ask = pending(server, cid)
    assert ask["kind"] == "question" and ask["input"]["questions"][0]["options"][1]["label"] == "Blue"
    server.req("POST", f"/api/chats/{cid}/answer", {"request_id": ask["id"], "answers": {"Which colour?": "Blue"}})
    assert '"colour": {"answers": ["Blue"]}' in text(reply(server, cid))



def live_status(server, cid):
    return (server.req("GET", f"/api/chats/{cid}")[1]["live"] or {}).get("status")


def test_codex_retrying_shows_under_working_until_the_reply_moves(server, agent_log):
    """Codex says "Reconnecting... 2/5" while it retries. The window used to drop that and show only "Working…"
    until Codex gave up (87 s with a dead connection, 2026-11-15); now it is the line under "Working…", gone with
    the reply's next text."""
    cid = new_chat(server, "codex")
    say(server, cid, "RETRY")
    shown = _wait(lambda: live_status(server, cid), msg="the retry is shown")
    assert shown == t("Retrying ({n}/{max}): {reason}", n=2, max=5, reason="stream disconnected before completion: error sending request")
    _wait(lambda: server.req("GET", f"/api/chats/{cid}")[1]["live"] and live_status(server, cid) is None,
          msg="the first text clears it while the reply still runs")
    assert text(reply(server, cid)) == "codex heard: RETRY"


def test_a_quiet_reply_says_when_the_agents_service_cant_be_reached(server, agent_log):
    """No event at all for a while: the chat checks the agent's service hosts and says when none answers.
    It never stops the reply, it doesn't check while a card waits for the user, and it clears once a host answers."""
    chats = server.inst.chats
    asked = []
    down = {"now": True}
    chats.quiet_after = 0.5
    chats.probe = lambda hosts: asked.append(tuple(hosts)) or (list(hosts) if down["now"] else [])

    cid = new_chat(server, "codex")
    say(server, cid, "QUESTION")
    pending(server, cid)
    # before the card came the reply may have been quiet long enough to check (a slow start on a busy machine,
    # 2026-12-02): what counts is that nothing is checked while the card waits
    asked.clear()
    time.sleep(2)
    assert asked == [] and live_status(server, cid) is None            # waiting for the user, not the service
    ask = pending(server, cid)
    server.req("POST", f"/api/chats/{cid}/answer", {"request_id": ask["id"], "answers": {"Which colour?": "Red"}})
    reply(server, cid)

    say(server, cid, "SLOW")
    status = _wait(lambda: live_status(server, cid), timeout=15, msg="the unreachable service is shown")
    assert status == t("Can't reach {host}. {agent} is still waiting for it: check the network, proxy or VPN.",
                       host="chatgpt.com / api.openai.com", agent="Codex")
    assert asked[0] == ("chatgpt.com", "api.openai.com")
    assert server.req("GET", f"/api/chats/{cid}")[1]["running"]          # only said, never stopped
    down["now"] = False
    _wait(lambda: live_status(server, cid) is None, timeout=15, msg="a host that answers again clears it")
    server.req("POST", f"/api/chats/{cid}/cancel")
    reply(server, cid)


def test_claude_and_pi_retries_show_too(tmp_path):
    from core.chat import ChatRunner, ChatStore, Turn
    from core.drivers import ClaudeDriver, PiDriver
    from core.events import EventBus

    runner = ChatRunner(EventBus(), ChatStore(tmp_path), cwd=tmp_path)
    turn = Turn("c1")
    runner.turns["c1"] = turn
    ClaudeDriver(agents.get("claude")).handle(runner, turn, {"type": "system", "subtype": "api_retry", "attempt": 1,
                                                             "max_retries": 10, "retry_delay_ms": 600, "error_status": 529,
                                                             "error": "overloaded"})
    assert turn.status == t("Retrying ({n}/{max}): {reason}", n=1, max=10, reason="overloaded (HTTP 529)")
    runner._text(turn, "hello")
    assert turn.status is None
    PiDriver(agents.get("pi")).handle(runner, turn, {"type": "auto_retry_start", "attempt": 3, "maxAttempts": 3,
                                                     "delayMs": 8000, "errorMessage": "fetch failed"})
    assert turn.status == t("Retrying ({n}/{max}): {reason}", n=3, max=3, reason="fetch failed")


def test_codex_stop_interrupts_and_errors_show(server, agent_log):
    cid = new_chat(server, "codex")
    say(server, cid, "SLOW")
    _wait(lambda: sent(agent_log, "turn/start"), msg="turn started")
    time.sleep(0.3)
    server.req("POST", f"/api/chats/{cid}/cancel")
    m = reply(server, cid)
    assert m["cancelled"] and sent(agent_log, "turn/interrupt")

    say(server, cid, "FAIL")
    assert reply(server, cid)["error"] == "fake codex failed"

    say(server, cid, "PLANNED")
    reply(server, cid)
    tasks = server.req("GET", f"/api/chats/{cid}")[1]["chat"]["tasks"]
    assert [(x["subject"], x["status"]) for x in tasks] == [("Read", "completed"), ("Write", "in_progress")]


def test_codex_fork_at_a_message(server, agent_log):
    cid = new_chat(server, "codex")
    say(server, cid, "one")
    first = reply(server, cid)
    say(server, cid, "two")
    reply(server, cid)
    code, r = server.req("POST", f"/api/chats/{cid}/fork", {"index": 2})
    assert code == 200 and r["chat"]["agent"] == "codex" and r["text"] == "two"
    say(server, r["chat"]["id"], "two, rewritten")
    assert text(reply(server, r["chat"]["id"])) == "codex heard: two, rewritten"
    fork = sent(agent_log, "thread/fork")[0]["params"]
    assert fork["lastTurnId"] == first["uuid"]


def test_acp_agent_session_load_permission_and_learned_modes(server, agent_log):
    cid = new_chat(server, "qwen")
    say(server, cid, "hello qwen")
    m = reply(server, cid)
    assert text(m) == "acp heard: hello qwen"
    assert next(b for b in m["blocks"] if b["type"] == "thinking")["text"] == "thinking it over"
    meta = server.req("GET", f"/api/chats/{cid}")[1]["chat"]
    assert meta["session_id"].startswith("s-") and meta["model"] == "fake-max" and meta["mode_actual"] == "default"
    assert [x["status"] for x in meta["tasks"]] == ["completed", "in_progress"]
    assert any(x["argv"][-1] == "--acp" for x in lines(agent_log) if "argv" in x)
    first = sent(agent_log, "session/prompt")[0]["params"]["prompt"][0]["text"]
    assert first.startswith("<context>") and first.endswith("hello qwen")   # the window's note rides along: ACP has no system prompt
    # what the first session said about the agent: its modes, models and commands, for the pickers
    r = server.req("GET", "/api/claude?agent=qwen")[1]
    assert [x["id"] for x in r["modes"]] == ["plan", "default", "yolo"] and r["modes"][0]["label"] == "Plan"
    assert [x["value"] for x in r["info"]["models"]] == ["fake-max", "fake-mini"]
    assert r["info"]["commands"][0]["name"] == "review"

    server.req("PUT", f"/api/chats/{cid}", {"model": "fake-mini", "mode": "yolo"})
    say(server, cid, "PERM")
    ask = pending(server, cid)
    assert sent(agent_log, "session/load")[0]["params"]["sessionId"] == meta["session_id"]
    assert sent(agent_log, "session/set_model")[0]["params"]["modelId"] == "fake-mini"
    assert sent(agent_log, "session/set_mode")[0]["params"]["modeId"] == "yolo"
    assert ask["tool"] == "Bash" and ask["input"]["command"] == "echo hi"
    assert ask["suggestions"] == [{"type": "option", "label": "Always allow echo", "optionId": "always"}]
    server.req("POST", f"/api/chats/{cid}/answer", {"request_id": ask["id"], "allow": True, "suggestion": 0})
    m = reply(server, cid)
    assert text(m).startswith("outcome=always") and "OLD HISTORY" not in text(m)   # the replayed history isn't shown again

    say(server, cid, "PERM no")
    ask = pending(server, cid)
    server.req("POST", f"/api/chats/{cid}/answer", {"request_id": ask["id"], "allow": False})
    assert text(reply(server, cid)).startswith("outcome=no")


def test_acp_stop_and_error(server, agent_log):
    cid = new_chat(server, "dsh")
    say(server, cid, "SLOW")
    _wait(lambda: sent(agent_log, "session/prompt"), msg="prompt sent")
    time.sleep(0.3)
    server.req("POST", f"/api/chats/{cid}/cancel")
    assert reply(server, cid)["cancelled"] and sent(agent_log, "session/cancel")
    assert any(x["argv"][-2:] == ["--profile", "acp"] for x in lines(agent_log) if "argv" in x)
    say(server, cid, "FAIL")
    assert reply(server, cid)["error"] == "fake acp failed"
    # an ACP agent can't go back to the middle of a chat
    code, err = server.req("POST", f"/api/chats/{cid}/fork", {"index": 2})
    assert code == 409


def test_pi_chat_session_tools_and_usage(server, agent_log):
    cid = new_chat(server, "pi", model="anthropic/claude-fake", effort="minimal")
    say(server, cid, "hello pi")
    m = reply(server, cid)
    assert text(m) == "pi heard: hello pi"
    tool = next(b for b in m["blocks"] if b["type"] == "tool")
    assert tool["name"] == "Read" and tool["hint"] == "resume.yaml" and tool["status"] == "done"
    # the chat's own process (the one with a session): a model-list fetch (`--no-session`) or another agent's
    # background probe may have started before it
    argv = next(x["argv"] for x in lines(agent_log) if "argv" in x and "--session-id" in x["argv"])
    assert argv[argv.index("--model") + 1] == "anthropic/claude-fake" and argv[argv.index("--thinking") + 1] == "minimal"
    assert "--append-system-prompt" in argv and "--session-id" in argv
    meta = server.req("GET", f"/api/chats/{cid}")[1]["chat"]
    assert meta["session_id"] == argv[argv.index("--session-id") + 1]
    assert meta["context"]["used"] == 1020 and meta["context"]["window"] == 200000

    say(server, cid, "again")
    reply(server, cid)
    argv = [x for x in lines(agent_log) if "argv" in x][-1]["argv"]
    assert argv[argv.index("--session") + 1] == meta["session_id"]

    say(server, cid, "FAIL")
    assert reply(server, cid)["error"] == "fake pi failed"
    r = server.req("GET", "/api/claude?agent=pi&refresh=1")[1]
    assert [x["value"] for x in r["info"]["models"]] == ["anthropic/claude-fake", "openai/gpt-fake"] and r["modes"] == []


def test_a_chat_keeps_its_agent(server, agent_log):
    """New chats start on the last agent picked; a chat that has talked to one agent stays with it."""
    server.req("PUT", "/api/chat-defaults", {"agent": "codex"})
    code, chat = server.req("POST", "/api/chats")
    cid = chat["id"]
    say(server, cid, "who")
    assert text(reply(server, cid)) == "codex heard: who"
    assert server.req("GET", f"/api/chats/{cid}")[1]["chat"]["agent"] == "codex"
    server.req("PUT", "/api/chat-defaults", {"agent": "claude"})
    say(server, cid, "still codex?")
    assert text(reply(server, cid)) == "codex heard: still codex?"
    code, err = server.req("PUT", f"/api/chats/{cid}", {"agent": "pi"})
    assert code == 409
    # an empty chat can switch, and drops the other agent's model / mode
    code, chat = server.req("POST", "/api/chats", {"agent": "codex", "model": "gpt-fake-1", "mode": "plan"})
    code, meta = server.req("PUT", f"/api/chats/{chat['id']}", {"agent": "qwen"})
    assert code == 200 and meta["agent"] == "qwen" and meta["model_choice"] is None and meta["mode"] is None
    assert server.req("POST", "/api/chats", {"agent": "nope"})[0] == 400


def test_signed_in_comes_from_the_tools_own_files(tmp_path, monkeypatch):
    monkeypatch.delenv("STUDIO_CODEX_CMD", raising=False)
    monkeypatch.delenv("STUDIO_QWEN_CMD", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("CODEX_API_KEY", raising=False)
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex"))
    monkeypatch.setattr(agents, "HOME", tmp_path)
    assert agents.BY_ID["codex"].signed_in() is False
    (tmp_path / "codex").mkdir()
    (tmp_path / "codex" / "auth.json").write_text("{}", encoding="utf-8")
    assert agents.BY_ID["codex"].signed_in() is True
    assert agents.BY_ID["qwen"].signed_in() is False
    (tmp_path / ".qwen").mkdir()
    (tmp_path / ".qwen" / "settings.json").write_text(json.dumps({"security": {"auth": {"selectedType": "qwen-oauth"}}}), encoding="utf-8")
    assert agents.BY_ID["qwen"].signed_in() is True
    assert os.environ.get("STUDIO_CLAUDE_CMD") is None or agents.BY_ID["claude"].signed_in() is True
