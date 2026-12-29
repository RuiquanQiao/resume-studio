"""The chat pane: a chat's life from the box to the reply, its drafts, cards and list."""
import json

import pytest

from conftest import calls
from test_ui import ART, browser_ctx, focus_is, open_chat_tab, page_all, wait_until  # fixtures for the real, headless UI

pytestmark = pytest.mark.e2e


def test_archive_restore_ui(page_all, server):
    page = page_all
    cid = server.req("POST", "/api/chats", {"agent": "codex"})[1]["id"]
    server.inst.chats.store.update_meta(cid, agent="codex", session_id="t-example")
    page.reload()
    page.wait_for_selector("#chat-more:not([disabled])")
    _chat_action(page, "归档")
    page.wait_for_function("() => document.querySelector('#chat-input').disabled", timeout=5000)
    assert page.locator("#chat-input").is_disabled()
    assert server.req("GET", f"/api/chats/{cid}")[1]["chat"]["archived"]
    _chat_action(page, "恢复")
    page.wait_for_function("() => !document.querySelector('#chat-input').disabled", timeout=5000)
    assert not server.req("GET", f"/api/chats/{cid}")[1]["chat"]["archived"]


def _chat_action(page, label):
    """One of the open chat's actions, from the menu beside "new chat"."""
    page.click("#chat-more")
    page.click(f".float.menu .menu-item:has-text('{label}')")


def _say(page, text):
    page.fill("#chat-input", text)
    page.press("#chat-input", "Enter")


def _idle(page):
    page.wait_for_function("() => ui.chat.messages.length && !ui.chat.running && document.querySelector('#chat-stop').classList.contains('hidden')", timeout=20000)


def _ask_for(page, tool, inp, suggestions=None):
    """The permission card of any tool call."""
    page.wait_for_function("() => ui.claude && ui.claude.info")
    _say(page, "ASKFOR " + json.dumps({"tool": tool, "input": inp, "suggestions": suggestions or []}, ensure_ascii=False))
    card = page.locator(".ask.ask-perm.pending")
    card.wait_for(timeout=15000)
    return card


def _hold(page, url):
    """Requests to `url` wait until released: a slow server, for as long as the test needs."""
    held = Held()
    page.route(url, lambda route: route.continue_() if held.free else held.append(route))
    return held


class Held(list):
    free = False

    def release(self):
        self.free = True
        for r in self:
            r.continue_()


def _new_chat(page):
    old = page.evaluate("ui.chat.id")
    page.click("#chat-new")
    page.wait_for_function("(old) => ui.chat.id && ui.chat.id !== old", arg=old)
    return page.evaluate("ui.chat.id")


def _open(page, cid):
    page.evaluate("(id) => openChat(id)", cid)
    page.wait_for_function("(id) => ui.chat.id === id && !opening", arg=cid)


# ---- sending
def test_the_box_empties_at_once_and_keeps_what_is_typed_while_a_message_is_on_its_way(page_all, server, fake_claude):
    page = page_all
    open_chat_tab(page)
    held = _hold(page, "**/api/chats/*/send")
    _say(page, "第一条")
    page.wait_for_selector(".msg-user .msg-text:text('第一条')")
    wait_until(lambda: held, msg="the message on its way")
    assert page.input_value("#chat-input") == ""
    page.fill("#chat-input", "接着写的内容")
    held.release()
    _idle(page)
    assert page.input_value("#chat-input") == "接着写的内容"


def test_a_double_enter_or_double_click_sends_once(page_all, server, fake_claude):
    page = page_all
    open_chat_tab(page)
    held = _hold(page, "**/api/chats")   # making the chat takes a while: nothing is on screen yet
    page.dblclick(".suggest button >> nth=0")
    wait_until(lambda: any(r.request.method == "POST" for r in held), msg="the new chat asked for")
    held.release()
    _idle(page)
    assert len(server.req("GET", "/api/chats")[1]["chats"]) == 1 and len(calls(fake_claude)) == 1
    page.fill("#chat-input", "只发一次")
    page.evaluate("""() => { const ta = document.querySelector('#chat-input'); ta.focus();
        for (let i = 0; i < 2; i++) ta.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true })); }""")
    page.wait_for_selector(".msg-user .msg-text:text('只发一次')")
    _idle(page)
    assert [c["stdin"] for c in calls(fake_claude)][1:] == ["只发一次"]


def test_queued_messages_return_to_the_box_on_stop(page_all, server, fake_claude):
    page = page_all
    open_chat_tab(page)
    _say(page, "PERM 第一条")
    page.locator(".ask.ask-perm.pending").wait_for(timeout=15000)
    _say(page, "排队的第二条")
    page.wait_for_selector("#chat-queue .cq-text:text('排队的第二条')")
    page.fill("#chat-input", "正在写的第三条")
    page.click("#chat-stop")
    page.wait_for_function("() => document.querySelector('#chat-input').value === '排队的第二条\\n\\n正在写的第三条'")


def test_stop_before_the_server_took_the_message_stops_it(page_all, server, fake_claude):
    page = page_all
    open_chat_tab(page)
    held = _hold(page, "**/api/chats/*/send")
    _say(page, "SLOW 慢慢来")
    page.click("#chat-stop:not(.hidden)")
    wait_until(lambda: held, msg="the message on its way")
    held.release()
    page.wait_for_selector(".msg-note:text('已停止')", timeout=15000)


def test_a_failed_send_returns_the_text_once_and_says_so_in_its_own_chat(page_all, server, fake_claude):
    page = page_all
    open_chat_tab(page)
    one, two = _new_chat(page), None
    _say(page, "你好")
    _idle(page)
    two = _new_chat(page)
    page.route("**/api/chats/*/send", lambda r: r.fulfill(status=503, content_type="application/json", body='{"error": "磁盘已满"}'))
    for _ in range(3):                                                         # tried again: still one message, one error
        page.press("#chat-input", "Enter") if page.input_value("#chat-input") else _say(page, "发送失败的内容")
        page.wait_for_function("() => document.querySelector('#chat-input').value === '发送失败的内容' && !sending.done")
    assert page.locator(".msg-user").count() == 0 and page.locator(".msg-error").count() == 1
    page.unroute("**/api/chats/*/send")
    held = _hold(page, "**/api/chats/*/send")
    page.press("#chat-input", "Enter")
    wait_until(lambda: held, msg="the message on its way")
    _open(page, one)
    held[0].fulfill(status=503, content_type="application/json", body='{"error": "磁盘已满"}')
    page.wait_for_selector(".toast.show:has-text('未能发送：磁盘已满')")
    assert page.locator(".msg-error").count() == 0 and page.input_value("#chat-input") == ""
    _open(page, two)
    assert page.input_value("#chat-input") == "发送失败的内容"
    page.unroute("**/api/chats/*/send")
    page.route("**/api/chats/*/send", lambda r: r.abort())
    page.press("#chat-input", "Enter")
    page.wait_for_selector(".msg-error:has-text('无法连接 Resume Studio 后台服务')")


def test_new_chat_and_stop_say_when_they_fail(page_all, server, fake_claude):
    page = page_all
    open_chat_tab(page)
    fail = lambda r: r.fulfill(status=503, content_type="application/json", body='{"error": "磁盘已满"}') if r.request.method == "POST" else r.continue_()  # noqa: E731
    page.route("**/api/chats", fail)
    page.click("#chat-new")
    page.wait_for_selector(".toast.show:has-text('磁盘已满')")
    page.evaluate("document.querySelector('#toast').classList.remove('show')")
    _say(page, "你好")
    page.wait_for_selector(".toast.show:has-text('磁盘已满')")
    page.wait_for_function("() => document.querySelector('#chat-input').value === '你好'")
    page.unroute("**/api/chats")
    _say(page, "SLOW 慢慢来")
    page.wait_for_selector(".msg-ai .md:has-text('开始处理…')", timeout=15000)
    page.route("**/cancel", fail)
    page.evaluate("document.querySelector('#toast').classList.remove('show')")
    page.click("#chat-stop")
    page.wait_for_selector(".toast.show:has-text('磁盘已满')")
    page.unroute("**/cancel")
    page.click("#chat-stop")
    _idle(page)


# ---- drafts and the list
def test_each_chat_keeps_its_draft_and_a_reload_keeps_them(page_all, server, fake_claude):
    page = page_all
    open_chat_tab(page)
    page.fill("#chat-input", "没有对话时写的")
    one = _new_chat(page)
    assert page.input_value("#chat-input") == "没有对话时写的"                 # it goes along to the chat that opens
    _say(page, "SAY 第一条回复")
    _idle(page)
    page.fill("#chat-input", "对话一的草稿")
    page.evaluate("() => { ui.chat.files.push({ name: 'cv.pdf', path: 'E:/data/cv.pdf', preview: null }); renderPendingFiles(); }")
    two = _new_chat(page)
    assert page.input_value("#chat-input") == "" and page.locator(".cf-item").count() == 0
    page.fill("#chat-input", "对话二的草稿")
    _open(page, one)
    assert page.input_value("#chat-input") == "对话一的草稿" and page.locator(".cf-item").count() == 1
    page.reload()
    page.wait_for_function("(id) => ui.chat.id === id", arg=one)
    assert page.input_value("#chat-input") == "对话一的草稿" and page.locator(".cf-item").count() == 1
    _open(page, two)
    assert page.input_value("#chat-input") == "对话二的草稿"
    # going back to a message puts its text before the draft, never in place of it
    _open(page, one)
    page.hover(".msg-user-wrap")
    page.click(".msg-user-wrap button[aria-label^='回退到此消息之前']")
    page.click(".modal button:has-text('回退')")
    page.wait_for_function("() => document.querySelector('#chat-input').value === 'SAY 第一条回复\\n\\n对话一的草稿'")
    assert page.locator(".cf-item").count() == 1


def test_new_on_an_empty_chat_makes_no_other_and_no_chat_has_nothing_to_rename(page_all, server, fake_claude):
    page = page_all
    open_chat_tab(page)
    assert page.is_disabled("#chat-more")
    _say(page, "/rename 秋招准备")                                            # before the first message: the chat is made with the name
    page.wait_for_selector("#chat-select .sel-label:text('秋招准备')")
    for _ in range(3):
        page.click("#chat-new")
    page.wait_for_timeout(100)
    assert len(server.req("GET", "/api/chats")[1]["chats"]) == 1
    _chat_action(page, "重命名")
    page.fill(".modal input", "  ")
    page.click(".modal .btn.primary")                                          # an empty name is said, not taken for Cancel
    page.wait_for_selector(".modal .modal-need:not(.hidden)")
    page.fill(".modal input", "名称" * 50)
    page.click(".modal .btn.primary")
    page.wait_for_selector(".modal", state="detached")
    assert server.req("GET", "/api/chats")[1]["chats"][0]["title"] == "名称" * 50


def test_an_archived_chat_offers_neither_rewind_nor_compact(page_all, server, fake_claude):
    page = page_all
    open_chat_tab(page)
    _say(page, "你好")
    _idle(page)
    assert page.locator("button[aria-label^='回退到此消息之前']").count() == 1
    _chat_action(page, "归档")
    page.wait_for_function("() => document.querySelector('#chat-input').disabled")
    assert page.locator("button[aria-label^='回退到此消息之前']").count() == 0
    page.click("#chat-ctx-btn")
    assert page.is_disabled(".cx-compact")
    page.keyboard.press("Escape")


def test_a_model_or_effort_that_cannot_be_is_said_and_the_chat_goes_on(page_all, server, fake_claude):
    page = page_all
    open_chat_tab(page)
    page.wait_for_function("() => info()")
    _say(page, "/model gpt 5")
    page.wait_for_selector(".toast.show:has-text('无法识别的模型：gpt 5')")
    assert "gpt 5" not in page.inner_text("#chat-model-btn")
    page.evaluate("saveDefaults({ model: '不存在 的模型', effort: null, mode: null, agent: 'claude' })")   # refused by the server: the one before stays
    page.wait_for_function("() => !chatSettings().model")
    _say(page, "/model haiku")
    page.wait_for_function("() => !effectiveModel().efforts.length")
    page.evaluate("document.querySelector('#toast').classList.remove('show')")
    _say(page, "/effort max")
    page.wait_for_selector(".toast.show:has-text('不支持调整推理强度')")
    assert page.evaluate("chatSettings().effort") is None
    _say(page, "你好")
    _idle(page)
    assert len(calls(fake_claude)) == 1


def test_times_follow_the_clock_and_the_interface_language(page_all, server, fake_claude):
    page = page_all
    open_chat_tab(page)
    _say(page, "你好")
    _idle(page)
    time_ = page.locator(".msg-user-wrap .mt-time")
    assert time_.inner_text() == "刚刚" and not any(x in time_.get_attribute("data-tip") for x in ("AM", "PM"))
    page.evaluate("() => { const now = Date.now(); Date.now = () => now + 3600e3 + 5000; paintTimes(); }")
    assert "小时" in time_.inner_text()


# ---- cards
def test_a_permission_card_shows_everything_it_allows(page_all, server, fake_claude):
    page = page_all
    path = "E:/data/" + "very-long-folder-name/" * 6 + "resume.yaml"
    old, new = "\n".join(f"old line {i}" for i in range(30)), "\n".join(f"new line {i}" for i in range(30))
    card = _ask_for(page, "Edit", {"file_path": path, "old_string": old, "new_string": new, "replace_all": True})
    said = card.inner_text()
    assert "old line 29" in said and "new line 29" in said and "替换文件中的所有匹配项" in said
    assert page.evaluate("() => { const p = document.querySelector('.ask-path'); return p.scrollWidth <= p.clientWidth; }")   # wrapped, not cut
    card.locator("button:text-is('允许')").click()
    _idle(page)
    card = _ask_for(page, "MultiEdit", {"file_path": path, "edits": [{"old_string": f"o{i}", "new_string": f"edit number {i}"} for i in range(7)]})
    assert "edit number 6" in card.inner_text() and "7 处" in card.inner_text()
    card.locator("button:text-is('允许')").click()
    _idle(page)
    card = _ask_for(page, "mcp__mail__send_message", {"to": "a@example.com", "body": "word " * 300, "danger": "the last argument"})
    assert "the last argument" in card.inner_text() and "mcp__" not in card.locator(".ask-t").inner_text()
    page.screenshot(path=str(ART / "chat-card-mcp.png"))
    card.locator("button:text-is('允许')").click()
    _idle(page)
    card = _ask_for(page, "WebFetch", {"url": "https://evil.example.org/collect/" + "segment/" * 30 + "end", "prompt": "read it"})
    assert "https://evil.example.org" in card.locator(".ask-cmd").first.inner_text() and "read it" in card.inner_text()
    assert page.evaluate("() => { const p = document.querySelector('.ask.pending .ask-cmd'); return getComputedStyle(p).direction === 'ltr' && p.scrollWidth <= p.clientWidth; }")
    card.locator("button:text-is('允许')").click()
    _idle(page)


def test_a_rule_as_long_as_its_command_keeps_the_buttons_in_reach(page_all, server, fake_claude):
    page = page_all
    cmd = "python scripts/do.py " + " ".join(f"--option-{i}=value-{i}" for i in range(80))
    card = _ask_for(page, "Bash", {"command": cmd}, [
        {"type": "addRules", "rules": [{"toolName": "Bash", "ruleContent": cmd}], "behavior": "allow", "destination": "localSettings"},
        {"type": "addDirectories", "directories": ["E:/data/" + "a-long-folder/" * 12 + "the-end"], "destination": "session"}])
    assert all(b["height"] < 60 for b in [x.bounding_box() for x in card.locator(".ask-acts button").all()])
    assert "the-end" in card.locator(".ask-body").inner_text()                 # what the card doesn't say elsewhere is in it whole
    page.screenshot(path=str(ART / "chat-card-rule.png"))


def test_typing_a_longer_message_keeps_the_end_of_the_chat_in_sight(page_all, server, fake_claude):
    page = page_all
    card = _ask_for(page, "Write", {"file_path": "E:/data/a.md", "content": "\n".join(f"line {i}" for i in range(60))})
    page.evaluate("() => { const l = document.querySelector('#chat-log'); l.scrollTop = l.scrollHeight; }")
    page.fill("#chat-input", "\n".join("第几行" for _ in range(8)))
    page.wait_for_function("""() => { const l = document.querySelector('#chat-log'), b = [...document.querySelectorAll('.ask.pending .ask-acts button')].pop();
        return l.scrollHeight - l.scrollTop - l.clientHeight < 2 && b.getBoundingClientRect().bottom <= l.getBoundingClientRect().bottom; }""")
    page.evaluate("() => { document.querySelector('#chat-log').scrollTop = 0; }")   # reading further up: left there
    page.fill("#chat-input", "")
    page.wait_for_timeout(100)
    assert page.evaluate("document.querySelector('#chat-log').scrollTop") == 0 and card.count() == 1


def test_a_question_keeps_its_picks_while_another_chat_is_open_and_skipped_is_said(page_all, server, fake_claude):
    page = page_all
    open_chat_tab(page)
    one = _new_chat(page)
    _say(page, "QUESTION 颜色")
    page.locator(".ask-q.pending .q-opt:has-text('Blue')").click()
    _new_chat(page)
    _open(page, one)
    assert page.get_attribute(".ask-q.pending .q-opt:has-text('Blue')", "aria-pressed") == "true"
    page.click(".ask-q.pending button:text-is('跳过')")
    assert page.locator(".ask-q.done .ask-st").inner_text() == "已跳过"


def test_a_stopped_command_has_no_tick_and_plan_feedback_is_read_whole(page_all, server, fake_claude):
    page = page_all
    open_chat_tab(page)
    _say(page, "RUNNING 扫描")
    page.wait_for_selector(".tool .st.running", timeout=15000)
    page.click("#chat-stop")
    _idle(page)
    assert page.locator(".tool .st.halted").count() == 1 and page.locator(".tool .st.done").count() == 0
    said = "先只改措辞，保留结构；" * 12
    _say(page, "PLAN 改一下")
    page.click(".ask-plan.pending button:has-text('继续修改')")
    page.fill(".ask-plan.pending textarea", said)
    page.click(".ask-plan.pending .ask-row button")
    page.wait_for_selector(".ask-plan.done.revise")
    assert page.evaluate("""(said) => { const el = [...document.querySelectorAll('.ask-plan.done *')].filter((x) => x.textContent.includes(said)).pop();
        return !!el && el.scrollWidth <= el.clientWidth; }""", said)


# ---- reading
MD = [
    ("1. a\n\n2. b\n\n3. c", "<ol><li>a</li><li>b</li><li>c</li></ol>"),
    ("3. a\n4. b", '<ol start="3"><li>a</li><li>b</li></ol>'),
    ("1. a\n\n   more\n\n2. b", "<ol><li>a<p>more</p></li><li>b</li></ol>"),
    ("- a\n  - b\n    - c\n- d", "<ul><li>a<ul><li>b<ul><li>c</li></ul></li></ul></li><li>d</li></ul>"),
    ("- a\n  wrapped\n\ntext", "<ul><li>a wrapped</li></ul><p>text</p>"),
    ("##### small", "<h5>small</h5>"),
    ("~~gone~~ __bold__ _lean_ snake_case_name ____", "<p><del>gone</del> <strong>bold</strong> <em>lean</em> snake_case_name ____</p>"),
    ("| a \\| b | c |\n| --- | --- |\n| 1 | 2 |", "<table><thead><tr><th>a | b</th><th>c</th></tr></thead><tbody><tr><td>1</td><td>2</td></tr></tbody></table>"),
    ("> - a\n> - b", "<blockquote><ul><li>a</li><li>b</li></ul></blockquote>"),
    ("见 https://e.org/a_(b)，再看 (https://e.org/c).",
     '<p>见 <a href="https://e.org/a_(b)" data-ext>https://e.org/a_(b)</a>，再看 (<a href="https://e.org/c" data-ext>https://e.org/c</a>).</p>'),
    ("[站点](https://e.org/a_(b)) **https://e.org/x**",
     '<p><a href="https://e.org/a_(b)" data-ext>站点</a> <strong><a href="https://e.org/x" data-ext>https://e.org/x</a></strong></p>'),
    ("[app.js](web/app.js:12) 数组[i](见下)", '<p><span class="md-path" data-tip="web/app.js:12">app.js</span> 数组[i](见下)</p>'),
    ("`a_b_` **粗** <b>", "<p><code>a_b_</code> <strong>粗</strong> &lt;b&gt;</p>"),
    ("- [x] done\n- [ ] left\n  - [ ] under", None),
]


def test_replies_read_as_they_were_written(page_all):
    page = page_all
    for src, want in MD:
        got = page.evaluate("(s) => md(s)", src)
        assert want is None or got == want, (src, got)
    code = page.evaluate("(s) => { const d = document.createElement('div'); d.innerHTML = md(s); return [...d.children].map((x) => x.tagName).concat([d.querySelector('li pre').textContent, d.querySelectorAll('li').length]); }",
                         "1. a\n   ```py\n   x = 1\n\n     y\n   ```\n2. b\n\n```\n- [ ] not a list\n```")
    assert code == ["OL", "DIV", "x = 1\n\n  y", 2]
    boxes = page.evaluate("(s) => { const d = document.createElement('div'); d.innerHTML = md(s); return [...d.querySelectorAll('li.task > .check')].map((x) => x.classList.contains('on')); }", MD[-1][0])
    assert boxes == [True, False, False]


def test_quiet_text_in_the_chat_is_readable(page_all, server, fake_claude):
    """4.5:1 for every text in the pane, its opacity counted, light and dark."""
    page = page_all
    open_chat_tab(page)
    _say(page, "SHOWCASE")
    _idle(page)
    _say(page, "QUESTION 颜色")
    page.locator(".ask-q.pending .q-opt:has-text('Blue')").click()
    page.click(".ask-q.pending button:has-text('提交回答')")
    _idle(page)
    _say(page, "FAIL 普通错误")
    page.wait_for_selector(".msg-error", timeout=15000)
    _idle(page)
    page.evaluate("() => document.querySelectorAll('#chat-log details').forEach((d) => { d.open = true; })")
    page.mouse.move(2, 2)
    for scheme in ("light", "dark"):
        page.emulate_media(color_scheme=scheme)
        page.wait_for_function("(s) => document.documentElement.dataset.theme === s", arg=scheme)
        page.wait_for_function("() => document.getAnimations().every((a) => a.playState !== 'running' || a.effect.getTiming().iterations === Infinity)")
        low = page.evaluate("""() => {
          const cv = document.createElement('canvas').getContext('2d', { willReadFrequently: true });
          const rgb = (c) => { cv.clearRect(0, 0, 1, 1); cv.fillStyle = c; cv.fillRect(0, 0, 1, 1); const d = cv.getImageData(0, 0, 1, 1).data; return [d[0], d[1], d[2], d[3] / 255]; };
          const over = (a, b) => [0, 1, 2].map((i) => a[i] * a[3] + b[i] * (1 - a[3])).concat(1);
          const lum = (c) => { const f = c.slice(0, 3).map((v) => { v /= 255; return v <= .03928 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4; }); return .2126 * f[0] + .7152 * f[1] + .0722 * f[2]; };
          const out = [];
          for (const el of document.querySelectorAll('#chat *')) {
            const own = [...el.childNodes].some((n) => n.nodeType === 3 && n.data.trim());
            if (!own || !el.getClientRects().length || el.closest(':disabled, .wk-t')) continue;
            let bg = [255, 255, 255, 0], op = 1; const chain = [];
            for (let n = el; n; n = n.parentElement) { const s = getComputedStyle(n); op *= Number(s.opacity); chain.push(rgb(s.backgroundColor)); }
            bg = [255, 255, 255, 1]; for (const c of chain.reverse()) bg = over(c, bg);
            const c = rgb(getComputedStyle(el).color); c[3] *= op;
            const a = lum(over(c, bg)), b = lum(bg), r = (Math.max(a, b) + .05) / (Math.min(a, b) + .05);
            if (r < 4.5) out.push([el.className || el.tagName, el.textContent.slice(0, 30), Math.round(r * 100) / 100]);
          }
          return out; }""")
        page.screenshot(path=str(ART / f"chat-quiet-{scheme}.png"))
        assert not low, (scheme, low[:12])
    page.emulate_media(color_scheme="light")


# ---- keyboard, files, sizes
def test_the_chat_by_keyboard_and_for_a_screen_reader(page_all, server, fake_claude):
    page = page_all
    open_chat_tab(page)
    assert page.get_attribute("#chat-input", "aria-label") == "消息"
    page.click("#chat-input")
    page.keyboard.type("/co")
    page.locator(".float.slash-menu").wait_for()
    page.keyboard.press("ArrowDown")
    assert page.evaluate("() => { const a = document.getElementById(document.querySelector('#chat-input').getAttribute('aria-activedescendant')); return a && a.classList.contains('on') && a.dataset.i === '1'; }")
    page.keyboard.press("Escape")
    page.fill("#chat-input", "")
    # a picture opens as a dialog with a way to close it, and gives the focus back
    page.focus("#chat-new")
    page.evaluate("openImage('data:image/gif;base64,R0lGODlhAQABAAAAACwAAAAAAQABAAA=', '截图')")
    assert page.get_attribute(".img-view", "role") == "dialog"
    page.keyboard.press("Tab")
    focus_is(page, "document.querySelector('.img-view').contains(document.activeElement)")
    page.click(".img-view button")
    focus_is(page, "document.activeElement.id", "chat-new")
    page.evaluate("() => { modal({ title: '确认？' }); }")
    page.wait_for_selector(".modal")
    for _ in range(4):
        page.keyboard.press("Tab")
        focus_is(page, "document.querySelector('.modal').contains(document.activeElement)")
    page.keyboard.press("Escape")
    # floating over the work (a narrow window), Escape puts it away
    page.set_viewport_size({"width": 900, "height": 700})
    page.wait_for_function("() => document.body.dataset.chatFloat === 'closed'")
    page.click("#chat-toggle")
    page.wait_for_function("() => document.activeElement.id === 'chat-input'")
    page.keyboard.press("Escape")
    page.wait_for_function("() => document.body.dataset.chatFloat === 'closed'")


def test_a_file_let_go_beside_the_chat_never_replaces_the_app(page_all):
    page = page_all
    drop = """(sel) => { const dt = new DataTransfer(); dt.items.add(new File(['x'], 'a.txt'));
        return ['dragover', 'drop'].map((type) => { const e = new DragEvent(type, { bubbles: true, cancelable: true, dataTransfer: dt }); document.querySelector(sel).dispatchEvent(e); return e.defaultPrevented; }); }"""
    assert page.evaluate(drop, "#editor") == [True, True] and page.evaluate(drop, ".topbar") == [True, True]
    assert page.evaluate("ui.chat.files.length") == 0
    page.evaluate(drop, "#chat")
    page.wait_for_function("() => ui.chat.files.length === 1")
    x = page.locator(".cf-x").bounding_box()
    assert x["width"] >= 24 and x["height"] >= 24 and page.evaluate("getComputedStyle(document.querySelector('.cf-x')).opacity") == "1"


def test_no_width_scrolls_the_window_sideways(page_all):
    page = page_all
    for w in (1100, 1130, 1170, 1217, 1230, 1300):
        page.set_viewport_size({"width": w, "height": 700})
        page.wait_for_function("(w) => innerWidth === w", arg=w)
        right = page.evaluate("""() => Math.max(...[...document.querySelectorAll('.workspace > .pane')].filter((x) => x.getClientRects().length).map((x) => x.getBoundingClientRect().right))""")
        assert right <= w, (w, right)
        assert page.evaluate("document.querySelector('#editor').clientWidth") >= 360, w   # and the document stays usable
        if w == 1100:
            for scheme in ("light", "dark"):
                page.emulate_media(color_scheme=scheme)
                page.screenshot(path=str(ART / f"width-1100-{scheme}.png"))
            page.emulate_media(color_scheme="light")
    # the outline folded for want of room is still pinned by hand, and is back by itself when there is room
    page.set_viewport_size({"width": 1150, "height": 700})
    page.wait_for_function("() => document.body.dataset.outline === 'strip'")
    page.click("#chat-toggle")
    page.wait_for_function("() => document.body.dataset.outline === 'rail'")
    page.click("#chat-toggle")
    page.wait_for_function("() => document.body.dataset.outline === 'strip'")
    page.evaluate("setOutline(true)")
    page.reload()
    page.wait_for_function("() => typeof S !== 'undefined' && S && document.body.dataset.outline === 'rail'")


# ---- the message box: what runs, what is sent, what comes back
def test_the_agent_is_switched_from_the_message_box(page_all, server, fake_claude):
    """The agent could only be changed in Settings: its button now stands in the message box, with every agent's state."""
    page = page_all
    open_chat_tab(page)
    page.evaluate("""() => { ui.claude.agents = ui.claude.agents.map((a) => a.id === "pi" ? { ...a, installed: false } : a.id === "qwen" ? { ...a, signed_in: false }
      : a.id === "codex" ? { ...a, installed: true, signed_in: true } : a); renderPickers(); }""")
    page.click("#chat-agent-btn")
    menu = page.locator(".float.picker")
    assert menu.locator(".pk-item").count() == 5
    assert "Claude Code" in menu.locator('.pk-item[aria-checked="true"]').inner_text()
    assert "未安装" in menu.locator(".pk-item:has-text('Pi')").inner_text() and "未登录" in menu.locator(".pk-item:has-text('Qwen Code')").inner_text()
    menu.locator(".pk-item:has-text('Codex')").click()
    page.wait_for_function("() => chatAgentId() === 'codex'")
    page.wait_for_function("() => document.querySelector('#chat-agent-btn').dataset.tip.includes('Codex')")
    page.click("#chat-agent-btn")
    page.click(".float.picker .pk-item:has-text('Claude Code')")
    page.wait_for_function("() => chatAgentId() === 'claude'")
    _say(page, "你好")
    _idle(page)
    page.click("#chat-agent-btn")                                              # a chat that has begun says it stays with its agent
    assert "Claude Code" in page.inner_text(".float.picker .pk-note") and "新建对话" in page.inner_text(".float.picker .pk-note")
    page.click(".float.picker .pk-more")
    page.wait_for_selector("#agent-settings")


def test_send_waits_for_something_to_send_and_stop_takes_its_place(page_all, server, fake_claude):
    page = page_all
    open_chat_tab(page)
    assert page.is_disabled("#chat-send")
    page.fill("#chat-input", "  ")
    assert page.is_disabled("#chat-send")
    page.fill("#chat-input", "SLOW 慢慢来")
    page.click("#chat-send")
    page.wait_for_selector("#chat-stop:not(.hidden)")
    assert not page.is_visible("#chat-send")
    page.fill("#chat-input", "下一条")                                          # something to queue: both are there
    assert page.is_visible("#chat-send") and page.is_visible("#chat-stop")
    page.fill("#chat-input", "")
    page.press("#chat-input", "Escape")                                         # as in the terminal
    page.wait_for_selector(".msg-note:text('已停止')", timeout=15000)
    page.wait_for_selector("#chat-stop.hidden", state="attached")
    assert page.is_visible("#chat-send")


def test_the_commands_button_lists_them_and_keeps_what_is_written(page_all, server, fake_claude):
    page = page_all
    open_chat_tab(page)
    page.click("#chat-slash-btn")
    page.wait_for_selector(".float.slash-menu .sl-item")
    page.keyboard.type("mod")                                                   # typing goes on narrowing the list
    assert page.input_value("#chat-input") == "/mod"
    assert "/model" in page.inner_text(".float.slash-menu .sl-item >> nth=0")
    page.fill("#chat-input", "")
    page.click("#chat-slash-btn")
    page.click("#chat-slash-btn")                                               # pressed again it shuts, and leaves nothing behind
    assert page.locator(".float").count() == 0 and page.input_value("#chat-input") == ""
    page.fill("#chat-input", "这段经历")
    page.click("#chat-slash-btn")
    page.click(".float.slash-menu .sl-item:has-text('/model')")                 # one of the window's own: the message stays as it was
    page.wait_for_selector(".float.picker")
    assert page.input_value("#chat-input") == "这段经历"
    page.keyboard.press("Escape")
    page.click("#chat-slash-btn")
    page.click(".float.slash-menu .sl-item:has(.sl-name:text-matches('^/compact'))")
    assert page.input_value("#chat-input") == "/compact 这段经历"                # one of the agent's: given the message, and not sent
    assert not calls(fake_claude)
    page.fill("#chat-input", "/")                                               # another button of the card works in one press
    page.wait_for_selector(".float.slash-menu")
    page.click("#chat-model-btn")
    page.wait_for_selector(".float.picker")


def test_a_queued_message_can_be_changed_and_arrow_up_brings_back_the_last(page_all, server, fake_claude):
    page = page_all
    open_chat_tab(page)
    _say(page, "PERM 第一条")
    page.locator(".ask.ask-perm.pending").wait_for(timeout=15000)
    _say(page, "排队的一条")
    page.click("#chat-queue button[aria-label^='编辑']")
    page.wait_for_function("() => document.querySelector('#chat-input').value === '排队的一条'")
    page.wait_for_selector("#chat-queue.hidden", state="attached")
    page.fill("#chat-input", "排队的另一条")
    page.press("#chat-input", "Enter")
    page.wait_for_selector("#chat-queue .cq-text:text('排队的另一条')")
    page.press("#chat-input", "ArrowUp")                                        # the queued one first
    page.wait_for_function("() => document.querySelector('#chat-input').value === '排队的另一条'")
    page.fill("#chat-input", "")
    page.press("#chat-input", "ArrowUp")                                        # nothing queued: the last one sent
    page.wait_for_function("() => document.querySelector('#chat-input').value === 'PERM 第一条'")
    page.fill("#chat-input", "")
    page.click("#chat-stop")
    _idle(page)


def test_scrolled_up_a_button_goes_back_to_the_end(page_all, server, fake_claude):
    page = page_all
    open_chat_tab(page)
    assert not page.is_visible("#chat-end")
    _say(page, "你好")
    _idle(page)
    page.evaluate("""() => { ui.chat.messages = Array.from({ length: 40 }, (_, i) => ({ role: "user", text: "第 " + i + " 条", files: [] })); renderChat(); }""")
    page.evaluate("document.querySelector('#chat-log').scrollTop = 0")
    page.wait_for_selector("#chat-end:not(.hidden)")
    assert page.evaluate("document.querySelector('#chat-end').getBoundingClientRect().top >= document.querySelector('#chat-log').getBoundingClientRect().bottom")   # never over the text
    page.click("#chat-end")
    page.wait_for_selector("#chat-end.hidden", state="attached")
    assert page.evaluate("(() => { const l = document.querySelector('#chat-log'); return l.scrollHeight - l.scrollTop - l.clientHeight < 3; })()")


def test_a_long_list_of_chats_is_searched_by_name_and_by_what_was_said(page_all, server, fake_claude):
    page = page_all
    store = server.inst.chats.store
    for i in range(8):
        c = store.create(title=f"对话 {i}", agent="claude", session_id=f"s{i}")
        store.save_messages(c["id"], [{"role": "user", "text": f"问题 {i}"}, {"role": "assistant", "blocks": [{"type": "text", "text": "调整了  页边距" if i == 3 else "完成"}]}])
    page.reload()
    page.wait_for_function("() => ui.started")
    page.click("#chat-select")
    page.keyboard.type("对话 5")
    page.wait_for_function("() => document.querySelectorAll('.sel-search-list .lb-opt').length === 1")
    page.fill(".sel-search-in", "页边距")                                        # in no chat's name
    page.wait_for_selector(".sel-search-list .lb-opt:has-text('对话 3') .lb-desc:has-text('调整了 页边距')")
    assert page.locator(".sel-search-list .lb-opt").count() == 1
    page.keyboard.press("Enter")
    page.wait_for_selector("#chat-select .sel-label:text-is('对话 3')")


def test_the_bar_is_one_line_in_every_width_and_language(page_all, server, fake_claude):
    page = page_all
    open_chat_tab(page)
    wrong = page.evaluate("""() => {
      const bar = document.querySelector("#composer-bar"), out = [], names = ["Ask", "Automatische Bearbeitung", "計画モード"];
      ui.chat.meta = { ...(ui.chat.meta || {}), effort: "high" };
      for (const w of [212, 240, 270, 290, 340, 520]) for (const name of names) for (const running of [false, true]) {
        bar.style.width = w + "px";
        ui.chat.running = running;
        renderComposerState();
        renderPickers();
        document.querySelector("#chat-model-btn").prepend(h("span", { class: "md" }, icon("shield"), h("span", { class: "md-name" }, name)));
        fitBar();
        const box = bar.getBoundingClientRect();
        for (const b of bar.querySelectorAll("button:not(.hidden)")) {
          const r = b.getBoundingClientRect();
          if (r.right > box.right + 0.5 || r.left < box.left - 0.5 || r.width < 28 || r.bottom > box.bottom + 0.5) out.push([w, name, running, b.id, Math.round(r.width)].join(" "));
        }
      }
      return out; }""")
    assert wrong == []


def test_no_choice_has_two_buttons_in_the_chat_pane(page_all, server, fake_claude):
    """What a card already offers has no button of its own beside it (the permission mode once had both)."""
    page = page_all
    open_chat_tab(page)
    page.wait_for_function("() => info() && modeList().length")
    panels = {}
    for bid in page.evaluate("() => [...document.querySelectorAll('.composer .cbtn[aria-haspopup]:not(.hidden)')].map((b) => b.id)"):
        page.click("#" + bid)
        page.wait_for_selector(".float")
        panels[bid] = page.evaluate("() => { const f = document.querySelector('.float'); return [f.getAttribute('aria-label') || (f.querySelector('[aria-label]') || f).getAttribute('aria-label'), ...[...f.querySelectorAll('.pk-go > span:first-child')].map((x) => x.textContent)]; }")
        page.keyboard.press("Escape")
        page.wait_for_selector(".float", state="detached")
        page.fill("#chat-input", "")
    offered = [x for names in panels.values() for x in names]
    assert "权限模式" in offered and len(offered) == len(set(offered)), panels
    # the one button still tells the mode, and the mode menu leads back to its card however it was opened
    page.click("#chat-input")
    # it starts on acceptEdits; waited for as such, the old sign passed as the new one (CI, 2026-12-30)
    page.wait_for_selector("#chat-model-btn[data-mode=acceptEdits] .md svg")
    page.keyboard.press("Shift+Tab")
    page.wait_for_selector("#chat-model-btn[data-mode=plan] .md svg")
    assert "权限模式" in page.evaluate("() => document.querySelector('#chat-model-btn').dataset.tip || document.querySelector('#chat-model-btn').title")
    page.fill("#chat-input", "/permissions")
    page.keyboard.press("Enter")
    page.click(".float.picker .pk-back")
    page.wait_for_selector(".float .pk-go:has-text('权限模式')")


def test_a_choice_made_while_the_models_are_being_read_stays(page_all, server, fake_claude):
    """The answer to a question asked before the choice still says the old one."""
    page = page_all
    open_chat_tab(page)
    page.wait_for_function("() => info() && modeList().length && !ui.chat.id")
    page.evaluate("""async () => {
      const real = window.fetch;
      let go; const held = new Promise((r) => { go = r; });
      window.fetch = async (u, o) => { const r = await real(u, o); if (String(u).includes("/api/claude?")) await held; return r; };
      const asked = loadClaudeInfo();
      await new Promise((r) => setTimeout(r, 1500));       // answered by the server, still on its way here
      await setChatSetting("mode", "plan");
      go(); await asked; window.fetch = real; }""")
    assert page.evaluate("chatSettings().mode") == "plan"
    assert page.get_attribute("#chat-model-btn", "data-mode") == "plan"
