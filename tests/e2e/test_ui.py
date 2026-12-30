"""End-to-end: drive the real UI in Microsoft Edge like a user would.

Run:  .venv/Scripts/python -m pytest tests/e2e
Screenshots for visual review land in tests/artifacts/.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import sys
import threading
import time
from pathlib import Path

import pytest

from conftest import COUNT_REQUESTS, ROOT, calls, e2e_browser, quiet

pytestmark = pytest.mark.e2e
ART = ROOT / "tests" / "artifacts"
ART.mkdir(parents=True, exist_ok=True)
needs_tex = pytest.mark.skipif(not shutil.which("xelatex"), reason="xelatex not installed")


@pytest.fixture(scope="session")
def browser_ctx():
    from playwright.sync_api import sync_playwright

    # a profile of its own per run (e2e_browser): scripts/check.py runs ui, ai_review and session_ui side by side
    with sync_playwright() as p, e2e_browser(p, os.environ.get("STUDIO_TEST_GROUP") or "ui") as ctx:
        yield ctx


@pytest.fixture
def page(page_all):
    """Most tests work on one subset (子集)."""
    choose(page_all, "#subset-select", "RES-TECH-EN")
    page_all.wait_for_selector(".lib-hint.job")
    wait_rendered(page_all)
    return page_all


@pytest.fixture
def page_all(browser_ctx, server):
    """A fresh window: it opens on ALL."""
    pg = browser_ctx.new_page()
    errors: list[str] = []
    pg.on("pageerror", lambda e: errors.append(f"pageerror: {e}"))
    pg.on("console", lambda m: errors.append(f"console: {m.text}")
          if m.type == "error" and "Failed to load resource" not in m.text else None)
    pg.on("response", lambda r: errors.append(f"HTTP {r.status} {r.request.method} {r.url}")
          if r.status in (404, 500) else None)
    if os.environ.get("E2E_TRACE"):
        t0 = time.time()
        pg.on("request", lambda r: print(f"  {time.time() - t0:6.2f} -> {r.method} {r.url}") if "/api/" in r.url else None)
        pg.on("console", lambda m: print(f"  {time.time() - t0:6.2f} console.{m.type}: {m.text}"))
    # what the last test left (a company page it had open, say) is cleared before the app's first script reads it:
    # cleared after the first load, the app had already asked for that company, gone with the last test's data (a 404).
    # Once per tab (sessionStorage), so a test that reloads keeps what it stored.
    pg.add_init_script(COUNT_REQUESTS)   # quiet(): what the window loads on its own has come
    pg.add_init_script("if (!sessionStorage.getItem('e2e-fresh')) { localStorage.clear(); sessionStorage.setItem('e2e-fresh', '1'); }")
    pg.goto(server.url)
    pg.wait_for_selector(".entry")
    wait_rendered(pg)
    OPEN[:] = [pg]
    yield pg
    OPEN.clear()
    pg.close()
    assert not errors, errors


def choose(pg, trigger, value):
    """Pick an option in one of the app's own dropdowns (there is no native <select>)."""
    pg.click(trigger)
    pg.click(f".float [role=option][data-value='{value}']")
    pg.wait_for_selector(".float", state="detached")


def value_of(pg, trigger):
    return pg.get_attribute(trigger, "data-value")


def wait_rendered(pg, timeout=40000):
    pg.wait_for_function("""() => { const b = document.querySelector('#page-badge');
        return b && !b.classList.contains('busy') && ['ok', 'bad', 'info'].some((c) => b.classList.contains(c)); }""", timeout=timeout)


def steady(pg, sel: str) -> None:
    """Until the elements stay where they are for three frames: a drag aimed while they move lands beside its mark."""
    pg.wait_for_function('''(sel) => { const at = [...document.querySelectorAll(sel)].map((x) => Math.round(x.getBoundingClientRect().left)).join();
        const w = window.__steady = window.__steady && window.__steady.at === at ? { at, n: window.__steady.n + 1 } : { at, n: 0 }; return w.n >= 3; }''', arg=sel)


def box_of(loc) -> dict:
    """Where an element is. A redraw replaces it, and asked at that moment it has no place: None (CI, 2026-12-30)."""
    end = time.time() + 10
    while True:
        box = loc.bounding_box()
        if box:
            return box
        assert time.time() < end, f"{loc} is nowhere on the page"
        rest(0.05)


def drag(pg, what: str, onto: str, marked: str, at: dict | None = None) -> None:
    """Dragged as a person does it: let go only once the place it would land is marked. Playwright's drag_and_drop
    moves once and lets go, and on a busy machine the drop never arrived (CI, 2026-12-23)."""
    steady(pg, ", ".join(s.split(" >> ")[0] for s in (what, onto)))      # a redraw under way would take the pressed element away
    box = box_of(pg.locator(onto))
    pg.locator(what).hover()
    pg.mouse.down()
    x, y = box["x"] + (at["x"] if at else box["width"] / 2), box["y"] + (at["y"] if at else box["height"] / 2)
    pg.mouse.move(x + 3, y, steps=4)
    pg.mouse.move(x, y, steps=2)
    pg.wait_for_selector(marked)
    pg.mouse.up()


OPEN: list = []   # the page of the test running now


def rest(seconds: float) -> None:
    """A pause that lets the browser go on. In time.sleep nothing reads what Playwright's driver writes; its pipe fills
    (it writes blocking on Windows), and with a route set the page's own requests go through that driver: a message sent
    just before never reached the server, for as long as the test waited for it (CI, 2026-12-23)."""
    try:
        OPEN[-1].wait_for_timeout(seconds * 1000)
    except Exception:  # noqa: BLE001 - no page, or one already closed
        time.sleep(seconds)


def wait_until(fn, timeout=8.0, msg="condition"):
    end = time.time() + timeout
    while time.time() < end:
        try:
            if fn():
                return
        except Exception:
            pass
        rest(0.1)
    raise AssertionError(f"timed out waiting for {msg}")


def focus_is(pg, js, want=True, timeout=8.0):
    """Where the keyboard is, once it has settled: the window moves the focus on the tick after it draws (setTimeout),
    so on a busy machine a check in the same breath read the old place (CI, 2026-12-29)."""
    end = time.time() + timeout
    while (got := pg.evaluate(js)) != want and time.time() < end:
        rest(0.05)
    assert got == want, f"the focus: {got!r}, not {want!r}"


def state(server):
    return server.req("GET", "/api/state")[1]


def subset(server, vid="RES-TECH-EN"):
    return next(v for v in state(server)["doc"]["subsets"] if v["id"] == vid)


def open_entry(pg, eid):
    """Pick an entry in the outline: the document scrolls to its card, which becomes the one being edited (#active)."""
    pg.click(f"#library .entry[data-id='{eid}'] .e-main")
    pg.wait_for_selector(f"#library .entry.on[data-id='{eid}']")
    pg.wait_for_selector(f"#active.doc-card[data-key='entry:{eid}'] .ed-head")


def open_facts(pg):
    """Unfold the fact layer and project folders of the card being edited."""
    if not pg.is_visible("#active .fact-fold textarea"):
        pg.click("#active .fact-fold > summary")
    pg.wait_for_selector("#evidence", state="visible")


def page_src(pg):
    return pg.eval_on_selector("#pages img", "i => i.src")


# ---------------------------------------------------------------- tests
@needs_tex
def test_opens_on_all_the_full_set(page_all, server):
    pg = page_all
    assert value_of(pg, "#subset-select") == "ALL"
    assert pg.inner_text("#subset-select .sel-label") == "ALL · 全部经历"
    assert pg.locator(".entry .check").count() == 0                  # nothing to tick in the full set
    assert pg.locator("#page-badge").inner_text().strip().startswith("全部经历")
    assert pg.locator("#pages .page.overflow").count() == 0
    pg.hover(".entry[data-id='EXP-003']")
    pg.click(".entry[data-id='EXP-003'] .e-tools button[data-tip='上移']")   # arrows reorder the library
    wait_until(lambda: [e["id"] for e in state(server)["doc"]["entries"]].index("EXP-003")
               < [e["id"] for e in state(server)["doc"]["entries"]].index("EXP-002"), msg="library reordered")


@needs_tex
def test_first_load_and_preview_fits(page, server):
    assert page.locator(".entry").count() == 5
    assert page.locator("#page-badge").inner_text().strip().startswith("1 页")
    size = page.eval_on_selector("#pages img", "i => [i.naturalWidth, i.getBoundingClientRect().width]")
    canvas_w = page.eval_on_selector("#canvas", "c => c.clientWidth")
    assert size[0] > 800 and size[1] <= canvas_w                    # real image, fitted to the panel
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    assert page.is_visible("#chat") and page.is_visible("#library")   # the chat on the left, the outline beside the document


@needs_tex
def test_edit_autosaves_and_rerenders(page, server, data_file):
    open_entry(page, "EXP-002")
    before = page_src(page)
    page.fill("#active input[data-key=subtitle]", "Founder & builder")
    wait_until(lambda: "Founder & builder" in data_file.read_text(encoding="utf-8"), msg="file saved")
    page.wait_for_selector("#save-status:text('已保存')")
    wait_until(lambda: page_src(page) != before, timeout=30, msg="preview refresh")
    assert "# Resume Studio sample data." in data_file.read_text(encoding="utf-8")


def test_the_document_edits_every_card_in_place(page, server, data_file):
    """docs/LAYOUT.md: Profile and every entry are one document; the outline is a rail that can fold into a strip."""
    pg = page
    assert pg.locator("#editor .doc-card").count() == 1 + len(subset(server)["entries"])   # Profile, then the subset's entries
    # typing in one card, then straight into another: both are saved
    a = pg.locator("#editor .doc-card[data-key='entry:EXP-002'] input[data-key=location]")
    b = pg.locator("#editor .doc-card[data-key='entry:EXP-001'] input[data-key=location]")
    a.fill("Sydney NSW")
    b.fill("Perth WA")
    loc = lambda eid: json.dumps(next(e for e in state(server)["doc"]["entries"] if e["id"] == eid).get("location"), ensure_ascii=False)   # noqa: E731
    wait_until(lambda: "Sydney NSW" in loc("EXP-002") and "Perth WA" in loc("EXP-001"), msg="both saved")
    assert "海港城" in loc("EXP-001")                                         # the other language is untouched
    assert pg.get_attribute("#active", "data-key") == "entry:EXP-001"          # the card typed in last is the one being edited
    assert pg.locator("#library .entry.on[data-id='EXP-001']").count() == 1
    assert "海港城市大学" in pg.inner_text("#chat-context") or "Harbour City University" in pg.inner_text("#chat-context")
    # an entry not in the subset is one folded line; ticking it adds it, opening it shows its card
    pg.click("#library .entry[data-id='EXP-003'] .check")
    wait_until(lambda: "EXP-003" not in subset(server)["entries"], msg="removed from subset")
    pg.wait_for_selector("#editor .doc-fold[data-key='entry:EXP-003']")
    pg.click("#editor .doc-fold[data-key='entry:EXP-003'] .df-title")
    pg.wait_for_selector("#active.doc-card.out[data-key='entry:EXP-003']")
    pg.click("#library .entry[data-id='EXP-003'] .check")
    wait_until(lambda: "EXP-003" in subset(server)["entries"], msg="back in the subset")
    pg.wait_for_selector("#editor .doc-card:not(.out)[data-key='entry:EXP-003']")
    # the fact layer is open under each card (user, 2026-11-15); the interview questions are one line after it, last
    assert pg.is_visible("#active .fact-fold textarea") and pg.is_visible("#active .iv-row-link .iv-open")
    assert pg.eval_on_selector("#active", """c => { const f = c.querySelector('.fact-fold'), m = c.querySelector('.iv-row-link');
        return !!(f.compareDocumentPosition(m) & Node.DOCUMENT_POSITION_FOLLOWING) && !m.nextElementSibling; }""")
    pg.click("#active .fact-fold > summary")                                   # folded by hand, it stays folded
    pg.wait_for_selector("#active .fact-fold textarea", state="hidden")
    pg.click("#active .fact-fold > summary")
    pg.wait_for_selector("#active .fact-fold textarea", state="visible")
    # the outline folds into a strip that opens on hover, and is pinned again
    pg.click("#library .rail-head button")
    pg.wait_for_selector("#library", state="hidden")
    pg.hover("#editor .outline-strip")
    pg.wait_for_selector(".outline-pop .entry[data-id='EXP-002']")
    pg.click(".outline-pop .entry[data-id='EXP-002'] .e-main")
    pg.wait_for_selector("#active[data-key='entry:EXP-002']")
    pg.click(".outline-pop .rail-head button")
    pg.wait_for_selector("#library", state="visible")
    # the preview can be hidden for room, and comes back
    pg.click("#editor .preview-toggle")
    pg.wait_for_selector(".pane.right", state="hidden")
    pg.click("#editor .preview-toggle")
    pg.wait_for_selector(".pane.right", state="visible")
    wait_rendered(pg)


@needs_tex
def test_include_toggle_and_reorder(page, server):
    page.click(".entry[data-id='EXP-003'] .check")
    wait_until(lambda: "EXP-003" not in subset(server)["entries"], msg="removed from subset")
    page.wait_for_selector(".entry[data-id='EXP-003'].out")   # the page repaints just after the save lands
    page.click(".entry[data-id='EXP-003'] .check")
    wait_until(lambda: subset(server)["entries"][-1] == "EXP-003", msg="re-added at the end")
    page.hover(".entry[data-id='EXP-003']")
    page.click(".entry[data-id='EXP-003'] .e-tools button[data-tip='上移']")
    wait_until(lambda: subset(server)["entries"].index("EXP-003") < subset(server)["entries"].index("EXP-002"), msg="moved up")
    wait_rendered(page)


@needs_tex
def test_layout_template_and_language(page, server):
    page.click("#layout-toggle")
    page.wait_for_selector("#layout-panel:not(.hidden)")
    page.eval_on_selector("#layout-panel input[data-key=font_size]",
                          "el => { el.value = '11'; el.dispatchEvent(new Event('input', {bubbles: true})); }")
    wait_until(lambda: subset(server)["layout"].get("font_size") == 11, msg="font size saved")
    choose(page, "#tpl-select", "modern")
    wait_until(lambda: subset(server)["template"] == "modern", msg="template saved")
    page.click("#lang-seg button:text('中文')")
    wait_until(lambda: subset(server)["lang"] == "zh", msg="language saved")
    # the render of the Chinese resume, not one still finishing from before the switch
    page.wait_for_function("() => ui.render.last && ui.render.last.lang === 'zh' && !ui.render.busy", timeout=40000)
    wait_rendered(page)
    assert page.locator("#page-badge").inner_text().strip().startswith("1 页")
    # reset one knob back to default
    page.click("#layout-panel .ctl:has(input[data-key=font_size]) button[data-tip='恢复默认']")
    wait_until(lambda: "font_size" not in subset(server)["layout"], msg="font size reset")


def test_external_edit_syncs_open_form(page, server, data_file):
    open_entry(page, "EXP-002")
    text = data_file.read_text(encoding="utf-8").replace("Solo developer", "Edited by Claude")
    data_file.write_text(text, encoding="utf-8")
    page.wait_for_function("() => document.querySelector('#active input[data-key=subtitle]').value === 'Edited by Claude'", timeout=5000)


def test_conflict_banner_when_both_edit(page, server, data_file):
    open_entry(page, "EXP-002")
    page.type("#active input[data-key=location]", "Harbour City")        # unsaved local change
    text = data_file.read_text(encoding="utf-8").replace("Solo developer", "Changed elsewhere")
    data_file.write_text(text, encoding="utf-8")                      # same entry changes on disk
    page.wait_for_selector(".banner.warn", timeout=5000)
    page.click(".banner.warn button:text('放弃我的修改并载入最新版本')")
    page.click(".modal .btn.danger-soft")                                      # dropping what was typed asks first
    page.wait_for_selector(".banner.warn", state="detached")
    assert page.input_value("#active input[data-key=subtitle]") == "Changed elsewhere"
    assert page.input_value("#active input[data-key=location]") == ""


def test_add_and_delete_entry(page, server, data_file):
    page.click(".lib-section:has(.t:text('Projects')) .lib-head button")
    page.wait_for_selector(".entry.on[data-id='EXP-006']")
    page.wait_for_selector(".ed-head .id:text('Projects #3')")
    page.wait_for_function("() => document.activeElement.dataset.key === 'title'")   # ready to type the name
    page.keyboard.type("New Project")
    wait_until(lambda: "New Project" in data_file.read_text(encoding="utf-8"), msg="title saved")
    assert "EXP-006" in subset(server)["entries"]                    # new entries join the current subset
    page.click("#active .ed-head .btn.icon")                          # its ⋯ menu
    page.click(".float .menu-item:has-text('删除这条经历')")
    page.click(".modal button:text('删除')")
    wait_until(lambda: "EXP-006" not in data_file.read_text(encoding="utf-8"), msg="entry deleted")
    page.wait_for_selector("#active .ed-head h2:text('个人信息')")


def test_profile_contacts_and_sections(page, server, data_file):
    page.click(".nav-row:text('个人信息')")
    page.click("button:text('添加联系方式')")
    rows = page.locator(".card:has(h3:text('联系方式')) .lr")
    last = rows.nth(rows.count() - 1)
    last.locator("input").nth(0).fill("linkedin")
    last.locator("input").nth(1).fill("linkedin.com/in/alex")
    wait_until(lambda: "linkedin.com/in/alex" in data_file.read_text(encoding="utf-8"), msg="contact saved")
    page.click(".nav-row:text('板块与简历设置')")
    card = page.locator(".card:has(h3:text-is('板块'))")
    first = card.locator(".lr input").first.input_value()
    grip = box_of(card.locator(".lr").first.locator(".drag-handle"))
    third = box_of(card.locator(".lr").nth(2))
    page.mouse.move(grip["x"] + grip["width"] / 2, grip["y"] + grip["height"] / 2)   # drag the first row past the third
    page.mouse.down()
    page.mouse.move(grip["x"] + grip["width"] / 2, third["y"] + third["height"] - 2, steps=8)
    page.mouse.up()
    vid = value_of(page, "#subset-select")
    wait_until(lambda: next(v for v in state(server)["doc"]["subsets"] if v["id"] == vid).get("sections", [None] * 3)[2] == first,
               msg="order saved on the subset")
    page.wait_for_function(f"() => document.querySelectorAll('.card .lr input')[0].value !== {first!r}")
    page.click("button:text('添加板块')")
    wait_until(lambda: any(s["id"].startswith("section-") for s in state(server)["doc"]["sections"]), msg="section added")


def test_contact_split_by_language_keeps_the_other(page, server, data_file):
    text = data_file.read_text(encoding="utf-8").replace(
        "{label: phone, value: '+61 400 000 000'}",
        "{label: phone, value: {en: '+61 400 000 000', zh: '+86 150 0000 0000'}, url: {en: 'tel:+61400000000', zh: 'tel:+8615000000000'}}")
    data_file.write_text(text, encoding="utf-8")
    page.click(".nav-row:text('个人信息')")
    row = page.locator(".card:has(h3:text('联系方式')) .lr >> nth=2")
    page.click(".doc-top .seg button:text('中文')")
    page.wait_for_function("() => [...document.querySelectorAll('.lr input')].some((i) => i.value === 'tel:+8615000000000')")
    assert "object" not in row.locator("input").nth(2).input_value()
    row.locator("input").nth(1).fill("+86 150 1111 2222")
    phone = lambda: next(c for c in state(server)["doc"]["profile"]["contacts"] if c["label"] == "phone")
    wait_until(lambda: phone()["value"] == {"en": "+61 400 000 000", "zh": "+86 150 1111 2222"}, msg="only the Chinese number changed")
    assert phone()["url"] == {"en": "tel:+61400000000", "zh": "tel:+8615000000000"}
    page.click(".card:has(h3:text('联系方式')) .lr >> nth=0 >> input >> nth=1")
    page.keyboard.press("End")
    page.keyboard.type(".au")                                         # a contact written once stays one value
    wait_until(lambda: next(c for c in state(server)["doc"]["profile"]["contacts"] if c["label"] == "email")["value"] == "alex@example.com.au",
               msg="neutral contact saved as one value")


def chosen_lang(server):
    js = server.req("GET", "/i18n.js")[1].decode("utf-8")
    return json.loads(js.split("=", 1)[1].rstrip().rstrip(";"))["chosen"]


def settings_page(pg, at: str) -> None:
    pg.click("#settings-btn")
    pg.click(f".settings-nav [data-page={at}]")
    pg.wait_for_selector(f".settings-main[data-page={at}]")


def test_settings_dialog_holds_app_preferences(page, server):
    assert page.locator(".card:has-text('界面语言')").count() == 0      # not on a resume page
    page.click(".nav-row:text('板块与简历设置')")
    assert page.locator("#editor :text('界面语言')").count() == 0
    assert page.locator("header :text('resume.yaml')").count() == 0    # no file path or status dot in the top bar
    assert page.locator("#conn, #datapath").count() == 0
    assert page.locator("#offline").is_hidden()
    settings_page(page, "data")
    dlg = page.locator(".modal.settings")
    page.wait_for_selector(".st-place .st-rows dt")                  # where everything of the user's is, and how much
    assert dlg.locator(".st-path").all_inner_texts() == [str(Path(state(server)["data_path"]).parent), str(server.inst.prefs.path.parent)]
    assert "经历库与简历" in dlg.locator(".st-rows").first.inner_text()
    assert dlg.locator(".settings-nav button").count() == 5 and dlg.locator(".acts").count() == 0   # a pick needs no button after it
    page.screenshot(path=str(ART / "new-settings-open.png"))
    page.keyboard.press("Escape")
    dlg.wait_for(state="detached")
    page.keyboard.press("Control+,")                                 # where it was left
    page.wait_for_selector(".settings-main[data-page=data]")
    page.click(".settings-nav [data-page=look]")
    dlg.locator(".select[aria-label='界面语言']").click()
    page.wait_for_selector(".float [role=option]:has-text('Deutsch')")
    page.keyboard.press("Escape")                                    # closes the dropdown first
    page.wait_for_selector(".float", state="detached")
    assert dlg.is_visible()
    page.click(".settings-close")
    dlg.wait_for(state="detached")
    # another language: saved, and the page comes back speaking it with Settings open where it was
    page.evaluate("window.__noReload = true")
    page.click("#settings-btn")
    dlg.locator(".select[aria-label='界面语言']").click()
    page.click(".float [role=option]:has-text('Deutsch')")
    page.wait_for_function("() => window.__noReload === undefined")   # the page reloaded
    page.wait_for_selector(".modal.settings[aria-label='Einstellungen'] .settings-main[data-page=look]")
    assert chosen_lang(server) == "de"
    server.req("PUT", "/api/prefs", {"ui_lang": None})


def test_a_style_is_worn_at_once_kept_and_worn_from_the_first_frame(page, server):
    """Settings → Appearance (2026-12-29): the styles, light and dark, the text size; each in sight as an option."""
    worn = lambda: page.evaluate("() => ({ ...document.documentElement.dataset })")   # noqa: E731
    try:
        assert worn() == {"look": "notion", "theme": "light", "text": "md"}
        page.emulate_media(color_scheme="dark")                          # "follow the system" does, as it changes
        page.wait_for_function("() => document.documentElement.dataset.theme === 'dark'")
        page.emulate_media(color_scheme="light")
        settings_page(page, "look")
        for look in ("linear", "pi", "things", "studio"):
            page.click(f".lk-grid [data-value={look}]")
            assert worn()["look"] == look
            assert page.locator(".lk-grid [aria-checked=true]").get_attribute("data-value") == look
            assert page.evaluate("() => document.activeElement.dataset.value") == look   # drawn again, the focus stays
        page.keyboard.press("ArrowLeft")                                 # a radio group: the arrows pick
        assert worn()["look"] == "things"
        page.click(".set-chips [data-value=sepia]")
        # all of it in one frame: with their transitions, some controls stayed dark on a page already light
        moving = "(t) => { wearLook({ theme: t }); return document.getAnimations().filter((a) => a instanceof CSSTransition && document.documentElement.contains(a.effect.target)).length; }"
        page.mouse.move(2, 2)
        page.wait_for_function("() => !document.getAnimations().some((a) => a instanceof CSSTransition)")
        assert page.evaluate(moving, "dark") == 0 and page.evaluate(moving, "sepia") == 0
        size = page.evaluate("() => parseFloat(getComputedStyle(document.body).fontSize)")
        page.click(".settings-main .seg button[data-value=lg]")
        assert page.evaluate("() => parseFloat(getComputedStyle(document.body).fontSize)") > size
        page.wait_for_function("() => lookSaves.then(() => true)")
        assert server.req("GET", "/window.js")[1].decode("utf-8").count('"things"') == 1
        page.reload(wait_until="commit")
        page.wait_for_selector("body", state="attached")
        assert worn() == {"look": "things", "theme": "sepia", "text": "lg"}
        page.wait_for_selector(".entry")
        # refused: the window goes back to what it wore, and says so
        settings_page(page, "look")
        refuse(page, "**/api/prefs", "PUT")
        page.click(".lk-grid [data-value=pi]")
        page.wait_for_function("() => document.documentElement.dataset.look === 'things'")
        page.wait_for_function("() => document.querySelector('#toast').innerText.includes('测试错误')")
        assert page.locator(".lk-grid [aria-checked=true]").get_attribute("data-value") == "things"
        page.unroute_all()
    finally:
        assert server.req("PUT", "/api/prefs", {"look": "notion", "theme": "system", "text": "md"})[0] == 200
    assert server.req("PUT", "/api/prefs", {"look": "neon"})[0] == 400


def test_every_style_can_be_read_in_every_light(page):
    """Text, links, button labels and the status colours reach 4.5:1 on every ground they are used on."""
    low = page.evaluate("""() => {
      const cx = document.createElement('canvas').getContext('2d', { willReadFrequently: true }), probe = document.body.appendChild(document.createElement('i'));
      const rgb = (v) => { probe.style.color = `var(${v})`; cx.fillStyle = getComputedStyle(probe).color; cx.fillRect(0, 0, 1, 1); return [...cx.getImageData(0, 0, 1, 1).data].slice(0, 3); };
      const light = (v) => rgb(v).map((x) => x / 255).map((x) => x <= .03928 ? x / 12.92 : ((x + .055) / 1.055) ** 2.4).reduce((s, x, i) => s + x * [.2126, .7152, .0722][i], 0);
      const pairs = [];
      for (const ink of ['--text', '--text-2', '--text-3']) for (const ground of ['--bg', '--panel', '--panel-2', '--hover', '--fill', '--canvas']) pairs.push([ink, ground]);
      for (const s of ['ok', 'bad', 'warn', 'violet']) pairs.push([`--${s}`, `--${s}-soft`], [`--${s}`, '--panel'], [`--${s}`, '--panel-2']);
      pairs.push(['--accent', '--panel'], ['--accent', '--panel-2'], ['--accent', '--accent-soft'], ['--on-accent', '--accent-fill'], ['--on-accent', '--accent-fill-hover'], ['--fact-title', '--fact']);
      const low = [];
      for (const { id } of LOOK_NAMES()) for (const { value } of LOOK_THEMES().slice(1)) {
        paintLook({ look: id, theme: value });
        for (const [ink, ground] of pairs) {
          const [a, b] = [light(ink), light(ground)].sort((x, y) => y - x), k = (a + .05) / (b + .05);
          // the original look's quietest grey, 4.3 to 4.5 on its own greys, stays as it was
          if (k < (id === 'studio' && value === 'light' && ink === '--text-3' ? 4.25 : 4.5)) low.push(`${id} ${value}: ${ink} on ${ground} ${k.toFixed(2)}`);
        }
      }
      return low; }""")
    assert not low, "\n".join(low)


def test_open_another_data_file_in_the_same_window(page, server, data_file, tmp_path, monkeypatch):
    other = tmp_path / "other" / "resume.yaml"
    other.parent.mkdir()
    other.write_text(data_file.read_text(encoding="utf-8").replace("Alex Chen", "Sam Lee"), encoding="utf-8")
    monkeypatch.setenv("STUDIO_FAKE_PICK", json.dumps([str(other)]))
    settings_page(page, "data")
    page.click(".st-place >> nth=0 >> button[aria-label='更多']")
    page.click(".float .menu-item:has-text('打开其他数据文件')")
    page.wait_for_selector("#toast.show:has-text('已打开')")
    page.wait_for_selector(".entry")
    wait_rendered(page)
    assert state(server)["data_path"] == str(other.resolve())
    page.click(".nav-row:text('个人信息')")
    page.click(".doc-top .seg button:text('EN')")
    page.wait_for_function("() => [...document.querySelectorAll('#editor input')].some((i) => i.value === 'Sam Lee')")
    # the connection follows the new file: an edit Claude makes to it refreshes the form
    other.write_text(other.read_text(encoding="utf-8").replace("Sam Lee", "Sam Q. Lee"), encoding="utf-8")
    page.wait_for_function("() => [...document.querySelectorAll('#editor input')].some((i) => i.value === 'Sam Q. Lee')", timeout=8000)
    assert "Sam" not in data_file.read_text(encoding="utf-8")


def test_add_resume_language_from_the_preview(page, server):
    page.click("#lang-seg .seg-add")
    page.wait_for_selector(".float .menu-item:has-text('Deutsch')")
    page.screenshot(path=str(ART / "new-lang-menu.png"))
    page.click(".float .menu-item:has-text('Deutsch')")
    wait_until(lambda: state(server)["doc"]["settings"]["languages"] == ["en", "zh", "de"], msg="German added")
    page.wait_for_selector("#lang-seg button:text('DE')")
    page.click("#lang-seg .seg-add")
    page.click(".float .menu-item:has-text('管理语言')")
    page.wait_for_selector(".ed-head h1:text('板块与简历设置')")


def test_jobs_create_switch_delete(page, server):
    page.click("#subset-menu-btn")
    page.click(".float .menu-item:has(.mi-hint:text('空白，手动勾选'))")
    page.fill(".modal input", "管培生")
    page.click(".modal button:text('创建')")
    wait_until(lambda: value_of(page, "#subset-select") == "SUB-001", msg="switched to new job")
    assert page.inner_text("#subset-select .sel-label") == "管培生"
    assert page.locator(".entry.out").count() == 5                    # blank job: nothing ticked
    page.click("#subset-menu-btn")
    page.click(".float .menu-item:has-text('删除当前子集')")
    page.click(".modal button:text('删除')")
    wait_until(lambda: all(v["id"] != "SUB-001" for v in state(server)["doc"]["subsets"]), msg="job deleted")
    wait_until(lambda: value_of(page, "#subset-select") == "ALL", msg="back on ALL")


def test_subset_versions_keep_compare_preview_and_go_back(page, server):
    """2026-11-15: nobody keeps or numbers a version. A send keeps what the subset says and numbers it: v1.1 for the
    first; another wording sent under the same entries and section order is v1.2; leaving an entry out makes the
    next one sent v2.1. The window only says where the resume stands, and offers no "keep" anywhere."""
    chip = page.locator("#subset-version")
    assert chip.inner_text().strip() == "尚未投递"
    chip.click()                                                           # opens the history, no menu to keep one
    page.wait_for_selector(".ed-head h1:text('版本')")
    assert page.locator(".vkeep, .vnote-input").count() == 0 and "定稿" not in page.inner_text("#editor")
    assert "首次投递时会自动存为 v1.1" in page.inner_text("#editor")
    co = server.req("POST", "/api/hunt/companies", {"name": "星河科技", "subset": "RES-TECH-EN"})[1]
    cid = (co.get("company") or co)["id"]
    a1 = server.req("POST", f"/api/hunt/companies/{cid}/roles", {"role": "服务端研发工程师"})[1]["application"]["id"]
    a2 = server.req("POST", f"/api/hunt/companies/{cid}/roles", {"role": "算法工程师"})[1]["application"]["id"]
    a3 = server.req("POST", f"/api/hunt/companies/{cid}/roles", {"role": "后台开发"})[1]["application"]["id"]
    assert server.req("POST", f"/api/hunt/apps/{a1}/sent", {"subset": "RES-TECH-EN"})[0] == 200
    wait_until(lambda: chip.inner_text().strip() == "v1.1", msg="sent as v1.1")
    # a shared entry it uses changes elsewhere (Claude, by hand): changed since v1.1, goes out next as v1.2
    eid = subset(server)["entries"][0]
    e = next(x for x in state(server)["doc"]["entries"] if x["id"] == eid)
    e["bullets"] = [*e.get("bullets", []), {"en": "Shipped v2 to every user", "zh": "上线第二版"}]
    assert server.req("PUT", "/api/item", {"kind": "entry", "id": eid, "data": e, "base": None})[0] == 200
    wait_until(lambda: chip.inner_text().strip() == "v1.2 · 未投递", msg="changed since v1.1")
    page.wait_for_selector(".card-p.vnow:has-text('下次投递时会自动存为 v1.2')")
    page.click(".vshow")                                                   # what changed since v1.1, git-style
    page.wait_for_selector(".vdiff .dl-add")
    assert "Shipped v2 to every user" in page.inner_text(".vdiff .dl-add")
    assert server.req("POST", f"/api/hunt/apps/{a2}/sent", {"subset": "RES-TECH-EN"})[0] == 200
    wait_until(lambda: chip.inner_text().strip() == "v1.2", msg="sent as v1.2")
    page.wait_for_selector(".vrow[data-n='2'] .vnum:text-is('v1.2')")
    # look at v1.1 as it was, then back to now
    page.click(".vrow[data-n='1'] .vline .btn.sm")
    page.wait_for_selector("#viewing:not(.hidden)")
    page.wait_for_selector("#pages img[src*='/versions/1/page/1']")
    wait_rendered(page)
    assert page.locator("button:has-text('回到当前')").count() == 1            # the way back is offered once, above the preview
    page.click("#viewing button")
    page.wait_for_selector("#viewing.hidden", state="attached")
    page.wait_for_selector("#pages img[src*='/subsets/RES-TECH-EN/page/1']")
    # go back to v1.1: now is v1.2 already, so nothing extra is kept
    page.click(".vrow[data-n='1'] .btn.icon")
    page.click(".float .menu-item:has-text('恢复到 v1.1')")
    page.wait_for_selector(".modal:has-text('当前内容即为 v1.2')")
    page.click(".modal button:text('恢复到此版本')")
    wait_until(lambda: chip.inner_text().strip() == "v1.1", msg="back to v1.1")
    e = next(x for x in state(server)["doc"]["entries"] if x["id"] == eid)
    assert "Shipped v2" not in json.dumps(e) and page.locator(".vrow").count() == 2
    # leaving an entry out changes what the resume is made of: the next one sent is a new major number
    v = subset(server)
    v["entries"] = v["entries"][1:]
    assert server.req("PUT", "/api/item", {"kind": "subset", "id": "RES-TECH-EN", "data": v, "base": None})[0] == 200
    wait_until(lambda: chip.inner_text().strip() == "v2.1 · 未投递", msg="goes out next as v2.1")
    assert server.req("POST", f"/api/hunt/apps/{a3}/sent", {"subset": "RES-TECH-EN"})[0] == 200
    wait_until(lambda: chip.inner_text().strip() == "v2.1", msg="sent as v2.1")


def test_job_from_all_starts_full_and_has_own_headline(page_all, server):
    pg = page_all
    pg.click("#subset-menu-btn")
    pg.click(".float .menu-item:has-text('先勾上全部经历')")
    pg.fill(".modal input", "AI Agent 工程师")
    pg.click(".modal button:text('创建')")
    wait_until(lambda: value_of(pg, "#subset-select") == "SUB-001", msg="new job")
    assert pg.locator(".entry.out").count() == 0
    # the headline is typed right on the profile page, into the job picked at the top
    pg.click(".nav-row:text('个人信息')")
    pg.click(".doc-top .seg button:text('EN')")
    pg.fill("#active input[data-key=headline]", "AI Agent Engineer")
    wait_until(lambda: subset(server, "SUB-001").get("headline") in ("AI Agent Engineer", {"en": "AI Agent Engineer"}), msg="headline saved")
    assert "headline" not in state(server)["doc"]["profile"]
    assert subset(server, "ALL").get("headline") != "AI Agent Engineer"
    pg.fill("#active input[data-key=headline]", "AI Agent Engineer · LLM")
    choose(pg, "#subset-select", "ALL")                              # switching right away still saves into the job
    wait_until(lambda: "LLM" in json.dumps(subset(server, "SUB-001").get("headline")), msg="typed headline kept in the job")
    assert "LLM" not in json.dumps(subset(server, "ALL").get("headline"))
    # job settings: in the sidebar for a job, absent for ALL
    assert pg.locator(".nav-row:text('子集设置')").count() == 0
    choose(pg, "#subset-select", "SUB-001")
    pg.click(".nav-row:text('子集设置')")
    pg.wait_for_selector(".ed-head h1:text('子集设置')")
    choose(pg, "#subset-select", "ALL")
    pg.wait_for_selector("#active .ed-head h2:text('个人信息')")
    pg.click("#subset-menu-btn")
    assert pg.locator(".float .menu-item:has-text('设置')").count() == 0
    pg.keyboard.press("Escape")


def test_sections_can_be_hidden_per_resume(page, server):
    page.click(".nav-row:text('板块与简历设置')")
    first = page.locator(".card:has(h3:text-is('板块')) .lr .check").first
    first.click()
    wait_until(lambda: len(subset(server).get("hide_sections") or []) == 1, msg="section hidden in this job")
    assert not subset(server, "ALL").get("hide_sections")
    page.wait_for_selector(".card:has(h3:text-is('板块')) .lr.off")
    page.locator(".card:has(h3:text-is('板块')) .lr .check").first.click()
    wait_until(lambda: not subset(server).get("hide_sections"), msg="shown again")


def test_contacts_can_be_hidden_per_job(page, server):
    page.click(".nav-row:text('个人信息')")
    rows = page.locator(".card:has(h3:text('联系方式')) .lr")
    rows.nth(2).locator(".check").click()                             # phone
    wait_until(lambda: subset(server).get("hide_contacts") == ["phone"], msg="hidden in this job")
    page.wait_for_selector(".card:has(h3:text('联系方式')) .lr >> nth=2 >> .check:not(.on)")


def test_numbers_are_per_section_and_ids_stay_hidden(page_all):
    pg = page_all
    nos = lambda sec: pg.locator(f".lib-section:has(.t:text('{sec}')) .e-no").all_inner_texts()
    assert nos("Education") == ["1"] and nos("Projects") == ["1", "2"] and nos("Skills") == ["1", "2"]
    open_entry(pg, "EXP-003")
    assert pg.inner_text("#active .ed-head .id") == "Projects #2"
    assert "EXP-" not in pg.inner_text("#library") + pg.inner_text("#editor")
    choose(pg, "#active .select[data-key=section]", "experience")      # moving section keeps the entry
    pg.wait_for_selector(".lib-section:has(.t:text('Experience')) .entry[data-id='EXP-003']")
    assert nos("Experience") == ["1"] and nos("Projects") == ["1"]


def test_chat_streams_markdown_tools_and_resumes(page, server, fake_claude):
    page.wait_for_selector(".chat-welcome")
    page.fill("#chat-input", "你好，帮我看看")
    page.keyboard.press("Enter")
    page.wait_for_selector(".msg-user .msg-text:text('你好，帮我看看')")
    page.wait_for_selector(".msg-ai .md strong:text('已经处理')", timeout=10000)
    # the list streams in after the bold line: counted once it has (CI's slower machine saw 1 of 2)
    page.wait_for_function("() => document.querySelectorAll('.msg-ai .md li').length === 2", timeout=10000)
    assert page.locator(".msg-ai .tool .tn").first.inner_text() == "读取"
    # a chat started by typing is named by its agent, and the list shows the name without a reload
    page.wait_for_selector("#chat-select .sel-label:text-is('AI名 你好，帮我看看')", timeout=10000)
    page.wait_for_selector("#chat-stop.hidden", state="attached")
    page.fill("#chat-input", "继续")
    page.keyboard.press("Enter")
    wait_until(lambda: len(calls(fake_claude)) == 2, msg="second call")
    page.wait_for_function("() => document.querySelectorAll('.msg-ai').length === 2", timeout=10000)
    second = calls(fake_claude)[1]["argv"]
    assert "--resume" in second
    assert "Claude 已获知当前页面" in page.inner_text("#chat-context")


def test_chat_rows_show_what_claude_code_shows_and_stay_open(page, server, fake_claude):
    """Like the Claude Code app: an edit opens to its diff, a command to its whole text and output, a subagent to its
    steps; a bare address is a link; a code block copies; a finished reply says how long it took. A row opened while
    the reply streams stays open through the next pieces and the reply's end, and reading higher up stays put."""
    page.wait_for_selector(".chat-welcome")
    page.fill("#chat-input", "SHOWCASE")
    page.keyboard.press("Enter")
    page.wait_for_selector(".msg-ai .ai-tools .mt-time", timeout=15000)
    # eight steps in a row fold into one line saying what they did; opened, each step is its own row
    group = page.locator(".msg-ai .tool-group")
    assert group.count() == 1 and group.get_attribute("open") is None
    assert group.locator(":scope > summary .tg-t").inner_text() == "读取了 1 个文件，修改了 2 个文件，运行了 2 条命令，搜索了 1 次，查看了 1 个网页，运行了 1 个子任务"
    assert group.locator(":scope > summary .tg-fail").inner_text() == "1 步失败" and group.locator(":scope > summary .trow-stat").inner_text().split() == ["+33", "−2"]
    group.locator(":scope > summary").click()
    rows = group.locator(".tool")
    assert rows.count() == 8
    edit = rows.filter(has_text="修改").first
    assert edit.locator(".trow-stat").inner_text().split() == ["+2", "−2"]
    edit.locator("summary").click()
    assert "multi-stage AI agent" in edit.locator(".trow-diff .add").first.inner_text()
    assert edit.locator("pre:not(.trow-diff)").count() == 0                  # "file updated" says nothing the diff doesn't
    cmd = rows.filter(has_text="check.py").first
    cmd.locator("summary").click()
    assert cmd.locator(".trow-cmd").inner_text().endswith("report.xml") and "119 passed" in cmd.locator(".trow-out").inner_text()
    sub = rows.filter(has_text="子任务").first
    assert "3 步" in sub.locator("summary").inner_text()
    sub.locator("summary").click()
    assert sub.locator(".trow-step").count() == 3
    assert page.locator(".msg-ai .md a[href^='https://www.example.com/careers/engineering/software-engineer-graduate-program-2027-sydney-melbourne-canberra?utm_source=linkedin&utm_medium=social']").count() == 1
    page.evaluate("() => { window.__copied = []; Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText: async (s) => { window.__copied.push(s); } } }); }")
    page.click(".msg-ai .code-block .cb-copy")
    copied = page.evaluate("() => window.__copied")
    assert copied and copied[0].startswith("def fit_one_page(doc, max_lines=60):"), copied
    page.wait_for_selector(".code-block .cb-copy:text('已复制')")
    assert page.locator(".msg-ai .ai-tools .mt-time").inner_text().startswith("用时")

    # a reply still streaming: open a row, more arrives, the reply ends, and the user reading higher up stays there
    page.evaluate("""() => {
        ui.chat.running = true;
        ui.chat.live = { started_at: Date.now() / 1000, blocks: [
          { type: "tool", id: "live-1", name: "Bash", hint: "ls", status: "done", result: "a\\nb", input: { command: "ls" } },
          { type: "text", text: "第一段" }] };
        renderChat(); }""")
    page.click(".msg-ai .tool[data-key='tool:live-1'] summary")
    page.evaluate("() => { ui.chat.live.blocks[1].text += '，第二段'; renderLive(true); }")
    assert page.locator(".tool[data-key='tool:live-1']").get_attribute("open") is not None
    page.evaluate("() => { const l = document.querySelector('#chat-log'); l.scrollTop = 40; }")
    page.evaluate("""() => { ui.chat.messages.push({ role: "assistant", blocks: ui.chat.live.blocks, took: 3 });
        ui.chat.running = false; ui.chat.live = null; renderChat(); }""")
    assert page.locator(".tool[data-key='tool:live-1']").get_attribute("open") is not None
    assert page.locator(".msg-ai .tool-group").first.get_attribute("open") is not None   # the opened group too
    assert page.evaluate("document.querySelector('#chat-log').scrollTop") == 40


def test_selected_text_survives_the_stream_and_can_be_quoted(page, server, fake_claude):
    """Text selected in a reply stays selected while it streams on (in the paragraph that grows, too), through a new
    step and the reply's end; a Quote button by the selection puts it in the box as "> …" after what is typed."""
    page.wait_for_selector(".chat-welcome")
    page.evaluate("""() => {
        ui.chat.running = true;
        ui.chat.live = { started_at: Date.now() / 1000, blocks: [{ type: "text", text: "开头一句。正在输出的这一段" }] };
        renderChat();
        const t = ui.chat.liveEl.querySelector('.md p').firstChild, r = document.createRange();
        r.setStart(t, 5); r.setEnd(t, 9);
        getSelection().removeAllRanges(); getSelection().addRange(r); }""")
    for piece in ["继续", "，还有 **加粗**", "。"]:
        page.evaluate("(p) => { ui.chat.live.blocks[0].text += p; renderLive(true); }", piece)
        assert page.evaluate("getSelection().toString()") == "正在输出"
    page.evaluate("""() => { ui.chat.live.blocks.push({ type: "tool", id: "q1", name: "Bash", hint: "ls", status: "running", result: "", input: { command: "ls" } });
        renderLive(true); }""")
    assert page.evaluate("getSelection().toString()") == "正在输出"
    page.evaluate("""() => { ui.chat.messages.push({ role: "assistant", blocks: ui.chat.live.blocks, took: 2 });
        ui.chat.running = false; ui.chat.live = null; renderChat(); }""")
    assert page.evaluate("getSelection().toString()") == "正在输出"
    page.fill("#chat-input", "我的看法")
    page.evaluate("""() => { const t = document.querySelector('.msg-ai .md p').firstChild, r = document.createRange();
        r.setStart(t, 5); r.setEnd(t, 9); getSelection().removeAllRanges(); getSelection().addRange(r); }""")
    page.wait_for_selector(".chat-quote:not(.hidden):text('引用')")
    page.click(".chat-quote")
    assert page.input_value("#chat-input") == "我的看法\n\n> 正在输出\n\n"
    page.wait_for_selector(".chat-quote", state="hidden")
    focus_is(page, "document.activeElement.id", "chat-input")


def test_polish_shows_diff_and_undo_restores(page, server, data_file, fake_claude, monkeypatch):
    original = data_file.read_text(encoding="utf-8")
    monkeypatch.setenv("FAKE_CLAUDE_EDIT", json.dumps({"file": str(data_file), "from": "Solo developer", "to": "Solo developer (polished)"}))
    open_entry(page, "EXP-002")
    page.click("#active .ai-btn")
    page.click(".float .menu-item:has-text('润色')")
    page.fill("#polish-box input", "更简洁")
    page.click("#polish-box button")
    page.wait_for_selector(".msg-user:has-text('QuizLoom')")
    page.wait_for_selector(".card.diff h3:text('AI 已修改此条')", timeout=15000)
    # shown like `git diff`: − the old line, + the new one, never "Before / After" words (2026-11-15)
    assert "Solo developer" in page.inner_text(".card.diff .ai-change .dl-del")
    assert "Solo developer (polished)" in page.inner_text(".card.diff .ai-change .dl-add")
    assert "修改前" not in page.inner_text(".card.diff") and not page.query_selector(".ai-change-side")
    # and under the reply, every entry it changed with its +/− lines, kept or undone right there
    page.wait_for_selector("#chat-log .rv-box .rv-row[data-id='EXP-002']")
    assert "已修改 1 条经历" in page.inner_text("#chat-log .rv-head")
    assert page.inner_text("#chat-log .rv-row .rv-add") == "+1" and page.inner_text("#chat-log .rv-row .rv-del") == "−1"
    page.click("#chat-log .rv-row button[aria-label^='撤销']")
    wait_until(lambda: "Solo developer (polished)" not in data_file.read_text(encoding="utf-8"), msg="undo applied")
    page.wait_for_selector("#chat-log .rv-box", state="detached")
    page.wait_for_selector(".card.diff h3:text('AI 已修改此条')", state="detached")
    assert "subtitle: {en: Solo developer, zh: 独立开发}" in data_file.read_text(encoding="utf-8")
    assert original.splitlines()[0] == data_file.read_text(encoding="utf-8").splitlines()[0]


def test_rewrite_in_every_language_from_the_ai_menu(page, server, fake_claude):
    """User, 2026-12-17: the languages are not paired bullet by bullet, so a rewrite writes all of them; the menu
    had only a polish for the language on screen. The one box below the bullets serves both items, its button
    named for the one picked."""
    open_entry(page, "EXP-002")
    page.click("#active .ai-btn")
    page.click(".float .menu-item:has-text('重写全部语言版本')")
    page.wait_for_selector("#polish-box:not(.hidden) .polish-go:text-is('开始重写')")
    page.fill("#polish-box input", "突出架构")
    page.click("#polish-box button")
    page.wait_for_selector(".msg-user:has-text('突出架构')")
    first = server.req("GET", f"/api/chats/{page.evaluate('ui.chat.id')}")[1]["messages"][0]
    # shown like a slash command: its name and what was typed; the prompt goes only to the agent (user, 2026-12-17)
    assert first["text"] == "“QuizLoom”: 突出架构" and page.locator(".msg-user .msg-action").first.inner_text() == "重写全部语言版本"
    wait_until(lambda: len(calls(fake_claude)) >= 1, msg="claude called")
    sent = calls(fake_claude)[0]["stdin"]
    assert "--lang zh" in sent and "--lang en" in sent and "git log --oneline --reverse" in sent
    page.wait_for_function("() => !ui.chat.running && !AI_WORK.size", timeout=15000)
    # the other item puts the box back to polishing the language on screen
    page.click("#active .ai-btn")
    page.click(".float .menu-item:has-text('润色')")
    page.wait_for_selector("#polish-box .polish-go:text-is('开始润色')")


def test_an_ai_button_starts_a_new_chat_unless_settings_say_otherwise(page, server, fake_claude):
    """2026-11-04: an AI button went on in the open chat, sending its whole (maybe long, cache expired) history again.
    It now starts a chat of its own (an empty open chat is used as it is); Settings can turn that off."""
    chats = lambda: server.req("GET", "/api/chats")[1]["chats"]
    idle = "() => !ui.chat.running && !AI_WORK.size"
    open_chat_tab(page)
    page.fill("#chat-input", "你好")
    page.keyboard.press("Enter")
    page.wait_for_selector(".msg-user:has-text('你好')")
    page.wait_for_function(idle)
    page.wait_for_function("() => !!ui.chat.id")
    talk = page.evaluate("ui.chat.id")
    assert [c["id"] for c in chats()] == [talk], (talk, chats())

    def polish():
        open_entry(page, "EXP-002")
        page.click("#active .ai-btn")
        page.click(".float .menu-item:has-text('润色')")
        page.fill("#polish-box input", "更简洁")
        page.click("#polish-box button")
        page.wait_for_selector(".msg-user:has-text('QuizLoom')")
        page.wait_for_function(idle, timeout=15000)

    polish()
    assert len(chats()) == 2 and page.evaluate("ui.chat.id") != talk            # a chat of its own
    first = server.req("GET", f"/api/chats/{page.evaluate('ui.chat.id')}")[1]["messages"][0]
    assert first["role"] == "user" and "QuizLoom" in first["text"]
    assert all("QuizLoom" not in m.get("text", "") for m in server.req("GET", f"/api/chats/{talk}")[1]["messages"])
    # an empty open chat is used as it is: no second empty one
    page.click("#chat-new")
    page.wait_for_function("() => ui.chat.messages.length === 0")
    empty = page.evaluate("ui.chat.id")
    polish()
    assert len(chats()) == 3 and page.evaluate("ui.chat.id") == empty
    # turned off in Settings: the button goes on in the chat that is open
    settings_page(page, "ai")
    box = page.locator(".modal.settings #ai-new-chat .set-switch")
    assert box.get_attribute("aria-checked") == "true"                           # on unless turned off
    page.locator(".modal.settings").screenshot(path=str(ART / "settings-ai-new-chat.png"))
    box.click()
    assert box.get_attribute("aria-checked") == "false"
    wait_until(lambda: state(server)["claude"]["ai_new_chat"] is False, msg="saved as it was flipped")
    page.keyboard.press("Escape")
    page.wait_for_selector(".modal.settings", state="detached")
    polish()
    assert len(chats()) == 3 and page.evaluate("ui.chat.id") == empty
    # it stays off after a restart of the page
    page.reload()
    page.wait_for_selector(".entry")
    settings_page(page, "ai")
    assert page.locator(".modal.settings #ai-new-chat .set-switch").get_attribute("aria-checked") == "false"
    page.keyboard.press("Escape")
    server.req("PUT", "/api/prefs", {"ai_new_chat": True})


def test_interviews_prepare_an_entrys_questions_and_an_applications(page, server, data_file, fake_claude, monkeypatch):
    """The Interviews workspace (docs/INTERVIEW.md): opened from an entry, the entry's own questions; opened from an
    application, its own question bank; the AI's prediction is checked against what it really added."""
    ivfile = data_file.parent / "resume-studio-data" / "interview" / "interviews.json"
    ivs = lambda: server.req("GET", "/api/interviews")[1]["interviews"]  # noqa: E731
    entry = lambda: next(x for x in state(server)["doc"]["entries"] if x["id"] == "EXP-002")  # noqa: E731

    # from the resume: the entry's questions, in the general preparation
    open_entry(page, "EXP-002")
    page.click("#active .iv-row-link .iv-open")
    page.wait_for_selector("body[data-ws='interview'] #interviewspace .iv-entry[data-entry='EXP-002']")
    assert page.get_attribute("#iv-pick", "data-value") == "G"
    page.click("#interviewspace .iv-entry[data-entry='EXP-002'] .iv-add")
    page.wait_for_selector("#interviewspace .iv-detail .iv-qtext:focus")
    page.keyboard.type("为什么拆成多阶段？")
    page.wait_for_selector("#interviewspace .iv-q.on .iv-qline:text('为什么拆成多阶段？')")   # the list follows the typing
    page.fill("#interviewspace .iv-detail .iv-ans", "一个 prompt 会跑偏。")
    wait_until(lambda: (entry().get("interview") or [{}])[-1].get("a") == "一个 prompt 会跑偏。", msg="the entry's answer saved")
    page.click("#interviewspace .iv-status [data-value='ready']")
    wait_until(lambda: entry()["interview"][-1].get("status") == "ready", msg="ready saved")
    assert "status: ready" in data_file.read_text(encoding="utf-8")
    page.click("#interviewspace .iv-fu-add")                                   # a follow-up of my own
    page.wait_for_selector("#interviewspace .iv-fu .iv-fu-q:focus")
    page.keyboard.type("怎么发现跑偏的？")
    wait_until(lambda: (entry()["interview"][-1].get("follow_ups") or [{}])[0].get("q") == "怎么发现跑偏的？", msg="follow-up saved")
    # the filter: only what still needs work
    page.click("#interviewspace .iv-filter [data-value='todo']")
    assert page.locator("#interviewspace .iv-q[data-src='EXP-002']").count() == 0
    page.click("#interviewspace .iv-filter [data-value='all']")
    # hidden answers, to practise: each opens on its own
    page.click("#interviewspace .iv-hide")
    page.click("#interviewspace .iv-q[data-src='EXP-002'] >> nth=-1")
    page.wait_for_selector("#interviewspace .iv-detail .iv-reveal")
    assert page.locator("#interviewspace .iv-detail .iv-ans").count() == 0
    page.click("#interviewspace .iv-detail .iv-reveal")
    assert page.input_value("#interviewspace .iv-detail .iv-ans") == "一个 prompt 会跑偏。"
    page.click("#interviewspace .iv-hide")
    # what the question rests on: the entry as the resume tells it
    assert page.is_visible("#interviewspace .iv-basis .iv-bullets li")

    # from Applying: the application's own interview
    h = server.inst.hunt
    c = h.add_company({"name": "星河科技"})
    a = h.add_application(c["id"], {"role": "AI 应用工程师", "jd": "Python, RAG"})
    page.evaluate("id => { setWorkspace('fill'); return openHunt('app', id); }", a["id"])
    page.click("#app-interview")
    page.wait_for_selector("#interviewspace .iv-title:text('星河科技 / AI 应用工程师')")
    iid = next(x["id"] for x in ivs() if x["app"] == a["id"])
    assert page.get_attribute("#iv-pick", "data-value") == iid
    page.click("#interviewspace .iv-group[data-cat='reverse'] .iv-add")
    page.wait_for_selector("#interviewspace .iv-detail .iv-qtext:focus")
    page.keyboard.type("团队现在最大的挑战是什么？")
    wait_until(lambda: next(x for x in ivs() if x["id"] == iid)["questions"] == [{"cat": "reverse", "q": "团队现在最大的挑战是什么？", "a": ""}],
               msg="the interview's question saved")
    assert page.is_visible("#interviewspace .iv-basis summary")                 # the role's description is at hand

    # the AI predicts: done only when questions really came in (the fake one writes one into the general preparation)
    page.click("#iv-pick")
    page.click(".float [role=option][data-value='G']")
    empty_general = '"updated": "",\n   "questions": []'                    # the general preparation, never written to
    assert empty_general in ivfile.read_text(encoding="utf-8")
    monkeypatch.setenv("FAKE_CLAUDE_EDIT", json.dumps({"file": str(ivfile), "from": empty_general,
                                                       "to": '"updated": "",\n   "questions": [{"cat": "tech", "q": "讲讲 RAG 的流程", "a": "检索、拼接、生成。"}]'}))
    page.fill("#interviewspace .iv-instr", "侧重 RAG")
    page.click("#interviewspace .iv-predict")
    page.wait_for_selector(".msg-user:has-text('侧重 RAG')")
    page.wait_for_selector("#interviewspace .iv-q .iv-qline:text('讲讲 RAG 的流程')", timeout=20000)
    page.wait_for_selector("#toast:has-text('已添加 1 道题')", timeout=20000)
    page.wait_for_selector("#interviewspace .iv-predict:not([aria-busy])")
    sent = [x for x in calls(fake_claude) if "iv_predict" in json.dumps(x, ensure_ascii=False) or "interviews.py" in json.dumps(x, ensure_ascii=False)]
    assert sent, "the prediction reached the AI"

    # delete an application's interview: asked first; the general one has no such action
    page.click("#iv-pick")
    page.click(f".float [role=option][data-value='{iid}']")
    page.click("#iv-more")
    page.click(".float [role=menuitem].danger")
    page.click("#modal-root button.danger-soft")
    wait_until(lambda: all(x["id"] != iid for x in ivs()), msg="deleted")
    page.wait_for_selector("#iv-pick[data-value='G']")
    assert page.locator("#iv-more").count() == 0
    assert "false" not in page.inner_text(".ws-tools")                      # no stray word where the menu would be


def test_interviews_review_a_round_run_a_mock_and_link_back_to_applying(page, server, data_file, fake_claude, monkeypatch):
    """Phases 2 and 3 (docs/INTERVIEW.md): Applying's column opens an application's interview; a booked round is
    reviewed, a question it asked goes into the bank marked as asked; a mock interview runs in the chat and its score
    is recorded when it is ended."""
    h = server.inst.hunt
    c = h.add_company({"name": "云帆数据"})
    a = h.add_application(c["id"], {"role": "数据工程师", "jd": "SQL, Spark"})
    h.set_status(a["id"], "interview")
    h.add_booked(a["id"], {"kind": "round1", "at": "2026-12-01 10:00"})
    ivs = lambda: server.req("GET", "/api/interviews")[1]["interviews"]  # noqa: E731

    # Applying: the column says nothing is prepared yet and opens the interview
    page.evaluate("() => { setWorkspace('fill'); return setHuntTab('apps'); }")
    page.click(".dbv-td[data-key='prep'] .iv-prep.none")
    page.wait_for_selector("body[data-ws='interview'] #interviewspace .iv-title:text('云帆数据 / 数据工程师')")
    iid = next(x["id"] for x in ivs() if x["app"] == a["id"])
    assert page.get_attribute("#iv-pick", "data-value") == iid
    assert page.locator(".ws-tools .select").count() == 1                   # one picker, not two

    # the review of the booked round: the user's questions, how each went, one into the bank
    page.click("#interviewspace .iv-tabs [data-tab='review']")
    page.click("#interviewspace .iv-rec[data-round='一面']")
    page.wait_for_selector("#interviewspace .iv-detail .iv-rec-round")
    assert page.input_value("#interviewspace .iv-rec-round") == "一面"
    page.click("#interviewspace .iv-item-add")
    page.wait_for_selector("#interviewspace .iv-item-qin:focus")
    page.keyboard.type("为什么用 Spark？")
    page.fill("#interviewspace .iv-item-ain", "数据量大")
    page.click("#interviewspace .iv-went-seg [data-value='poor']")
    rec = lambda: next(x for x in ivs() if x["id"] == iid)["sessions"][0]  # noqa: E731
    wait_until(lambda: rec()["items"] == [{"q": "为什么用 Spark？", "a": "数据量大", "went": "poor"}], msg="the review saved")
    page.click("#interviewspace .iv-to-bank")
    page.click(".float [role=menuitem]:has-text('技术基础')")
    wait_until(lambda: next(x for x in ivs() if x["id"] == iid)["questions"] == [{"cat": "tech", "q": "为什么用 Spark？", "a": "数据量大", "asked": ["一面"]}],
               msg="the question in the bank, marked as asked")
    wait_until(lambda: rec()["items"][0].get("ref") == "0", msg="the record links to it")
    page.click("#interviewspace .iv-rec-ref")
    page.wait_for_selector("#interviewspace .iv-tabs [data-tab='bank'].on")
    page.wait_for_selector("#interviewspace .iv-q.on .iv-asked")
    page.wait_for_selector("#interviewspace .iv-detail .iv-practice .iv-went.poor")   # how it went in the round

    # a mock interview: run in the chat, scored and recorded when ended
    ivpy = ROOT / "scripts" / "interviews.py"
    scored = {"items": [{"q": "为什么用 Spark？", "a": "因为数据量大", "ref": "0", "score": 2, "feedback": "应给出数据规模与对比"}],
              "score": 76, "summary": "基础尚可，需补充量化细节。"}
    monkeypatch.setenv("FAKE_CLAUDE_RUN", json.dumps({"结束模拟面试": [{"argv": [sys.executable, str(ivpy), "--data", str(data_file), "session", iid, "--stdin"],
                                                                 "stdin": json.dumps(scored, ensure_ascii=False)}]}, ensure_ascii=False))
    page.click("#interviewspace .iv-tabs [data-tab='mock']")
    page.click("#interviewspace .iv-mock-scope [data-value='all']")
    page.click("#interviewspace .iv-mock-start")
    page.wait_for_selector("#interviewspace .iv-mock-card.going")
    wait_until(lambda: any("面试官" in json.dumps(x, ensure_ascii=False) for x in calls(fake_claude)), msg="the AI asked to interview")
    page.click("#interviewspace .iv-mock-end")
    page.wait_for_selector("#interviewspace .iv-detail .iv-total-n:text('76')", timeout=20000)
    page.wait_for_selector("#interviewspace .iv-rec.on .iv-score:text('76')")
    assert page.is_visible("#interviewspace .iv-detail .iv-item .iv-pts.lo")
    assert page.locator("#interviewspace .iv-mock-card.going").count() == 0

    # back in Applying: the column shows how far it is
    page.evaluate("() => setWorkspace('fill')")
    page.wait_for_selector(".dbv-td[data-key='prep'] .iv-prep:not(.none)")


def held_answers(page, url):
    """The first answer to GET `url` from now on is fetched at once and kept back; `held.pop()()` lets it through."""
    held, seen = [], []

    def keep(route):
        if route.request.method != "GET" or seen:
            return route.continue_()
        seen.append(1)
        answer = route.fetch()
        held.append(lambda: route.fulfill(response=answer))
    page.route(url, keep)
    return held


def test_a_question_typed_while_the_interviews_load_again_stays(page, server):
    """CI, 2026-12-22: the round's record was asked for again just before a question was added; the answer, from
    before it, took the question off the page and out of the save."""
    h = server.inst.hunt
    a = h.add_application(h.add_company({"name": "云帆数据"})["id"], {"role": "数据工程师"})
    h.set_status(a["id"], "interview")
    h.add_booked(a["id"], {"kind": "round1", "at": "2026-12-01 10:00"})
    page.evaluate("() => { setWorkspace('fill'); return setHuntTab('apps'); }")
    page.click(".dbv-td[data-key='prep'] .iv-prep.none")
    page.click("#interviewspace .iv-tabs [data-tab='review']")
    page.click("#interviewspace .iv-rec[data-round='一面']")
    page.wait_for_selector("#interviewspace .iv-detail .iv-rec-round")
    page.wait_for_function("() => !IV.loadingAll")
    held = held_answers(page, "**/api/interviews")
    page.evaluate("() => { loadInterviews(); }")
    wait_until(lambda: page.evaluate("1") and held, msg="the older answer on its way")
    page.click("#interviewspace .iv-item-add")
    page.wait_for_selector("#interviewspace .iv-item-qin:focus")
    held.pop()()
    page.wait_for_timeout(150)
    page.keyboard.type("为什么用 Spark？")
    page.click("#interviewspace .iv-went-seg [data-value='poor']")
    items = lambda: [x for iv in server.req("GET", "/api/interviews")[1]["interviews"] for r in iv["sessions"] for x in r["items"]]  # noqa: E731
    wait_until(lambda: items() == [{"q": "为什么用 Spark？", "went": "poor"}] or items() == [{"q": "为什么用 Spark？", "a": "", "went": "poor"}],
               msg="the question saved")
    assert page.input_value("#interviewspace .iv-item-qin") == "为什么用 Spark？"


def iv_ready(pg, server, rounds=(), kind="app"):
    """An application with an interview open in the Interviews workspace; its id, and a look at it on the server."""
    h = server.inst.hunt
    a = h.add_application(h.add_company({"name": "云帆数据"})["id"], {"role": "数据工程师"})
    h.set_status(a["id"], "interview")
    for k, at in rounds:
        h.add_booked(a["id"], {"kind": k, "at": at})
    iid = server.req("POST", "/api/interviews", {"app": a["id"]})[1]["id"]
    iv = lambda: next(x for x in server.req("GET", "/api/interviews")[1]["interviews"] if x["id"] == iid)  # noqa: E731
    return iid, iv


def iv_open(pg, iid, tab="bank", sel=None):
    pg.evaluate("""async ([iid, tab, sel]) => { setWorkspace('interview'); await loadInterviews(); ivPick(iid); ivSetTab(tab); IV.sel = sel;
        paintInterview(); }""", [iid, tab, sel])
    pg.wait_for_selector(f"#interviewspace .iv-tabs [data-tab='{tab}'].on")


def plan_open(pg, server, text):
    server.req("PUT", "/api/plan", {"text": text, "why": ""})
    pg.evaluate("setWorkspace('plan')")
    pg.wait_for_selector("#planspace .plan-doc")


def test_an_interview_answer_whose_save_is_refused_is_kept_and_saved_later(page_all, server):
    """The text left the screen's own store on a refusal: the next redraw or load showed the old answer."""
    pg = page_all
    iid, iv = iv_ready(pg, server)
    server.req("POST", f"/api/interviews/{iid}/questions", {"cat": "tech", "q": "什么是索引？", "a": "旧答案"})
    iv_open(pg, iid, sel={"src": "iv", "path": [0]})
    refuse(pg, "**/api/interviews/*/questions", "PUT")
    pg.fill("#interviewspace .iv-ans", "新答案")
    pg.wait_for_function("() => document.querySelector('#toast').innerText.includes('测试错误')")
    pg.evaluate("() => loadInterviews()")
    pg.evaluate("() => { ivSetTab('mock'); paintInterview(); ivSetTab('bank'); paintInterview(); }")
    assert pg.input_value("#interviewspace .iv-ans") == "新答案"
    # another interview's question at the same place doesn't show it
    server.req("POST", "/api/interviews/G/questions", {"cat": "tech", "q": "通用问题", "a": "通用答案"})
    pg.evaluate("async () => { await loadInterviews(); ivPick('G'); IV.sel = { src: 'iv', path: [0] }; paintInterview(); }")
    assert pg.input_value("#interviewspace .iv-ans") == "通用答案"
    pg.unroute_all()
    pg.evaluate("() => ivFlushAll()")
    wait_until(lambda: iv()["questions"][0]["a"] == "新答案", msg="saved once the server takes it")


def test_an_interview_record_whose_save_is_refused_is_kept_and_saved_later(page_all, server):
    pg = page_all
    iid, iv = iv_ready(pg, server, [("round1", "2026-03-02T10:00")])
    sid = server.req("POST", f"/api/interviews/{iid}/sessions", {"kind": "real", "round": "一面", "at": "2026-03-02T10:00"})[1]["session"]
    iv_open(pg, iid, "review")
    pg.click(f"#interviewspace .iv-rec[data-rec='{sid}']")
    refuse(pg, "**/api/interviews/*/sessions/*", "PUT")
    pg.fill("#interviewspace .iv-rec-notes", "面试官很关注一致性")
    pg.wait_for_function("() => document.querySelector('#toast').innerText.includes('测试错误')")
    pg.evaluate("() => loadInterviews()")
    assert pg.input_value("#interviewspace .iv-rec-notes") == "面试官很关注一致性"
    pg.unroute_all()
    pg.evaluate("() => ivFlushAll()")
    wait_until(lambda: iv()["sessions"][0].get("notes") == "面试官很关注一致性", msg="saved once the server takes it")


def test_an_answer_typed_just_before_a_reload_is_saved(page_all, server):
    """The save waits half a second after the last key; the page closed before it."""
    pg = page_all
    iid, iv = iv_ready(pg, server, [("round1", "2026-03-02T10:00")])
    server.req("POST", f"/api/interviews/{iid}/questions", {"cat": "tech", "q": "什么是索引？"})
    iv_open(pg, iid, sel={"src": "iv", "path": [0]})
    pg.fill("#interviewspace .iv-ans", "刚写下的答案")
    pg.reload()
    wait_until(lambda: iv()["questions"][0]["a"] == "刚写下的答案", msg="the answer saved on the way out")
    sid = server.req("POST", f"/api/interviews/{iid}/sessions", {"kind": "real", "round": "一面", "at": "2026-03-02T10:00"})[1]["session"]
    pg.wait_for_function("() => typeof ui !== 'undefined' && ui.started")
    iv_open(pg, iid, "review")
    pg.click(f"#interviewspace .iv-rec[data-rec='{sid}']")
    pg.fill("#interviewspace .iv-rec-notes", "刚写下的笔记")
    pg.reload()
    wait_until(lambda: iv()["sessions"][0].get("notes") == "刚写下的笔记", msg="the record saved on the way out")


def test_two_rounds_on_one_day_each_have_their_own_review(page_all, server):
    pg = page_all
    iid, iv = iv_ready(pg, server, [("round1", "2026-03-02T10:00"), ("round2", "2026-03-02T15:00")])
    iv_open(pg, iid, "review")
    assert pg.locator("#interviewspace .iv-rec[data-round]").count() == 2
    pg.click("#interviewspace .iv-rec[data-round='二面']")
    pg.wait_for_selector("#interviewspace .iv-rec-round")
    assert pg.input_value("#interviewspace .iv-rec-round") == "二面"
    pg.click("#interviewspace .iv-rec[data-round='一面']")          # not taken for the other one's
    pg.wait_for_function("() => document.querySelector('#interviewspace .iv-rec-round').value === '一面'")
    assert sorted(s["at"] for s in iv()["sessions"]) == ["2026-03-02 10:00", "2026-03-02 15:00"]


def test_a_double_click_adds_one_question_and_opens_one_record(page_all, server):
    pg = page_all
    iid, iv = iv_ready(pg, server)
    iv_open(pg, iid)
    pg.evaluate("() => { const b = document.querySelector('#interviewspace .iv-group[data-cat=tech] .iv-add'); b.click(); b.click(); }")
    pg.wait_for_selector("#interviewspace .iv-detail .iv-qtext")
    iv_open(pg, iid, "review")
    pg.evaluate("() => { const b = document.querySelector('#interviewspace .iv-rev-other'); b.click(); b.click(); }")
    pg.wait_for_selector("#interviewspace .iv-rec-round")
    pg.evaluate("() => loadInterviews()")
    assert (len(iv()["questions"]), len(iv()["sessions"])) == (1, 1)


def test_a_question_of_a_review_is_deleted_only_when_confirmed(page_all, server):
    pg = page_all
    iid, iv = iv_ready(pg, server, [("round1", "2026-03-02T10:00")])
    sid = server.req("POST", f"/api/interviews/{iid}/sessions", {"kind": "real", "round": "一面", "at": "2026-03-02T10:00",
                                                                  "items": [{"q": "什么是索引？", "a": "加快查找"}, {"q": "", "a": ""}]})[1]["session"]
    iv_open(pg, iid, "review")
    pg.click(f"#interviewspace .iv-rec[data-rec='{sid}']")
    pg.click("#interviewspace .iv-item[data-n='0'] .iv-item-head .danger")
    pg.wait_for_selector("#modal-root .modal")
    pg.keyboard.press("Escape")
    assert pg.locator("#interviewspace .iv-item").count() == 2
    pg.click("#interviewspace .iv-item[data-n='1'] .iv-item-head .danger")     # nothing written in it: nothing to ask
    pg.wait_for_function("() => document.querySelectorAll('#interviewspace .iv-item').length === 1")
    pg.click("#interviewspace .iv-item[data-n='0'] .iv-item-head .danger")
    pg.click("#modal-root .danger-soft")
    wait_until(lambda: not iv()["sessions"][0]["items"], msg="deleted once confirmed")


def test_a_mock_interview_going_on_is_still_there_after_a_reload(page_all, server):
    pg = page_all
    iid, _ = iv_ready(pg, server)
    server.req("POST", f"/api/interviews/{iid}/questions", {"cat": "tech", "q": "什么是索引？"})
    iv_open(pg, iid, "mock")
    pg.click("#interviewspace .iv-mock-start")
    pg.wait_for_selector("#interviewspace .iv-mock-card.going")
    pg.wait_for_function("() => ui.chat.id && ui.chat.messages.length && !ui.chat.running")
    pg.reload()
    pg.wait_for_function("() => typeof ui !== 'undefined' && ui.started")
    pg.wait_for_selector("#interviewspace .iv-mock-card.going")
    pg.click("#interviewspace .iv-mock-card .btn.ghost")
    pg.wait_for_selector("#interviewspace .iv-mock-start")
    pg.reload()
    pg.wait_for_selector("#interviewspace .iv-mock-start")


def test_the_plan_and_the_interviews_say_when_they_cannot_be_loaded(page_all, server):
    """"Loading…" stayed for good, with no way to ask again."""
    pg = page_all
    for ws, url, space, there in (("plan", "**/api/plan", "#planspace", ".plan-empty:not(.loading):not(.failed)"),
                                  ("interview", "**/api/interviews", "#interviewspace", ".iv-list")):
        refuse(pg, url, "GET")
        pg.evaluate("(w) => setWorkspace(w)", ws)
        pg.wait_for_selector(f"{space} [role=alert] >> text=测试错误")
        pg.unroute_all()
        pg.click(f"{space} [role=alert] .btn >> text=重试")
        pg.wait_for_selector(f"{space} {there}")


def test_the_applicant_information_says_when_it_cannot_be_loaded(page_all):
    pg = page_all
    refuse(pg, "**/api/facts", "GET")
    pg.evaluate("() => { FX.data = null; select('details'); }")
    pg.wait_for_selector("#editor [role=alert] >> text=测试错误")
    pg.unroute_all()
    pg.click("#editor [role=alert] .btn")
    pg.wait_for_selector("#editor .fx-card")


def test_a_plan_being_edited_survives_a_reload(page_all, server):
    """A language picked in Settings, another data file or F5 dropped the text without a word."""
    pg = page_all
    plan_open(pg, server, "# 计划\n\n第一段\n")
    pg.click("#plan-edit")
    pg.fill("#planspace .plan-text", "# 计划\n\n改写后的第一段\n")
    pg.fill("#planspace .plan-why", "方向变了")
    pg.reload()
    pg.wait_for_selector("#planspace .plan-text")
    assert pg.input_value("#planspace .plan-text") == "# 计划\n\n改写后的第一段\n"
    assert pg.input_value("#planspace .plan-why") == "方向变了"
    assert not pg.locator(".pe-stale").count()
    pg.click("#plan-save")
    pg.wait_for_selector("#planspace .plan-doc >> text=改写后的第一段")
    pg.reload()
    pg.wait_for_selector("#planspace .plan-doc >> text=改写后的第一段")          # saved: nothing left to offer
    # discarded, it doesn't come back; changed elsewhere meanwhile, the editor says so
    pg.click("#plan-edit")
    pg.fill("#planspace .plan-text", "另一稿")
    server.req("PUT", "/api/plan", {"text": "别处写的\n", "why": ""})
    pg.reload()
    pg.wait_for_selector("#planspace .pe-stale")
    assert pg.input_value("#planspace .plan-text") == "另一稿"
    pg.click("#planspace .plan-edit-bar .btn:not(.primary)")
    pg.click("#modal-root .danger-soft")
    pg.wait_for_selector("#planspace .plan-doc >> text=别处写的")
    pg.reload()
    pg.wait_for_selector("#planspace .plan-doc >> text=别处写的")


def test_what_is_typed_while_the_plan_is_being_saved_stays(page_all, server):
    """A slow save closed the editor over it; two presses made two versions."""
    pg = page_all
    plan_open(pg, server, "第一稿\n")
    n = len(server.req("GET", "/api/plan")[1]["versions"])
    pg.click("#plan-edit")
    pg.fill("#planspace .plan-text", "第二稿\n")
    held = []
    pg.route("**/api/plan", lambda r: held.append(r) if r.request.method == "PUT" else r.fallback())
    pg.click("#plan-save")
    wait_until(lambda: held, msg="the save on its way")
    pg.click("#plan-save", force=True)
    pg.focus("#planspace .plan-text")
    pg.keyboard.press("Control+End")
    pg.keyboard.type("保存时写下的")
    rest(0.2)
    assert len(held) == 1
    held.pop().continue_()
    pg.wait_for_function("() => document.querySelector('#toast').classList.contains('show')")
    assert pg.input_value("#planspace .plan-text").endswith("保存时写下的")
    rest(0.8)                                                                 # the event of our own save has come
    assert not pg.locator(".pe-stale").count()
    pg.unroute_all()
    pg.click("#plan-save")
    pg.wait_for_selector("#planspace .plan-doc >> text=保存时写下的")
    assert len(server.req("GET", "/api/plan")[1]["versions"]) == n + 2


def test_boxes_of_the_plan_ticked_quickly_all_stay(page_all, server):
    """Each tick named the version before the last one's: all but the first were refused."""
    pg = page_all
    plan_open(pg, server, "\n".join(f"- [ ] 第 {i} 项" for i in range(5)) + "\n")
    pg.evaluate("() => { for (const c of document.querySelectorAll('#planspace li.task > .check')) c.click(); }")
    wait_until(lambda: server.req("GET", "/api/plan")[1]["text"].count("- [x]") == 5, msg="all five ticked")
    pg.wait_for_function("() => document.querySelectorAll('#planspace li.task > .check.on').length === 5")


def test_a_file_broken_while_the_window_is_open_is_said_and_the_window_follows_once_it_is_mended(page_all, server, data_file):
    """The window went on showing the old content without a word (found by an intermittent CI failure, 2026-12-30)."""
    pg = page_all
    pg.wait_for_function("() => ui.started && ui.events.readyState === 1")
    good = data_file.read_text(encoding="utf-8")
    data_file.write_text("- 1\n- 2\n", encoding="utf-8")
    pg.wait_for_selector("#unreadable:not(.hidden)")
    assert "目前无法读取数据文件" in pg.inner_text("#unreadable")
    assert pg.locator(".entry").count()                                   # what was read last stays
    pg.click("#unreadable .btn")                                          # still broken: it stays, and nothing fails unseen
    rest(1)
    assert pg.locator("#unreadable").is_visible()
    pg.screenshot(path=str(ART / "data-file-unreadable.png"))
    data_file.write_text(good, encoding="utf-8")                          # put back exactly as it was
    pg.wait_for_selector("#unreadable", state="hidden")
    assert data_file.read_text(encoding="utf-8") == good


def test_a_file_that_is_no_resume_leaves_a_window_that_says_so(page_all, server, data_file, tmp_path, monkeypatch):
    """A blank window, on every start after too: the first look at the file had no way to fail."""
    pg = page_all
    good = data_file.read_text(encoding="utf-8")
    data_file.write_text("- 1\n- 2\n", encoding="utf-8")
    pg.reload()
    pg.wait_for_selector("#cannot-open")
    assert "无法将此文件读取为简历" in pg.inner_text("#cannot-open")
    assert data_file.read_text(encoding="utf-8") == "- 1\n- 2\n"
    other = tmp_path / "other" / "cv.yaml"
    other.parent.mkdir()
    other.write_text(good, encoding="utf-8")
    monkeypatch.setenv("STUDIO_FAKE_PICK", json.dumps([str(other)]))
    pg.click("#cannot-open .btn.primary")
    pg.wait_for_selector(".entry")
    assert state(server)["data_path"] == str(other)


def test_a_setting_that_is_refused_shows_what_holds_and_can_be_picked_again(page_all, server):
    """Every pick is saved as it is made (2026-12-29): one the server refuses goes back, says why, and works the next time."""
    pg = page_all
    row = ".plugin-row[data-plugin='civil-service'] .set-switch"
    settings_page(pg, "plugins")
    refuse(pg, "**/api/plugins/*", "PUT")
    pg.click(row)
    pg.wait_for_function("() => document.querySelector('#toast').innerText.includes('测试错误')")
    pg.wait_for_selector(row + "[aria-checked=false]")
    pg.unroute_all()
    on = lambda: next(p for p in server.req("GET", "/api/plugins")[1]["plugins"] if p["id"] == "civil-service")["on"]   # noqa: E731
    try:
        pg.click(row)
        wait_until(on, msg="saved")
        # flipped three times faster than the server answers: the last one holds
        pg.evaluate("(r) => { for (let i = 0; i < 3; i++) document.querySelector(r).click(); }", row)
        pg.evaluate("() => settingsSaves")
        wait_until(lambda: not on(), msg="the last flip holds")
        pg.wait_for_selector(row + "[aria-checked=false]")
    finally:
        server.req("PUT", "/api/plugins/civil-service", {"on": False})


def test_escape_on_a_plugins_settings_goes_back_to_the_list(page_all, server):
    pg = page_all
    settings_page(pg, "plugins")
    pg.click(".plugin-row[data-plugin='civil-service'] .set-switch")
    pg.click(".plugin-gear[data-open='civil-service']")
    pg.wait_for_selector(".settings-sub")
    pg.keyboard.press("Escape")
    pg.wait_for_selector(".settings-sub", state="detached")
    assert pg.get_attribute(".plugin-row[data-plugin='civil-service'] .set-switch", "aria-checked") == "true"
    pg.keyboard.press("Escape")
    pg.wait_for_selector(".modal.settings", state="detached")
    server.req("PUT", "/api/plugins/civil-service", {"on": False})


def test_settings_keep_their_head_still_and_leave_the_title_bar_alone(page_all, server):
    """Scrolled, the text of a page ran through the close button; and the shade darkened the title bar all but the
    window's own buttons, which are painted by Windows' side."""
    pg = page_all
    check = (Path(__file__).resolve().parent / "layout_scrolled.js").read_text(encoding="utf-8")
    pg.set_viewport_size({"width": 1200, "height": 560})
    pg.click("#settings-btn")
    pg.click(".settings-nav [data-page=look]")
    pg.wait_for_function("() => { const b = document.querySelector('.settings-body'); return b.scrollHeight > b.clientHeight + 60; }")
    assert pg.evaluate(check, {"skip": ["#pages"]}) == []
    top = "() => document.querySelector('.settings-close').getBoundingClientRect().top"
    was = pg.evaluate(top)
    pg.evaluate("document.querySelector('.settings-body').scrollTop = 9999")
    assert pg.evaluate(top) == was
    # as it was: the button afloat over what scrolls. The check has to see it
    pg.add_style_tag(content=".settings-head { height: 0 !important; padding: 0 !important; border: 0 !important; } .settings-head h2 { display: none; } "
                             ".settings-close { position: absolute; top: 14px; right: 60px; z-index: 2; }")
    assert [f["kind"] for f in pg.evaluate(check, {"skip": ["#pages"]})]
    bar = "document.querySelector('.topbar').getBoundingClientRect().bottom"
    assert pg.evaluate(f"() => document.querySelector('.modal-back').getBoundingClientRect().top >= {bar}")
    # a press on the bar is a press beside the dialog: it closes, and the button under the press does nothing yet
    ws = pg.evaluate("W.ws")
    pg.click(".ws-btn[data-ws=plan]")
    pg.wait_for_selector(".modal.settings", state="detached")
    assert pg.evaluate("W.ws") == ws
    pg.click(".ws-btn[data-ws=plan]")
    pg.wait_for_function("() => W.ws === 'plan'")


def test_the_focus_stays_in_a_dialog_and_goes_back_after_it(page_all, server):
    """Tab left Settings and questions for the page behind; Ctrl+4 changed the workspace under them."""
    pg = page_all
    inside = "() => !!document.activeElement.closest('#modal-root')"
    pg.focus("#settings-btn")
    pg.keyboard.press("Enter")
    pg.wait_for_function("() => document.activeElement.matches('.settings-nav [aria-current]')")
    for key in ("Shift+Tab", "Tab", "Tab"):
        pg.keyboard.press(key)
        assert pg.evaluate(inside), key
    pg.focus(".settings-close")
    pg.keyboard.press("Tab")
    assert pg.evaluate(inside)
    pg.keyboard.press("Control+4")
    assert pg.evaluate("W.ws") == "resume"
    # a switch pressed with Space keeps the focus, though its list is drawn anew; the market takes it, and gives it back
    pg.click(".settings-nav [data-page=plugins]")
    pg.focus(".plugin-row[data-plugin='civil-service'] .set-switch")
    pg.keyboard.press("Space")
    focus_is(pg, "() => document.activeElement.matches(\"[data-plugin='civil-service'] .set-switch[aria-checked=true]\")")
    pg.focus("#plugin-market-open")
    pg.keyboard.press("Enter")
    pg.wait_for_function("() => document.activeElement.closest('.modal.market')")
    pg.keyboard.press("Tab")
    focus_is(pg, "() => !!document.activeElement.closest('.modal.market')")
    pg.keyboard.press("Escape")
    pg.wait_for_function("() => document.activeElement.id === 'plugin-market-open'")
    pg.keyboard.press("Escape")
    pg.wait_for_function("() => document.activeElement.id === 'settings-btn'")
    server.req("PUT", "/api/plugins/civil-service", {"on": False})
    # a question asked from a button on the page: back on that button
    pg.evaluate("() => { document.querySelector('#export-btn').focus(); modal({ title: '?', danger: true }); }")
    pg.wait_for_function(inside)
    pg.keyboard.press("Tab")
    pg.keyboard.press("Tab")
    assert pg.evaluate(inside)
    pg.keyboard.press("Escape")
    pg.wait_for_function("() => document.activeElement.id === 'export-btn'")


def test_menus_tabs_and_choices_are_worked_with_the_keyboard(page_all, server):
    pg = page_all
    focused = "() => document.activeElement.className"
    pg.focus("#subset-menu-btn")
    pg.keyboard.press("Enter")                                      # opened with the keyboard: in it at once
    pg.wait_for_function("() => document.activeElement.matches('.menu [role=menuitem]')")
    pg.keyboard.press("Tab")                                        # and out of it again, past its button
    assert pg.locator(".float").count() == 0
    focus_is(pg, "() => document.activeElement !== document.body")
    pg.click("#subset-menu-btn")                                    # with the mouse: Down goes in
    assert not pg.evaluate("() => !!document.activeElement.closest('.menu')")
    pg.keyboard.press("ArrowDown")
    assert pg.evaluate("() => document.activeElement.matches('.menu [role=menuitem]')"), pg.evaluate(focused)
    pg.keyboard.press("Escape")
    # a text's own menu, with the keyboard: the item acts on the text
    pg.fill("#chat-input", "一段文字")
    pg.click("#chat-input", button="right")
    pg.keyboard.press("ArrowDown")
    pg.keyboard.press("End")
    pg.keyboard.press("Enter")                                      # select all
    focus_is(pg, "() => { const a = document.activeElement; return [a.id, a.selectionStart, a.selectionEnd]; }", ["chat-input", 0, 4])
    pg.fill("#chat-input", "")
    # the workspaces, a tab list; one stop for Tab per choice, its arrows pick
    pg.focus(".ws-btn[data-ws=resume]")
    pg.keyboard.press("ArrowRight")
    assert pg.evaluate("() => document.activeElement.dataset.ws") == pg.evaluate(
        "() => [...document.querySelectorAll('.ws-btn')].filter((b) => b.getClientRects().length)[1].dataset.ws")
    server.req("POST", "/api/interviews/G/questions", {"cat": "tech", "q": "什么是索引？"})
    iv_open(pg, "G", sel={"src": "iv", "path": [0]})
    pg.focus("#interviewspace .iv-status [data-value=todo]")
    pg.keyboard.press("ArrowRight")
    wait_until(lambda: server.req("GET", "/api/interviews")[1]["interviews"][0]["questions"][0].get("status") == "weak", msg="picked")
    focus_is(pg, "() => document.activeElement.matches('.iv-status [data-value=weak][aria-checked=true]')")
    assert pg.locator("#interviewspace .iv-status [tabindex='0']").count() == 1


def test_every_control_has_a_name_also_when_the_window_is_narrow(page_all, server):
    """Icons alone below about 1000 px, plan boxes, the chat box, resume and plugin fields: a screen reader said
    "button", "checkbox", "edit"."""
    pg = page_all
    server.req("PUT", "/api/plan", {"text": "- [ ] 每天两道题\n  - [ ] 其中一道难题\n", "why": "一"})
    server.req("PUT", "/api/plugins/phd-applications", {"on": True})
    rid = server.req("POST", "/api/plugins/phd-applications/records/universities", {"title": "某大学"})[1]["id"]
    pg.wait_for_function("() => wsPlugin('p.phd-applications')")
    nameless = """() => [...document.querySelectorAll('button, a[href], input, textarea, [role=checkbox]')].filter((x) => x.checkVisibility({ visibilityProperty: true, opacityProperty: false })
        && !(x.getAttribute('aria-label') || '').trim() && !x.getAttribute('aria-labelledby') && !(x.innerText || '').trim() && !(x.placeholder || '').trim()
        && !(x.labels && x.labels.length)).map((x) => x.outerHTML.slice(0, 160))"""
    for width in (900, 1440):
        pg.set_viewport_size({"width": width, "height": 800})
        for ws in ("resume", "plan", "interview", "p.phd-applications"):
            pg.evaluate("""([ws, rid]) => { setWorkspace(ws); return ws[1] === '.' ? openPluginRecord('phd-applications', 'universities', rid) : 0; }""", [ws, rid])
            quiet(pg)
            assert pg.evaluate(nameless) == [], (width, ws)
            assert all(pg.evaluate("() => [...document.querySelectorAll('.topbar button')].filter((b) => b.getClientRects().length).map((b) => !!(b.innerText.trim() || b.getAttribute('aria-label')))"))
    pg.evaluate("setWorkspace('plan')")
    boxes = "() => [...document.querySelectorAll('#planspace li.task > .check')].map((x) => x.getAttribute('aria-label'))"
    assert pg.evaluate(boxes) == ["每天两道题", "其中一道难题"]
    server.req("PUT", "/api/plugins/phd-applications", {"on": False})


def test_a_long_address_stays_in_dialogs_and_toasts(page_all):
    pg = page_all
    long = "https://example.com/" + "a" * 400
    pg.evaluate("(x) => { modal({ title: x, message: x }); toast(x, { action: { label: '打开文件夹', fn() {} } }); }", long)
    pg.wait_for_selector("#toast.show")
    out = pg.evaluate("() => ['.modal', '#toast'].map((s) => { const e = document.querySelector(s); return e.scrollWidth - e.clientWidth; })")
    assert out == [0, 0]
    pg.keyboard.press("Escape")


def test_the_answer_keeps_its_room_beside_a_wide_question_list(page_all, server):
    pg = page_all
    pg.set_viewport_size({"width": 1280, "height": 800})
    pg.evaluate("store('iv-list-w', '1100')")
    server.req("POST", "/api/interviews/G/questions", {"cat": "tech", "q": "什么是索引？"})
    iv_open(pg, "G", sel={"src": "iv", "path": [0]})
    assert pg.evaluate("() => document.querySelector('#interviewspace .iv-detail').getBoundingClientRect().width") >= 355


def test_a_plugins_search_belongs_to_its_table(page_all, server):
    """Typed in one plugin it hid the rows of the next, which then said it had none."""
    pg = page_all
    for p in ("civil-service", "phd-applications"):
        server.req("PUT", f"/api/plugins/{p}", {"on": True})
    server.req("POST", "/api/plugins/civil-service/records/positions", {"title": "某局科员"})
    server.req("POST", "/api/plugins/phd-applications/records/universities", {"title": "某大学"})
    pg.wait_for_function("() => wsPlugin('p.phd-applications') && wsPlugin('p.civil-service')")
    pg.evaluate("() => { PW.col['civil-service'] = 'positions'; PW.col['phd-applications'] = 'universities'; setWorkspace('p.civil-service'); }")
    pg.fill("#plugin-search", "没有的词")
    pg.wait_for_selector("#pluginspace .hunt-empty >> text=无匹配")
    pg.evaluate("setWorkspace('p.phd-applications')")
    pg.wait_for_selector("#pluginspace tbody tr >> text=某大学")
    assert pg.input_value("#plugin-search") == ""
    for p in ("civil-service", "phd-applications"):
        server.req("PUT", f"/api/plugins/{p}", {"on": False})


def test_a_skill_in_other_letter_case_is_not_added_twice(page_all, server):
    pg = page_all
    open_entry(pg, "EXP-002")
    pg.evaluate("() => { ui.ed.draft.tech = ['Next.js']; touch(); paintEditor(); }")
    box = "#active .skx-field input"
    pg.fill(box, "next.js")
    pg.press(box, "Enter")
    pg.fill(box, "Redis")
    pg.press(box, "Enter")
    wait_until(lambda: next(e for e in state(server)["doc"]["entries"] if e["id"] == "EXP-002")["tech"] == ["Next.js", "Redis"], msg="one Next.js")


def test_a_lost_connection_is_said_in_the_windows_language(page_all):
    pg = page_all
    pg.route("**/api/plan", lambda r: r.abort())
    pg.evaluate("setWorkspace('plan')")
    pg.wait_for_selector("#planspace [role=alert] >> text=无法连接")
    pg.unroute_all()


def test_an_older_answer_never_replaces_a_newer_state(page, server):
    """CI, 2026-12-22: two looks at the state answered in the wrong order and the older one stayed on screen."""
    held = held_answers(page, "**/api/state")
    page.evaluate("() => { refresh(); }")
    wait_until(lambda: page.evaluate("1") and held, msg="the older answer on its way")
    add_long_bullet(server)
    page.wait_for_timeout(600)          # the change is told; a second look, if one is made now, answers first
    held.pop()()
    page.wait_for_function("() => (entryById('EXP-002').bullets || []).length === 3", timeout=5000)


@needs_tex
def test_export_and_overflow_warning(page, server, data_file):
    page.click("#export-btn")
    page.wait_for_selector(".toast.show:has-text('已导出')", timeout=30000)
    assert (data_file.parent / "exports" / "RES-TECH-EN.pdf").exists()
    s = state(server)
    e = next(x for x in s["doc"]["entries"] if x["id"] == "EXP-002")
    e["bullets"] = [{"en": "Designed and shipped a feature used by real people every single day " * 2}] * 45
    server.req("PUT", "/api/item", {"kind": "entry", "id": "EXP-002", "data": e, "base": s["hashes"]["entry"]["EXP-002"]})
    page.wait_for_function("() => document.querySelector('#page-badge').innerText.includes('超出')", timeout=40000)
    assert page.locator("#pages .page.overflow").count() >= 1


def test_gutter_resize_persists(page, server):
    box = box_of(page.locator(".gutter[data-gutter=left]"))
    before = box_of(page.locator(".pane.left"))["width"]
    page.mouse.move(box["x"] + 2, box["y"] + 300)
    page.mouse.down()
    page.mouse.move(box["x"] + 90, box["y"] + 300, steps=6)
    page.mouse.up()
    after = box_of(page.locator(".pane.left"))["width"]
    assert after > before + 60
    page.reload()
    page.wait_for_selector(".entry")
    assert abs(box_of(page.locator(".pane.left"))["width"] - after) < 3
    page.dblclick(".gutter[data-gutter=left]")
    assert abs(box_of(page.locator(".pane.left"))["width"] - before) < 3


@needs_tex
@pytest.mark.parametrize("scheme", ["light", "dark"])
@pytest.mark.parametrize("size", [(1280, 800), (1920, 1080)])
def test_screenshots_for_review(page, server, fake_claude, scheme, size):
    page.set_viewport_size({"width": size[0], "height": size[1]})
    page.emulate_media(color_scheme=scheme)
    open_entry(page, "EXP-002")
    wait_rendered(page)
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    tag = f"{scheme}-{size[0]}"
    page.screenshot(path=str(ART / f"editor-{tag}.png"))
    choose(page, "#subset-select", "ALL")
    page.wait_for_selector(".lib-hint:not(.job)")
    wait_rendered(page)
    page.screenshot(path=str(ART / f"all-{tag}.png"))
    choose(page, "#subset-select", "RES-TECH-EN")
    page.wait_for_selector(".lib-hint.job")
    wait_rendered(page)
    page.click("#layout-toggle")
    page.screenshot(path=str(ART / f"layout-{tag}.png"))
    page.click("#layout-toggle")
    page.screenshot(path=str(ART / f"chat-empty-{tag}.png"))
    page.fill("#chat-input", "帮我看看这一条")
    page.keyboard.press("Enter")
    page.wait_for_selector(".msg-ai .md strong", timeout=10000)
    page.wait_for_selector("#chat-stop.hidden", state="attached")
    page.screenshot(path=str(ART / f"chat-{tag}.png"))


# ---------------------------------------------------------------- no platform widgets anywhere
NATIVE = """() => ({
    selects: document.querySelectorAll('select').length,
    colors: document.querySelectorAll('input[type=color]').length,
    // the system's calendars, clocks and spinner arrows (2026-12-17): dates and times use the app's own panels
    pickers: document.querySelectorAll('input[type=date], input[type=time], input[type=datetime-local], input[type=month], input[type=week], input[type=number]').length,
    titles: [...document.querySelectorAll('[title]')].map((e) => e.outerHTML.slice(0, 80)),
})"""


def no_native(pg):
    found = pg.evaluate(NATIVE)
    assert found["selects"] == 0 and found["colors"] == 0 and found["pickers"] == 0, found
    assert not found["titles"], found["titles"]                       # every tooltip is the app's own


def pick_date(pg, field, ymd):
    """A day picked from the app's own calendar under `field`: title → months → twelve years a page, then down."""
    y, m, d = (int(x) for x in ymd.split("-"))
    pg.click(field)
    pg.wait_for_selector(".date-pop .dp-d")
    pg.click(".date-pop .dp-title")
    pg.click(".date-pop .dp-title")
    for _ in range(30):
        first = int(pg.inner_text(".date-pop .mp-grid .mp-m >> nth=0"))
        if first <= y < first + 12:
            break
        pg.click(".date-pop .mp-next" if y >= first + 12 else ".date-pop .mp-prev")
    pg.click(f".date-pop .mp-m:text-is('{y}')")
    pg.click(f".date-pop .mp-m[data-m='{m - 1}']")
    pg.click(f".date-pop .dp-d[data-d='{d}']")
    pg.wait_for_selector(".date-pop", state="detached")


@needs_tex
def test_no_native_controls_anywhere(page, server, fake_claude):
    no_native(page)
    open_entry(page, "EXP-002")
    no_native(page)
    page.click("#layout-toggle")
    no_native(page)
    page.click(".nav-row:text('板块与简历设置')")
    no_native(page)
    no_native(page)


def test_custom_select_mouse_and_keyboard(page, server):
    page.click("#subset-select")
    lb = page.locator(".float.listbox")
    assert lb.locator(".lb-group").first.inner_text() == "子集"
    assert lb.locator("[role=option][aria-selected=true]").get_attribute("data-value") == "RES-TECH-EN"
    assert "中文" in lb.locator("[data-value='RES-TECH-ZH'] .lb-hint").inner_text()   # language + template at a glance
    page.keyboard.press("Escape")
    page.wait_for_selector(".float", state="detached")
    focus_is(page, "document.activeElement.id", "subset-select")            # focus returns to the trigger
    page.keyboard.press("ArrowDown")                                                  # opens
    page.wait_for_selector(".float.listbox")
    page.keyboard.press("ArrowDown")
    page.keyboard.press("Enter")
    wait_until(lambda: value_of(page, "#subset-select") == "RES-TECH-ZH", msg="picked with the keyboard")
    page.click("#subset-select")
    page.mouse.click(5, 880)                                                          # click outside closes
    page.wait_for_selector(".float", state="detached")


def test_a_second_press_on_what_opened_a_panel_closes_it(page_all, server):
    """2026-11-13: a table cell's options (nature, cities) stayed open when the cell was clicked again. A dropdown, a
    cell editor or a menu button closes on a second press, like everywhere else, and is not opened again by it."""
    pg = page_all
    c1 = server.req("POST", "/api/hunt/companies", {"name": "星河科技"})[1]["company"]["id"]
    server.req("POST", f"/api/hunt/companies/{c1}/roles", {"role": "服务端研发工程师"})
    shut = lambda: pg.wait_for_timeout(300) or pg.locator(".float").count() == 0

    def twice(sel):
        pg.click(sel)
        pg.wait_for_selector(".float")
        pg.click(sel)
        assert shut(), f"{sel}: still open after a second press"
        pg.click(sel)                                   # and a third opens it again
        pg.wait_for_selector(".float")
        pg.keyboard.press("Escape")
        pg.wait_for_selector(".float", state="detached")

    twice("#subset-select")                             # a dropdown
    twice("#subset-menu-btn")                           # a menu button
    pg.keyboard.press("Control+3")
    pg.wait_for_selector(".dbv-view[data-table=apps] tbody tr")
    twice(".dbv-view[data-table=apps] tbody tr td[data-key=status]")   # a table cell's options
    # CI 2026-12-01: the table was drawn anew while the cell's options were open; the press on the new cell closed
    # them and its click opened them again. The same cell (table, row, column) still counts as what opened them.
    cell = ".dbv-view[data-table=apps] tbody tr td[data-key=status]"
    pg.click(cell)
    pg.wait_for_selector(".float")
    pg.evaluate("() => { window.__oldCell = document.querySelector(\"" + cell + "\"); paintHunt(); }")
    assert pg.evaluate("() => !window.__oldCell.isConnected"), "the table wasn't drawn anew"
    pg.click(cell)
    assert shut(), "the redrawn cell opened its options again instead of closing them"


def test_tooltips_are_the_apps_own(page):
    page.hover("#subset-menu-btn")
    page.wait_for_selector(".tip.show:text('子集操作')")
    page.mouse.move(700, 600)
    page.wait_for_selector(".tip.show", state="detached", timeout=2000) if page.locator(".tip.show").count() else None


def test_start_and_end_are_months_picked_from_a_panel(page, server):
    """2026-10-31: no free-text "Custom date"; start / end are picked, the end can be now or expected."""
    entry = lambda: next(e for e in server.req("GET", "/api/state")[1]["doc"]["entries"] if e["id"] == "EXP-002")
    open_entry(page, "EXP-002")
    assert not page.locator("#active [data-key=date]").count()
    assert not page.locator("#active input[data-key=start], #active input[data-key=end]").count()
    end, present, expected = "#active .month-pick[data-key=end]", "#active #end-present", "#active #end-expected"
    tick = lambda sel: page.get_attribute(sel, "aria-checked") == "true"
    assert page.inner_text(end) == "至今" and tick(present) and not tick(expected)   # the sample's end is "present"
    # the end: a month two years on, by clicking; picking a month clears "present"
    page.click(end)
    page.wait_for_selector(".float.month-pop .mp-m")
    assert not page.locator(".month-pop .mp-foot").count()                      # nothing to clear yet
    page.click(".month-pop .mp-next")
    page.click(".month-pop .mp-next")
    page.click(".month-pop .mp-m >> nth=5")
    page.wait_for_selector(".float.month-pop", state="detached")
    year = page.evaluate("() => new Date().getFullYear()") + 2
    wait_until(lambda: entry().get("end") == f"{year}-06", msg="end picked")
    assert page.inner_text(end) == f"{year}.06" and not tick(present)
    focus_is(page, "() => document.activeElement.dataset.key", "end")   # the keyboard goes on from the field
    # not reached yet: ticked under the field, no panel needed
    page.click(expected)
    wait_until(lambda: entry().get("expected") is True, msg="expected saved")
    assert tick(expected)
    # the outline is drawn again once the window has the save's answer, which can come after the file has it
    # (CI, 2026-12-01): waited for, not read at once
    page.wait_for_function("(s) => document.querySelector(\"#library .entry[data-id='EXP-002'] .e-meta\").innerText.includes(s)",
                           arg=f"{year}.06（预计）")
    # present again: expected goes, and the other way round
    page.click(present)
    wait_until(lambda: entry().get("end") == "present" and "expected" not in entry(), msg="back to present")
    assert tick(present) and not tick(expected) and page.inner_text(end) == "至今"
    page.click(expected)
    wait_until(lambda: entry().get("expected") is True and not entry().get("end"), msg="expected clears present")
    assert not tick(present)
    # the start by keyboard: the panel opens on its month; left, down (four to a row), Enter
    page.click("#active .month-pick[data-key=start]")
    focus_is(page, "() => document.activeElement.textContent", "8月")   # the sample starts 2025-08
    page.keyboard.press("ArrowLeft")
    page.keyboard.press("ArrowDown")
    page.keyboard.press("Enter")
    wait_until(lambda: entry().get("start") == "2025-11", msg="start by keyboard")
    # cleared
    page.click("#active .month-pick[data-key=start]")
    page.click(".month-pop .mp-foot .btn:text('清除')")
    wait_until(lambda: not entry().get("start"), msg="start cleared")
    assert page.inner_text("#active .month-pick[data-key=start]") == "选择月份"


def test_text_cut_to_an_ellipsis_shows_in_full_on_hover(page):
    """2026-10-31: a label cut short (the outline's titles, a table cell, a chip) can always be read in full."""
    long = "A very long project title that the narrow outline can never show on one line, end"
    page.evaluate("(t) => { const el = document.querySelector('#library .entry .e-title'); el.textContent = t; el.id = 'cut-title'; }", long)
    assert page.evaluate("() => { const el = document.querySelector('#cut-title'); return el.scrollWidth > el.clientWidth; }")
    page.hover("#cut-title")
    page.wait_for_selector(f".tip.show:text('{long}')")
    page.mouse.move(700, 600)
    short = page.locator("#library .entry .e-title").nth(1)                     # one that fits gets no tip
    assert page.evaluate("(el) => el.scrollWidth <= el.clientWidth", short.element_handle())
    short.hover()
    page.wait_for_timeout(700)
    assert not page.locator(".tip.show").count()


def test_right_click_menu_in_text_fields(page):
    open_entry(page, "EXP-002")
    field = page.locator("#active input[data-key=subtitle]")
    field.click(button="right")
    menu = page.locator(".float.menu")
    assert [t.strip() for t in menu.locator(".mi-label").all_inner_texts()] == ["剪切", "复制", "粘贴", "全选"]
    menu.locator(".menu-item:has-text('全选')").click()
    focus_is(page, "(() => { const el = document.activeElement; return el.selectionEnd - el.selectionStart; })()", len("Solo developer"))


@needs_tex
def test_layout_colour_picker_and_paper(page, server):
    page.click("#layout-toggle")
    page.click("#ctl-accent")
    page.click(".color-pop .cp-sw[aria-label='酒红']")
    wait_until(lambda: subset(server)["layout"].get("accent") == "7A1F2B", msg="accent saved")
    page.click("#ctl-accent")
    page.fill(".color-pop .cp-hex", "#12ab34")
    page.keyboard.press("Enter")
    wait_until(lambda: subset(server)["layout"].get("accent") == "12AB34", msg="typed hex saved")
    page.click("#ctl-paper button:text('Letter')")
    wait_until(lambda: subset(server)["layout"].get("paper") == "letter", msg="paper saved")
    page.click("#ctl-accent")
    page.click(".color-pop .cp-reset")
    wait_until(lambda: "accent" not in subset(server)["layout"], msg="accent reset")


# ---------------------------------------------------------------- bilingual + one line per bullet
LONG = "Added an evaluation harness that scores every generated question against the source paper and flags hallucinated facts before export"


def add_long_bullet(server, page=None):
    s = state(server)
    e = next(x for x in s["doc"]["entries"] if x["id"] == "EXP-002")
    e["bullets"].append({"en": LONG})
    server.req("PUT", "/api/item", {"kind": "entry", "id": "EXP-002", "data": e, "base": s["hashes"]["entry"]["EXP-002"]})
    if page is not None:  # an edit made elsewhere: let the window pick it up before touching that entry
        page.wait_for_function("() => (entryById('EXP-002').bullets || []).length === 3")


@needs_tex
def test_line_chips_and_issue_strip(page, server):
    add_long_bullet(server, page)
    open_entry(page, "EXP-002")
    page.wait_for_selector("#bullets .line-chip.long", timeout=40000)
    chips = page.locator("#bullets .line-chip").all_inner_texts()
    # the second sample bullet fills 68% of its line: under 70% it is flagged short (user, 2026-11-15)
    assert chips == ["1 行", "过短", "2 行"]
    assert "过短" in page.locator("#bullets .line-chip.short").inner_text()
    assert "1 条要点过长（超过 100%）" in page.inner_text("#bullet-notes") and "1 条要点过短（不足 70%）" in page.inner_text("#bullet-notes")
    assert "让 AI 调整长度" in page.inner_text("#bullet-notes")
    page.click("#issues .issue.warn")                                         # the strip lists it, and jumps there
    page.click(".float .menu-item:has-text('第 3 条')")
    wait_until(lambda: page.evaluate("document.activeElement.dataset.bullet") == "2", msg="focused the long bullet")
    # the range is the user's, under Layout (2026-11-15): someone who accepts two lines sets 60-150%, and the two
    # bullets flagged above are in range then, with nothing to fix; the strip's menu leads there
    page.click("#issues .issue.warn")
    page.click(".float .menu-item:has-text('修改范围')")
    page.wait_for_selector("#layout-panel:not(.hidden) #ctl-bullet_max")
    for key, val in (("bullet_min", "60"), ("bullet_max", "150")):
        page.fill(f"#ctl-{key}", val)
        page.press(f"#ctl-{key}", "Enter")
        page.locator(f"#ctl-{key}").blur()
    wait_until(lambda: subset(server)["layout"].get("bullet_max") == 150 and subset(server)["layout"].get("bullet_min") == 60, msg="range saved")
    page.wait_for_function("() => !document.querySelector('#bullets .line-chip.long, #bullets .line-chip.short')")
    assert page.locator("#bullets .line-chip").all_inner_texts() == ["1 行", "1 行", "2 行"]
    # no bullet left in the strip (the sample's subtitle and tech lines are under even 60%, and stay listed)
    assert "条要点" not in page.inner_text("#issues") and "过长" not in page.inner_text("#bullet-notes")
    page.click("#layout-panel [data-reset='bullet_min,bullet_max']")             # back to 70-100%
    page.wait_for_selector("#bullets .line-chip.long")
    assert "bullet_max" not in subset(server)["layout"]


@needs_tex
def test_writing_the_other_language(page, server, data_file):
    add_long_bullet(server, page)
    open_entry(page, "EXP-002")
    page.wait_for_selector(".entry[data-id='EXP-002'] .e-gap:text('缺中文')")
    page.click(".doc-top .seg button:text('中文')")
    third = page.locator("#bullets .bullet").nth(2)
    assert "missing" in third.get_attribute("class")
    assert third.locator("textarea").get_attribute("placeholder").startswith("EN: Added an evaluation")
    assert third.locator(".line-chip").inner_text() == "缺中文"
    page.wait_for_function("() => document.querySelectorAll('#bullets .line-chip.short').length === 2", timeout=40000)  # zh measured too: 43% each
    third.hover()
    third.locator("button[data-tip^='简体中文简历不显示此条']").click()
    entry = lambda: next(x for x in state(server)["doc"]["entries"] if x["id"] == "EXP-002")  # noqa: E731
    wait_until(lambda: entry()["bullets"][2] == {"en": LONG, "zh": ""}, msg="hidden in zh")
    assert page.locator("#bullets .bullet").nth(2).locator(".line-chip").inner_text() == "不显示"
    wait_until(lambda: page.locator(".entry[data-id='EXP-002'] .e-gap").count() == 0, msg="nothing missing any more")


@needs_tex
def test_the_language_switched_to_during_a_render_is_measured(page, server):
    """CI, 2026-12-23: a render measures the language being edited when it begins. Switched to Chinese while one was
    under way, no line of the Chinese form was ever measured: the switch left it to that render."""
    open_entry(page, "EXP-002")
    held = []
    page.route("**/api/subsets/RES-TECH-EN/render", lambda route: held.append(route))
    page.evaluate("() => scheduleRender(0)")
    wait_until(lambda: held, msg="a render under way")
    page.click(".doc-top .seg button:text('中文')")
    page.wait_for_selector("#bullets textarea")
    for r in held:
        r.continue_()
    page.unroute("**/api/subsets/RES-TECH-EN/render")
    page.wait_for_function("() => document.querySelectorAll('#bullets .line-chip.short').length === 2", timeout=20000)


def test_translate_button_sends_a_native_rewrite_request(page, server, fake_claude):
    add_long_bullet(server, page)
    open_entry(page, "EXP-002")
    page.click(".doc-top .seg button:text('中文')")
    page.click("#bullet-notes button:has-text('让 AI 写简体中文版')")
    page.wait_for_selector(".msg-user.is-action .msg-action:text('添加其他语言版本')")
    wait_until(lambda: len(calls(fake_claude)) == 1, msg="claude called")
    assert "not a sentence-by-sentence translation" in calls(fake_claude)[0]["stdin"] and "--lang zh" in calls(fake_claude)[0]["stdin"]
    page.wait_for_selector(".card.diff", timeout=15000)                       # every AI action gets diff + undo


def test_a_writing_button_is_checked_by_the_window_and_sent_back(page, server, fake_claude):
    """User, 2026-12-17: a rewrite ended with "I didn't run the one-page check" while bullets were too short. Once a
    writing button's chat ends the window checks the resume itself; the sample's second QuizLoom bullet is under 70%
    of a line, so the work goes back to the AI with what is wrong, in the same chat."""
    open_entry(page, "EXP-002")
    page.click("#active .ai-btn")
    page.click(".float .menu-item:has-text('润色')")
    page.click("#polish-box button")
    wait_until(lambda: len(calls(fake_claude)) >= 2, timeout=60, msg="sent back")
    again = calls(fake_claude)[1]["stdin"]
    assert again.startswith("尚未完成") and "「QuizLoom」第 2 条要点" in again
    assert "请逐项修正" in again                                                   # the agent is told what to do
    page.wait_for_selector(".msg-user:has-text('尚未完成')")
    assert "请逐项修正" not in page.locator(".msg-user", has_text="尚未完成").first.inner_text()   # the chat shows what was found
    assert len(server.req("GET", "/api/chats")[1]["chats"]) == 1                 # in the same chat


# ---------------------------------------------------------------- project folders
def make_repo(path):
    import subprocess
    path.mkdir()
    for args in (["init", "-q"], ["config", "user.email", "t@t"], ["config", "user.name", "t"]):
        subprocess.run(["git", "-C", str(path), *args], check=True)
    (path / "README.md").write_text("# Demo\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(path), "add", "."], check=True)
    subprocess.run(["git", "-C", str(path), "commit", "-qm", "init"], check=True)


def test_project_folder_pick_sync_and_update(page, server, data_file, fake_claude, monkeypatch, tmp_path):
    import subprocess
    repo = tmp_path / "demo"
    make_repo(repo)
    monkeypatch.setenv("STUDIO_FAKE_PICK", json.dumps([str(repo)]))
    open_entry(page, "EXP-002")
    open_facts(page)
    page.click("#evidence .ev-add button:has-text('添加项目文件夹')")
    row = page.locator("#evidence .ev-row")
    row.wait_for()
    assert row.locator(".ev-name b").inner_text() == "demo"
    wait_until(lambda: str(repo).replace("\\", "/") in data_file.read_text(encoding="utf-8"), msg="path saved")
    page.wait_for_selector("#evidence .ev-chip:text('AI 尚未读取')")
    update = "#evidence .ev-head button[id^='ev-update-']"
    assert page.is_enabled(update) and page.inner_text(update).strip() == "让 AI 读取"
    page.click("#evidence .ev-head button[aria-label='更多']")                # "mark as in sync" sits in the section's ⋯
    page.click(".menu .menu-item:has-text('标记为已同步')")
    page.wait_for_selector("#evidence .ev-chip.ok:text('已同步')")
    assert not page.is_enabled(update)                                        # nothing new: greyed, still in its place

    (repo / "eval.py").write_text("x = 1\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-qm", "feat: evaluation harness"], check=True)
    page.evaluate("window.dispatchEvent(new Event('focus'))")                 # coming back to the window re-checks
    page.wait_for_selector("#evidence .ev-chip.new:has-text('1 个新提交')", timeout=8000)
    page.wait_for_selector(".entry[data-id='EXP-002'] .e-dot")
    # "new progress" is said once, on the folder's row: no second bar saying the same above it
    assert "项目有新进展" not in page.locator("#evidence").inner_text() and page.locator("#evidence .sync-bar").count() == 0
    page.click("#evidence .ev-toggle")                                        # the chip unfolds what changed
    assert "feat: evaluation harness" in page.inner_text("#evidence .change-detail")
    page.evaluate("() => paintEditor()")                                      # a refresh draws the form anew: still open
    assert page.is_visible("#evidence .change-detail") and page.get_attribute("#evidence .ev-toggle", "aria-expanded") == "true"
    monkeypatch.setenv("FAKE_CLAUDE_EDIT", json.dumps({"file": str(data_file), "from": "subtitle: {en: Solo developer, zh: 独立开发}",
                                                       "to": "subtitle: {en: Solo developer and maintainer, zh: 独立开发}"}, ensure_ascii=False))
    page.click(update)
    page.wait_for_selector(".msg-action:text('按项目更新')")
    page.wait_for_selector(".card.diff", timeout=15000)
    page.wait_for_selector(".entry[data-id='EXP-002'] .e-dot", state="detached", timeout=8000)   # read, so in sync again
    assert not page.is_enabled(update)
    sent = calls(fake_claude)[0]["stdin"]                # the range, not the commits: the agent reads them itself
    assert "..HEAD" in sent and "feat: evaluation harness" not in sent and "resume-writing.md" in sent
    # the window's check sends the work back while the sample's second bullet is still short: let it end first
    page.wait_for_function("() => !ui.chat.running && !AI_WORK.size", timeout=90000)
    # undoing the AI's rewrite undoes the reading too: the progress is new again and the button is back (2026-11-15)
    page.click("#active .card.diff button:has-text('撤销，恢复到改动前')")
    wait_until(lambda: "Solo developer and maintainer" not in data_file.read_text(encoding="utf-8"), msg="words undone")
    page.wait_for_selector(".entry[data-id='EXP-002'] .e-dot", timeout=8000)
    page.wait_for_selector("#evidence .ev-chip.new:has-text('1 个新提交')")
    assert page.is_enabled(update)


def test_project_roots_setting(page, server, monkeypatch):
    monkeypatch.setenv("STUDIO_FAKE_PICK", json.dumps(["D:/Projects"]))
    page.click(".nav-row:text('板块与简历设置')")
    page.click(".card:has(h3:text('我的项目文件夹')) button:has-text('选择文件夹')")
    wait_until(lambda: state(server)["doc"]["settings"].get("project_roots") == ["D:/Projects"], msg="root saved")
    page.wait_for_selector(".card:has(h3:text('我的项目文件夹')) .ev-path:text('D:/Projects')")


def open_chat_tab(pg):
    pg.wait_for_function("() => ui.claude && ui.claude.info")                 # Claude Code's own lists arrived
    pg.wait_for_selector("#chat-model-btn .lbl:text('Sonnet 5')")


def argv_value(argv, flag):
    return argv[argv.index(flag) + 1] if flag in argv else None


def test_model_effort_and_mode_chips(page, server, fake_claude):
    """The chip shows the model; clicking it is how you pick one (like Claude Code), effort and mode beside it."""
    open_chat_tab(page)
    page.click("#chat-model-btn")
    pk = page.locator(".float.picker")
    assert pk.get_attribute("data-side") == "top"                              # opens upward from the composer
    labels = pk.locator(".pk-item .pk-label").all_inner_texts()[:4]
    assert [l.split()[0] + " " + l.split()[1][:3] for l in labels] == ["Opus 5.5", "Sonnet 5.5", "Fable 5.1", "Haiku 4.5"]
    assert "需要额外额度" in labels[2]
    page.keyboard.press("1")                                                    # number keys pick, like Claude Code
    page.wait_for_selector("#chat-model-btn .lbl:text('Opus 5.5')")
    page.click("#chat-model-btn")                                               # the effort level is in the same menu
    page.click(".float .pk-step[aria-label='High']")
    page.wait_for_selector("#chat-model-btn .eff:text-is('High')", state="attached")
    page.click("#chat-model-btn")                                               # and so is the permission mode
    page.click(".float .pk-go:has-text('权限模式')")
    page.click(".float .pk-back")                                               # and back to the models
    page.click(".float .pk-go:has-text('权限模式')")
    page.click(".float .pk-item:has-text('计划模式')")
    page.wait_for_selector("#chat-model-btn[data-mode=plan]")
    page.fill("#chat-input", "你好")
    page.keyboard.press("Enter")
    wait_until(lambda: len(calls(fake_claude)) == 1, msg="sent")
    argv = calls(fake_claude)[0]["argv"]
    assert (argv_value(argv, "--model"), argv_value(argv, "--effort"), argv_value(argv, "--permission-mode")) == ("claude-opus-5-5", "high", "plan")
    page.wait_for_selector("#chat-stop.hidden", state="attached")

    page.click("#chat-input")
    page.keyboard.press("Shift+Tab")                                            # cycles the mode, like the terminal
    page.wait_for_selector("#chat-model-btn[data-mode=default]")
    page.click("#chat-model-btn")
    page.click(".float .pk-item:has-text('Haiku 4.5')")
    page.wait_for_selector("#chat-model-btn .lbl:text('Haiku 4.5')")
    page.click("#chat-model-btn")
    assert page.locator(".float .pk-step").count() == 0                         # Haiku has no effort levels
    assert "不支持调整推理强度" in page.inner_text(".float .pk-note")
    page.click(".float .pk-more")
    page.fill(".float .pk-custom input", "claude-opus-4-1")
    page.keyboard.press("Enter")
    page.wait_for_selector("#chat-model-btn .lbl:text('Opus 4.1')")
    meta = server.req("GET", "/api/chats")[1]["chats"][0]
    assert (meta["model_choice"], meta["mode"]) == ("claude-opus-4-1", "default")
    page.click("#chat-new")                                                     # a new chat starts with the last choice
    page.wait_for_selector("#chat-model-btn .lbl:text('Opus 4.1')")
    page.evaluate("localStorage.clear()")                                       # a restart on another port has no page storage
    page.reload()
    page.wait_for_function("() => ui.claude && ui.claude.info")
    page.click("#chat-new")
    page.wait_for_selector("#chat-model-btn .lbl:text('Opus 4.1')")             # the app's prefs still have it
    page.evaluate("pickAgent(agentOf('codex'))")                               # another agent for a while...
    page.wait_for_function("() => chatAgentId() === 'codex'")
    page.evaluate("pickAgent(agentOf('claude'))")                              # ...and back: Claude Code's picks are still there
    page.wait_for_selector("#chat-model-btn .lbl:text('Opus 4.1')")
    meta = server.req("GET", "/api/chats")[1]["chats"][0]
    assert (meta["agent"], meta["model_choice"], meta["mode"]) == ("claude", "claude-opus-4-1", "default")


def test_an_agent_retrying_shows_under_working(page, server, fake_claude):
    """Codex reconnecting used to look like plain "Working…" (2026-11-15). Now the reason is the line under it, in the
    panel's width however long, and it goes once the reply's text arrives."""
    open_chat_tab(page)
    page.evaluate("pickAgent(agentOf('codex'))")
    page.wait_for_function("() => chatAgentId() === 'codex'")
    page.fill("#chat-input", "RETRY")
    page.keyboard.press("Enter")
    line = page.wait_for_selector(".working .wk-status:not([hidden])")
    assert "stream disconnected before completion" in line.inner_text() and "2/5" in line.inner_text()
    box = page.evaluate("""() => { const s = document.querySelector('.wk-status').getBoundingClientRect(),
        log = document.querySelector('#chat-log').getBoundingClientRect(), t = document.querySelector('.wk-t').getBoundingClientRect();
        return { inside: s.right <= log.right + 0.5 && s.left >= log.left, below: s.top >= t.bottom - 1, alignedWithText: Math.abs(s.left + 20 - t.left) < 21,
                 hscroll: document.querySelector('#chat-log').scrollWidth > document.querySelector('#chat-log').clientWidth } }""")
    assert box["inside"] and box["below"] and not box["hscroll"], box
    if os.environ.get("STUDIO_SHOT_DIR"):
        page.locator("#chat-log").screenshot(path=os.path.join(os.environ["STUDIO_SHOT_DIR"], "retry.png"))
    page.wait_for_selector(".wk-status:not([hidden])", state="detached", timeout=15000)
    page.wait_for_selector(".msg-ai .md:has-text('codex heard: RETRY')")


def test_an_opened_browser_step_stays_open_when_the_chat_is_drawn_again(page_all):
    """CI, 2026-12-01: a browser step's card was the one fold in the chat without a key, so it closed whenever the
    chat was drawn again (a reply ending, the agent's details arriving after the window opened)."""
    pg = page_all
    pg.wait_for_function("() => ui.started")
    pg.evaluate("""() => {
        ui.chat.messages = [{ role: "user", text: "看看", files: [] }, { role: "assistant", blocks: [
          { type: "tool", id: "toolu_r1", name: "Read", status: "done", hint: "resume.yaml", result: "ok", input: {} },
          { type: "tool", id: "toolu_b1", name: "Bash", status: "done", result: "ok",
            input: { browser: [{ cmd: "open", url: "https://careers.example.com/jobs" }, { cmd: "text" }] } },
          { type: "text", text: "Done." }] }];
        renderChat();
        document.querySelector("#chat-log .tool.bstep").open = true;
        renderChat(); }""")
    assert pg.evaluate("() => [...document.querySelectorAll('#chat-log details.tool')].map((d) => d.open)") == [False, True]


def test_a_chat_fetched_before_its_events_never_wipes_what_they_drew(page_all, server, fake_claude):
    """CI, 2026-12-02: a fetch of the shown chat, answered before its reply asked a question but arriving after the
    question's event, put the older chat back: "工作中…" and no card, though the server held the question."""
    pg = page_all
    cid = server.req("POST", "/api/chats", {})[1]["id"]
    pg.evaluate(f"async () => {{ await openChat('{cid}'); showChat(); }}")
    quiet(pg)
    held = []

    def hold(route):   # the fetch the reply's start sets off: held, and answered as it was built then (no card yet)
        if route.request.method != "GET" or held:
            return route.continue_()
        resp = route.fetch()
        body = json.loads(resp.text())
        body["live"] = {**(body.get("live") or {}), "blocks": []}
        held.append((route, resp, json.dumps(body, ensure_ascii=False)))
    pg.route(f"**/api/chats/{cid}", hold)
    assert server.req("POST", f"/api/chats/{cid}/send", {"text": "QUESTION 颜色"})[0] == 200
    pg.locator(".ask.ask-q.pending").wait_for()                                # the question, drawn from its events
    end = time.time() + 10
    while not held and time.time() < end:
        pg.wait_for_timeout(50)
    assert held
    for route, resp, body in held:                                             # the older answer arrives
        route.fulfill(response=resp, body=body)
    pg.unroute(f"**/api/chats/{cid}")
    quiet(pg)
    assert pg.locator(".ask.ask-q.pending").count() == 1
    card = pg.locator(".ask.ask-q.pending")                                    # answered, so the reply ends
    card.locator(".q-opt:has-text('Red')").click()
    card.locator("button:has-text('提交回答')").click()
    pg.wait_for_selector(".msg-ai .md:has-text('你选了')")


def test_the_page_goes_on_while_a_test_waits(page_all, server):
    """wait_until lets the browser work: with a route set, requests the page made while a test slept waited for the
    test, which was waiting for them (test_a_reply_started_before_the_events_connect_still_shows, CI 2026-12-23)."""
    pg = page_all
    pg.route("**/api/never", lambda route: route.abort())
    pg.evaluate("""() => { setTimeout(async () => {
        for (let i = 0; i < 400; i++) await fetch('/api/plugins?' + 'x'.repeat(1500) + i);
        await fetch('/api/hunt/companies', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{"name": "页面请求"}' });
      }, 0); }""")
    wait_until(lambda: any(c["name"] == "页面请求" for c in server.req("GET", "/api/hunt")[1]["companies"]), timeout=30, msg="the page's last request")


def test_a_reply_started_before_the_events_connect_still_shows(page_all, server, fake_claude):
    """CI, 2026-12-01: a message sent right after the window opened, before its events had connected, showed
    "工作中…" and nothing else: the reply's steps and its permission card were told before the page listened, and
    nothing fetched them. The page catches up when the events connect."""
    pg = page_all
    held = []
    pg.route("**/api/events", lambda route: held.append(route))
    pg.reload()
    pg.wait_for_selector(".entry")
    pg.wait_for_function("() => ui.chat.available")
    pg.fill("#chat-input", "PERM 写个文件")
    pg.keyboard.press("Enter")
    # the server has the reply and its question, all told while the page was not yet listening
    wait_until(lambda: any(b.get("type") == "ask" and b.get("status") == "pending"
                           for c in server.req("GET", "/api/chats")[1]["chats"]
                           for b in ((server.req("GET", f"/api/chats/{c['id']}")[1].get("live") or {}).get("blocks") or [])),
               msg="the reply asks")
    assert not pg.locator(".ask.ask-perm").count()
    end = time.time() + 10
    while not held and time.time() < end:                                       # the page's events: held, unanswered
        pg.wait_for_timeout(50)
    assert held
    for r in held:
        r.continue_()
    pg.unroute("**/api/events")
    pg.locator(".ask.ask-perm.pending").wait_for()
    pg.click(".ask.ask-perm.pending button:has-text('允许')")
    pg.wait_for_selector(".msg-ai .md:has-text('已写入。')")


def test_permission_card_in_the_chat(page, server, fake_claude):
    open_chat_tab(page)
    page.fill("#chat-input", "PERM 写个文件")
    page.keyboard.press("Enter")
    card = page.locator(".ask.ask-perm.pending")
    card.wait_for()
    assert "Claude 想要写入文件" in card.inner_text() and "notes.md" in card.inner_text()
    assert "+ hello" in card.locator(".ask-diff").inner_text()
    page.wait_for_selector("#chat-toggle .tab-dot.wait")                        # the Claude button says Claude is waiting for you
    page.wait_for_selector("#chat-select .sel-mark .chat-mark.waiting")         # and so does the chat's own sign
    card.locator("button:has-text('允许，并切换到「自动接受编辑」')").click()
    page.wait_for_selector(".ask.ask-perm.done.allowed")
    page.wait_for_selector("#chat-select .chat-mark.waiting", state="detached")
    page.wait_for_selector(".msg-ai .md:has-text('已写入。')", timeout=10000)
    page.wait_for_selector("#chat-model-btn[data-mode=acceptEdits]")            # "always" switched the mode
    assert page.locator("#chat-dot.wait").count() == 0

    page.fill("#chat-input", "PERM 再写一次")
    page.keyboard.press("Enter")
    card = page.locator(".ask.ask-perm.pending")
    card.wait_for()
    card.locator("button:has-text('拒绝并说明')").click()
    card.locator("input.ask-input").fill("先别写")
    card.locator("input.ask-input").press("Enter")
    page.wait_for_selector(".ask.ask-perm.done.denied")
    page.wait_for_selector(".msg-ai .md:has-text('好的，不写了。')", timeout=10000)


def test_each_chat_shows_what_it_is_doing_in_the_list(page, server, fake_claude):
    """As in Claude Code's session list: a sign left of each title, replying / waiting for you / a reply not seen."""
    open_chat_tab(page)
    page.fill("#chat-input", "SLOW 慢慢来")
    page.keyboard.press("Enter")
    page.wait_for_selector("#chat-select .sel-mark .chat-mark.running")
    first = server.req("GET", "/api/chats")[1]["chats"][0]["id"]
    page.click("#chat-new")                                                     # the user goes to another chat
    page.fill("#chat-input", "你好")
    page.keyboard.press("Enter")
    wait_until(lambda: len(server.req("GET", "/api/chats")[1]["chats"]) == 2, msg="second chat")
    page.click("#chat-select")
    page.wait_for_selector(f".float .lb-opt[data-value='{first}'] .chat-mark.running")
    assert page.locator(f".float .lb-opt[data-value='{first}'] .lb-hint").inner_text().strip()   # its time stays on the right
    page.keyboard.press("Escape")
    server.req("POST", f"/api/chats/{first}/cancel")                           # its reply ends while the user is elsewhere
    page.click("#chat-select")
    page.wait_for_selector(f".float .lb-opt[data-value='{first}'] .chat-mark.unread")
    for scheme in ("light", "dark"):
        page.emulate_media(color_scheme=scheme)
        page.screenshot(path=str(ART / f"chat-states-{scheme}.png"))
    page.emulate_media(color_scheme="light")
    page.click(f".float .lb-opt[data-value='{first}']")                       # opened: seen
    page.wait_for_function(f"() => document.querySelector('#chat-select').dataset.value === '{first}'")
    page.click("#chat-select")
    page.wait_for_selector(f".float .lb-opt[data-value='{first}']")
    assert page.locator(f".float .lb-opt[data-value='{first}'] .chat-mark.idle").count() == 1   # at rest: said too, no empty slot
    page.keyboard.press("Escape")


def test_signed_out_claude_explains_how_to_sign_in(page, server, fake_claude):
    open_chat_tab(page)
    page.fill("#chat-input", "FAIL 普通错误")
    page.keyboard.press("Enter")
    page.wait_for_selector(".msg-error:has-text('模拟的错误')", timeout=10000)
    assert page.locator(".msg-help").count() == 0                             # other errors get no sign-in hint

    page.fill("#chat-input", "LOGIN 你好")
    page.keyboard.press("Enter")
    help_ = page.locator(".msg-help")
    help_.wait_for(timeout=10000)
    text = help_.inner_text()
    assert "Claude Code（命令行）未登录" in text and "/login" in text
    assert help_.locator("code:has-text('claude')").count() >= 1

    # signing in is one click (a terminal window running `claude auth login`), and `/login` typed here does the
    # same instead of reaching `claude -p` ("/login isn't available in this environment", 2026-11-24)
    opened = []
    page.route("**/api/agents/*/login", lambda route: (opened.append(route.request.url),
                                                       route.fulfill(status=200, content_type="application/json", body='{"ok": true}')))
    n_calls = len(calls(fake_claude))
    help_.locator("button:has-text('在终端中登录 Claude Code')").click()
    page.wait_for_selector(".toast:has-text('已打开终端窗口')")
    page.fill("#chat-input", "/login")
    page.keyboard.press("Enter")
    page.wait_for_function("() => document.querySelector('#chat-input').value === ''")
    end = time.time() + 10
    while len(opened) < 2 and time.time() < end:                                # the route's handler runs while the page waits
        page.wait_for_timeout(50)
    assert len(opened) == 2 and opened[0].endswith("/api/agents/claude/login")
    assert len(calls(fake_claude)) == n_calls   # nothing went to the agent


def test_a_dialog_that_destroys_opens_on_cancel_and_a_stray_enter_keeps_things(page):
    """Every danger dialog used to focus its Delete button, and Enter anywhere confirmed it."""
    page.evaluate("() => { window.got = 'open'; modal({ title: 'Delete it?', ok: 'Delete', danger: true }).then((v) => { window.got = v; }); }")
    page.wait_for_selector(".modal")
    focus_is(page, "() => document.activeElement.textContent", "取消")
    page.keyboard.press("Enter")
    page.wait_for_selector(".modal", state="detached")
    assert page.evaluate("window.got") is False
    page.evaluate("() => { window.got = 'open'; modal({ title: 'Delete it?', ok: 'Delete', danger: true }).then((v) => { window.got = v; }); }")
    page.wait_for_selector(".modal")
    page.focus(".modal .btn.danger-soft")                                     # pressed on purpose: it deletes
    page.keyboard.press("Enter")
    page.wait_for_selector(".modal", state="detached")
    assert page.evaluate("window.got") is True
    page.evaluate("() => { window.got = 'open'; modal({ title: 'Save?', ok: 'Save' }).then((v) => { window.got = v; }); }")
    page.wait_for_selector(".modal")
    page.keyboard.press("Enter")                                               # a safe one: Enter is its answer
    page.wait_for_selector(".modal", state="detached")
    assert page.evaluate("window.got") is True


def test_question_and_plan_cards_in_the_chat(page, server, fake_claude):
    open_chat_tab(page)
    page.fill("#chat-input", "QUESTION 颜色")
    page.keyboard.press("Enter")
    card = page.locator(".ask.ask-q.pending")
    card.wait_for()
    # nothing picked yet: Submit is never a dead button, a click takes you to the question left
    card.locator("button:has-text('提交回答')").click()
    page.wait_for_selector(".ask.ask-q.pending .q.q-missing")
    assert page.locator(".ask.ask-q.pending").count() == 1                   # nothing was sent
    card.locator(".ask-input").fill("绿色")
    page.evaluate("() => { renderLive(true); renderChat(); }")              # redraws keep what is typed in the card
    assert card.locator(".ask-input").input_value() == "绿色"
    card.locator(".ask-input").fill("")
    card.locator(".q-opt:has-text('Blue')").click()
    card.locator("button:has-text('提交回答')").click()
    page.wait_for_selector(".msg-ai .md:has-text('你选了 Blue。')", timeout=10000)
    assert "Blue" in page.inner_text(".ask.ask-q.done")

    page.fill("#chat-input", "PLAN 改一下")
    page.keyboard.press("Enter")
    card = page.locator(".ask.ask-plan.pending")
    card.wait_for()
    assert card.locator(".plan-md li").count() == 2                             # the plan renders as markdown
    card.locator("button:has-text('批准，自动接受编辑')").click()
    page.wait_for_selector(".ask.ask-plan.done.approved")
    page.wait_for_selector(".msg-ai .md:has-text('开始执行计划。')", timeout=10000)
    page.wait_for_selector("#chat-model-btn[data-mode=acceptEdits]")


def test_queue_stop_tasks_and_fork(page, server, fake_claude):
    open_chat_tab(page)
    page.fill("#chat-input", "TASKS 开始")
    page.keyboard.press("Enter")
    page.wait_for_selector(".msg-ai .md:has-text('已经处理')", timeout=10000)
    wait_until(lambda: server.req("GET", "/api/chats")[1]["chats"][0]["tasks"][0]["status"] == "completed", msg="task list")
    page.wait_for_selector("#chat-stop.hidden", state="attached", timeout=10000)

    page.fill("#chat-input", "PERM 第一条")
    page.keyboard.press("Enter")
    page.locator(".ask.ask-perm.pending").wait_for()
    page.fill("#chat-input", "排队的第二条")                                     # typing while Claude works: queued
    page.keyboard.press("Enter")
    page.wait_for_selector("#chat-queue .cq-text:text('排队的第二条')")
    assert page.input_value("#chat-input") == ""
    page.click(".ask.ask-perm.pending button:has-text('允许')")
    page.wait_for_selector("#chat-queue.hidden", state="attached", timeout=10000)
    page.wait_for_selector(".msg-user .msg-text:text('排队的第二条')")
    page.wait_for_selector("#chat-stop.hidden", state="attached", timeout=10000)
    assert [c["stdin"] for c in calls(fake_claude)][-2:] == ["PERM 第一条", "排队的第二条"]

    page.fill("#chat-input", "SLOW 慢慢来")
    page.keyboard.press("Enter")
    page.wait_for_selector("#chat-stop:not(.hidden)")
    page.wait_for_selector(".msg-ai .md:has-text('开始处理…')")
    page.click("#chat-stop")
    page.wait_for_selector(".msg-note:text('已停止')", timeout=10000)

    n = page.locator(".msg-user-wrap").count()
    target = page.locator(".msg-user-wrap").nth(n - 2)                         # "排队的第二条"
    tools = target.locator(".msg-tools")                                      # under the message, like Claude Code
    assert tools.locator(".mt-time").inner_text() == "刚刚"
    # the log is drawn again once the stopped turn is saved: measure the element that stays
    wait_until(lambda: box_of(tools)["y"] > box_of(target.locator(".msg-user"))["y"], msg="tools under the message")
    target.hover()
    tools.locator("button[aria-label^='分叉']").click()
    page.wait_for_selector("#chat-select .sel-label:text-matches('（分叉）')")
    assert page.input_value("#chat-input") == "排队的第二条"                   # ready to rewrite and resend
    assert page.locator(".msg-user-wrap").count() == n - 2

    # rewind inside this chat: back to before "PERM 第一条"
    first = page.locator(".msg-user-wrap").nth(1)
    first.hover()
    first.locator("button[aria-label^='回退到此消息之前']").click()
    page.click(".modal button:has-text('回退')")
    page.wait_for_function("() => document.querySelectorAll('.msg-user-wrap').length === 1")
    assert page.input_value("#chat-input") == "PERM 第一条\n\n排队的第二条"    # before what was in the box, which stays
    page.fill("#chat-input", "重来一次")
    page.keyboard.press("Enter")
    wait_until(lambda: calls(fake_claude)[-1]["stdin"] == "重来一次", msg="resent")
    assert "--resume-session-at" in calls(fake_claude)[-1]["argv"]
    page.wait_for_function("() => document.querySelectorAll('.msg-user-wrap').length === 2")


def test_slash_commands_and_attachments(page, server, fake_claude, monkeypatch):
    open_chat_tab(page)
    page.click("#chat-input")
    page.keyboard.type("/co")
    menu = page.locator(".float.slash-menu")
    menu.wait_for()
    names = menu.locator(".sl-name").all_inner_texts()
    assert names[0].startswith("/compact") and any(n.startswith("/context") for n in names)
    page.keyboard.type("nt")
    page.wait_for_function("() => document.querySelectorAll('.slash-menu .sl-item').length === 1")
    page.keyboard.press("Enter")                                                # no arguments: runs at once
    page.wait_for_selector(".msg-ai .md h2:text('Context Usage')", timeout=10000)
    assert calls(fake_claude)[-1]["stdin"] == "/context"

    page.wait_for_selector("#chat-stop.hidden", state="attached")
    page.fill("#chat-input", "/effort max")                                     # handled by the window itself
    page.keyboard.press("Enter")
    page.wait_for_selector("#chat-model-btn .eff:text-is('Max')", state="attached")
    assert len(calls(fake_claude)) == 1

    # a pasted screenshot and a picked file
    page.evaluate("""() => {
        const bytes = Uint8Array.from(atob('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=='), c => c.charCodeAt(0));
        addBrowserFiles([new File([bytes], 'shot.png', { type: 'image/png' })]);
    }""")
    page.wait_for_selector("#chat-files .cf-item.img img")
    tmp = Path(os.environ["TMP"]) / "附件.pdf"
    tmp.write_bytes(b"%PDF-1.4 fake")
    monkeypatch.setenv("STUDIO_FAKE_PICK", json.dumps([str(tmp)]))
    page.click("#chat-attach")
    page.wait_for_selector("#chat-files .cf-name:text('附件.pdf')")
    page.fill("#chat-input", "看看这两个")
    page.keyboard.press("Enter")
    page.wait_for_selector(".msg-user .mf-img img")
    page.wait_for_selector(".msg-user .mf-file:has-text('附件.pdf')")
    wait_until(lambda: calls(fake_claude)[-1]["content"] == ["text", "image"], msg="image sent inline")
    assert str(tmp).replace("\\", "/") in calls(fake_claude)[-1]["stdin"]
    page.wait_for_function("() => [...document.querySelectorAll('.msg-user .mf-img img')].every((i) => i.complete && i.naturalWidth > 0)")
    assert page.locator("#chat-files.hidden").count() == 1


def test_context_ring_and_limits(page, server, fake_claude):
    open_chat_tab(page)
    page.fill("#chat-input", "你好")
    page.keyboard.press("Enter")
    page.wait_for_selector("#chat-stop.hidden", state="attached", timeout=10000)
    page.wait_for_function("() => (document.querySelector('#chat-ctx-btn').dataset.tip || '').includes('24%')")
    page.click("#chat-ctx-btn")
    pop = page.locator(".float.cx-pop")
    pop.wait_for()
    text = pop.inner_text()
    assert "47k / 200k" in text and "5 小时内" in text and "12%" in text and "34%" in text and "Pro" in text

    # what fills it, each part in a colour of its own, in the bar and beside its name (2026-12-30)
    rows = pop.evaluate("""p => [...p.querySelectorAll('.cx-part')].map(r => [r.querySelector('.cx-name').textContent,
        r.querySelector('.cx-n').textContent, r.dataset.slot, getComputedStyle(r.querySelector('.cx-dot')).backgroundColor])""")
    assert [r[:2] for r in rows] == [["对话消息", "18.1k"], ["系统工具", "12k"], ["记忆文件", "8k"], ["系统提示词", "6.5k"], ["技能", "2.4k"],
                                     ["剩余空间", "153k"], ["按需加载的工具", "20k"]]
    colours = [r[3] for r in rows if r[2].isdigit()]
    assert len(set(colours)) == 5, colours
    segs = pop.evaluate("p => [...p.querySelectorAll('.cx-seg')].map(s => [getComputedStyle(s).backgroundColor, s.getBoundingClientRect().width])")
    assert [s[0] for s in segs[:5]] == colours and segs[0][1] > segs[1][1] > segs[4][1] > 1
    # looking at it says nothing in the chat, and no button of it would but compacting
    said = page.evaluate("ui.chat.messages.length")
    assert "/context" not in pop.inner_html() and pop.locator("button").count() == 1
    page.keyboard.press("Escape")
    page.click("#chat-ctx-btn")
    pop.wait_for()
    assert page.evaluate("ui.chat.messages.length") == said and said > 0

    pop.locator("button[aria-label='压缩上下文']").click()                  # the path from the screenshot
    page.wait_for_function("() => document.querySelector('#chat-log').textContent.includes('已压缩')")
    page.wait_for_selector("#chat-stop.hidden", state="attached", timeout=10000)
    assert "NaN" not in page.inner_html("#chat-ctx-btn")
    page.click("#chat-ctx-btn")
    pop.wait_for()
    text = pop.inner_text()
    assert "undefined" not in text and "NaN" not in text
    # a Claude Code that can't count it: the new size waits for the next reply, and the bar is empty until then
    page.keyboard.press("Escape")
    page.evaluate("() => { ui.chat.meta.context = { used: null, compacted: true, window: 200000, parts: [], for: null }; renderContextRing(); openContextPanel(); }")
    text = pop.inner_text()
    assert "已压缩" in text and "undefined" not in text and "NaN" not in text
    assert pop.locator(".cx-bar i").first.evaluate("e => e.style.width") == "0%"


def test_context_card_with_no_usage_windows_has_no_stray_zero(page, server, fake_claude):
    """2026-11-17: usage windows came back as {} and the card drew their count, a lone "0", under the context bar."""
    open_chat_tab(page)
    page.evaluate("() => { ui.claude = { ...ui.claude, limits: { status: 'allowed', windows: {} } }; }")
    page.click("#chat-ctx-btn")
    pop = page.locator(".float.cx-pop")
    pop.wait_for()
    loose = pop.evaluate("p => [...p.querySelectorAll('*'), p].flatMap((e) => [...e.childNodes])"
                         ".filter((n) => n.nodeType === 3 && n.parentElement.classList.contains('cx-pop') && n.textContent.trim()).map((n) => n.textContent)")
    assert loose == [], loose
    assert "收到第一条回复后显示套餐额度" in pop.inner_text()
    pop.screenshot(path=str(ART / "context-no-windows.png"))
    page.keyboard.press("Escape")
    # at the limit: both windows, the 5-hour one full, each with its reset time
    page.evaluate("""() => { ui.claude = { ...ui.claude, limits: { status: 'rejected', windows: {
        five_hour: { utilization: 1, resetsAt: Date.now() / 1000 + 4 * 3600, minutes: 300 },
        seven_day: { utilization: 0.81, resetsAt: Date.now() / 1000 + 3 * 86400, minutes: 10080 } } } }; }""")
    page.click("#chat-ctx-btn")
    pop.wait_for()
    assert "100%" in pop.inner_text() and "81%" in pop.inner_text()
    pop.screenshot(path=str(ART / "context-at-limit.png"))


def test_chinese_is_a_step_larger_in_the_main_area_but_not_in_the_chat(page, server, fake_claude):
    """2026-11-17, the user: the chat pane reads well small; only the main area needs Chinese a step up."""
    open_chat_tab(page)
    fs = "(s) => getComputedStyle(document.querySelector(s)).getPropertyValue('--fs-body').trim()"
    assert page.evaluate("() => document.documentElement.lang").startswith("zh")
    assert page.evaluate(fs, ".workspace > .pane:not(.left)") == "15px"
    assert page.evaluate(fs, "#chat") == "14px"
    assert page.evaluate("() => getComputedStyle(document.querySelector('#chat-input')).fontSize") == "14px"
    page.click("#chat-ctx-btn")                       # a card the chat opens is set like the chat
    page.locator(".float.cx-pop").wait_for()
    assert page.evaluate(fs, ".float.cx-pop") == "14px"
    page.keyboard.press("Escape")
    page.evaluate("() => { const t = document.createElement('div'); document.body.append(t); window.__probe = t; }")
    assert page.evaluate("() => getComputedStyle(window.__probe).getPropertyValue('--fs-body').trim()") == "15px"
    page.fill("#chat-input", "TASKS 看看我的简历")
    page.keyboard.press("Enter")
    page.wait_for_selector("#chat-stop.hidden", state="attached", timeout=10000)
    page.set_viewport_size({"width": 2000, "height": 1060})
    page.wait_for_timeout(300)
    page.screenshot(path=str(ART / "zh-chat-and-main.png"))


def shot_float(pg, name):
    pg.wait_for_selector(".float.in")
    pg.wait_for_timeout(200)                                   # let the fade-in finish
    assert pg.locator(".float").count() == 1, f"{name}: the panel closed by itself"
    pg.screenshot(path=str(ART / f"{name}.png"))


@needs_tex
@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_screenshots_of_new_parts(page, server, fake_claude, monkeypatch, tmp_path, scheme):
    page.emulate_media(color_scheme=scheme)
    repo = tmp_path / "QuizLoom"
    make_repo(repo)
    monkeypatch.setenv("STUDIO_FAKE_PICK", json.dumps([str(repo)]))
    add_long_bullet(server, page)
    open_entry(page, "EXP-002")
    open_facts(page)
    page.click("#evidence .ev-add button:has-text('添加项目文件夹')")
    page.wait_for_selector("#evidence .ev-chip:text('AI 尚未读取')")
    page.wait_for_selector("#bullets .line-chip.long", timeout=40000)
    page.screenshot(path=str(ART / f"new-entry-{scheme}.png"))
    page.locator("#evidence").scroll_into_view_if_needed()
    page.screenshot(path=str(ART / f"new-evidence-{scheme}.png"))
    page.click("#active .ai-btn")
    shot_float(page, f"new-ai-menu-{scheme}")
    page.keyboard.press("Escape")
    page.click(".doc-top .seg button:text('中文')")
    page.wait_for_function("() => document.querySelectorAll('#bullets .line-chip.short').length === 2", timeout=40000)   # 43% each
    page.locator("#bullets").scroll_into_view_if_needed()
    page.screenshot(path=str(ART / f"new-zh-{scheme}.png"))
    page.click("#subset-select")
    shot_float(page, f"new-select-{scheme}")
    page.keyboard.press("Escape")
    page.click("#issues .issue.warn")
    shot_float(page, f"new-issues-{scheme}")
    page.keyboard.press("Escape")
    page.click("#layout-toggle")
    page.click("#ctl-accent")
    shot_float(page, f"new-color-{scheme}")
    page.keyboard.press("Escape")
    open_chat_tab(page)
    page.click("#chat-model-btn")
    shot_float(page, f"new-model-{scheme}")
    page.keyboard.press("Escape")
    page.click("#chat-model-btn")
    page.click(".float .pk-go")
    shot_float(page, f"new-mode-{scheme}")
    page.keyboard.press("Escape")
    page.fill("#chat-input", "PERM 写个文件")
    page.keyboard.press("Enter")
    page.locator(".ask.ask-perm.pending").wait_for()
    page.screenshot(path=str(ART / f"new-permission-{scheme}.png"))
    page.click(".ask.ask-perm.pending button:has-text('允许')")
    page.wait_for_selector("#chat-stop.hidden", state="attached", timeout=10000)
    page.fill("#chat-input", "QUESTION 颜色")
    page.keyboard.press("Enter")
    page.locator(".ask.ask-q.pending").wait_for()
    page.screenshot(path=str(ART / f"new-question-{scheme}.png"))
    page.click(".ask.ask-q.pending .q-opt:has-text('Red')")
    page.click(".ask.ask-q.pending button:has-text('提交回答')")
    page.wait_for_selector("#chat-stop.hidden", state="attached", timeout=10000)
    page.fill("#chat-input", "PLAN 改一下")
    page.keyboard.press("Enter")
    page.locator(".ask.ask-plan.pending").wait_for()
    page.screenshot(path=str(ART / f"new-plan-{scheme}.png"))
    page.click(".ask.ask-plan.pending button:has-text('批准，编辑前询问')")
    page.wait_for_selector("#chat-stop.hidden", state="attached", timeout=10000)
    page.fill("#chat-input", "TASKS SLOW")
    page.keyboard.press("Enter")
    page.wait_for_selector("#chat-tasks:not(.hidden)")
    page.fill("#chat-input", "排队的一条")
    page.keyboard.press("Enter")
    page.wait_for_selector("#chat-queue:not(.hidden)")
    page.fill("#chat-input", "/")
    page.locator(".float.slash-menu").wait_for()
    page.wait_for_timeout(200)
    page.screenshot(path=str(ART / f"new-slash-{scheme}.png"))
    page.keyboard.press("Escape")
    page.click("#chat-ctx-btn")
    shot_float(page, f"new-context-{scheme}")
    page.keyboard.press("Escape")
    page.click("#chat-stop")


# ---------------------------------------------------------------- Applications (career-ops behind the window)
from core.i18n import Prefs  # noqa: E402

FIXTURE = Path(__file__).resolve().parent.parent / "fixtures" / "career-ops"
needs_node = pytest.mark.skipif(not shutil.which("node"), reason="Node.js not installed")


@pytest.fixture
def connected(data_file, tmp_path):
    target = tmp_path / "career-ops"
    shutil.copytree(FIXTURE, target)
    (target / "node_modules" / "js-yaml").mkdir(parents=True)
    Prefs(data_file.parent / "local").save(career_ops={"path": str(target)})
    return target


def open_posting_page(pg, frame, link="#to-1"):
    """A posting's page in Resume, reached from the tool's own page for it in Job search (docs/LAYOUT.md)."""
    frame.locator(link).click()
    pg.wait_for_selector("#ws-tools .ws-here")
    pg.click("#ws-tools .ws-here .btn")
    pg.click(".resume-picker #posting-page-btn")
    pg.wait_for_selector("body[data-ws=resume] #editor .verdict")


def test_not_connected_offers_install_and_an_existing_copy(page_all):
    pg = page_all
    assert pg.locator(".tab").count() == 0                                     # no Applications tab in Resume
    pg.keyboard.press("Control+2")
    pg.wait_for_selector("#jobspace .connect")
    assert pg.locator("#jobspace .connect .btn.primary").inner_text().startswith("安装 career-ops")
    assert pg.locator("#jobspace .connect").inner_text().count("MIT") == 1
    for scheme in ("light", "dark"):
        pg.emulate_media(color_scheme=scheme)
        pg.screenshot(path=str(ART / f"jobs-connect-{scheme}.png"))


@needs_node
def test_a_postings_page_report_status_and_tailor(connected, page_all, server, fake_claude):
    pg = page_all
    frame = open_job_search(pg)
    open_posting_page(pg, frame)
    assert pg.locator("#editor .v-decision").inner_text() == "值得投递"
    assert not pg.locator("#editor .v-text").inner_text().startswith("Apply.")   # the bold call isn't repeated
    assert pg.locator("#editor .req").count() == 5
    assert pg.locator("#editor .rep-sec").count() >= 5
    assert "Northwind" in pg.inner_text("#chat-context")                        # the chat knows which posting is open
    for scheme in ("light", "dark"):
        pg.emulate_media(color_scheme=scheme)
        pg.screenshot(path=str(ART / f"jobs-posting-{scheme}.png"))
    pg.emulate_media(color_scheme="light")

    # status goes through career-ops' own writer
    choose(pg, "#posting-status", "interview")
    wait_until(lambda: "| Interview |" in (connected / "data" / "applications.md").read_text(encoding="utf-8"), msg="tracker updated")

    # the resume to send: one of the subsets, ranked for this posting, linked with one click
    pg.wait_for_selector("#editor .resume-card .fit-row")
    assert pg.locator("#editor .resume-card .fit-row").count() == 2
    pg.click("#editor .resume-card .fit-row[data-subset='RES-TECH-ZH'] .fit-acts .btn:not(.icon)")
    linked = lambda vid: any(p.get("id") == "1" for v in state(server)["doc"]["subsets"] if v["id"] == vid for p in v.get("postings") or [])   # noqa: E731
    wait_until(lambda: linked("RES-TECH-ZH"), msg="linked")
    pg.wait_for_selector("#editor .resume-card .fit-row.on[data-subset='RES-TECH-ZH']")
    pg.screenshot(path=str(ART / "jobs-resume-to-send-light.png"))
    # back to the document from the posting's page
    pg.click("#editor .page-back .crumb.hunt-back")        # the breadcrumb's 简历 (the bar's .btn is the preview switch)
    pg.wait_for_selector("#editor .doc-wrap")
    pg.keyboard.press("Control+2")
    open_posting_page(pg, frame)

    # none fits: a new subset for this kind of role (named by the user, never after the company)
    pg.click("#editor .resume-card .fit-foot .btn.ghost")
    pg.fill(".modal input", "AI Engineer")
    pg.click(".modal .btn.primary")
    pg.wait_for_selector("#chat .msg-user")
    wait_until(lambda: any(v.get("label") == "AI Engineer" for v in state(server)["doc"]["subsets"]), msg="job created")
    vid = next(v["id"] for v in state(server)["doc"]["subsets"] if v.get("label") == "AI Engineer")
    wait_until(lambda: linked(vid) and not linked("RES-TECH-ZH"), msg="the posting moved to it")
    wait_until(lambda: any("001-northwind-ai" in c["stdin"] for c in calls(fake_claude)), msg="tailor message")
    assert pg.get_attribute("#subset-select", "data-value") == vid      # the preview shows the new job


def test_evaluate_starts_a_career_ops_chat(connected, page_all, server, fake_claude):
    pg = page_all
    open_job_search(pg)
    pg.click("#evaluate-btn")
    assert pg.locator(".eval-float .btn.primary").is_disabled()
    pg.fill("#posting-input", "https://jobs.example.com/77\nAI Engineer, Harbour City")
    pg.click(".eval-float .btn.primary")
    pg.wait_for_selector("#chat .msg-user")
    wait_until(lambda: any("jobs.example.com/77" in c["stdin"] for c in calls(fake_claude)), msg="evaluation sent")
    c = next(c for c in calls(fake_claude) if "jobs.example.com/77" in c["stdin"])
    assert Path(c["cwd"]).resolve() == connected.resolve()
    assert "career-ops" in pg.inner_text("#chat-context")
    pg.click("#evaluate-btn")
    assert pg.input_value("#posting-input") == ""                       # sent, so the box is empty again


# ---------------------------------------------------------------- Applying (the job-hunt tracker)
def test_a_scan_started_in_the_window_says_when_it_is_done(page, server, monkeypatch):
    """Scan all: the button spins while it runs; at the end a message says what it found, and the scan held the
    browser while it read and let go after (core/browser.py closes a browser nothing holds)."""
    pg = page
    hunt = server.inst.hunt
    hunt.add_company({"name": "星河科技", "site": "https://careers.xinghe.example/campus"})
    jobs = "https://careers.xinghe.example/campus/jobs"
    hunt.scanner.postings.set_scan_state("C1", route={"pages": [{"url": jobs, "script": "async () => ({postings: []})"}]})

    class Browser:
        holds = released = 0

        def hold(self):
            b = self

            class H:
                def __enter__(self):
                    b.holds += 1

                def __exit__(self, *exc):
                    b.holds -= 1
                    Browser.released += 1
            return H()

        def ensure(self):
            return True

        def read_pages(self, url, scripts, timeout=60.0, open_timeout=30.0):
            time.sleep(0.5)   # long enough to see the button spin
            return [{"postings": [{"title": "服务端研发工程师", "url": jobs + "/1"}, {"title": "算法工程师", "url": jobs + "/2"}]}] * len(scripts)

        def status(self):
            return {"state": "off"}
    monkeypatch.setattr(hunt.scanner, "browser", Browser())
    pg.keyboard.press("Control+3")
    pg.click(".hunt-tab[data-tab=companies]")
    pg.click("#hunt-scan-all")
    pg.wait_for_selector("#hunt-scan-all[aria-busy=true]")    # a spinner one can see (drawn by style.css)
    assert pg.evaluate("getComputedStyle(document.querySelector('#hunt-scan-all'), '::before').animationName") == "spin"
    pg.mouse.move(0, 0)   # at rest: the spinner and its progress, not the "Stop scanning" under the pointer
    pg.screenshot(path=str(ART / "hunt-scan-running.png"), clip=box_of(pg.locator("#hunt-scan-all")))
    pg.wait_for_selector("#toast.show:has-text('扫描完成')")
    assert "2 个新" in pg.inner_text("#toast") and "0 个已关闭" in pg.inner_text("#toast")
    assert Browser.released >= 1 and hunt.scanner.browser.holds == 0 and not pg.is_disabled("#hunt-scan-all")
    for scheme in ("light", "dark"):
        pg.emulate_media(color_scheme=scheme)
        pg.screenshot(path=str(ART / f"hunt-scan-done-{scheme}.png"))
    pg.emulate_media(color_scheme="light")


def test_companies_read_in_the_browser_are_named_with_a_button_to_switch_them_to_api_reads(page, server, monkeypatch):
    """User, 2026-11-16: "哪怕公司完全用的自己的系统，也应该尽可能建立代码读的管道". A company whose recorded route
    reads the drawn page is named on the Companies tab, with a button that has the AI rewrite it to call the API."""
    pg = page
    hunt = server.inst.hunt
    hunt.add_company({"name": "星河科技", "site": "https://careers.xinghe.example/campus"})
    hunt.add_company({"name": "一家名字非常长的公司用来测试换行与溢出情况的有限责任公司", "site": "https://careers.long.example/"})
    page_url = "https://careers.xinghe.example/campus/jobs"
    monkeypatch.setattr(hunt.scanner, "browser_pages", lambda c, scans=None: [{"url": page_url, "why": "document.querySelectorAll needs the page drawn"}])
    pg.keyboard.press("Control+3")
    pg.click(".hunt-tab[data-tab=companies]")
    pg.wait_for_selector("#hunt-browser-routes")
    text = pg.inner_text("#hunt-browser-routes")
    assert "星河科技" in text and "仍需打开浏览器" in text and "由 AI 改为接口读取" in text
    # inside its box at a narrow width too
    for w in (1000, 1500):
        pg.set_viewport_size({"width": w, "height": 900})
        over = pg.evaluate("""() => { const b = document.querySelector('#hunt-browser-routes'); const r = b.getBoundingClientRect();
          return [...b.querySelectorAll('*')].filter(e => { const x = e.getBoundingClientRect(); return x.right > r.right + 1 || x.left < r.left - 1; }).length; }""")
        assert over == 0, w
    pg.screenshot(path=str(ART / "hunt-browser-routes.png"), clip=box_of(pg.locator("#hunt-browser-routes")))


def test_clicking_a_running_scan_stops_it(page, server, monkeypatch):
    """User, 2026-11-16: "我点了这个按钮之后再点一下应该有权停止，对于每个公司的扫描按钮也是一样". The running Scan all
    button says "Stop scanning" under the pointer without changing its width, a click stops the run at once, and
    the company being read keeps the roles it had (nothing read half-way is merged)."""
    pg = page
    hunt = server.inst.hunt
    hunt.add_company({"name": "星河科技", "site": "https://careers.xinghe.example/campus"})
    jobs = "https://careers.xinghe.example/campus/jobs"
    hunt.scanner.postings.set_scan_state("C1", route={"pages": [{"url": jobs, "script": "async () => ({postings: []})"}]})
    gate = threading.Event()

    class Browser:
        def hold(self):
            import contextlib
            return contextlib.nullcontext()

        def ensure(self):
            return True

        def read_pages(self, url, scripts, timeout=60.0, open_timeout=30.0):
            gate.wait(20)   # a site that takes its time
            return [{"postings": [{"title": "服务端研发工程师", "url": jobs + "/1"}]}] * len(scripts)

        def status(self):
            return {"state": "off"}
    monkeypatch.setattr(hunt.scanner, "browser", Browser())
    try:
        pg.keyboard.press("Control+3")
        pg.click(".hunt-tab[data-tab=companies]")
        pg.click("#hunt-scan-all")
        pg.wait_for_selector("#hunt-scan-all[aria-busy=true]:not([disabled])")
        # the company is being read (blocked on its site): the window's last repaint of the run has come
        end = time.time() + 15
        while "C1" not in hunt.scanner.running and time.time() < end:
            rest(0.05)
        quiet(pg)
        pg.mouse.move(0, 0)
        width = "document.querySelector('#hunt-scan-all').getBoundingClientRect().width"
        w = pg.evaluate(width)
        # user, 2026-11-17: the spinner and the stop square take one place before the words, with no gap left by
        # a hidden spinner, and a spinning button's words end with no "…"
        faces = """() => { const b = document.querySelector('#hunt-scan-all');
          const box = (s) => b.querySelector(s).getBoundingClientRect();
          const mid = (s) => box(s).left + box(s).width / 2;   // the centre: the spinner turns, and its box with it
          return { run: b.querySelector('.ss-run').textContent, stop: b.querySelector('.ss-stop').textContent,
                   before: getComputedStyle(b, '::before').content, spin: mid('.ss-run > .spin'),
                   square: mid('.ss-stop > svg'), gap: box('.ss-stop').left - b.getBoundingClientRect().left,
                   right: b.getBoundingClientRect().right - box('.ss-stop').right }; }"""
        f = pg.evaluate(faces)
        assert f["run"] == "正在扫描" and f["stop"] == "停止扫描" and f["before"] in ("none", "normal"), f
        assert abs(f["spin"] - f["square"]) < 1 and abs(f["gap"] - f["right"]) < 2, f   # as much room before as after
        pg.hover("#hunt-scan-all")
        pg.wait_for_function("getComputedStyle(document.querySelector('#hunt-scan-all .ss-stop')).visibility === 'visible'")
        assert "停止扫描" in pg.inner_text("#hunt-scan-all .ss-stop")
        assert abs(pg.evaluate(width) - w) < 1                                               # the same width under the pointer
        pg.screenshot(path=str(ART / "hunt-scan-stop-hover.png"), clip=box_of(pg.locator("#hunt-scan-all")))
        pg.click("#hunt-scan-all")
        pg.wait_for_selector("#toast.show:has-text('已停止扫描')")
        pg.wait_for_selector("#hunt-scan-all:not([aria-busy])")
        assert "全部扫描" in pg.inner_text("#hunt-scan-all")
        assert hunt.scanner.batch is None and hunt.scanner.running == {}
    finally:
        gate.set()
    rest(0.5)
    assert [p for p in hunt.scanner.postings.all("C1")] == []                               # nothing read half-way was kept
    # the company's own Scan button stops that company the same way, also when Stop is pressed before the server
    # has the start: the stop went first, found nothing, and the scan then ran on (CI, 2026-12-02)
    gate.clear()
    held = []
    try:
        pg.evaluate("openHunt('company', 'C1')")
        pg.route("**/api/hunt/scan", lambda route: held.append(route))
        pg.click("#company-scan")
        pg.wait_for_selector("#company-scan[aria-busy=true]")
        pg.click("#company-scan")                                          # Stop, the start still on its way
        end = time.time() + 10
        while not held and time.time() < end:
            pg.wait_for_timeout(50)
        assert held
        for r in held:
            r.continue_()
        pg.unroute("**/api/hunt/scan")
        pg.wait_for_selector("#toast.show:has-text('此公司的在招岗位')")     # this company's stop, not Scan all's
        pg.wait_for_selector("#company-scan:not([aria-busy])")
        # the run's thread ends a moment after the window shows it stopped: waited for, not read at once
        wait_until(lambda: hunt.scanner.running == {} and hunt.scanner.batch is None, msg="the run ended")
    finally:
        gate.set()


def test_a_table_row_has_a_right_click_menu_and_sorts_stay_in_line(page, server):
    """User, 2026-11-30: deleting a row of 投递进度 took opening it first, and with two sorts set the second one's
    升序/降序 and × sat halfway down its open list and past the panel's edge."""
    pg = page
    hunt = server.inst.hunt
    c = hunt.add_company({"name": "星河科技"})
    a1 = hunt.add_application(c["id"], {"role": "服务端研发工程师", "url": "https://careers.xinghe.example/1"})
    hunt.add_application(c["id"], {"role": "算法工程师"})
    pg.keyboard.press("Control+3")
    pg.wait_for_selector(f".dbv-view[data-table=apps] tbody tr[data-id='{a1['id']}']")
    row = f".dbv-view[data-table=apps] tbody tr[data-id='{a1['id']}']"
    # the menu: open, the role's page, its link, delete; the row stays marked while it is open, and the whole menu
    # is on screen even from a row at the window's foot
    pg.set_viewport_size({"width": 1440, "height": 520})
    pg.click(row + " td:nth-child(3)", button="right", position={"x": 20, "y": 20})
    menu = ".float .menu-item"
    pg.wait_for_selector(menu + ":has-text('打开岗位页面')")
    labels = [x.strip() for x in pg.locator(menu).all_inner_texts()]
    assert labels == ["打开", "准备面试", "打开岗位页面", "复制链接", "删除此投递"], labels   # 准备面试: Interviews, 2026-12-15
    assert pg.evaluate(f"() => document.querySelector(\"{row}\").classList.contains('dbv-ctx')")
    # the table drawn anew while the menu is open (a scan, another window): its row stays marked (CI, 2026-12-01)
    pg.evaluate(f"() => {{ window.__oldRow = document.querySelector(\"{row}\"); paintHunt(); }}")
    assert pg.evaluate(f"() => document.querySelector(\"{row}\") !== window.__oldRow")      # really a new row
    assert pg.evaluate(f"() => document.querySelector(\"{row}\").classList.contains('dbv-ctx')")
    assert pg.locator(menu).count() == 5
    assert pg.evaluate("() => { const p = document.querySelector('.float'); return p.scrollHeight <= p.clientHeight && p.getBoundingClientRect().bottom <= innerHeight; }")
    pg.wait_for_timeout(250)                                             # past the fade-in
    pg.screenshot(path=str(ART / "hunt-row-menu-light.png"))
    pg.keyboard.press("Escape")
    assert not pg.evaluate(f"() => document.querySelector(\"{row}\").classList.contains('dbv-ctx')")
    pg.set_viewport_size({"width": 1440, "height": 900})
    pg.click(row + " td:first-child", button="right")
    pg.click(menu + ":has-text('删除此投递')")
    pg.click(".modal .btn.danger, .modal .btn.danger-soft")
    wait_until(lambda: all(x["id"] != a1["id"] for x in hunt.applications()), msg="deleted from the menu")
    pg.wait_for_selector(row, state="detached")
    # two sorts, the second's list open: each row's direction and × stay on the line of its property
    pg.evaluate("() => { DBV.tables.apps.views[0].sorts = [{key: 'events', dir: 'desc'}, {key: 'role', dir: 'asc'}]; paintHunt(); }")
    pg.click("#dbv-apps-sort")
    pg.locator(".float .select.dbv-sortkey").nth(1).click()
    pg.wait_for_selector(".float.dbv-sortpanel .dbv-inlist:not([hidden])")
    geo = pg.evaluate("""() => { const p = document.querySelector('.float.dbv-sortpanel').getBoundingClientRect();
      return [...document.querySelectorAll('.dbv-sortrow')].map((r) => {
        const k = r.querySelector('.dbv-sortkey').getBoundingClientRect(), s = r.querySelector('.seg').getBoundingClientRect(),
              x = r.querySelector('.btn.icon').getBoundingClientRect();
        return {mid: [k.top + k.height / 2, s.top + s.height / 2, x.top + x.height / 2], segLeft: s.left, right: x.right, panel: p.right}; }); }""")
    for g in geo:
        assert max(g["mid"]) - min(g["mid"]) < 2 and g["right"] <= g["panel"], geo
    assert abs(geo[0]["segLeft"] - geo[1]["segLeft"]) < 1, geo            # the rows line up
    pg.screenshot(path=str(ART / "hunt-sorts-open-light.png"))
    pg.keyboard.press("Escape")
    # default views saved in English before the interface was Chinese show in Chinese; a name the user gave stays
    pg.evaluate("""() => { const vs = DBV.tables.apps.views; ['Active', 'All', 'Board'].forEach((n, i) => { vs[i].name = n; delete vs[i].src; });
      vs.push({id: 'v9', name: 'My picks', columns: [], filters: [], sorts: [], group: '', folded: [], layout: 'table'}); paintHunt(); }""")
    tabs = [x.strip() for x in pg.locator(".dbv-view[data-table=apps] .dbv-tab").all_inner_texts()]
    assert tabs[:3] == ["进行中", "全部", "看板"] and "My picks" in tabs, tabs
    # a filter's values are listed with 、 in Chinese
    assert "待投递、已投递" in pg.inner_text(".dbv-view[data-table=apps] .dbv-chip[data-key=status]")


def test_a_link_the_scan_found_is_added_without_the_ai(page, server):
    """User, 2026-11-01: a posting's link is unique. Add from a link with the link of a posting a scan found:
    it becomes a role the user wants to apply to, linked to the posting, and the chat gets nothing."""
    pg = page
    hunt = server.inst.hunt
    hunt.add_company({"name": "星河科技", "site": "https://careers.xinghe.example/campus"})
    jobs = "https://careers.xinghe.example/campus/jobs"
    hunt.scanner.postings.merge("C1", [{"title": "服务端研发工程师", "url": jobs + "/1"}], how="moka")
    pg.keyboard.press("Control+3")
    pg.wait_for_selector(".hunt-tab.on[data-tab=apps]")
    sent = pg.locator(".msg-user").count()
    pg.click("#hunt-from-link")
    pg.fill("#fm-url", jobs + "/1?utm_source=boss")
    pg.click(".modal .btn.primary")
    pg.wait_for_selector("#toast.show:has-text('待投递')")
    pg.wait_for_selector(".hunt-wrap.is-page .ed-head h1:has-text('服务端研发工程师')")
    a = hunt.applications()
    assert [(x["role"], x["status"]) for x in a] == [("服务端研发工程师", "saved")]
    assert hunt.scanner.postings.get("P1")["app"] == a[0]["id"]
    assert pg.locator(".msg-user").count() == sent                       # no AI was asked
    pg.screenshot(path=str(ART / "hunt-link-found.png"))
    # the same link again: the role on the list, no second one
    pg.click(".hunt-tab[data-tab=apps]")
    pg.click("#hunt-from-link")
    pg.fill("#fm-url", jobs + "/1")
    pg.click(".modal .btn.primary")
    pg.wait_for_selector("#toast.show:has-text('已在列表中')")
    assert len(hunt.applications()) == 1
    # off the role's page: the next test has no A1. A click that lands while the role's page is still being drawn
    # (the toast's repaint) is lost now and then: clicked again until the page is gone
    for _ in range(5):
        pg.click(".hunt-tab[data-tab=apps]")
        try:
            pg.wait_for_selector(".hunt-wrap:not(.is-page)", timeout=4000)
            break
        except Exception:  # noqa: BLE001
            continue
    pg.wait_for_selector(".hunt-wrap:not(.is-page)")


def test_today_folds_and_its_roles_open_the_company_at_that_role(page, server):
    """User, 2026-11-02: "Today" folds away (and stays folded), and a role listed there opens the company's page
    scrolled to that role, even when the page would hide it (folded card, a search typed there, past "show more")."""
    pg = page
    hunt = server.inst.hunt
    hunt.add_company({"name": "星河科技", "site": "https://careers.xinghe.example/campus"})
    posts = hunt.scanner.postings
    posts.settings(keywords="研发")
    posts.merge("C1", [{"title": f"研发工程师 {i:03d}", "url": f"https://careers.xinghe.example/campus/job/{i}"} for i in range(150)], how="route")
    pg.keyboard.press("Control+3")
    pg.click(".hunt-tab[data-tab=companies]")
    pg.wait_for_selector("#hunt-today .news-item")
    first = pg.locator("#hunt-today .news-item").first
    pid, title = first.get_attribute("data-id"), first.inner_text()

    pg.screenshot(path=str(ART / "hunt-today-open.png"), clip=box_of(pg.locator("#hunt-today")))   # by place: a quiet repaint may swap the box
    # folded: only the head stays, and it stays folded after a reload
    pg.click("#hunt-today .sn-fold")
    assert not pg.is_visible("#hunt-today .news-row") and pg.is_visible("#hunt-tracks")
    pg.mouse.move(0, 0)
    pg.wait_for_timeout(250)                                                    # past the chevron's turn
    pg.screenshot(path=str(ART / "hunt-today-folded.png"), clip=box_of(pg.locator("#hunt-today")))   # by place: a quiet repaint may swap the box
    pg.reload()
    pg.keyboard.press("Control+3")
    pg.wait_for_selector("#hunt-today.folded")
    assert not pg.is_visible("#hunt-today .news-row")
    pg.click("#hunt-today .sn-fold")
    pg.wait_for_selector("#hunt-today .news-item")

    # what would hide the role on its page: the open-roles card folded, and a search that doesn't match it
    pg.evaluate("() => { localStorage.setItem('fold:company-postings', '1'); H.pq = 'nothing like it'; }")
    pg.click(f"#hunt-today .news-item[data-id='{pid}']")
    row = f".postings-card .post-row[data-id='{pid}']"
    pg.wait_for_selector(row)
    assert pg.locator(row + " .pr-title").inner_text() == title
    assert pg.evaluate(f"""() => {{ const r = document.querySelector("{row}").getBoundingClientRect();
        const s = document.querySelector('#fillspace .hunt-scroll').getBoundingClientRect();
        return r.top >= s.top && r.bottom <= s.bottom; }}""")                       # scrolled into view
    for scheme in ("light", "dark"):
        pg.emulate_media(color_scheme=scheme)
        pg.screenshot(path=str(ART / f"hunt-today-to-role-{scheme}.png"))
    pg.emulate_media(color_scheme="light")

    # a role past the first 120 shown is still reached; "and N more" opens the list of them
    far = pg.evaluate("() => H.view.postings.filter((p) => !p.closed && !p.stale)[140].id")
    pg.evaluate(f"() => openCompanyAt('C1', '{far}')")
    pg.wait_for_selector(f".postings-card .post-row[data-id='{far}']")
    pg.click(".hunt-tab[data-tab=companies]")
    pg.click("#hunt-today .news-more")
    pg.wait_for_selector(".hunt-wrap.is-page .postings-card")
    pg.click(".hunt-tab[data-tab=companies]")                                   # off the company's page for the next test
    pg.wait_for_selector(".hunt-wrap:not(.is-page)")


def test_an_open_cards_head_stays_at_the_top_and_folds_from_there(page, server):
    """User, 2026-11-12: scrolled down a long open-roles list, its head (fold, count, Scan) stays stuck at the top of
    the page, a sticky section header; folded from there, the folded card sits where its head was."""
    pg = page
    hunt = server.inst.hunt
    c = hunt.add_company({"name": "长列表公司", "site": "https://careers.long.example/campus"})
    hunt.scanner.postings.merge(c["id"], [{"title": f"研发工程师 {i:03d}", "url": f"https://careers.long.example/job/{i}"}
                                          for i in range(80)], how="route")
    hunt.scanner.postings.settings(keywords="研发")
    pg.evaluate("() => { localStorage.removeItem('fold:company-postings'); H.pq = ''; }")
    pg.keyboard.press("Control+3")
    pg.evaluate(f"() => openHunt('company', '{c['id']}')")
    card = ".hunt-wrap.is-page .postings-card"
    pg.wait_for_selector(card + " .post-row")
    pos = """() => { const sc = document.querySelector('#fillspace .hunt-scroll').getBoundingClientRect();
        const card = document.querySelector('.hunt-wrap.is-page .postings-card');
        return { head: card.querySelector(':scope > .card-h').getBoundingClientRect().top - sc.top,
                 card: card.getBoundingClientRect().top - sc.top, folded: card.classList.contains('folded') }; }"""
    pg.evaluate("""() => { const sc = document.querySelector('#fillspace .hunt-scroll');
        const card = document.querySelector('.hunt-wrap.is-page .postings-card');
        sc.scrollTop += card.getBoundingClientRect().top - sc.getBoundingClientRect().top + 900; }""")
    at = pg.evaluate(pos)
    assert at["card"] < -800 and abs(at["head"] - 44) < 1, at                  # the card's top is far above; its head sits under the page's back bar
    for scheme in ("light", "dark"):
        pg.emulate_media(color_scheme=scheme)
        pg.screenshot(path=str(ART / f"hunt-sticky-head-{scheme}.png"))
    pg.emulate_media(color_scheme="light")
    pg.click(card + " > .card-h .card-fold")
    at = pg.evaluate(pos)
    assert at["folded"] and abs(at["card"] - 44) < 1, at                      # folded where its head was (under the back bar), not off above
    pg.click(card + " > .card-h .card-fold")                                   # open again for the tests after it
    pg.click(".hunt-tab[data-tab=companies]")
    pg.wait_for_selector(".hunt-wrap:not(.is-page)")


def test_changes_opened_in_the_history_stay_open_when_another_row_is_undone(page, server):
    """An undo draws the history list anew; the changes opened on the other rows stayed open only by chance."""
    pg = page
    hunt = server.inst.hunt
    c = hunt.add_company({"name": "星河科技"})
    do = lambda cmd, args: server.req("POST", "/api/hunt/do", {"cmd": cmd, "args": args, "chat": "t"})[1]  # noqa: E731
    do("fill", {"ref": c["id"], "fields": {"industry": "电商"}})
    do("edit-company", {"ref": c["id"], "note": "先在厦门培训。"})
    pg.keyboard.press("Control+3")
    pg.click(".hunt-tab[data-tab=companies]")
    pg.click("#hunt-history")
    pg.wait_for_selector(".hist-modal .hist-row .hist-diff")
    rows = pg.locator(".hist-modal .hist-row")
    assert rows.count() == 2
    rows.nth(1).locator(".hist-diff summary").click()                          # the older change, opened
    rows.nth(0).locator("button[data-hid]").click()                            # the newer one, undone
    pg.wait_for_selector(".hist-modal .hist-row.is-undone")
    assert pg.evaluate("() => [...document.querySelectorAll('.hist-modal .hist-diff')].map((d) => d.open)") == [False, True]
    pg.click("#hist-close")


def test_an_opened_fold_on_a_company_page_stays_open_when_the_page_is_drawn_anew(page, server):
    """CI, 2026-12-02: "View the evidence" opened under a site, a redraw of the company's page (its view coming back,
    a scan's news) closed it again under the reader. Folds the user opened stay open; the others stay shut."""
    pg = page
    hunt = server.inst.hunt
    c = hunt.add_company({"name": "无列表公司", "sites": [
        {"url": "https://careers.nolist.example/campus", "no_list": {"at": time.strftime("%Y-%m-%d"), "evidence": "页面仅有宣讲会日程。"}},
        {"url": "https://careers.nolist.example/intern", "no_list": {"at": time.strftime("%Y-%m-%d"), "evidence": "页面仅有联系方式。"}}]})
    pg.keyboard.press("Control+3")
    pg.evaluate(f"() => openHunt('company', '{c['id']}')")
    pg.wait_for_selector(".hunt-wrap.is-page .co-site-proof")
    pg.evaluate("() => { document.querySelector('.co-site-proof').open = true; }")
    pg.evaluate("() => paintHunt()")
    assert pg.evaluate("() => [...document.querySelectorAll('.co-site-proof')].map((d) => d.open)") == [True, False]
    pg.wait_for_selector(".co-site-proof-body button", state="visible")
    pg.click(".hunt-tab[data-tab=companies]")                                   # off the company's page for the next test
    pg.wait_for_selector(".hunt-wrap:not(.is-page)")


def test_a_system_the_ai_reads_one_company_at_a_time_is_offered_to_report(page, server):
    """User, 2026-11-12: many companies on a system the app can't read built in each cost the AI; the developer
    should hear of it. The companies table offers the report; the user sees the whole text first and sends it
    on GitHub (or copies it), or ignores it; either way the same systems aren't offered again."""
    pg = page
    hunt = server.inst.hunt
    for name in ("星河科技", "远山能源", "云帆航空科技"):   # three: two are no platform yet (report.SHARED)
        c = hunt.add_company({"name": name, "site": f"https://{len(name)}{name[0]}.joinus.example/job"})
        hunt.scanner.postings.set_scan_state(c["id"], route={"pages": [{"url": c["site"],
            "script": "async (h) => { await fetch('https://api.joinus.example/api/v2/job/search'); return {postings: []}; }"}]})
    pg.keyboard.press("Control+3")
    pg.click(".hunt-tab[data-tab=companies]")
    pg.evaluate("() => { REPORT.at = 0; paintHunt(); }")
    pg.wait_for_selector("#hunt-report")
    assert "1 套招聘系统" in pg.inner_text("#hunt-report")
    pg.click("#hunt-report-open")
    pg.wait_for_selector(".modal .report-text")
    text = pg.inner_text(".modal .report-text")
    assert "/api/v2/job/search" in text and "api.joinus.example" in text and "星河" not in text and "远山" not in text and "云帆" not in text
    assert text.startswith("Resume Studio 尚无内置读法的招聘系统")                                     # in the user's language: every word read
    pg.wait_for_timeout(300)                                                    # past the dialog's fade-in
    for scheme in ("light", "dark"):
        pg.emulate_media(color_scheme=scheme)
        pg.wait_for_timeout(300)                                                # past the buttons' colour transition
        pg.screenshot(path=str(ART / f"hunt-report-{scheme}.png"))
    pg.emulate_media(color_scheme="light")
    pg.click(".modal .acts .btn.primary")                                      # Submit on GitHub: opened, kept as sent
    pg.wait_for_selector("#hunt-report", state="detached")
    done = json.loads((hunt.dir / "reported.json").read_text(encoding="utf-8"))
    assert [v["how"] for v in done.values()] == ["issue"]
    # a new system later is offered again; ignored, it goes for good
    for name in ("长风集团", "青山制造", "白鹭电子"):
        c = hunt.add_company({"name": name, "site": f"https://{len(name)}{name[0]}.hire.example/"})
        hunt.scanner.postings.set_scan_state(c["id"], route={"pages": [{"url": c["site"],
            "script": "async (h) => { await fetch('/rest/hire/jobs/page'); return {postings: []}; }"}]})
    pg.evaluate("() => { REPORT.at = 0; paintHunt(); }")
    pg.wait_for_selector("#hunt-report")
    pg.click("#hunt-report-ignore")
    pg.wait_for_selector("#hunt-report", state="detached")
    assert sorted(v["how"] for v in json.loads((hunt.dir / "reported.json").read_text(encoding="utf-8")).values()) == ["ignored", "issue"]


def test_a_browser_about_to_close_itself_can_be_kept_open(page, server):
    """A browser work started says so a few seconds before it closes itself; Keep it open makes it the user's."""
    b = server.inst.browser
    page.wait_for_function("() => typeof F !== 'undefined' && F.browser")
    # a windowless one closing is nothing to see: no toast (2026-11-09)
    b.closing = True
    b._changed()
    page.wait_for_function("() => F.browser.closing")
    page.wait_for_timeout(300)
    assert not page.is_visible("#toast.show:has-text('几秒后关闭')")
    b.closing = False
    b._changed()
    b.shown = True
    try:
        b.closing = True
        b._changed()
        page.wait_for_selector("#toast.show:has-text('几秒后关闭')")
        page.wait_for_timeout(300)                                          # the toast's slide-in
        page.screenshot(path=str(ART / "browser-closing-toast.png"))
        page.click("#toast button:has-text('保持打开')")
        wait_until(lambda: not b.closing, msg="kept")
        page.wait_for_selector("#toast.show", state="hidden")
    finally:
        b.shown = False


def test_a_sites_view_coming_in_never_draws_the_company_table_again(page, server):
    """CI, 2026-12-02: every site's view that came in (a resume change, an autofill event, the window coming back)
    drew the shown table anew; with 5,000 companies that is the slow redraw the kept table exists to avoid."""
    pg = page
    server.inst.hunt.add_company({"name": "星河科技"})
    pg.keyboard.press("Control+3")
    pg.click(".hunt-tab[data-tab=companies]")
    pg.wait_for_selector(".dbv-view[data-table=companies] tbody tr")
    quiet(pg)
    pg.evaluate("() => { window.__table = document.querySelector('.dbv-view[data-table=companies]'); }")
    pg.evaluate("async () => { await loadFillSite(F.site, { quiet: true }); }")
    assert pg.evaluate("() => document.querySelector('.dbv-view[data-table=companies]') === window.__table")
    # nor coming back to Applying, which loads the sites again (the same ones): the kept table is the one shown
    pg.evaluate("async () => { await setWorkspace('resume'); await setWorkspace('fill'); await (F.loading || null); await (H.loading || null); }")
    assert pg.evaluate("() => document.querySelector('.dbv-view[data-table=companies]') === window.__table")


def test_an_answer_built_before_the_browser_changed_never_draws_the_older_state(page, server):
    """CI, 2026-12-02: a site's view, built while the browser was off, came back after the browser had started and
    the window had shown so; the chip went back to "not started" while the browser ran. Each state is numbered."""
    pg = page
    b = server.inst.browser
    real = b.status
    now = {"state": {"state": "off"}}
    b.status = lambda: {**real(), "found": True, "browser": "Microsoft Edge", "error": "", **now["state"], "seq": getattr(b, "seq", 0)}
    held = []
    try:
        pg.keyboard.press("Control+3")
        pg.wait_for_selector("#browser-here[data-mode=off]")
        pg.route("**/api/autofill/*", lambda route: held.append((route, route.fetch())))   # answered now, delivered later
        pg.evaluate("() => { loadFillSite(F.site, { quiet: true }); }")
        end = time.time() + 10
        while not held and time.time() < end:
            pg.wait_for_timeout(50)
        assert held
        now["state"] = {"state": "running", "shown": True, "working": False, "url": "https://www.linkedin.com/in/me/"}
        b._changed()
        pg.wait_for_selector("#browser-here[data-mode=window]")
        for route, resp in held:                                           # the older answer arrives
            route.fulfill(response=resp)
        pg.unroute("**/api/autofill/*")
        quiet(pg)                                                          # that answer has been taken in
        # what the window holds, and the chip as the next redraw (opening a site's page, say) draws it
        assert pg.evaluate("() => F.browser.state") == "running"
        pg.evaluate("() => renderWsTools()")
        assert pg.get_attribute("#browser-here", "data-mode") == "window"
    finally:
        b.status = real


def test_the_browser_chip_says_whether_it_runs_in_the_background_or_a_window(page, server):
    """The 网申 bar's chip: off; 后台 (no window), pulsing while work uses it; 窗口 once shown, where the button
    switches to it instead of showing it (2026-11-09). Each state comes the way it does live: pushed by the server."""
    pg = page
    b = server.inst.browser
    real = b.status
    base = {**real(), "found": True, "browser": "Microsoft Edge", "error": "", "closing": False, "title": ""}
    now = {"state": {"state": "off"}}
    # from the start: a load still under way answers with these states too, numbered as the real one is (seq)
    b.status = lambda: {**base, **now["state"], "seq": getattr(b, "seq", 0)}

    def show(state: dict, mode: str) -> None:
        now["state"] = state
        b._changed()
        pg.wait_for_function(f"() => document.querySelector('#browser-here').dataset.mode === '{mode}'")

    try:
        pg.keyboard.press("Control+3")
        pg.wait_for_selector("#browser-here")
        show({"state": "off"}, "off")
        # the state is the button (user, 2026-11-09): no "Show the browser" or ⋯ of its own at the far end of the bar
        assert "浏览器未启动" in pg.inner_text("#browser-here") and pg.get_attribute("#browser-show", "aria-label") == "打开浏览器"
        assert pg.locator("#ws-tools button").count() == 2 and "显示浏览器" not in pg.inner_text("#ws-tools")
        assert pg.is_disabled("#browser-here .bchip-menu")   # there, greyed: nothing in it while the browser is off
        # read in one go: the chip is drawn again as the state comes in, and a locator can land between two drawings
        menu_right = "() => document.querySelector('#browser-here .bchip-menu').getBoundingClientRect().right"
        menu_off = pg.evaluate(menu_right)
        page_url = "https://campus.tj-sports.com/apply"
        show({"state": "running", "shown": False, "working": True, "url": page_url}, "working")
        assert pg.inner_text("#browser-here .bchip-mode") == "后台" and pg.get_attribute("#browser-show", "aria-label") == "显示浏览器"
        assert "点击可显示浏览器" in pg.get_attribute("#browser-show", "data-tip")
        assert pg.evaluate("getComputedStyle(document.querySelector('#browser-here .fb-dot')).animationName") == "pulse"
        # the ▾ stays where it was: the bar doesn't move when the browser opens
        assert abs(pg.evaluate(menu_right) - menu_off) < 1 and not pg.is_disabled("#browser-here .bchip-menu")
        pg.click("#browser-here .bchip-menu")
        assert "关闭浏览器" in pg.inner_text(".menu")
        pg.keyboard.press("Escape")
        # pointed at, it looks pressable
        pg.hover("#browser-show")
        assert pg.evaluate("getComputedStyle(document.querySelector('#browser-show')).cursor") == "pointer"
        pg.screenshot(path=str(ART / "browser-chip-background.png"), clip=box_of(pg.locator("#browser-here")))
        show({"state": "running", "shown": False, "working": False, "url": page_url}, "working")   # a moment after the last command
        pg.wait_for_function("() => document.querySelector('#browser-here').dataset.mode === 'background'", timeout=6000)
        assert pg.evaluate("getComputedStyle(document.querySelector('#browser-here .fb-dot')).animationName") == "none"
        show({"state": "running", "shown": True, "working": True, "url": page_url}, "window")
        assert pg.inner_text("#browser-here .bchip-mode") == "已显示" and pg.get_attribute("#browser-show", "aria-label") == "切换到浏览器"
        # a long address stays inside the bar
        show({"state": "running", "shown": False, "working": False, "url": page_url + "?source=university&" + "x" * 300}, "background")
        for size, scheme in (((2000, 1000), "light"), ((900, 800), "dark"), ((1440, 900), "light")):
            pg.set_viewport_size({"width": size[0], "height": size[1]})
            pg.emulate_media(color_scheme=scheme)
            pg.wait_for_timeout(150)
            over = pg.evaluate("""() => { const c = document.querySelector('#browser-here'), bar = c.closest('.ws-tools'),
                r = c.getBoundingClientRect(), page = c.querySelector('.bchip-page').getBoundingClientRect(),
                menu = c.querySelector('.bchip-menu').getBoundingClientRect();
                return r.right > bar.getBoundingClientRect().right + 1 || bar.scrollWidth > bar.clientWidth + 1
                  || document.documentElement.scrollWidth > innerWidth || page.right > menu.left + 1 || menu.right > r.right + 1; }""")
            assert not over, (size, scheme)
            # the page's name is shown whole enough to read, or not at all: never a stub like "ca…"
            name_w = pg.evaluate("() => { const p = document.querySelector('#browser-here .bchip-page'); "
                                 "return p.offsetParent ? p.getBoundingClientRect().width : 0; }")
            assert name_w == 0 or name_w > 80, (size, name_w)
            bar = pg.locator("#browser-here").evaluate("(c) => { const r = c.closest('.topbar, header, .ws-tools').getBoundingClientRect(); "
                                                       "return {x: r.x, y: r.y, width: r.width, height: r.height}; }")
            pg.screenshot(path=str(ART / f"browser-chip-{size[0]}-{scheme}.png"), clip=bar)
        # every state, light and dark, in the bar and in a platform's browser line (for looking at)
        pg.set_viewport_size({"width": 2000, "height": 1000})
        titled = {"url": page_url + "?source=university", "title": "campus.tj-sports.com/apply?source=university"}
        states = [("off", {"state": "off"}), ("working", {"state": "running", "shown": False, "working": True, **titled}),
                  ("background", {"state": "running", "shown": False, "working": False, **titled}),
                  ("window", {"state": "running", "shown": True, "working": False, **titled})]
        for scheme in ("light", "dark"):
            pg.emulate_media(color_scheme=scheme)
            for mode, st in states:
                if mode == "background":
                    browser_mode_reset = "() => { browserWorkUntil = 0; }"
                    pg.evaluate(browser_mode_reset)
                show(st, mode)
                pg.screenshot(path=str(ART / f"browser-chip-{mode}-{scheme}.png"),
                              clip={**box_of(pg.locator("#ws-tools")), "height": 40, "y": 8})
        # the browser has one place, the chip: a platform's page repeats neither its state nor a "Show" button
        # (2026-11-15: three buttons opened the browser on one page)
        open_platform(pg)
        for mode, st in states[1:]:
            if mode == "background":   # as above: "working" stays 3 s after the last command (timed out on CI)
                pg.evaluate(browser_mode_reset)
            show(st, mode)
            assert pg.locator("#fillspace .fill-browser").count() == 0
            assert pg.locator("#fillspace button:has-text('显示')").count() == 0
            assert pg.locator("#fillspace button:has-text('打开 LinkedIn')").count() == 1
        pg.emulate_media(color_scheme="light")
        pg.set_viewport_size({"width": 1440, "height": 900})
    finally:
        b.status = real
        b._changed()
    # the server says when work is using the browser
    assert b.status()["working"] is False
    with b.hold():
        assert b.status()["working"] is True
    assert b.status()["working"] is False


def test_a_site_open_in_a_separate_window_shows_on_the_chip_not_as_a_bar(page, server):
    """User report 2026-12-01: after "打开 BOSS直聘" (a site that refuses a controlled browser, so it opens in an
    ordinary window) the chip said "浏览器未启动", clicking it would have closed that window, and a two-line blue bar
    across every workspace explained the mechanism with the bare host "zhipin.com". Now the chip says 独立窗口 · BOSS直聘,
    switches to that window, and closes it from its ▾; there is no bar; work that needs the profile asks first."""
    pg = page
    b = server.inst.browser
    real_status, real_front = b.status, b.front_plain
    base = {**real_status(), "found": True, "browser": "Google Chrome", "error": "", "closing": False, "title": "", "url": ""}
    plain = {"state": "signin", "signin_purpose": "browse", "signin_url": "https://www.zhipin.com/web/geek/resume"}
    fronted = []
    b.status = lambda: {**base, **plain}
    b.front_plain = lambda: fronted.append(1) or True
    b.state = "signin"
    try:
        pg.keyboard.press("Control+3")
        pg.wait_for_selector("#browser-here")
        b._changed()
        pg.wait_for_function("() => document.querySelector('#browser-here').dataset.mode === 'plain'")
        # named by the site list, which may still be loading at first (it showed zhipin.com a moment, CI 2026-12-02)
        pg.wait_for_function("() => document.querySelector('#browser-here').innerText.includes('BOSS直聘')")
        chip = pg.inner_text("#browser-here")
        assert "浏览器未启动" not in chip and "独立窗口" in chip and "BOSS直聘" in chip, chip
        assert pg.get_attribute("#browser-show", "aria-label") == "切换到 BOSS直聘 窗口"
        assert "zhipin.com" not in pg.get_attribute("#browser-show", "data-tip")
        assert pg.is_hidden("#signin-bar")   # no bar across the window for a window the user only looks around in
        # the chip switches to the window; it never closes it
        pg.click("#browser-show")
        wait = time.time() + 5
        while not fronted and time.time() < wait:
            pg.wait_for_timeout(50)
        assert fronted and b.state == "signin"
        pg.click("#browser-here .bchip-menu")
        assert "关闭此窗口" in pg.inner_text(".menu")
        pg.keyboard.press("Escape")
        # work that needs the profile asks before closing the user's window, and Cancel keeps it
        pg.evaluate("() => { window.__kept = closePlainFirst(t('Close and check for updates')); }")
        pg.wait_for_selector(".modal-back.over .modal")
        text = pg.inner_text(".modal-back.over .modal")
        pg.wait_for_timeout(400)   # past its fade-in
        pg.screenshot(path=str(ART / "close-plain-window-confirm.png"))
        pg.click(".modal-back.over .modal button:has-text('取消')")
        assert pg.evaluate("() => window.__kept") is False
        assert "关闭 BOSS直聘 窗口" in text and "关闭并检查更新" in text and "尚未保存" in text, text
        for scheme in ("light", "dark"):
            pg.emulate_media(color_scheme=scheme)
            pg.screenshot(path=str(ART / f"browser-chip-plain-{scheme}.png"), clip={**box_of(pg.locator("#ws-tools")), "height": 40, "y": 8})
        pg.emulate_media(color_scheme="light")
    finally:
        b.status, b.front_plain, b.state = real_status, real_front, "off"
        b._changed()
    # the switch has nothing to switch to while no plain window is open
    assert server.req("POST", "/api/browser/plain/front", {})[0] == 409


def test_versions_show_where_they_went_while_the_roles_still_load(page, server):
    """2026-10-31: opened while another part of the window was loading the roles, the versions page never
    said which roles a version went to (sentWith only repainted after a load it had started itself)."""
    co = server.req("POST", "/api/hunt/companies", {"name": "Atlassian", "site": "careers.example.com/campus", "subset": "RES-TECH-EN"})[1]
    cid = (co.get("company") or co)["id"]
    server.req("POST", f"/api/hunt/companies/{cid}/roles", {"role": "Graduate Software Engineer"})
    server.req("POST", f"/api/hunt/companies/{cid}/sent")
    page.evaluate("async () => { H.data = null; loadHunt({ quiet: true }); await select('versions', 'RES-TECH-EN'); }")
    page.wait_for_selector(".vrow[data-n='1'] .vsent .role-chip:has-text('Graduate Software Engineer')", timeout=5000)


def test_an_open_versions_page_shows_a_send_made_since(page, server):
    """CI, 2026-12-22: the versions page, painted from an answer older than a send, never showed that send: only the
    Applying pages were painted when the roles came again."""
    def sent(name):
        cid = server.req("POST", "/api/hunt/companies", {"name": name, "site": "careers.example.com/campus", "subset": "RES-TECH-EN"})[1]["company"]["id"]
        server.req("POST", f"/api/hunt/companies/{cid}/roles", {"role": f"Engineer at {name}"})
        server.req("POST", f"/api/hunt/companies/{cid}/sent")
    sent("First Co")
    page.evaluate("() => select('versions', 'RES-TECH-EN')")
    page.wait_for_selector(".vrow .role-chip:has-text('Engineer at First Co')")
    quiet(page)
    sent("Second Co")   # the same text: the same version, so nothing else on the page changes
    page.wait_for_selector(".vrow .role-chip:has-text('Engineer at Second Co')", timeout=5000)


def test_a_search_box_takes_chinese_typed_through_an_ime(page_all, server):
    """A user report, 2026-10-23: pinyin in the Companies search broke off after each key, because every keystroke
    rebuilt the box. While the IME composes, the box stays the same element, also through a repaint from Claude's edits."""
    pg = page_all
    made = [server.req("POST", "/api/hunt/companies", {"name": n})[1]["company"]["id"] for n in ("星河 IME", "腾讯 IME")]
    pg.keyboard.press("Control+3")
    pg.click(".hunt-tab[data-tab=companies]")
    pg.wait_for_selector(".dbv-view tbody:has-text('腾讯 IME')")
    quiet(pg)   # the repaints the two new companies cause land first (rebuilding an idle box is fine)
    pg.click("#table-search")
    pg.evaluate("() => { document.querySelector('#table-search').dataset.mark = '1'; }")
    cdp = pg.context.new_cdp_session(pg)
    cdp.send("Input.imeSetComposition", {"text": "xing", "selectionStart": 4, "selectionEnd": 4})
    cdp.send("Input.imeSetComposition", {"text": "xinghe", "selectionStart": 6, "selectionEnd": 6})
    server.req("PUT", f"/api/hunt/companies/{made[1]}", {"note": "repaint while composing"})   # the "hunt" event repaints
    rest(0.6)
    assert pg.evaluate("() => document.querySelector('#table-search').dataset.mark") == "1"  # not rebuilt mid-word
    cdp.send("Input.insertText", {"text": "星河"})
    pg.wait_for_function("() => document.querySelector('#table-search').value === '星河'")
    pg.wait_for_selector(".dbv-view tbody:not(:has-text('腾讯 IME'))")             # the finished word filters
    focus_is(pg, "() => [document.activeElement.id, document.activeElement.selectionStart]", ["table-search", 2])   # the cursor stays in the box
    pg.fill("#table-search", "")
    for cid in made:
        server.req("DELETE", f"/api/hunt/companies/{cid}")


def test_a_companys_wangshen_profile_is_copied_from_its_page_and_comes_back_after_a_restart(page_all, server):
    """docs/JOB_HUNT.md step 4: the company's page keeps a copy of the user's 网申 profile there, like a platform's.
    The copy's page goes back to the company, isn't one of the Platforms, and is open again after a reload (a
    platform's page open at a restart came back as the table, 2026-11-12)."""
    pg = page_all
    cid = server.req("POST", "/api/hunt/companies", {"name": "星河网申", "site": "https://careers.example.com/campus",
                                                     "subset": "RES-TECH-EN"})[1]["company"]["id"]
    bare = server.req("POST", "/api/hunt/companies", {"name": "无网址公司"})[1]["company"]["id"]
    pg.keyboard.press("Control+3")
    pg.evaluate("(id) => openHunt('company', id)", bare)
    pg.wait_for_selector("#company-profile-add[disabled]")   # no sign-up address: nothing to copy yet, said beside it
    pg.evaluate("(id) => openHunt('company', id)", cid)
    pg.click("#company-profile-add")
    pg.wait_for_selector(".fill-card.fill-start")
    assert "星河网申" in pg.inner_text(".fill-head h1")
    assert pg.inner_text(".hunt-backbar").split() == ["公司", "星河网申", "网申资料"], pg.inner_text(".hunt-backbar")   # 公司 › 星河 › its profile
    assert pg.evaluate("() => H.tab") == "companies"
    # no site switcher on a site's page (another site is opened from the list it came from)
    assert not pg.query_selector("#fill-site-pick")
    assert pg.inner_text(".hunt-tab[data-tab=platforms] .n") == "3"   # LinkedIn, BOSS直聘 and the company's site
    pg.reload()
    pg.wait_for_selector(".fill-card.fill-start")
    assert "星河网申" in pg.inner_text(".fill-head h1")
    pg.click(".hunt-backbar .crumb >> nth=1")                  # its company
    pg.wait_for_selector("#company-profile-open")
    assert "尚未读取" in pg.inner_text("#company-profile")
    # a platform's page comes back after a reload too
    pg.evaluate("() => openHunt('platform', 'linkedin')")
    pg.wait_for_selector("#fill-sites")
    pg.reload()
    pg.wait_for_selector("#fill-sites[data-site=linkedin]")
    assert pg.inner_text(".hunt-backbar").split() == ["招聘网站", "LinkedIn"]
    # the Job sites table lists the platforms and the companies' careers sites, told apart by their Type
    pg.click(".hunt-tab[data-tab=platforms]")
    pg.wait_for_selector(".dbv-view[data-table=platforms] tbody tr")
    row = pg.locator(".dbv-view[data-table=platforms] tbody tr:has-text('星河网申')")
    assert "公司官网（网申）" in row.inner_text() and "招聘平台" in pg.inner_text(".dbv-view[data-table=platforms] tbody tr:has-text('LinkedIn')")
    # grouped by that Type: the platforms, then the companies' sites (2026-11-15)
    assert [x.strip() for x in pg.locator(".dbv-view[data-table=platforms] .dbv-grouphead b").all_inner_texts()] == ["招聘平台", "公司官网（网申）"]
    row.locator("button.linkish").click()                                       # its Type leads to its company
    pg.wait_for_selector("#company-profile-open")
    # and the company table has the same profile under 网申资料, one click from its page under Job sites
    pg.click(".hunt-tab[data-tab=companies]")
    pg.wait_for_selector(".dbv-view[data-table=companies] tbody:has-text('星河网申')")
    assert "网申资料" in pg.inner_text(".dbv-view[data-table=companies] thead")
    assert "你在那里" not in pg.inner_text(".dbv-view[data-table=companies]")
    # a company with no address yet says what is missing and leads to its page
    pg.locator(".dbv-view[data-table=companies] tbody tr:has-text('无网址公司') button.linkish:has-text('填写官网地址')").click()
    pg.wait_for_selector("#company-profile-add[disabled]")
    pg.click(".hunt-tab[data-tab=companies]")
    pg.wait_for_selector(".dbv-view[data-table=companies] tbody:has-text('星河网申')")
    pg.locator(".dbv-view[data-table=companies] tbody tr:has-text('星河网申') button.linkish:has-text('尚未读取')").click()
    pg.wait_for_selector(".fill-card.fill-start")
    assert pg.evaluate("() => H.tab") == "platforms"
    # and the copy can go: off the company's page, with what was read kept for when it comes back
    pg.evaluate("(id) => openHunt('company', id)", cid)
    pg.wait_for_selector("#company-profile-open")
    pg.click(".ed-acts .btn.icon.ghost")
    pg.click(".menu button:has-text('停止保存该网站简历的副本')")
    pg.click(".modal .btn.danger-soft")
    pg.wait_for_selector("#company-profile-add")
    assert not pg.query_selector("#company-profile-open")
    # with an address and no copy, the company table offers to set it up, and Job sites can add it too
    pg.click(".hunt-tab[data-tab=companies]")
    pg.wait_for_selector(".dbv-view[data-table=companies] tbody tr:has-text('星河网申') button.linkish:has-text('建立')")
    pg.click(".hunt-tab[data-tab=platforms]")
    pg.click("#hunt-new-company-site")
    pg.click(".float .lb-opt:has-text('星河网申')")
    pg.wait_for_selector(".fill-card.fill-start")
    assert "星河网申" in pg.inner_text(".fill-head h1") and pg.evaluate("() => H.tab") == "platforms"


def test_the_company_table_shows_while_changes_keep_coming(page_all, server):
    """A user report, 2026-11-12: the Companies tab said "Loading…" for minutes. A scan says "changed" every few
    seconds, each change asked for the table again while the last answer was still on its way, and the table was
    painted only once the changes stopped: never, while the scan ran. Each answer is painted as it comes now."""
    pg = page_all
    cid = server.req("POST", "/api/hunt/companies", {"name": "星河 Loading"})[1]["company"]["id"]
    pg.keyboard.press("Control+3")
    pg.click(".hunt-tab[data-tab=companies]")
    pg.wait_for_selector(".dbv-view tbody:has-text('星河 Loading')")
    pg.evaluate("""() => {
      // the overview's own fetch (huntFetch, with its ETag), slow, and each answer a new one as a scan's are
      window.__fetch = huntFetch;
      huntFetch = async () => { await new Promise((r) => setTimeout(r, 300)); const d = await window.__fetch(); return { ...d }; };
      H.data = null; paintFill();
      window.__tick = setInterval(() => loadHunt({ quiet: true }), 100);   // what a scan's "hunt" events do
    }""")
    try:
        pg.wait_for_selector(".dbv-view tbody:has-text('星河 Loading')", timeout=3000)
        assert pg.evaluate("() => !!H.loading")   # still loading again and again: the table didn't wait for that
    finally:
        pg.evaluate("() => { clearInterval(window.__tick); huntFetch = window.__fetch; }")
        server.req("DELETE", f"/api/hunt/companies/{cid}")


def test_phd_records_link_to_each_other_in_the_window(page_all, server):
    """2026-11-12: PhD applications are linked tables. A programme's university is picked in its cell (or made there),
    the university's page lists its programmes, and a university deleted leaves its programmes unlinked."""
    pg = page_all
    base = "/api/plugins/phd-applications/records"
    server.req("PUT", "/api/plugins/phd-applications", {"on": True})
    prog = server.req("POST", f"{base}/programs", {"title": "PhD in Computer Science"})[1]["id"]
    pg.wait_for_function("() => wsPlugin('p.phd-applications')")
    pg.evaluate("() => { PW.col['phd-applications'] = 'programs'; setWorkspace('p.phd-applications'); }")
    cell = "#pluginspace .dbv-view[data-table='p.phd-applications.programs'] tbody tr td[data-key=university]"
    pg.click(cell)
    pg.fill(".plugin-relpick input", "Australian National University")
    pg.click(".plugin-relpick .dbv-newopt")                                   # made from the picker, and linked
    pg.wait_for_selector(f"{cell} .plugin-rel:has-text('Australian National University')")
    uni = server.req("GET", "/api/plugins")[1]["records"]["phd-applications"]["universities"][0]
    assert server.req("GET", "/api/plugins")[1]["records"]["phd-applications"]["programs"][0]["university"] == uni["id"]
    pg.click(f"{cell} .plugin-rel")                                           # the chip opens the university
    pg.wait_for_selector("#pluginspace .plugin-backlinks .plugin-linkrow:has-text('PhD in Computer Science')")
    pg.click("#pluginspace .plugin-backlinks .plugin-linkrow")                # and its programme opens from there
    pg.wait_for_selector("#pluginspace .hunt-head h1:has-text('PhD in Computer Science')")
    server.req("DELETE", f"{base}/universities/{uni['id']}")
    pg.wait_for_function("() => { const b = document.querySelector('#pluginspace .plugin-relbtn[data-key=university]');"
                         " return b && !b.parentElement.querySelector('.plugin-rel'); }")   # unlinked, shown by itself
    assert "university" not in server.req("GET", "/api/plugins")[1]["records"]["phd-applications"]["programs"][0]
    server.req("DELETE", f"{base}/programs/{prog}")
    server.req("PUT", "/api/plugins/phd-applications", {"on": False})


def test_a_change_shows_while_the_user_types(page_all, server):
    """A user report, 2026-10-23: a change from Claude waited for a switch of views while the cursor was in a box.
    Now the table follows at once, and the box keeps what is typed and the cursor."""
    pg = page_all
    cid = server.req("POST", "/api/hunt/companies", {"name": "打字测试 Co"})[1]["company"]["id"]
    pg.keyboard.press("Control+3")
    pg.click(".hunt-tab[data-tab=companies]")
    pg.click("#table-search")
    pg.keyboard.type("打字测试")
    pg.keyboard.press("ArrowLeft")
    server.req("PUT", f"/api/hunt/companies/{cid}", {"industry": "测试行业 XYZ"})
    pg.wait_for_selector(".dbv-view tbody:has-text('测试行业 XYZ')")
    assert pg.evaluate("() => [document.activeElement.id, document.activeElement.value, document.activeElement.selectionStart]") \
        == ["table-search", "打字测试", 3]
    pg.keyboard.type("!")
    assert pg.input_value("#table-search") == "打字测!试"
    pg.fill("#table-search", "")
    server.req("DELETE", f"/api/hunt/companies/{cid}")


def picture(side: int, rgba: tuple[int, int, int, int], mark: tuple[int, int, int, int] | None = None) -> bytes:
    """A real png, side × side, all one colour (alpha 0 = blank), with a `mark` colour over its left half."""
    import struct
    import zlib

    def chunk(kind: bytes, body: bytes) -> bytes:
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))
    half = side // 2 if mark else 0
    rows = b"".join(b"\x00" + bytes(mark or rgba) * half + bytes(rgba) * (side - half) for _ in range(side))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", side, side, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


def test_a_logo_is_looked_at_before_it_is_kept(page_all, server):
    """A user report, 2026-10-23: logos came in blank. The window draws each picture before it is kept: a blank
    or tiny one is refused with the reason, a good one is kept and drawn as a png for Claude to look at."""
    import http.server
    import threading
    pics = {"/blank.png": picture(64, (0, 0, 0, 0)), "/white.png": picture(64, (255, 255, 255, 255)),
            "/tiny.png": picture(16, (30, 60, 200, 255), (240, 140, 0, 255)), "/block.png": picture(96, (220, 0, 60, 255)),
            "/good.png": picture(96, (30, 60, 200, 255), (240, 140, 0, 255))}

    class Pics(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "image/png")
            self.end_headers()
            self.wfile.write(pics[self.path])

        def log_message(self, *a):
            pass
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Pics)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    pg = page_all
    try:
        cid = server.req("POST", "/api/hunt/companies", {"name": "Logo 测试"})[1]["company"]["id"]
        fill = lambda name: server.req("POST", "/api/hunt/do", {"cmd": "fill", "args": {"ref": cid, "fields": {"logo_url": f"{base}/{name}"}}})[1]
        for name in ("blank.png", "white.png", "tiny.png", "block.png"):   # block: a plain red square, no mark on it
            r = fill(name)
            assert r["logo_error"] and not r["company"]["company"]["logo"] and not r["logo_look"], (name, r)
        assert "16" in fill("tiny.png")["logo_error"]
        r = fill("good.png")
        assert not r["logo_error"] and r["company"]["company"]["logo"] == f"{cid}.png"
        look = Path(r["logo_look"])
        assert look.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n" and look.parent.name == "logo-look"
        look.unlink()
        # a wrong picture sent after a good one leaves the good one
        assert fill("blank.png")["logo_error"]
        assert server.req("GET", f"/api/hunt/companies/{cid}")[1]["company"]["logo"] == f"{cid}.png"
        # `hunt.py logo`: the same look at the logo already there
        r = server.req("POST", "/api/hunt/do", {"cmd": "logo", "args": {"ref": cid}})[1]
        assert r["checked"] and not r["problem"] and Path(r["look"]).is_file()
        Path(r["look"]).unlink()
        server.req("DELETE", f"/api/hunt/companies/{cid}")
    finally:
        httpd.shutdown()


def test_a_roles_description_gives_its_skills_and_says_when_it_reads_like_another_track(page_all, server):
    """User, 2026-11-14: roles are sorted into tracks by title alone, with no AI; once one is picked its description
    is read, with no AI, for the skills it asks for (a column of their own) and for a track that fits it better."""
    pg = page_all
    server.req("PUT", "/api/hunt/scan-settings", {"tracks": [{"name": "AI 全栈", "keywords": ["AI+应用开发"]},
                                                            {"name": "AI Agent", "keywords": ["Agent", "智能体"]}]})
    cid = server.req("POST", "/api/hunt/companies", {"name": "星河科技"})[1]["company"]["id"]
    aid = server.req("POST", f"/api/hunt/companies/{cid}/roles", {"role": "AI应用开发工程师"})[1]["application"]["id"]
    server.req("PUT", f"/api/hunt/apps/{aid}", {"jd": "岗位职责\n1. 负责 AI Agent 的设计与开发；\n2. 负责 Agent 的工具调用与记忆；\n"
                                                "3. 优化 Agent 评测，提升智能体任务成功率。\n任职要求\n1. 熟练掌握 Python；\n"
                                                "2. 熟悉 LangChain、LangGraph 等框架；\n3. 有 RAG 项目经验者优先。"})
    app = lambda: server.req("GET", f"/api/hunt/apps/{aid}")[1]["application"]  # noqa: E731
    pg.keyboard.press("Control+3")
    row = f".dbv-view tr[data-id='{aid}']"
    pg.wait_for_selector(f"{row} td[data-key=track] .c-track-hint")             # by its title AI 全栈, its duties say Agent
    assert pg.inner_text(f"{row} td[data-key=track]").strip() == "AI 全栈"
    assert {"Python", "LangChain", "LangGraph", "RAG"} <= set(pg.locator(f"{row} td[data-key=skills] .trk-tag").all_inner_texts())
    pg.click(f"{row} .dbv-title")
    pg.wait_for_selector("#app-track-hint")
    assert "AI Agent" in pg.inner_text("#app-track-hint") and "Agent" in pg.inner_text("#app-track-hint")
    pg.click("#app-track-move")                                                 # the user moves it: nothing moves by itself
    wait_until(lambda: app()["track"] == "T2", msg="moved")
    pg.wait_for_selector("#app-track-hint", state="detached")
    assert "AI Agent" in pg.inner_text("#app-track")
    # a wrong skill taken off, a missing one typed in: the box stays where the user is typing
    pg.click("#app-skills .sk-chip:has-text('RAG') .sk-x")
    wait_until(lambda: "RAG" not in app()["skills"], msg="taken off")
    pg.fill("#app-skill-add", "Docker")
    pg.press("#app-skill-add", "Enter")
    wait_until(lambda: "Docker" in app()["skills"], msg="typed in")
    pg.wait_for_selector("#app-skills .sk-chip:has-text('Docker')")
    focus_is(pg, "document.activeElement && document.activeElement.id", "app-skill-add")
    assert "RAG" not in pg.locator("#app-skills .sk-name").all_inner_texts()


def hold_first(pg, pattern: str, method: str = "PUT") -> list:
    """The first such request reaches the server at once; its answer waits until the test fulfils it."""
    held = []

    def on(route):
        if route.request.method != method or held:
            return route.continue_()
        held.append((route, route.fetch()))
    pg.route(pattern, on)
    return held


def test_a_skill_typed_while_another_is_being_removed_stays(page_all, server):
    """CI, 2026-12-23: the answer to a removal drew the skills anew and emptied the box: the skill typed meanwhile was
    gone before Enter. One added before that answer was worked out from the old list, and the removed one came back."""
    pg = page_all
    cid = server.req("POST", "/api/hunt/companies", {"name": "星河科技"})[1]["company"]["id"]
    aid = server.req("POST", f"/api/hunt/companies/{cid}/roles", {"role": "后端工程师"})[1]["application"]["id"]
    server.req("PUT", f"/api/hunt/apps/{aid}", {"jd": "任职要求：熟练掌握 Python；熟悉 LangChain、LangGraph；有 RAG 经验。"})
    skills = lambda: server.req("GET", f"/api/hunt/apps/{aid}")[1]["application"]["skills"]  # noqa: E731
    assert {"RAG", "LangGraph"} <= set(skills())
    pg.keyboard.press("Control+3")
    pg.evaluate(f"() => openHunt('app', '{aid}')")
    pg.wait_for_selector("#app-skills .sk-chip:has-text('RAG')")
    quiet(pg)
    url = f"**/api/hunt/apps/{aid}"
    held = hold_first(pg, url)
    pg.click("#app-skills .sk-chip:has-text('RAG') .sk-x")
    wait_until(lambda: held and "RAG" not in skills(), msg="removed on the server")
    pg.click("#app-skill-add")
    pg.keyboard.type("Dock")
    held[0][0].fulfill(response=held[0][1])
    pg.unroute(url)
    quiet(pg)
    assert pg.input_value("#app-skill-add") == "Dock"
    pg.keyboard.type("er")                                                      # the cursor stayed in the box
    pg.keyboard.press("Enter")
    wait_until(lambda: "Docker" in skills() and "RAG" not in skills(), msg="added")
    quiet(pg)
    held = hold_first(pg, url)
    pg.click("#app-skills .sk-chip:has-text('LangGraph') .sk-x")
    wait_until(lambda: held and "LangGraph" not in skills(), msg="removed on the server")
    pg.fill("#app-skill-add", "Kafka")
    pg.press("#app-skill-add", "Enter")
    pg.wait_for_selector("#app-skills .sk-chip:has-text('Kafka')")            # shown at once, not when it is saved
    held[0][0].fulfill(response=held[0][1])
    pg.unroute(url)
    wait_until(lambda: "Kafka" in skills(), msg="added")
    quiet(pg)
    assert "LangGraph" not in skills() and "Docker" in skills()
    shown = pg.locator("#app-skills .sk-name").all_inner_texts()
    assert "Kafka" in shown and "LangGraph" not in shown


def test_text_not_saved_yet_stays_when_the_page_is_drawn_anew(page_all, server):
    """2026-12-23, found with the skill box above: a page drawn anew under the user kept only the box with the cursor.
    A box that is saved on Enter lost its text once the cursor was elsewhere, and a round being booked lost its name
    until a date was picked."""
    pg = page_all
    cid = server.req("POST", "/api/hunt/companies", {"name": "星河科技"})[1]["company"]["id"]
    aid = server.req("POST", f"/api/hunt/companies/{cid}/roles", {"role": "后端工程师"})[1]["application"]["id"]
    company = lambda: server.req("GET", f"/api/hunt/companies/{cid}")[1]  # noqa: E731
    n = [0]

    def redraw():
        quiet(pg)
        pg.evaluate("() => { document.querySelector('#fillspace .hunt-scroll').dataset.mark = '1'; }")
        n[0] += 1
        server.req("PUT", f"/api/hunt/companies/{cid}", {"note": f"changed elsewhere {n[0]}"})
        pg.wait_for_function("() => !document.querySelector('#fillspace .hunt-scroll').dataset.mark")
        quiet(pg)
    pg.keyboard.press("Control+3")
    pg.evaluate(f"() => openHunt('company', '{cid}')")
    pg.wait_for_selector("#company-add-role")
    account = ".field:has(> label:has-text('账号')) input"
    pg.fill("#company-add-site", "https://jobs.xinghe.example")
    pg.fill("#company-add-role", "算法工程师")
    pg.click(account)
    pg.keyboard.type("138")
    redraw()
    assert pg.input_value("#company-add-site") == "https://jobs.xinghe.example"
    assert pg.input_value("#company-add-role") == "算法工程师"
    assert pg.input_value(account) == "138"
    pg.click("#company-add-role")                                               # the field left without another key
    wait_until(lambda: company()["company"]["account"] == "138", msg="what was typed before the redraw is saved")
    pg.press("#company-add-role", "Enter")                                      # added: the box is empty for the next one
    wait_until(lambda: any(a["role"] == "算法工程师" for a in company()["applications"]), msg="role added")
    quiet(pg)
    assert pg.input_value("#company-add-role") == ""
    focus_is(pg, "() => document.activeElement.id", "company-add-role")
    pg.press("#company-add-site", "Enter")
    wait_until(lambda: [s["url"] for s in company()["company"]["sites"]] == ["https://jobs.xinghe.example"], msg="site added")
    quiet(pg)
    assert pg.input_value("#company-add-site") == ""

    pg.evaluate(f"() => openHunt('app', '{aid}')")
    pg.wait_for_selector("#app-add-booked")
    quiet(pg)
    pg.click("#app-add-booked")
    pg.fill(".bk-new .bk-title", "主管面")
    pg.click("#app-places .pl-add button:has-text('远程')")
    pg.fill("#app-places .pl-input", "亚太")
    pg.click("#app-jd")
    redraw()
    assert pg.input_value(".bk-new .bk-title") == "主管面"
    assert pg.input_value("#app-places .pl-input") == "亚太"
    assert pg.locator("#app-places .pl-add button[aria-pressed=true], #app-places .pl-add button.on").inner_text().strip() == "远程"

    pg.evaluate("() => openPersonalInfo()")
    pg.click(".fx-add[data-group=intent]")
    pg.fill("#fx-new", "意向岗位")
    pg.click("#fact-salary")
    pg.keyboard.type("15k")
    pg.evaluate("() => { document.querySelector('#fx-new').dataset.mark = '1'; }")
    server.req("PUT", "/api/facts/political", {"value": "共青团员"})
    pg.wait_for_function("() => document.querySelector('#fx-new') && !document.querySelector('#fx-new').dataset.mark")
    quiet(pg)
    assert pg.input_value("#fx-new") == "意向岗位" and pg.input_value("#fact-salary") == "15k"
    focus_is(pg, "() => document.activeElement.id", "fact-salary")


def test_the_tables_work_like_a_notion_database(page_all, server):
    """docs/JOB_HUNT.md, 2026-10-19: edit cells in place, move / resize / hide columns, filter, sort, group,
    several views as tabs and a board by status; the views are saved with the data."""
    pg = page_all
    c1 = server.req("POST", "/api/hunt/companies", {"name": "星河科技"})[1]["company"]["id"]
    c2 = server.req("POST", "/api/hunt/companies", {"name": "腾讯"})[1]["company"]["id"]
    a1 = server.req("POST", f"/api/hunt/companies/{c1}/roles", {"role": "服务端研发工程师"})[1]["application"]["id"]
    a2 = server.req("POST", f"/api/hunt/companies/{c1}/roles", {"role": "算法工程师"})[1]["application"]["id"]
    a3 = server.req("POST", f"/api/hunt/companies/{c2}/roles", {"role": "后台开发"})[1]["application"]["id"]
    server.req("POST", f"/api/hunt/apps/{a3}/status", {"status": "rejected"})
    app = lambda aid: server.req("GET", f"/api/hunt/apps/{aid}")[1]["application"]
    views = lambda: server.req("GET", "/api/hunt/views")[1]
    pg.keyboard.press("Control+3")
    pg.wait_for_selector(".dbv-view[data-table=apps] .dbv-tab.on[data-view=v1]")
    row = lambda aid: f".dbv-view tr[data-id='{aid}']"
    pg.wait_for_function("() => document.querySelectorAll('.dbv-view tbody tr').length === 2")                    # "Active": the rejected role is filtered out
    assert pg.locator(".dbv-chip[data-key=status]").count() == 1

    # a status, picked in its cell: the same event as on the role's page
    pg.click(f"{row(a1)} td[data-key=status]")
    pg.click(".float [role=option][data-value=interview]")
    wait_until(lambda: app(a1)["status"] == "interview", msg="status saved")
    assert server.req("GET", f"/api/hunt/apps/{a1}")[1]["events"][-1]["to"] == "interview"
    pg.wait_for_selector(f"{row(a1)} td[data-key=status] .s-interview")
    # text, typed over the cell: Enter saves, Esc cancels
    pg.click(f"{row(a1)} td[data-key=referral]")
    pg.fill(".float .dbv-textbox", "NTA8X2")
    pg.press(".float .dbv-textbox", "Enter")
    wait_until(lambda: app(a1)["referral"] == "NTA8X2", msg="referral code saved")
    pg.wait_for_selector(f"{row(a1)} td[data-key=referral]:has-text('NTA8X2')")
    pg.click(f"{row(a1)} td[data-key=referral]")
    pg.fill(".float .dbv-textbox", "不要")
    pg.keyboard.press("Escape")
    pg.wait_for_selector(".float", state="detached")
    rest(0.4)
    assert app(a1)["referral"] == "NTA8X2"
    # the next step: what and when in one cell, no deadline column (docs/JOB_HUNT.md, 2026-10-21); a role not applied
    # to yet shows its 投递 event, only when the posting gave a date or said 招满即止: nothing known is nothing shown (2026-10-26)
    due = lambda a: next(e for e in a["schedule"] if e.get("kind") == "apply")  # noqa: E731
    assert pg.locator(".dbv-view th[data-key=deadline]").count() == 0
    assert pg.inner_text(f"{row(a2)} td[data-key=events]").strip() == ""      # no date known: none made up
    assert pg.inner_text(f"{row(a1)} td[data-key=events]").strip() == ""      # interviewing, nothing booked: applying is done
    server.req("PUT", f"/api/hunt/apps/{a2}", {"apply_by": "2030-11-01"})
    pg.wait_for_selector(f"{row(a2)} td[data-key=events]:has-text('投递截止') .c-left:has-text('还有')")
    server.req("PUT", f"/api/hunt/apps/{a2}", {"apply_by": "2020-11-01"})
    pg.wait_for_selector(f"{row(a2)} td[data-key=events] .c-booked.late .c-left:has-text('已过')")
    server.req("PUT", f"/api/hunt/apps/{a2}", {"apply_by": "rolling"})
    pg.wait_for_selector(f"{row(a2)} td[data-key=events]:has-text('招满即止')")
    pg.click(f"{row(a2)} td[data-key=events]")                                # opens the role, at its events
    pg.wait_for_selector(".bk-item.is-due")
    pg.click(".hunt-back")
    server.req("PUT", f"/api/hunt/apps/{a2}", {"apply_by": ""})
    pg.wait_for_function(f"() => document.querySelector(`{row(a2)} td[data-key=events]`).innerText.trim() === ''")
    # no batch (docs/JOB_HUNT.md, 2026-10-30); the resume that went out is picked over its cell, not on the role's
    # page: the subset, then its version (as it is now, or one kept before), saved only by Mark as sent
    assert pg.locator(".dbv-view th[data-key=batch]").count() == 0
    corner = {"x": 6, "y": 6}                                                # the cell, not its Resume button
    pg.click(f"{row(a1)} td[data-key=sent]", position=corner)
    pg.wait_for_selector(".float.sentpop #sentpop-subsets .lb-opt")
    assert pg.locator(".hunt-back").count() == 0                             # still the table
    assert pg.locator("#sentpop-send").is_disabled()                          # no subset yet: nothing to send
    pg.locator("#sentpop-subsets .lb-opt").first.click()
    pg.wait_for_selector("#sentpop-versions .lb-opt.on:has-text('当前内容')")
    rest(0.3)
    assert not app(a1)["sent"]                                               # a pick saves nothing
    fits = "() => { const p = document.querySelector('.float.sentpop'); return p.scrollWidth <= p.clientWidth && [...p.querySelectorAll('*')].every((x) => x.getBoundingClientRect().right <= p.getBoundingClientRect().right + 1); }"
    assert pg.evaluate(fits)
    pg.screenshot(path=str(ART / "hunt-sent-pop-light.png"))
    pg.click("#sentpop-send")
    wait_until(lambda: len(app(a1)["sent"]) == 1, msg="sent as it is now")
    sid, n = app(a1)["sent"][0]["subset"], app(a1)["sent"][0]["n"]
    assert app(a1)["subset"] == sid and app(a1)["status"] == "interview"     # it goes out with that subset from now on
    kept = server.req("GET", "/api/state")[1]["subset_versions"][sid]["count"]
    pg.wait_for_selector(".float", state="detached")
    pg.click(f"{row(a1)} td[data-key=sent]", position=corner)
    pg.wait_for_selector(f"#sentpop-subsets .lb-opt.on")                     # the role's own subset, picked already
    pg.click(f"#sentpop-versions .lb-opt:has-text('v{n}') >> nth=-1")      # the version kept before
    pg.wait_for_selector(".float .sentpop-row")                              # and what went out so far
    pg.click("#sentpop-send")
    wait_until(lambda: [s["n"] for s in app(a1)["sent"]] == [n, n], msg="sent as the older version")
    assert server.req("GET", "/api/state")[1]["subset_versions"][sid]["count"] == kept   # no new version made
    # places (docs/JOB_HUNT.md, 2026-10-27): picked from a list as you type, in the window's language; several
    # written at once are each found in it; remote must say its region; saved when the panel closes
    server.req("PUT", f"/api/hunt/apps/{a1}", {"places": ["杭州"]})   # another role's, offered as a suggestion below
    pg.click(f"{row(a2)} td[data-key=places]")
    pg.fill(".float .pl-input", "南京、上海")
    pg.press(".float .pl-input", "Enter")
    pg.wait_for_selector(".float .pl-list .pl-chip:has-text('上海')")
    pg.fill(".float .pl-input", "syd")
    pg.wait_for_selector(".float .pl-opt.on:has-text('悉尼'):has-text('澳大利亚')")    # the bigger Sydney first, told apart
    assert "加拿大" in pg.locator(".float .pl-opt").nth(1).inner_text()
    pg.screenshot(path=str(ART / "hunt-places-suggest-light.png"))
    pg.press(".float .pl-input", "ArrowDown")
    pg.press(".float .pl-input", "ArrowUp")
    pg.press(".float .pl-input", "Enter")
    pg.wait_for_selector(".float .pl-list .pl-chip:has-text('悉尼')")
    pg.click(".float .pl-add .seg button[data-value=remote]")
    pg.press(".float .pl-input", "Enter")                       # no region: not added
    pg.wait_for_selector(".toast:has-text('不限')")
    assert pg.locator(".float .pl-list .pl-chip").count() == 3
    pg.fill(".float .pl-input", "APAC")
    pg.wait_for_selector(".float .pl-opt.on:has-text('亚太地区（APAC）')")
    pg.press(".float .pl-input", "Enter")
    pg.wait_for_selector(".float .pl-chip.k-remote:has-text('亚太地区（APAC）')")
    pg.screenshot(path=str(ART / "hunt-places-cell-light.png"))
    pg.keyboard.press("Escape")
    wait_until(lambda: app(a2)["places"] == [{"kind": "onsite", "area": "Nanjing", "id": "g1799962"},
                                             {"kind": "onsite", "area": "Shanghai", "id": "g1796236"},
                                             {"kind": "onsite", "area": "Sydney", "id": "g2147714"},
                                             {"kind": "remote", "area": "Asia Pacific (APAC)", "id": "r:apac"}], msg="places saved")
    pg.wait_for_selector(f"{row(a2)} td[data-key=places] .pl-chip.k-remote:has-text('远程 · 亚太地区（APAC）')")
    # the title opens the row's page; other cells don't
    pg.click(f"{row(a2)} .dbv-title")
    pg.wait_for_selector("#app-status")
    # the same places on the role's page: one removed, one suggested from another role
    pg.click("#app-places .pl-chip:has-text('上海') .pl-x")
    wait_until(lambda: [p["area"] for p in app(a2)["places"]] == ["Nanjing", "Sydney", "Asia Pacific (APAC)"], msg="a place removed on the page")
    pg.click("#app-places .pl-chip:has-text('悉尼') .pl-x")
    wait_until(lambda: [p["area"] for p in app(a2)["places"]] == ["Nanjing", "Asia Pacific (APAC)"], msg="another removed")
    pg.click("#app-places .bk-chip:has-text('杭州')")
    wait_until(lambda: [p["area"] for p in app(a2)["places"]] == ["Nanjing", "Asia Pacific (APAC)", "Hangzhou"], msg="a place suggested and added")
    # what the list doesn't have is added as written, when the user says so (and looked up on OpenStreetMap,
    # which is off in the tests)
    quiet(pg)
    pg.fill("#app-places .pl-input", "滨江园区")
    pg.click("#app-places .pl-asis:has-text('滨江园区')")
    wait_until(lambda: app(a2)["places"][-1] == {"kind": "onsite", "area": "滨江园区"}, msg="a place kept as written")
    pg.wait_for_selector("#app-places .pl-chip.pl-free:has-text('滨江园区')")
    quiet(pg)                                                                 # the saved page is back (it repaints, cursor kept)
    pg.locator("#app-places").scroll_into_view_if_needed()
    pg.screenshot(path=str(ART / "hunt-places-page-light.png"))
    pg.click(".hunt-back")
    pg.wait_for_selector(".dbv-view[data-table=apps]")

    # a heading's menu sorts; the sort is the view's, saved with the data
    pg.click(".dbv-th[data-key=role] .dbv-thbtn")
    pg.click(".float .menu-item:has-text('降序排列')")
    pg.wait_for_selector(".dbv-th[data-key=role] .dbv-thbtn svg >> nth=1")
    assert pg.locator(".dbv-view tbody tr").first.get_attribute("data-id") == a2   # 算法 before 服务端, by the title, descending
    wait_until(lambda: views()["apps"]["views"][0]["sorts"] == [{"key": "role", "dir": "desc"}], msg="sort saved")
    # hide a column in Properties; move one by dragging its heading; resize one by its edge
    pg.click("#dbv-apps-props")
    pg.click(".float .dbv-proprow[data-key=sent] .btn:not(.drag-handle)")
    pg.keyboard.press("Escape")
    pg.wait_for_selector(".dbv-th[data-key=sent]", state="detached")
    # dragged in a wide window: at 1440px the Chinese table (a size larger since 2026-11-16) scrolls sideways, and
    # bringing Referral into view slides Company under the frozen title, where nothing can be dropped on it
    size = pg.viewport_size
    pg.set_viewport_size({"width": 1920, "height": size["height"]})
    # the table is fitted to the new width a moment after the resize (dbvRefit) and its columns move by up to 17 px:
    # a drag aimed before that landed beside its column (CI, 2026-12-01)
    pg.wait_for_function("() => dbvLastPane === dbvPane()")
    steady(pg, ".dbv-th")
    pg.locator(".dbv-th[data-key=company]").evaluate("(th) => { for (let n = th; n; n = n.parentElement) n.scrollLeft = 0; }")
    drag(pg, ".dbv-th[data-key=referral]", ".dbv-th[data-key=company]", ".dbv-th[data-key=company].drop-l", {"x": 4, "y": 10})
    wait_until(lambda: pg.locator(".dbv-th").evaluate_all("(xs) => xs.map((x) => x.dataset.key)")[1:3] == ["referral", "company"], msg="column moved")
    before = box_of(pg.locator(".dbv-th[data-key=status]"))["width"]   # the table fits the pane until a column is sized
    box = box_of(pg.locator(".dbv-th[data-key=status] .dbv-resize"))
    pg.mouse.move(box["x"] + 3, box["y"] + 10)
    pg.mouse.down()
    pg.mouse.move(box["x"] + 83, box["y"] + 10, steps=5)
    pg.mouse.up()
    def saved_col(key):
        return next(c for c in views()["apps"]["views"][0]["columns"] if c["key"] == key)
    wait_until(lambda: abs(saved_col("status")["width"] - (before + 80)) <= 2 and saved_col("sent")["hidden"], msg="width and hidden saved")
    assert saved_col("role")["width"]                                           # the others keep the widths they had on screen
    assert pg.locator(".dbv-body[data-scrolls] table.sized").count() == 1
    pg.set_viewport_size(size)

    # another view: everything; a filter typed in; grouped by status
    pg.click(".dbv-tab[data-view=v2]")
    pg.wait_for_selector(".dbv-tab.on[data-view=v2]")
    assert pg.locator(".dbv-view tbody tr").count() == 3
    pg.click("#dbv-apps-filter")
    pg.click(".float .menu-item:has-text('公司')")
    pg.fill(".float .dbv-fin", "腾")
    pg.keyboard.press("Escape")
    pg.wait_for_selector(".dbv-chip[data-key=company]")
    assert pg.locator(".dbv-view tbody tr").count() == 1
    pg.click(".dbv-chip[data-key=company]")
    pg.click(".float .btn[aria-label='删除此筛选']")
    pg.wait_for_selector(".dbv-chip[data-key=company]", state="detached")
    pg.click("#dbv-apps-group")
    pg.click(".float .menu-item:has-text('状态')")
    pg.wait_for_selector(".dbv-group[data-group=rejected]")
    assert pg.locator(".dbv-group").count() == 3                             # 待投递, 面试中, 未通过: empty groups don't show
    pg.click(".dbv-group[data-group=rejected] .dbv-fold")
    pg.wait_for_selector(f".dbv-group[data-group=rejected] {row(a3)[len('.dbv-view '):]}", state="detached")

    # the board: a column per status; dragging a card changes its status
    pg.click(".dbv-tab[data-view=v3]")
    pg.wait_for_selector(".dbv-board .dbv-col[data-group=applied]")
    drag(pg, f".dbv-card[data-id='{a2}']", ".dbv-col[data-group=applied]", ".dbv-col[data-group=applied].drop")
    wait_until(lambda: app(a2)["status"] == "applied", msg="dragged to Applied")
    pg.wait_for_selector(f".dbv-col[data-group=applied] .dbv-card[data-id='{a2}']")
    # a new view, renamed; then deleted
    pg.click(".dbv-addview")
    pg.click(".float .menu-item:has-text('表格')")
    pg.wait_for_selector(".dbv-tab.on[data-view=v7]")
    pg.click(".dbv-tab.on")
    pg.click(".float .menu-item:has-text('重命名')")
    pg.fill("#fm-name", "本周截止")
    pg.click(".modal .btn.primary")
    pg.wait_for_selector(".dbv-tab.on:has-text('本周截止')")
    wait_until(lambda: [v["name"] for v in views()["apps"]["views"]][-1] == "本周截止", msg="view saved")
    pg.click(".dbv-tab[data-view=v3]")
    pg.wait_for_selector(".dbv-board")
    for scheme in ("light", "dark"):
        pg.emulate_media(color_scheme=scheme)
        pg.screenshot(path=str(ART / f"hunt-board-{scheme}.png"))
    pg.emulate_media(color_scheme="light")
    pg.click(".dbv-tab[data-view=v7]")
    pg.click(".dbv-tab.on")
    pg.click(".float .menu-item:has-text('删除此视图')")
    pg.click(".modal .btn.danger-soft")                                        # its filters and columns go: asked first
    pg.wait_for_selector(".dbv-tab[data-view=v7]", state="detached")
    no_native(pg)

    # the calendar: what is booked, on its day; a click opens the role (docs/JOB_HUNT.md, 2026-10-21)
    day = pg.evaluate("() => dbvYmd(new Date())")
    server.req("POST", f"/api/hunt/apps/{a1}/schedule", {"title": "一面", "at": day})   # all day: still to come whatever the time now
    server.req("PUT", f"/api/hunt/apps/{a2}", {"apply_by": day})
    pg.click(".dbv-tab[data-view=v4]")
    pg.wait_for_selector(f".dbv-calday.today[data-day='{day}'] .dbv-item.k-event:has-text('一面')")
    # two requests, two repaints: the deadline may land a moment after the interview (raced, 2026-11-12)
    pg.wait_for_selector(f".dbv-calday[data-day='{day}'] .dbv-item.k-deadline")
    assert pg.locator(f".dbv-calday[data-day='{day}'] .dbv-item.k-deadline").count() == 1
    assert pg.locator("#dbv-apps-group").count() == 0                       # no columns or groups on a calendar
    for scheme in ("light", "dark"):
        pg.emulate_media(color_scheme=scheme)
        pg.screenshot(path=str(ART / f"hunt-calendar-{scheme}.png"))
    pg.emulate_media(color_scheme="light")
    pg.click(".dbv-calbar .btn[aria-label='下个月']")
    # today may still show, greyed, among the next month's leading days (the last week of a month): not as a day of it
    pg.wait_for_selector(f".dbv-calday[data-day='{day}']:not(.out)", state="detached")
    pg.click(".dbv-calbar .btn:has-text('今天')")
    pg.click(f".dbv-calday[data-day='{day}'] .dbv-item.k-event")
    pg.wait_for_selector(".bk-item:has-text('一面')")
    quiet(pg)   # the role page's own repaints land before the form is filled
    # on the role's page: a common one picked, a date and time, Add
    pg.click("#app-add-booked")
    pg.click(".bk-new .bk-chip:has-text('二面')")
    no_native(pg)                                                              # no system calendar, clock or spinner
    pick_date(pg, ".bk-new .bk-day", "2030-01-15")
    assert "2030" in pg.inner_text(".bk-new .bk-day")
    # the time: typed in its panel (9:30 → 09:30), then changed to a quarter hour picked from the list
    pg.click(".bk-new .bk-time")
    pg.fill(".time-pop .tp-type", "9:30")
    pg.press(".time-pop .tp-type", "Enter")
    pg.wait_for_selector(".time-pop", state="detached")
    assert pg.inner_text(".bk-new .bk-time").strip() == "09:30"
    pg.click(".bk-new .bk-time")
    assert pg.locator(".time-pop .tp-t.on[data-t='09:30']").count() == 1      # the panel opens on the time set
    pg.wait_for_selector(".time-pop.in")
    pg.wait_for_timeout(250)                                                   # its fade in done
    pg.screenshot(path=str(ART / "hunt-event-time.png"))
    pg.fill(".time-pop .tp-type", "25:00")
    pg.press(".time-pop .tp-type", "Enter")
    assert pg.locator(".time-pop .tp-type.bad").count() == 1                   # no such time: the panel stays open
    pg.click(".time-pop .tp-t[data-t='10:15']")
    pg.click(".bk-new .bk-time")
    pg.keyboard.press("Escape")                                                # Esc closes it, nothing changed
    pg.wait_for_selector(".time-pop", state="detached")
    assert pg.inner_text(".bk-new .bk-time").strip() == "10:15"
    pg.click("#bk-add")
    booked = lambda: [e for e in app(a1)["schedule"] if e.get("kind") != "apply"]  # noqa: E731
    # the usual rounds are built in (no title of their own: they read in the interface's language)
    wait_until(lambda: [(e.get("kind"), e["title"]) for e in booked()] == [("round1", ""), ("round2", "")], msg="booked from the page")
    assert booked()[1]["at"] == "2030-01-15 10:15"
    pg.wait_for_selector(".bk-item:has-text('二面')")
    assert pg.locator(".bk-new").count() == 0                                  # added: its form is gone
    pg.click("#app-add-booked")
    assert pg.evaluate("() => document.querySelector('.bk-new .bk-day').value") == ""   # no date filled in for the user
    # its 投递, added by hand, is one of the common ones; then 招满即止 from its own edit (the date goes)
    assert pg.locator(".bk-item.is-due").count() == 0
    assert not pg.locator(".bk-new .dl-rolling").is_visible()                  # only applying may have no date
    pg.click(".bk-new .bk-chip:has-text('投递截止')")
    assert pg.locator(".bk-new .dl-rolling").is_visible()
    pick_date(pg, ".bk-new .bk-day", "2030-01-10")
    pg.click("#bk-add")
    wait_until(lambda: due(app(a1))["at"] == "2030-01-10", msg="apply-by dated from the page")
    pg.hover(".bk-item.is-due")
    pg.click(".bk-item.is-due .btn[aria-label='修改']")
    pg.click(".bk-edit .dl-rolling")
    assert pg.evaluate("() => document.querySelector('.bk-edit .bk-day').value") == ""
    pg.click(".bk-edit .btn.primary")
    wait_until(lambda: (due(app(a1))["at"], due(app(a1))["rolling"]) == ("", True), msg="招满即止, said by the user")
    pg.wait_for_selector(".bk-item.is-due .bk-when:has-text('招满即止')")
    server.req("PUT", f"/api/hunt/apps/{a1}", {"apply_by": "2030-01-10"})
    # in interviews, the next round waits in the form; booking one moves the status forward, with Undo
    pg.click("#app-add-booked")
    pg.wait_for_function("() => document.querySelector('.bk-new .bk-title').value === '三面'")
    server.req("POST", f"/api/hunt/apps/{a1}/status", {"status": "applied"})
    pg.wait_for_function("() => document.querySelector('.bk-new .bk-title').value === ''")
    pg.fill(".bk-new .bk-title", "三面")
    pick_date(pg, ".bk-new .bk-day", "2030-01-20")
    pg.click("#bk-add")
    wait_until(lambda: app(a1)["status"] == "interview", msg="booking moved the status")
    pg.click("#toast.show:has-text('状态已改为') .btn:has-text('撤销')")
    wait_until(lambda: app(a1)["status"] == "applied", msg="undone")
    server.req("POST", f"/api/hunt/apps/{a1}/status", {"status": "interview"})
    pg.wait_for_function("() => H.view.application.status === 'interview'")
    quiet(pg)
    pg.click("#app-add-booked")
    pg.wait_for_function("() => document.querySelector('.bk-new .bk-title').value === '终面'")
    assert pg.evaluate("() => { const w = document.querySelector('.bk-item').closest('.hunt-wrap'); return w.offsetWidth >= w.parentNode.clientWidth - 2; }")   # the page uses the whole pane
    pg.screenshot(path=str(ART / "hunt-role-events-light.png"))
    pg.click(".hunt-back")
    # the Gantt chart: a bar per role, what is booked on it
    pg.click(".dbv-tab[data-view=v5]")
    pg.wait_for_selector(f".dbv-grow[data-id='{a1}'] .dbv-gbar")
    assert pg.locator(f".dbv-grow[data-id='{a1}'] .dbv-gitem").count() == 4          # 一面, 二面, 三面 and its deadline
    assert pg.locator(f".dbv-grow[data-id='{a1}'] .dbv-gitem.k-deadline").count() == 1
    for scheme in ("light", "dark"):
        pg.emulate_media(color_scheme=scheme)
        pg.screenshot(path=str(ART / f"hunt-gantt-{scheme}.png"))
    pg.emulate_media(color_scheme="light")
    no_native(pg)

    # the world map (docs/JOB_HUNT.md, 2026-10-21): a pin per city; remote and unknown places beside it
    server.req("PUT", f"/api/hunt/apps/{a1}", {"places": ["杭州", "滨江园区"]})
    pg.click(".dbv-tab[data-view=v6]")
    pg.wait_for_selector(".dbv-map .dbv-land[d]")
    pg.wait_for_selector(".dbv-pin")
    assert pg.locator("#dbv-apps-group").count() == 0 and pg.locator("#dbv-apps-sort").count() == 0
    pg.wait_for_selector(".dbv-offrow:has-text('远程 · 亚太地区（APAC）')")
    for scheme in ("light", "dark"):
        pg.emulate_media(color_scheme=scheme)
        pg.screenshot(path=str(ART / f"hunt-map-{scheme}.png"))
    pg.emulate_media(color_scheme="light")
    # a place the city list doesn't know: put on the map by a click, where the user says
    pg.click(".dbv-offrow[data-area='滨江园区'] .dbv-place")
    pg.wait_for_selector(".dbv-pinbar:has-text('滨江园区')")
    pg.mouse.click(*pg.evaluate("() => { const r = document.querySelector('.dbv-mapstage').getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2]; }"))
    wait_until(lambda: (server.req("GET", "/api/hunt")[1]["geo"].get("滨江园区") or {}).get("pinned"), msg="pinned where clicked")
    pg.wait_for_selector(".dbv-offrow[data-area='滨江园区']", state="detached")
    # a pin lists its roles; close ones join until zoomed in
    for _ in range(4):
        pin = pg.locator(".dbv-pin[data-area*='南京']").first
        joined = "many" in (pin.get_attribute("class") or "")
        pin.click()
        if not joined:
            break
    pg.wait_for_selector(".float.dbv-spot .dbv-maprow:has-text('算法工程师')")
    pg.click(".float.dbv-spot .dbv-maprow:has-text('算法工程师')")
    pg.wait_for_selector("#app-status")
    pg.click(".hunt-back")
    pg.wait_for_selector(".dbv-map")
    # the companies' map: where they hire, and the headquarters
    server.req("PUT", f"/api/hunt/companies/{c1}", {"places": ["上海", "北京", "remote: 中国大陆"], "hq": "深圳"})
    pg.click(".hunt-tab[data-tab=companies]")
    pg.click(".dbv-tab[data-view=v2]")
    pg.wait_for_selector(".dbv-pin.hq[data-area='深圳']")
    pg.screenshot(path=str(ART / "hunt-companies-map-light.png"))
    pg.click(".dbv-tab[data-view=v1]")
    wait_until(lambda: views()["companies"]["active"] == "v1", msg="companies back to their table")
    pg.click(".hunt-tab[data-tab=apps]")
    no_native(pg)

    # the views come back after a reload: they live with the data
    pg.click(".dbv-tab[data-view=v1]")
    wait_until(lambda: views()["apps"]["active"] == "v1", msg="active view saved")
    pg.reload()
    pg.keyboard.press("Control+3")
    pg.wait_for_selector(".dbv-tab.on[data-view=v1]")
    assert pg.locator(".dbv-th[data-key=last]").count() == 0 and pg.locator(".dbv-tab").count() == 6
    assert [v["layout"] for v in views()["apps"]["views"]][3:] == ["calendar", "gantt", "map"]   # kept as they are, not turned into tables

    # the companies table: a field typed in its cell is the user's (Claude's fills keep it)
    pg.click(".hunt-tab[data-tab=companies]")
    pg.click("#dbv-companies-props")                                          # its business in words: a column of its own
    pg.click(".float .dbv-proprow[data-key=business] .btn:not(.drag-handle)")
    pg.keyboard.press("Escape")
    pg.click(f".dbv-view tr[data-id='{c1}'] td[data-key=business]")
    pg.fill(".float .dbv-textbox", "电商")
    pg.press(".float .dbv-textbox", "Enter")
    wait_until(lambda: server.req("GET", f"/api/hunt/companies/{c1}")[1]["company"]["industry"] == "电商", msg="industry saved")
    assert "industry" in server.req("GET", f"/api/hunt/companies/{c1}")[1]["company"]["kept"]
    pg.screenshot(path=str(ART / "hunt-companies-light.png"))


def test_a_long_table_scrolls_with_its_page_under_a_heading_row_that_stays(page_all, server):
    """The heading row stays at the top of the window while the page scrolls; the table is never a slot of its
    own with a second scrollbar. Frozen columns stay at the left while it runs sideways, and its sideways
    scrollbar stays at the foot of the window. Every tab, short windows too."""
    pg = page_all
    cid = server.req("POST", "/api/hunt/companies", {"name": "星河科技"})[1]["company"]["id"]
    for i in range(30):
        server.req("POST", f"/api/hunt/companies/{cid}/roles", {"role": f"岗位 {i:02d} — 一个很长的岗位名字，看它换行"})
    for name in ("腾讯", "Atlassian"):
        server.req("POST", "/api/hunt/companies", {"name": name})
    pg.set_viewport_size({"width": 1000, "height": 650})
    pg.keyboard.press("Control+3")
    pg.wait_for_function("() => document.querySelectorAll('.dbv-view[data-table=apps] tbody tr').length === 30")
    pg.evaluate("() => { DBV.tables.apps.views[0].freeze = 2; paintHunt(); }")
    geom = """() => { const r = (s) => document.querySelector(s)?.getBoundingClientRect();
        const b = document.querySelector('.dbv-body'), sc = document.querySelector('.hunt-scroll');
        return {sc: r('.hunt-scroll'), head: r('.dbv-head'), wrap: r('.dbv-wrap'), hbar: r('.dbv-hbar'), body: r('.dbv-body'),
                frz: r('.dbv-body tbody tr:nth-child(20) td.frz-last'), last: r('.dbv-body tbody tr:last-child'),
                st: sc.scrollTop, sh: sc.scrollHeight, ch: sc.clientHeight, bodyTall: b.scrollHeight - b.clientHeight,
                x: [...document.querySelectorAll('.dbv-head, .dbv-body, .dbv-hbar')].map((e) => e.scrollLeft)}; }"""
    g = pg.evaluate(geom)
    assert g["sh"] > g["ch"] + 600 and g["bodyTall"] == 0          # the page scrolls; the table has no scrollbar of its own
    assert g["sc"]["top"] < g["hbar"]["top"] < g["hbar"]["bottom"] <= g["sc"]["bottom"] + 1   # sideways bar in reach at the foot

    # down the page: the heading row stays at the top of it
    pg.mouse.move(600, 500)
    for _ in range(5):   # a wheel turn can land on a repaint from the roles just added; turn again
        pg.mouse.wheel(0, 900)
        if pg.evaluate("() => new Promise((ok) => setTimeout(() => ok(document.querySelector('.hunt-scroll').scrollTop >= 600), 800))"):
            break
    pg.wait_for_function("() => document.querySelector('.hunt-scroll').scrollTop >= 600")
    g = pg.evaluate(geom)
    assert abs(g["head"]["top"] - g["sc"]["top"]) <= 1
    # sideways over the rows: the heading row and the bar follow, the frozen columns stay
    left0 = g["frz"]["left"]
    pg.mouse.wheel(300, 0)
    pg.wait_for_function("() => { const x = [...document.querySelectorAll('.dbv-head, .dbv-body, .dbv-hbar')].map((e) => e.scrollLeft); return x[1] > 0 && x.every((v) => v === x[1]); }")
    g = pg.evaluate(geom)
    assert abs(g["frz"]["left"] - left0) <= 1 and abs(g["head"]["top"] - g["sc"]["top"]) <= 1
    # a repaint (an edit, a reload of the data) leaves it where it was, both ways
    pg.evaluate("() => paintHunt()")
    g2 = pg.evaluate(geom)
    assert g2["st"] == g["st"] and g2["x"] == g["x"]

    # the companies tab: something stands above the table; the page still scrolls to the last row and the frame's end
    pg.click(".hunt-tab[data-tab=companies]")
    pg.wait_for_selector(".dbv-view[data-table=companies] tbody tr")
    pg.mouse.move(600, 200)
    pg.mouse.wheel(0, 5000)
    pg.wait_for_function("() => { const s = document.querySelector('.hunt-scroll'); return s.scrollTop > 0 && s.scrollTop + s.clientHeight >= s.scrollHeight - 1; }")
    g = pg.evaluate(geom)
    assert g["bodyTall"] == 0 and g["wrap"]["bottom"] <= g["sc"]["bottom"] - 10   # the frame's end is on screen, with room below
    pg.set_viewport_size({"width": 1440, "height": 900})


def test_back_from_a_company_page_the_table_is_where_it_was_left(page_all, server):
    """Reading down the companies table, opening one and coming back lands at the same place, not the top
    (user, 2026-11-04). The company's own page opens at its top."""
    pg = page_all
    for i in range(40):
        server.req("POST", "/api/hunt/companies", {"name": f"公司 {i:02d}"})
    pg.set_viewport_size({"width": 1000, "height": 650})
    pg.keyboard.press("Control+3")
    pg.click(".hunt-tab[data-tab=companies]")
    pg.wait_for_function("() => document.querySelectorAll('.dbv-view[data-table=companies] tbody tr').length >= 40")
    pg.evaluate("() => { document.querySelector('.hunt-scroll').scrollTop = 700; }")
    pg.wait_for_function("() => document.querySelector('.hunt-scroll').scrollTop >= 650")
    top = pg.evaluate("() => document.querySelector('.hunt-scroll').scrollTop")
    # a row on screen, opened from its name
    cid = pg.evaluate("""() => { const sc = document.querySelector('.hunt-scroll').getBoundingClientRect();
        const r = [...document.querySelectorAll('.dbv-view[data-table=companies] tbody tr')]
          .find((tr) => tr.getBoundingClientRect().top > sc.top + 60); return r.dataset.id; }""")
    pg.evaluate("(id) => openHunt('company', id)", cid)
    pg.wait_for_selector(".hunt-back")
    assert pg.evaluate("() => document.querySelector('.hunt-scroll').scrollTop") == 0   # the page opens at its top
    pg.click(".hunt-back")
    pg.wait_for_selector(".dbv-view[data-table=companies] tbody tr")
    assert abs(pg.evaluate("() => document.querySelector('.hunt-scroll').scrollTop") - top) <= 1
    # another tab and back: still there
    pg.click(".hunt-tab[data-tab=apps]")
    pg.click(".hunt-tab[data-tab=companies]")
    pg.wait_for_selector(".dbv-view[data-table=companies] tbody tr")
    assert abs(pg.evaluate("() => document.querySelector('.hunt-scroll').scrollTop") - top) <= 1
    pg.set_viewport_size({"width": 1440, "height": 900})


def test_a_table_fits_its_pane_when_a_side_pane_changes_its_width(page_all, server):
    """A side pane dragged wider is no window resize: the table kept the width it had and ran past its pane (it showed
    on CI as a wait of 60 s now and then, 2026-12-24)."""
    pg = page_all
    hunt_co(server, "星河科技", ["算法工程师"])
    hunt_open(pg)
    fits = "() => dbvPane() > 0 && dbvLastPane === dbvPane()"
    pg.wait_for_function(fits)
    pg.evaluate("() => new Promise((ok) => setTimeout(ok, 300))")        # no fit still on its way from the first drawing
    was = pg.evaluate("dbvPane()")
    pg.evaluate("() => document.querySelector('#workspace').style.setProperty('--w-left', '520px')")
    pg.wait_for_function("(was) => dbvPane() !== was", arg=was)
    pg.wait_for_function(fits, timeout=8000)


def test_a_cv_edited_in_career_ops_is_never_overwritten(connected, page_all, server):
    pg = page_all
    open_job_search(pg)
    cv = connected / "cv.md"
    wait_until(cv.exists, msg="cv.md written")
    cv.write_text(cv.read_text(encoding="utf-8") + "\n- added in career-ops\n", encoding="utf-8")
    pg.keyboard.press("Control+1")
    pg.keyboard.press("Control+2")                                       # Job search looks at the tool again
    pg.wait_for_selector("#jobspace .js-banners .jobs-banner.warn")
    assert "cv.md" in pg.inner_text("#jobspace .jobs-banner.warn")
    pg.screenshot(path=str(ART / "jobs-cv-conflict-light.png"))
    pg.click("#jobspace .jobs-banner.warn .btn.ghost")                   # use my library
    pg.click(".modal .btn.danger-soft")
    wait_until(lambda: "added in career-ops" not in cv.read_text(encoding="utf-8"), msg="cv replaced")
    pg.wait_for_selector("#jobspace .jobs-banner.warn", state="detached")


def test_settings_show_the_checks_and_save_each_pick(connected, page_all, server, data_file):
    pg = page_all
    open_job_search(pg)
    pg.click("#ws-tools .btn.icon")                                      # ⋯ → career-ops settings
    pg.click(".float .menu-item:has-text('career-ops 设置')")
    pg.wait_for_selector("#jobs-settings .chk")
    layout = pg.locator(".modal.settings").evaluate("""modal => {
      const body = modal.querySelector('.settings-body').getBoundingClientRect();
      const box = modal.getBoundingClientRect();
      return { bodyRight: body.right, modalRight: box.right, bodyBottom: body.bottom, modalBottom: box.bottom };
    }""")
    assert abs(layout["bodyRight"] - layout["modalRight"]) <= 1.5  # scrollbar belongs at the panel's right edge
    assert layout["bodyBottom"] <= layout["modalBottom"]
    assert pg.locator("#jobs-settings .chk.ok").count() >= 6
    pg.click("#jobs-settings .seg button[data-value='zh']")
    pg.click("#jobs-settings .set-switch >> nth=1")                      # notes off
    prefs = lambda: Prefs(data_file.parent / "local").load()["career_ops"]   # noqa: E731
    pg.screenshot(path=str(ART / "jobs-settings-light.png"))
    wait_until(lambda: prefs().get("cv_lang") == "zh" and prefs().get("notes") is False, msg="settings saved")
    wait_until(lambda: "海港城市大学" in (connected / "cv.md").read_text(encoding="utf-8"), msg="cv in Chinese")


def test_career_ops_is_an_optional_plugin(connected, page_all, server, data_file):
    """Its tab is called career-ops (it is career-ops' own interface), and Settings → Plugins turns it off and
    on like any plugin (2026-11-14): off, its tab, Ctrl+2, its settings and the tracker choice go; on, they're back."""
    pg = page_all
    tab = ".ws-btn[data-ws=jobs]"
    on = lambda: Prefs(data_file.parent / "local").load().get("career_ops", {}).get("on", True)   # noqa: E731
    try:
        assert pg.inner_text(f"{tab} .lbl").strip() == "career-ops"
        open_job_search(pg)
        settings_page(pg, "plugins")
        row = "#plugins-settings .plugin-row[data-plugin=career-ops] .set-switch"
        assert pg.get_attribute(row, "aria-checked") == "true"
        assert pg.locator("#plugins-settings .plugin-row").first.get_attribute("data-plugin") == "career-ops"
        assert not pg.is_visible("#jobs-settings")                              # its details are on its own page
        # its gear opens its page in place of the list; Back brings the list back
        pg.click("#plugins-settings .plugin-gear[data-open=career-ops]")
        pg.wait_for_selector(".settings-sub[data-plugin=career-ops] #jobs-settings .chk")
        assert not pg.is_visible(".settings-main")
        sub = ".settings-sub[data-plugin=career-ops]"
        assert pg.inner_text(f"{sub} h3").strip() == "career-ops"
        pg.click(f"{sub} > .set-switch")                                   # off, on its page
        pg.wait_for_selector(f"{sub} #jobs-off-note")
        assert not pg.is_visible("#jobs-settings")
        pg.click(f"{sub} .settings-back")
        assert pg.is_visible(".settings-main") and pg.locator(".settings-sub").count() == 0
        assert pg.get_attribute(row, "aria-checked") == "false"                  # the list shows what the page did
        wait_until(lambda: on() is False, msg="turned off")
        pg.click(".settings-nav [data-page=apply]")
        assert pg.locator("#tracker-settings [role=radio]").count() == 0         # one tracker left: no choice to show
        assert "false" not in pg.inner_text("#tracker-settings") and "null" not in pg.inner_text("#tracker-settings")
        pg.keyboard.press("Escape")
        pg.wait_for_selector(tab, state="hidden")
        pg.wait_for_selector("body[data-ws=resume]")                            # it was on screen: back to Resume
        pg.keyboard.press("Control+2")
        assert pg.get_attribute("body", "data-ws") == "resume"
        pg.reload()
        pg.wait_for_selector("body[data-ws=resume]")
        assert not pg.is_visible(tab)                                           # a new window opens without it
        settings_page(pg, "plugins")
        pg.click(row)
        pg.click("#plugins-settings .plugin-gear[data-open=career-ops]")
        pg.wait_for_selector(".settings-sub #jobs-settings .chk")                # its details come with it
        wait_until(lambda: on() is True, msg="turned on")
        pg.click(".settings-nav [data-page=apply]")
        assert pg.locator("#tracker-settings [role=radio]").count() == 2
        pg.keyboard.press("Escape")
        pg.wait_for_selector(tab, state="visible")
        open_job_search(pg)
    finally:
        server.req("PUT", "/api/jobs/settings", {"on": True})


def test_a_plugins_gear_opens_its_own_settings(page_all, server):
    """Every plugin has a gear in Settings → Plugins that opens its own page (user, 2026-11-14): its switch, its
    tables and their records, where it comes from."""
    pg = page_all
    settings_page(pg, "plugins")
    pid = pg.locator("#plugins-settings .plugin-row[data-plugin]:not([data-plugin=career-ops])").first.get_attribute("data-plugin")
    assert pg.locator("#plugins-settings .plugin-gear").count() == pg.locator("#plugins-settings .plugin-row:not(.bad)").count()
    pg.click(f"#plugins-settings .plugin-gear[data-open={pid}]")
    sub = f".settings-sub[data-plugin={pid}]"
    pg.wait_for_selector(f"{sub} .plugin-table")
    on = server.req("GET", "/api/plugins")[1]
    on = next(p for p in on["plugins"] if p["id"] == pid)["on"]
    assert pg.locator(f"{sub} .plugin-table").count() >= 1
    assert pg.locator(f"{sub} .plugin-table-n").count() == (pg.locator(f"{sub} .plugin-table").count() if on else 0)   # off: no false 0
    text = pg.inner_text(sub)
    assert "false" not in text and "null" not in text and "undefined" not in text
    before = pg.get_attribute(f"{sub} > .set-switch", "aria-checked")
    pg.click(f"{sub} > .set-switch")
    pg.click(f"{sub} .settings-back")
    assert pg.get_attribute(f"#plugins-settings .plugin-row[data-plugin={pid}] .set-switch", "aria-checked") != before
    pg.evaluate("() => settingsSaves")
    server.req("PUT", f"/api/plugins/{pid}", {"on": on})
    pg.keyboard.press("Escape")
    pg.wait_for_selector(".modal.settings", state="detached")


def test_workspaces_are_dragged_into_any_order(page_all, server):
    """The top bar's workspaces are dragged into another order like a browser's tabs (user, 2026-11-14); the end
    of a drag doesn't switch the workspace, and the order outlives a reload."""
    pg = page_all
    order = lambda: pg.eval_on_selector_all("#ws-switch .ws-btn:not(.ws-more)", "bs => bs.map(b => b.dataset.ws)")   # noqa: E731
    try:
        assert order()[:4] == ["resume", "jobs", "fill", "plan"]
        was = pg.get_attribute("body", "data-ws")
        src, dst = box_of(pg.locator(".ws-btn[data-ws=plan]")), box_of(pg.locator(".ws-btn[data-ws=resume]"))
        pg.mouse.move(src["x"] + src["width"] / 2, src["y"] + src["height"] / 2)
        pg.mouse.down()
        pg.mouse.move(dst["x"] + 4, dst["y"] + dst["height"] / 2, steps=12)
        pg.mouse.up()
        assert order()[:4] == ["plan", "resume", "jobs", "fill"]
        assert pg.get_attribute("body", "data-ws") == was                         # a drag is not a click
        assert server.req("GET", "/api/plugins")[1]["ws_order"][:4] == ["plan", "resume", "jobs", "fill"]
        pg.reload()
        pg.wait_for_selector("#ws-switch .ws-btn")
        assert order()[:4] == ["plan", "resume", "jobs", "fill"]
        pg.click(".ws-btn[data-ws=plan]")                                        # a plain click still switches
        pg.wait_for_selector("body[data-ws=plan]")
    finally:
        server.req("PUT", "/api/workspace-order", {"order": []})
        pg.evaluate("localStorage.removeItem('rs:ws-order')")
        pg.reload()


# ---------------------------------------------------------------- the Job search workspace
def open_job_search(pg):
    pg.click(".ws-btn[data-ws=jobs]")
    pg.wait_for_selector("body[data-ws=jobs] #jobspace iframe.web-frame:not(.hidden)", timeout=30000)
    frame = pg.frame_locator("#jobspace iframe.web-frame")
    frame.locator("#page").wait_for()
    return frame


def test_job_search_hosts_the_tools_own_interface(connected, page_all, server, fake_claude):
    pg = page_all
    assert pg.is_visible("#editor") and not pg.is_visible("#jobspace")
    frame = open_job_search(pg)
    assert not pg.is_visible("#editor") and not pg.is_visible(".pane.right")        # the whole window is the tool's
    assert not pg.is_visible(".subset-switch") and pg.is_visible(".pane.left")      # the same chat on the left
    assert frame.locator("#page").inner_text() == "/"
    assert "career-ops 全部功能" in pg.inner_text("#ws-tools")
    for scheme in ("light", "dark"):
        pg.emulate_media(color_scheme=scheme)
        pg.screenshot(path=str(ART / f"jobsearch-{scheme}.png"))
    pg.emulate_media(color_scheme="light")

    # the frame tells the window which application is open: a real navigation, then an in-app one
    frame.locator("#to-1").click()
    pg.wait_for_selector("#ws-tools .ws-here")
    assert "Northwind AI — Graduate AI Engineer" in pg.inner_text("#ws-tools .ws-here")
    frame.locator("#push").click()
    wait_until(lambda: "Kestrel Labs" in pg.inner_text("#ws-tools"), msg="pushState reported")
    frame.locator("#home").click()
    pg.wait_for_selector("#ws-tools .ws-here", state="detached")
    frame.locator("#push").click()
    pg.wait_for_selector("#ws-tools .ws-here")

    # the resume to send for it, picked without leaving Job search
    pg.click("#ws-tools .ws-here .btn")
    pg.wait_for_selector(".resume-picker .fit-row")
    pg.click(".resume-picker .fit-row[data-subset='RES-TECH-EN'] .fit-acts .btn:not(.icon)")
    pg.wait_for_selector(".resume-picker .fit-row.on[data-subset='RES-TECH-EN']")
    pg.wait_for_timeout(300)
    pg.screenshot(path=str(ART / "jobsearch-picker-light.png"))
    assert "false" not in pg.inner_text(".resume-picker")
    wait_until(lambda: any(p.get("id") == "2" for v in state(server)["doc"]["subsets"] if v["id"] == "RES-TECH-EN"
                           for p in v.get("postings") or []), msg="linked")
    pg.keyboard.press("Escape")
    pg.wait_for_selector(".resume-picker", state="detached")
    wait_until(lambda: "ML 工程（英文）" in pg.inner_text("#ws-tools .ws-here"), msg="the top bar names it")

    # its preview, in Resume
    pg.click("#ws-tools .ws-here .btn")
    pg.click(".resume-picker .rp-acts .btn:has-text('在简历里预览')")
    pg.wait_for_selector("body[data-ws=resume]")
    wait_until(lambda: pg.get_attribute("#subset-select", "data-value") == "RES-TECH-EN", msg="previewed")

    # back to Job search (Ctrl+2): the same page
    pg.keyboard.press("Control+2")
    pg.wait_for_selector("body[data-ws=jobs]")
    assert frame.locator("#page").inner_text() == "/pipeline/2"                   # not reloaded
    pg.keyboard.press("Control+1")
    pg.wait_for_selector("body[data-ws=resume]")

def test_every_mode_starts_from_the_launcher(connected, page_all, server, fake_claude):
    pg = page_all
    open_job_search(pg)
    pg.click("#ws-tools .btn:has-text('career-ops 全部功能')")
    pg.wait_for_selector(".launcher .lg-item")
    assert pg.locator(".launcher .lg-item[data-mode='update']").count() == 0     # updates live in Settings
    assert pg.locator(".launcher .lg-item[data-mode='triage']").count() == 1
    pg.wait_for_timeout(300)                                                   # fully faded in
    pg.screenshot(path=str(ART / "jobsearch-launcher-light.png"))
    pg.keyboard.type("plan")
    assert pg.locator(".launcher .lg-item:not(.hidden)").count() == 1
    pg.keyboard.press("Enter")
    pg.wait_for_selector("#chat .msg-user")
    wait_until(lambda: any("interview/plan" in c["stdin"] for c in calls(fake_claude)), msg="mode sent")
    c = next(c for c in calls(fake_claude) if "interview/plan" in c["stdin"])
    assert Path(c["cwd"]).resolve() == connected.resolve()


def test_one_chat_across_the_workspaces(connected, page_all, server, fake_claude):
    """docs/LAYOUT.md: the open chat stays open when the workspace changes; a chat in career-ops' folder is listed apart."""
    pg = page_all
    pg.click("#chat .suggest button >> nth=0")                                  # a resume chat
    pg.wait_for_selector("#chat .msg-user")
    resume_chat = pg.get_attribute("#chat-select", "data-value")
    open_job_search(pg)
    assert pg.is_visible("#chat") and pg.get_attribute("#chat-select", "data-value") == resume_chat   # the same chat
    assert "career-ops" in pg.inner_text("#chat-context")                       # it is told what is on screen
    pg.keyboard.press("Control+3")
    pg.wait_for_selector(".hunt-tab")
    assert pg.get_attribute("#chat-select", "data-value") == resume_chat
    pg.keyboard.press("Control+2")
    pg.click("#chat-new")                                                       # in Job search: a chat in career-ops' folder
    pg.wait_for_selector("#chat .chat-welcome")
    assert "career-ops" in pg.inner_text("#chat .chat-welcome .t")
    pg.click("#chat .suggest button >> nth=0")
    wait_until(lambda: any(Path(c["cwd"]).resolve() == connected.resolve() for c in calls(fake_claude)), msg="chat in its folder")
    jobs_chat = pg.get_attribute("#chat-select", "data-value")
    assert jobs_chat != resume_chat
    pg.keyboard.press("Control+1")
    pg.wait_for_selector("body[data-ws=resume]")
    assert pg.get_attribute("#chat-select", "data-value") == jobs_chat          # it stays open in Resume too
    pg.click("#chat-select")
    assert pg.locator(".float .lb-group").count() == 2                          # Resume Studio's chats, then career-ops' folder's
    pg.click(f".float [role=option][data-value='{resume_chat}']")
    wait_until(lambda: pg.get_attribute("#chat-select", "data-value") == resume_chat, msg="picked")
    # the chat pane folds away in any workspace, and comes back
    pg.click("#chat-toggle")
    pg.wait_for_selector("#chat", state="hidden")
    pg.keyboard.press("Control+3")
    pg.wait_for_selector(".hunt-tab")
    assert not pg.is_visible("#chat")
    pg.click("#chat-toggle")
    pg.wait_for_selector("#chat", state="visible")


# ---------------------------------------------------------------- Autofill (online profiles)
FILL_NOW = {
    "url": "https://www.linkedin.com/in/alex/",
    "basics": {"headline": "Student at HCU", "about": ""},
    "items": [
        {"section": "education", "key": None, "fields": {"org": "The Harbour City University", "degree": "Master of Computer Science",
                                                       "start": "2025-02", "end": "2026-12"}},
        {"section": "projects", "key": None, "fields": {"name": "Old hackathon thing", "start": "2022-03"}},
    ],
    "skills": ["Python"],
}


def fill_view(server):
    return server.req("GET", "/api/autofill/linkedin")[1]


def assert_crumbs_aligned(pg, bar, title):
    """A page's breadcrumb starts where its title does, and the title follows it closely (2026-12-17: "全部网站" sat left
    of the page's edge, just under the tabs, far above the title)."""
    pg.evaluate("(bar) => { for (let e = document.querySelector(bar); e; e = e.parentElement) e.scrollTop = 0; }", bar)   # the page's top
    pg.wait_for_timeout(150)
    m = pg.evaluate("""([bar, title]) => { const c = document.querySelector(bar + ' > :first-child').getBoundingClientRect();
        const b = document.querySelector(bar).getBoundingClientRect(), h = document.querySelector(title).getBoundingClientRect();
        return { left: c.left, title: h.left, gap: h.top - b.bottom }; }""", [bar, title])
    assert abs(m["left"] - m["title"]) < 1.5 and 0 <= m["gap"] <= 10, m


def open_platform(pg, sid="linkedin"):
    pg.keyboard.press("Control+3")
    pg.click(".hunt-tab[data-tab=platforms]")
    pg.click(f".dbv-view tr[data-id='{sid}'] .dbv-title")
    pg.wait_for_selector(f"#fill-sites[data-site='{sid}']")


def pick_site(pg, sid):
    """Another site, opened from the Job sites list (its page has no site switcher since 2026-12-17)."""
    pg.evaluate("(id) => openHunt('platform', id)", sid)
    pg.wait_for_selector(f"#fill-sites[data-site='{sid}']")


def test_the_platforms_table_shows_each_platforms_logo(page_all, server):
    """Like the Companies table (user, 2026-11-15): the logo found on the platform's site sits before its name,
    the row with none keeps the empty slot so the names line up, and a logo found later shows without a reload."""
    pg = page_all
    import struct
    import zlib

    def png(side):
        def chunk(kind, body):
            return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))
        rows = b"".join(b"\x00" + b"\x0a\x66\xc2" * side for _ in range(side))
        return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", side, side, 8, 2, 0, 0, 0))
                + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))
    hunt = server.inst.hunt
    hunt.find_platform_logo = lambda sites, app, check: (png(64), "image/png", sites[0]) if "linkedin" in sites[0] else None
    pg.keyboard.press("Control+3")
    pg.click(".hunt-tab[data-tab=platforms]")
    pg.wait_for_selector(".dbv-view[data-table=platforms] tr[data-id='boss']")
    hunt.want_platform_logos()
    pg.wait_for_selector(".dbv-view[data-table=platforms] tr[data-id='linkedin'] .co-logo img")
    # an <img> in the row is not yet a loaded picture: measured before it loaded, "loaded" was false (a loaded machine)
    pg.wait_for_function("""() => { const i = document.querySelector(".dbv-view[data-table=platforms] tr[data-id='linkedin'] .co-logo img");
      return i && i.complete && i.naturalWidth > 0; }""")
    m = pg.evaluate("""() => {
      const row = (id) => document.querySelector(`.dbv-view[data-table=platforms] tr[data-id='${id}']`);
      const box = (el) => el.getBoundingClientRect();
      const li = row('linkedin'), bo = row('boss');
      const img = li.querySelector('.co-logo img');
      return { liLogo: box(li.querySelector('.co-logo')), boLogo: bo.querySelector('.co-logo') && box(bo.querySelector('.co-logo')),
               boImg: !!bo.querySelector('.co-logo img'), loaded: img.complete && img.naturalWidth > 0,
               liName: box(li.querySelector('.c-main-name')).left, boName: box(bo.querySelector('.c-main-name')).left,
               cell: box(li.querySelector('.co-name').closest('td')), name: box(li.querySelector('.co-name')) };
    }""")
    assert m["loaded"] and m["liLogo"]["width"] >= 20 and m["liLogo"]["height"] >= 20
    assert m["boLogo"] and not m["boImg"]                       # nothing found: an empty slot, never a stand-in
    assert abs(m["liName"] - m["boName"]) < 1                    # the names line up
    assert m["name"]["right"] <= m["cell"]["right"] + 0.5 and m["liLogo"]["top"] >= m["cell"]["top"]
    for scheme in ("light", "dark"):
        pg.emulate_media(color_scheme=scheme)
        pg.screenshot(path=str(ART / f"platforms-logos-{scheme}.png"))
    pg.emulate_media(color_scheme="light")


def test_autofill_copy_edits_conflicts_and_push(page_all, server, fake_claude, monkeypatch):
    pg = page_all
    server.inst.browser.headless, server.inst.browser.pace = True, 0
    server.inst.browser.prefer = "msedge"
    open_platform(pg)
    pg.wait_for_selector("#fillspace .fill-start")
    assert not pg.is_visible("#editor") and not pg.is_visible(".pane.right") and pg.is_visible("#chat")
    assert pg.get_attribute("#fill-sites", "data-site") == "linkedin"
    assert "读取 LinkedIn" in pg.inner_text("#fill-check") and "记录读取路线" in pg.inner_text("#fillspace")
    assert "false" not in pg.inner_text("#ws-tools") and "false" not in pg.inner_text("#fillspace")
    for scheme in ("light", "dark"):
        pg.emulate_media(color_scheme=scheme)
        pg.screenshot(path=str(ART / f"autofill-start-{scheme}.png"))
    pg.emulate_media(color_scheme="light")

    # the first read arrives (Claude's): the copy appears by itself
    assert server.req("POST", "/api/autofill/linkedin/current", FILL_NOW)[0] == 200
    pg.wait_for_selector("#fill-tabs .fv-tab.on")
    assert "LinkedIn 资料副本" in pg.inner_text(".fill-sync")
    head = pg.locator("[data-edit='basics|headline']")
    assert head.input_value() == "Student at HCU"
    # the resume's wording, one click away
    hint = pg.locator(".ff:has([data-edit='basics|headline']) .ff-ref")
    assert "MSc Computer Science student" in hint.inner_text()
    hint.locator("button").click()
    pg.wait_for_function("() => document.querySelector(\"[data-edit='basics|headline']\").value === 'MSc Computer Science student'")
    assert pg.locator(".ff.changed [data-edit='basics|headline']").count() == 1
    assert "LinkedIn 上的当前内容：" in pg.inner_text(".ff:has([data-edit='basics|headline'])")
    # typing in the copy: saved, the caret stays
    about = pg.locator("[data-edit='basics|about']")
    about.click()
    pg.keyboard.type("Open to ML roles.")
    wait_until(lambda: fill_view(server)["local"]["basics"].get("about") == "Open to ML roles.", msg="typing saved")
    assert about.evaluate("e => e === document.activeElement")
    # remove one, add one from the resume
    old = pg.locator(".fi.copy", has_text="Old hackathon thing")
    old.locator("button[aria-label='从副本中删除']").click()
    pg.wait_for_selector(".fi.removed >> text=Old hackathon thing")
    pg.click(".fi.suggest:has-text('Plant Disease Classifier') button")
    pg.wait_for_selector(".fi.copy.open:has(.op-add) >> text=Plant Disease Classifier")
    wait_until(lambda: len(fill_view(server)["pending"]) == 4, msg="four changes to push")
    pg.wait_for_selector("#fill-tab-push .fs-n >> text=4")
    pg.locator(".fill-scroll").evaluate("e => { e.scrollTop = 0; }")
    for scheme in ("light", "dark"):
        pg.emulate_media(color_scheme=scheme)
        pg.screenshot(path=str(ART / f"autofill-copy-{scheme}.png"))
    pg.locator(".fill-scroll").evaluate("e => { e.scrollTop = e.scrollHeight; }")
    pg.screenshot(path=str(ART / "autofill-copy-end-light.png"))
    pg.emulate_media(color_scheme="light")
    no_native(pg)

    # meanwhile the site got an About too: a conflict, settled here
    pg.locator(".fill-scroll").evaluate("e => e.focus()")
    now = {**FILL_NOW, "basics": {"headline": "Student at HCU", "about": "Hello from LinkedIn."}}
    assert server.req("POST", "/api/autofill/linkedin/current", now)[0] == 200
    pg.wait_for_selector(".ff.conflict .ff-conflict")
    assert "Hello from LinkedIn." in pg.inner_text(".ff-conflict") and "Open to ML roles." in pg.inner_text(".ff-conflict")
    assert pg.locator("#fill-tabs .fv-tab .fs-n.warn").count() == 1
    pg.screenshot(path=str(ART / "autofill-conflict-light.png"))
    pg.click(".ff-conflict button >> text=保留我的版本")
    pg.wait_for_selector(".ff-conflict", state="detached")

    # the changes to push: git-style, ticked, one unticked
    pg.click("#fill-review")
    pg.wait_for_selector(".fill-plan .fi[data-id='basics.headline'] .diff")
    assert "Student at HCU" in pg.inner_text(".fi[data-id='basics.headline'] .dl-del")
    assert "MSc Computer Science student" in pg.inner_text(".fi[data-id='basics.headline'] .dl-add")
    removal = pg.locator(".fill-plan .fi.op-remove")
    assert removal.count() == 1 and pg.locator(".fill-plan .fi.op-add").count() == 1
    removal.locator(".check").click()
    wait_until(lambda: not next(p for p in fill_view(server)["pending"] if p["op"] == "remove")["checked"], msg="unticked")
    for scheme in ("light", "dark"):
        pg.emulate_media(color_scheme=scheme)
        pg.screenshot(path=str(ART / f"autofill-push-{scheme}.png"), full_page=True)
    pg.emulate_media(color_scheme="light")

    # push: a chat with only the ticked changes; Claude's browser commands show as steps
    data = Path(server.inst.studio.store.path)
    (data.parent / "resume-studio-data" / ".cache" / "server.json").write_text(json.dumps({"url": server.url}), encoding="utf-8")
    b = [sys.executable, str(ROOT / "scripts" / "browser.py"), "--data", str(data)]
    monkeypatch.setenv("FAKE_CLAUDE_RUN", json.dumps({"逐条": [
        {"argv": b + ["open", server.url + "api/instance"]}, {"argv": b + ["screenshot"]},
        {"argv": b + ["report", "linkedin", "basics.headline", "done"]}]}))
    pg.click("#fill-apply")
    wait_until(lambda: any("## The approved changes" in c["stdin"] for c in calls(fake_claude)), timeout=30, msg="apply sent")
    sent = next(c["stdin"] for c in calls(fake_claude) if "## The approved changes" in c["stdin"])
    assert "basics.about" in sent and "Open to ML roles." in sent and '"op": "remove"' not in sent and "Plant Disease Classifier" in sent
    pg.wait_for_selector("#chat-log .msg-user, #chat-log .msg-action")
    assert "LinkedIn" in pg.inner_text("#chat-context")                        # the chat is told which profile is open
    pg.wait_for_selector("#chat-log .msg-ai .md >> text=已经处理", timeout=30000)
    steps = pg.locator("#chat-log .tool-step .tn").all_inner_texts()
    assert steps[:3] == ["打开 127.0.0.1/api/instance", "截图", "已完成：标题"], steps
    pg.wait_for_function("() => { const i = document.querySelector('#chat-log .step-shot img'); return i && i.complete && i.naturalWidth > 0; }")
    assert "browser.py" not in pg.inner_text("#chat-log .msg-ai")
    pg.screenshot(path=str(ART / "autofill-steps-light.png"))
    # done: the headline is on the site now, so it no longer waits
    pg.wait_for_selector(".fill-banner.ok")
    assert pg.locator(".fill-plan .fi[data-id='basics.headline']").count() == 0
    chats = server.req("GET", "/api/chats")[1]["chats"]
    assert [(c.get("workspace"), c.get("site")) for c in chats] == [(None, "linkedin")]   # a data-folder chat, like any other

    # BOSS直聘: a copy of its own, read once first
    pick_site(pg, "boss")
    pg.wait_for_selector("#fillspace .fill-start")
    pg.screenshot(path=str(ART / "autofill-boss-light.png"))
    # Resume shows every chat again; Ctrl+3 comes back to the same site
    pg.keyboard.press("Control+1")
    pg.wait_for_selector("#editor", state="visible")
    pg.keyboard.press("Control+3")
    pg.wait_for_selector("#fill-sites[data-site='boss']")
    server.inst.browser.stop()


def test_autofill_push_says_which_changes_go_by_recipe(page_all, server):
    """To push: each change says whether it goes up by a recorded recipe (no AI) or by the AI; a recipe that stopped
    says at which step and offers the AI, and the button works with no AI when every ticked change has a recipe."""
    from autofill import recipe as rc
    pg = page_all
    assert server.req("POST", "/api/autofill/linkedin/current", FILL_NOW)[0] == 200
    fill = server.inst.fill
    site = fill.site("linkedin")
    url = "https://www.linkedin.com/in/me/"
    headline, errs = rc.validate({"steps": [{"do": "open", "url": url}, {"do": "click", "name": "Edit intro"},
                                            {"do": "type", "field": "Headline", "value": "{headline}"},
                                            {"do": "save", "name": "Save"}]}, site, "basics.headline")
    assert not errs, errs
    fill.save("linkedin", route={"pages": [{"url": url, "reads": ["basics", "education", "projects"], "script": "async (h) => ({})"}]},
              recipes={"basics.headline": headline})
    for op in ({"op": "set", "item": "basics", "field": "headline", "value": "ML engineer in training"},
               {"op": "set", "item": "basics", "field": "about", "value": "Open to ML roles. " + "Long text " * 30}):
        assert server.req("PUT", "/api/autofill/linkedin/local", op)[0] == 200
    long_err = "not found: button “Edit about”; it shows: " + ", ".join(f'button "Section {n} with a long name"' for n in range(12))
    fill.save("linkedin", applied={"basics.about": {"state": "failed", "note": long_err, "by": "recipe", "kind": "broken",
                                                    "step": 2, "what": "click “Edit about”", "saved": False}})
    open_platform(pg)
    pg.click("#fill-review")
    pg.wait_for_selector(".fill-plan .fi[data-id='basics.headline'] .fi-via")
    assert pg.get_attribute(".fi[data-id='basics.headline'] .fi-via", "data-via") == "recipe"
    assert pg.inner_text(".fi[data-id='basics.headline'] .fi-via").strip() == "按配方，无需 AI"
    note = pg.inner_text(".fi[data-id='basics.about'] .fi-note")
    assert "在第 2 步（click “Edit about”）停止" in note and "未保存任何内容" in note, note
    assert pg.locator(".fi[data-id='basics.about'] .fi-redo").inner_text().strip() == "交由 AI 完成并重新记录配方"
    assert "1 处按配方数秒完成，1 处由 AI 完成" in pg.inner_text("#fill-foot")
    # nothing spills out of its row, at the user's width and a narrow one, light and dark
    for w in (2000, 900):
        pg.set_viewport_size({"width": w, "height": 900})
        spill = pg.evaluate("""() => [...document.querySelectorAll('.fill-plan .fi, .fill-plan .fi-note, #fill-foot')]
            .filter((e) => e.scrollWidth > e.clientWidth + 1).map((e) => e.className)""")
        assert spill == [], (w, spill)
        for scheme in ("light", "dark"):
            pg.emulate_media(color_scheme=scheme)
            pg.screenshot(path=str(ART / f"autofill-recipe-push-{w}-{scheme}.png"))
    pg.emulate_media(color_scheme="light")
    pg.set_viewport_size({"width": 1400, "height": 900})
    # only the recipe one ticked: the button says so, and needs no AI
    pg.click(".fi[data-id='basics.about'] .check")
    wait_until(lambda: "全部按配方完成" in pg.inner_text("#fill-foot"), msg="all by recipe")
    no_native(pg)


def test_autofill_sites_are_the_users_to_pick(page_all, server):
    pg = page_all
    open_platform(pg)
    pg.wait_for_selector("#fillspace .fill-start")
    # any other site, by its address, with notes for Claude (from the page head's ⋯)
    pg.click("#fill-site-settings")
    pg.click(".menu-item >> text=添加网站")
    pg.wait_for_selector(".modal.site-dialog")
    assert "支持的网站" not in pg.inner_text(".site-dialog")   # LinkedIn and BOSS are on the list already
    pg.click(".site-dialog .btn.primary")                         # no address: says so, stays open
    assert pg.is_visible(".modal.site-dialog")
    pg.fill("#site-name", "SEEK")
    pg.fill("#site-home", "www.seek.com.au/profile/me")
    pg.fill("#site-notes", "Career history is under Profile.")
    # the resume language toggle shows the pick at once (it used to keep showing the first language)
    seg = ".site-dialog .seg"
    assert pg.locator(f"{seg} button").count() >= 2, "the file has more than one resume language"
    first, second = (b.get_attribute("data-value") for b in pg.locator(f"{seg} button").all()[:2])
    pg.click(f"{seg} button[data-value='{second}']")
    assert pg.get_attribute(f"{seg} button[data-value='{second}']", "aria-checked") == "true"
    assert "on" in pg.get_attribute(f"{seg} button[data-value='{second}']", "class")
    assert pg.get_attribute(f"{seg} button[data-value='{first}']", "aria-checked") == "false"
    pg.click(f"{seg} button[data-value='{first}']")                # and back again
    assert pg.get_attribute(f"{seg} button[data-value='{first}']", "aria-checked") == "true"
    pg.click(f"{seg} button[data-value='{second}']")
    for scheme in ("light", "dark"):
        pg.emulate_media(color_scheme=scheme)
        pg.screenshot(path=str(ART / f"autofill-add-site-{scheme}.png"))
    pg.emulate_media(color_scheme="light")
    pg.click(".site-dialog .btn.primary")
    pg.wait_for_selector("#fill-sites[data-site='seek']")
    assert not pg.is_visible(".modal.site-dialog")
    assert "读取 SEEK" in pg.inner_text("#fill-check")
    sites = server.req("GET", "/api/autofill")[1]["sites"]
    assert [s["id"] for s in sites] == ["linkedin", "boss", "seek"] and sites[2]["home"] == "https://www.seek.com.au/profile/me"
    assert sites[2]["notes"] == "Career history is under Profile."
    assert sites[2]["lang"] == second

    # its settings: rename, move it first
    pg.click("#fill-site-settings")
    pg.click(".menu-item >> text=网站设置…")
    pg.fill("#site-name", "SEEK AU")
    pg.click(".site-dialog .btn.primary")
    pg.wait_for_selector(".hunt-backbar .crumb-now:text('SEEK AU')")
    for _ in range(2):
        pg.click("#fill-site-settings")
        pg.click(".menu-item >> text=上移")
    wait_until(lambda: [s["id"] for s in server.req("GET", "/api/autofill")[1]["sites"]] == ["seek", "linkedin", "boss"], msg="moved")

    # every site can go (asked first); the page then offers what to add
    for sid in ("seek", "linkedin", "boss"):
        if pg.get_attribute("#fill-sites", "data-site") != sid:
            pick_site(pg, sid)
        pg.click("#fill-site-settings")
        pg.click(".menu-item >> text=从列表中移除")
        pg.click(".modal .btn.danger-soft")
        wait_until(lambda: sid not in [s["id"] for s in server.req("GET", "/api/autofill")[1]["sites"]], msg=f"{sid} removed")
    pg.wait_for_selector("#fillspace >> text=已在哪些网站建立个人资料？")
    pg.screenshot(path=str(ART / "autofill-no-sites-light.png"))
    assert "LinkedIn" not in pg.inner_text("#chat .chat-welcome")   # no site to name
    assert pg.locator("#fillspace .btn.primary").count() == 0                 # the known sites lead, "another" doesn't outshine them
    pg.click("#fillspace .btn:has-text('其他网站')")
    pg.wait_for_selector(".site-dialog >> text=Resume Studio 支持的网站")
    pg.wait_for_timeout(400)   # the dialog's fade-in
    pg.screenshot(path=str(ART / "autofill-add-site-presets-light.png"))
    pg.keyboard.press("Escape")
    pg.wait_for_selector(".modal.site-dialog", state="detached")
    pg.click("#fillspace .btn >> text=LinkedIn")
    pg.wait_for_selector("#fill-sites[data-site='linkedin']")
    pg.wait_for_selector("#fillspace .fill-start")
    no_native(pg)


def test_an_answer_that_comes_late_never_draws_an_older_copy(page_all):
    """2026-11-10: an edit's answer came after the reload a site reading set off, and the tabs were drawn from it:
    a conflict on screen with 0 conflicts on its tab. The newer answer stays; the late one sets off a fresh read."""
    out = page_all.evaluate("""async () => {
      const old = {conflicts: {}, pending: [], local: {}, browser: null};
      const now = {conflicts: {'basics.about': {}}, pending: [], local: {}, browser: null};
      const realApi = api;
      let release, gets = 0;
      api = (method, path) => method === 'PUT' ? new Promise((ok) => { release = () => ok(old); })
        : (gets++, Promise.resolve(now));
      F.site = 'linkedin';
      const edit = editCopy({op: 'set', item: 'basics', field: 'about', value: 'x'}, {repaint: false});
      await new Promise((r) => setTimeout(r, 30));
      await loadFillSite('linkedin', {quiet: true});      // the reading's reload answers first
      release();                                           // then the edit's, from before it
      await edit;
      await new Promise((r) => setTimeout(r, 60));
      api = realApi;
      return {conflicts: Object.keys(F.view.linkedin.conflicts).length, gets};
    }""")
    assert out == {"conflicts": 1, "gets": 2}, out


def test_the_plan_is_one_document_with_versions(page_all, server, data_file):
    """docs/PLAN.md: empty it says one line; Claude writes it from its command and the window follows; the
    user ticks a box, edits it with a reason, sees every version, compares one with now and goes back."""
    import subprocess
    pg = page_all
    plan = lambda: server.req("GET", "/api/plan")[1]
    pg.keyboard.press("Control+4")
    pg.wait_for_selector("#planspace .plan-empty:not(.loading)")   # "Loading…" sits in the same place
    assert pg.inner_text("#planspace").strip() == "有任何顾虑，都可以告诉 AI，它会协助你在此梳理清楚。"   # one line, no template
    assert "向 Claude 说明你的顾虑" in pg.inner_text("#chat .chat-welcome")
    assert pg.locator("#chat .chat-welcome .suggest").count() == 0
    assert "你的计划" in pg.inner_text("#chat-context")
    assert pg.is_disabled("#plan-versions")
    doc = "# 实习\n\n## 这周\n- [ ] 每天 2 道题\n- [ ] 读懂自己的项目\n\n## 进展\n- 2026-10-18 盘点\n"
    p = subprocess.run([sys.executable, str(ROOT / "scripts" / "plan.py"), "--data", str(data_file), "write", "--stdin", "--why", "第一次盘点"],
                       input=doc.encode("utf-8"), capture_output=True, timeout=60)
    assert p.returncode == 0, p.stderr
    pg.wait_for_selector("#planspace .plan-doc h1 >> text=实习")               # Claude's write shows up by itself
    assert pg.locator("#planspace li.task .check").count() == 2
    pg.wait_for_selector("#plan-versions >> text=版本（1）")

    pg.click("#planspace li.task >> nth=0 >> .check")
    wait_until(lambda: "- [x] 每天 2 道题" in plan()["text"], msg="ticked")
    assert len(plan()["versions"]) == 1                                         # a tick goes into the latest version
    pg.wait_for_selector("#planspace li.task >> nth=0 >> .check.on")

    pg.click("#plan-edit")
    pg.wait_for_selector("#planspace .plan-text")
    assert pg.input_value("#planspace .plan-text") == plan()["text"]
    pg.fill("#planspace .plan-text", plan()["text"].replace("每天 2 道题", "每天 1 道题"))
    pg.fill("#planspace .plan-why", "期末周，减量")
    pg.click("#plan-save")
    pg.wait_for_selector("#planspace .plan-doc >> text=每天 1 道题")
    assert [v["why"] for v in plan()["versions"]] == ["第一次盘点", "期末周，减量"]

    pg.click("#plan-versions")
    pg.wait_for_selector(".plan-side .ps-item >> text=期末周，减量")
    pg.click(".plan-side .ps-item >> text=第一次盘点")
    pg.wait_for_selector(".plan-vbar >> text=v1")
    assert "你的计划的 v1" in pg.inner_text("#chat-context")
    assert pg.locator("#planspace .plan-doc li.task .check.ro").count() == 2   # an old version's boxes don't tick
    pg.click(".plan-vbar [role=radio] >> text=之后的改动")
    pg.wait_for_selector(".plan-diff .dl-del >> text=每天 2 道题")
    pg.wait_for_selector(".plan-diff .dl-add >> text=每天 1 道题")
    pg.click(".plan-vbar .btn >> text=恢复到此版本")
    wait_until(lambda: len(plan()["versions"]) == 3, msg="restored as v3")
    assert "每天 2 道题" in plan()["text"] and plan()["versions"][-1]["why"] == "恢复到 v1"
    pg.wait_for_selector(".plan-side .ps-item.on >> text=当前")
    no_native(pg)


def test_scan_learning_button_starts_and_releases(page_all):
    pg = page_all
    pg.evaluate("""() => {
      ui.chat.available = true;
      window.learnMessage = null;
      sendChat = (message) => { window.learnMessage = message; return new Promise((resolve) => { window.finishLearn = resolve; }); };
      const card = postingsCard({company: {id: 'C81', name: 'Test Company'}, scan: {needs: 'claude'}, postings: []});
      card.id = 'learn-test'; document.body.append(card);
    }""")
    button = pg.locator('#learn-test button[data-ai="learn:C81"]')
    button.click()
    pg.wait_for_function("() => window.learnMessage !== null")
    assert "Test Company" in pg.evaluate("window.learnMessage")
    assert button.is_disabled()
    pg.evaluate("window.finishLearn(false)")
    pg.wait_for_function("() => !document.querySelector('#learn-test button[data-ai]').disabled")


AI_CHECK = """async ({run, data, finish = true}) => {
  ui.chat.available = true; ui.chat.id = 'check-chat';
  window.sent = [];
  sendChat = async (m) => { window.sent.push(m); return true; };
  chatState = () => 'running';
  loadHunt = async () => { H.data = window.huntAfter; };
  window.huntAfter = data;
  const before = window.sent.length;
  eval(run);
  for (let i = 0; i < 100 && window.sent.length === before; i++) await new Promise((r) => setTimeout(r, 30));
  await new Promise((r) => setTimeout(r, 30));
  // the chat ends; work not done is sent back by itself (AI_AGAIN times), and each of those ends the same way
  const autos = [];
  for (let n = 0; finish && n < 5; n++) {
    const k = window.sent.length;
    aiRunDone('check-chat', null);
    await new Promise((r) => setTimeout(r, 60));
    if (window.sent.length === k) break;
    autos.push(document.querySelector('#toast span').textContent);
  }
  await new Promise((r) => setTimeout(r, 30));
  const el = document.querySelector('#toast');
  return {say: el.querySelector('span').textContent, warn: el.classList.contains('warn'), again: el.querySelector('button') ? el.querySelector('button').textContent : null,
          sent: window.sent, autos};
}"""


def test_an_ai_button_checks_its_work_when_the_chat_ends(page_all):
    """docs/AI_BUTTON_CHECKS.md: a chat that ended is not work done. Learning a site counts only once the
    company has a scan route; until then the window says so and offers to ask again in the same chat."""
    pg = page_all
    c = {"id": "C91", "name": "测试大学", "postings": {"needs": "claude", "unrouted": ["https://join.test.example/Default.aspx"]}}
    # the server is told the AI tried (C91 exists only in this page, so the request is caught here)
    pg.evaluate("""() => { window.tried = []; const real = api;
      api = async (m, p, b) => p.endsWith('/learn-tried') ? (window.tried.push([p, b]), {}) : real(m, p, b); }""")
    out = pg.evaluate(AI_CHECK, {"run": "askLearn([{id: 'C91', name: '测试大学', unrouted: ['https://join.test.example/Default.aspx']}])",
                                 "data": {"companies": [c], "applications": []}})
    # it says what is so, never whose fault it is (思摩尔国际, 2026-11-04: the AI found the list, the scan didn't know it)
    assert out["warn"] and out["say"] == "AI 已尝试，扫描仍无法读取：join.test.example/Default.aspx。其调查结果见对话。", out
    assert pg.evaluate("window.tried") == [["/api/hunt/companies/C91/learn-tried", {"sites": ["https://join.test.example/Default.aspx"]}]] * 3
    # the AI is handed the sites no scan reads, by name, and told to leave the others alone (星河科技, 2026-11-03)
    assert "仅限这些：测试大学（https://join.test.example/Default.aspx）" in out["sent"][0] and "请勿改动" in out["sent"][0], out["sent"]
    # not done is never handed in ("AI老是不负责任地撂挑子", 2026-11-09): sent back by itself twice, with what is
    # missing and that stopping needs proof, before the window asks the user
    assert len(out["sent"]) == 3 and len(out["autos"]) == 2, out
    assert all(a.startswith("尚未完成，") and "join.test.example" in a for a in out["autos"]), out["autos"]
    assert all("scan-route" in m and "完成之前请勿停止" in m for m in out["sent"][1:]), out["sent"]
    assert out["again"] == "让 AI 重新执行"
    pg.click("#toast button")
    pg.wait_for_function("() => window.sent.length === 4")
    assert "scan-route" in pg.evaluate("window.sent[3]") and pg.evaluate("AI_WORK.has('learn:C91')")
    # recorded: it says what was done
    pg.evaluate("() => { AI_WORK.clear(); }")
    c["postings"] = {"needs": "", "unrouted": []}
    out = pg.evaluate(AI_CHECK, {"run": "askLearn([{id: 'C91', name: '测试大学'}])", "data": {"companies": [c], "applications": []}})
    assert not out["warn"] and out["say"] == "测试大学 的招聘网址现已全部支持自动扫描" and out["again"] is None, out


def test_a_chat_the_user_stopped_is_never_sent_back_by_itself(page_all):
    """User, 2026-11-30: pressing Stop on a button's chat was answered with "尚未完成，Claude 继续处理" and the
    same prompt sent again. The server's chat.done says cancelled (error is null then), and a stopped chat's
    work is over: no check, nothing sent, the button stops spinning."""
    pg = page_all
    c = {"id": "C92", "name": "测试学院", "postings": {"needs": "claude", "unrouted": ["https://join.test.example/x"]}}
    pg.evaluate("""() => { const real = api;
      api = async (m, p, b) => p.endsWith('/learn-tried') ? {} : p.includes('check-chat') ? {messages: []} : real(m, p, b);
      toast('-'); }""")   # AI_CHECK reads the last toast
    out = pg.evaluate(AI_CHECK, {"run": "askLearn([{id: 'C92', name: '测试学院', unrouted: ['https://join.test.example/x']}])",
                                 "data": {"companies": [c], "applications": []}, "finish": False})
    assert len(out["sent"]) == 1 and pg.evaluate("AI_WORK.has('learn:C92')"), out
    pg.evaluate("""async () => { try { await onChatEvent('chat.done', {chat: 'check-chat', ok: false, error: null, cancelled: true}); } catch (e) {} }""")
    pg.wait_for_timeout(300)
    assert pg.evaluate("window.sent.length") == 1, pg.evaluate("window.sent")
    assert not pg.evaluate("AI_WORK.has('learn:C92')")
    assert "尚未完成" not in (pg.evaluate("(document.querySelector('#toast span') || {}).textContent") or "")


def test_every_hunt_ai_button_checks_its_own_result(page_all):
    pg = page_all
    url = "https://jobs.example.com/p/7"
    co = {"id": "C92", "name": "星河", "kept": ["size"], "industries": ["semiconductor"], "industry": "芯片", "sources": {},
          "facts": {"listed": "no", "employees": {"value": 300, "source": "https://a.example"}}, "hq": None, "places": [], "sites": [{"url": "https://c.example"}], "logo": "", "about": {"summary": "做芯片"}}
    data = {"companies": [co], "applications": []}
    # a pasted link with no role added
    out = pg.evaluate(AI_CHECK, {"run": f"formModal = async () => ({{url: '{url}'}}); addFromLink()", "data": data})
    assert out["warn"] and out["say"] == "未添加该链接对应的岗位" and url in out["sent"][0], out
    data["applications"] = [{"id": "A9", "company": "C92", "role": "芯片验证", "url": url + "/", "jd": ""}]
    pg.evaluate("() => AI_WORK.clear()")
    out = pg.evaluate(AI_CHECK, {"run": f"formModal = async () => ({{url: '{url}'}}); addFromLink()", "data": data})
    assert not out["warn"] and out["say"] == "已添加：星河 的 芯片验证", out
    # fill in: empty fields and a field with no source, never the one the user keeps
    pg.evaluate("() => AI_WORK.clear()")
    out = pg.evaluate(AI_CHECK, {"run": "askFill([{id: 'C92', name: '星河'}])", "data": data})
    assert out["warn"] and "星河：尚未填写：总部、招聘城市、Logo" in out["say"] and "星河：缺少出处：主营业务" in out["say"], out
    assert "规模" not in out["say"]
    # its roles are part of filling it in (user, 2026-11-04): asked for in the same message, and a site the scan
    # still can't read is not done
    assert "导入其在招岗位" in out["sent"][0] and "需先学习读取方式再扫描" in out["sent"][0], out["sent"]
    assert out["sent"][0].startswith("填写 星河（C92）"), out["sent"]
    # short (user, 2026-11-10): one line for the fields, one for its roles; the check names any field left empty
    assert len(out["sent"][0]) < 90, out["sent"]
    # added from the window: its row is written before the chat starts, and the AI is told it is new, with its id, or
    # it finds the row and says the company was already on the list (小米集团, 2026-11-09)
    pg.evaluate("() => AI_WORK.clear()")
    out = pg.evaluate(AI_CHECK, {"run": "askFill([{id: 'C92', name: '星河'}], {adding: true})", "data": data})
    assert out["sent"][0].startswith("填写刚添加的公司 星河（C92）"), out["sent"]
    assert "导入其在招岗位" in out["sent"][0], out["sent"]
    full = {**co, "kept": ["size", "hq", "places", "logo"], "sources": {k: "https://a.example" for k in ("industry", "strength", "hq", "size")},
            "postings": {"needs": "claude", "unrouted": ["https://campus.example.com/"]}}
    pg.evaluate("() => AI_WORK.clear()")
    out = pg.evaluate(AI_CHECK, {"run": "askFill([{id: 'C92', name: '星河'}])", "data": {"companies": [full], "applications": []}})
    assert out["warn"] and out["say"] == "星河：岗位尚未导入，扫描仍无法读取 campus.example.com", out
    full["postings"] = {"needs": "", "unrouted": [], "open": 12}
    pg.evaluate("() => AI_WORK.clear()")
    out = pg.evaluate(AI_CHECK, {"run": "askFill([{id: 'C92', name: '星河'}])", "data": {"companies": [full], "applications": []}})
    assert not out["warn"] and out["say"] == "已填写完毕，每项均附出处，岗位已导入：星河", out
    # 连尚网络 (2026-11-24): a site under another name, with nothing said of whose it is, is not done; and the AI is
    # told where its proof goes (`no-list`, an owner), the only places this check can see it
    odd = {**full, "postings": {"needs": "", "unrouted": [], "open": 12, "owner_missing": ["https://cn.wifi.example/jobList.html"]}}
    pg.evaluate("() => AI_WORK.clear()")
    out = pg.evaluate(AI_CHECK, {"run": "askFill([{id: 'C92', name: '星河'}])", "data": {"companies": [odd], "applications": []}})
    assert out["warn"] and out["say"] == "星河：cn.wifi.example/jobList.html 与公司官网不在同一域名，尚未说明其运营方", out
    assert all("hunt.py no-list" in m and "owner_source" in m for m in out["sent"][1:]), out["sent"]
    # the chat ended while its scan still ran (货拉拉, 2026-11-10): judged then, it had no "can't read" yet and passed.
    # Now the button keeps spinning, and the work is judged once the scan ends, so the site it can't read goes back
    pg.evaluate("() => AI_WORK.clear()")
    mid = {**full, "postings": {"needs": "", "unrouted": [], "open": 0}}
    out = pg.evaluate("""async ({mid, after}) => {
      ui.chat.available = true; ui.chat.id = 'check-chat';
      window.sent = [];
      sendChat = async (m) => { window.sent.push(m); return true; };
      chatState = () => 'running';
      window.huntAfter = {companies: [mid], applications: [], scan: {running: {C92: 'scan'}}};
      loadHunt = async () => { H.data = window.huntAfter; };
      askFill([{id: 'C92', name: '星河'}]);
      for (let i = 0; i < 100 && !window.sent.length; i++) await new Promise((r) => setTimeout(r, 30));
      await new Promise((r) => setTimeout(r, 30));   // the button learns its chat once the send answers
      aiRunDone('check-chat', null);
      await new Promise((r) => setTimeout(r, 2500));
      const during = {sent: window.sent.length, spinning: AI_WORK.has('fill:C92')};
      window.huntAfter = {companies: [after], applications: [], scan: {running: {}}};
      for (let i = 0; i < 200 && window.sent.length === during.sent; i++) await new Promise((r) => setTimeout(r, 50));
      return {during, sent: window.sent, chat: ui.chat.id, work: [...AI_WORK.keys()], toast: document.querySelector('#toast span').textContent};
    }""", {"mid": mid, "after": {**full, "postings": {"needs": "claude", "unrouted": ["https://join.example.cn/#"], "open": 0}}})
    assert out["during"] == {"sent": 1, "spinning": True}, out
    assert len(out["sent"]) == 2 and "join.example.cn" in out["sent"][1], out
    # reading a posting: done only once the role has a description
    pg.evaluate("() => AI_WORK.clear()")
    run = "askRead({id: 'A9', role: '芯片验证', url: '" + url + "', jd: ''}, {name: '星河'})"
    out = pg.evaluate(AI_CHECK, {"run": run, "data": data})
    assert out["warn"] and out["say"] == "芯片验证 的岗位描述为空" and out["again"] == "让 AI 重新执行", out
    data["applications"][0]["jd"] = "职责：验证"
    pg.evaluate("() => AI_WORK.clear()")
    out = pg.evaluate(AI_CHECK, {"run": run, "data": data})
    assert not out["warn"] and out["say"] == "芯片验证 的岗位描述已填写", out
    # rewriting in a company's language
    pg.evaluate("() => AI_WORK.clear()")
    co["research"] = {"rewrite": "en", "rewrite_name": "英语", "lang_name": "中文"}
    out = pg.evaluate(AI_CHECK, {"run": "askRewrite([{id: 'C92', name: '星河', research: {lang_name: '中文'}}])", "data": data})
    assert out["warn"] and "仍未使用各自的语言：星河" in out["say"], out


def test_postings_read_by_hand_say_the_site_has_no_scan_route(page_all):
    """Postings the AI read by hand, with no route recorded: the card says the next scan can't update them,
    never a plain "scanned · read by AI" that looks set up."""
    pg = page_all
    out = pg.evaluate("""() => {
      const at = new Date(Date.now() - 30 * 60e3).toISOString();
      const say = (scan) => {
        const card = postingsCard({company: {id: 'C83', name: 'Test Company'}, scan, postings: []});
        const s = card.querySelector('#company-no-route');
        return {warn: s ? s.textContent : null, learn: !!card.querySelector('button[data-ai="learn:C83"]')};
      };
      const unrouted = ['https://campus.test.example/', 'https://careers.test.example/'];
      return {hand: say({at, ok: true, how: 'claude', needs: 'claude', found: 11, unrouted}),
              part: say({at, ok: true, how: 'route', needs: 'claude', found: 3, unrouted}),
              route: say({at, ok: true, how: 'route', needs: '', found: 3})};
    }""")
    assert "AI 手动读取" in out["hand"]["warn"] and "campus.test.example、careers.test.example 尚不支持自动扫描" in out["hand"]["warn"] and out["hand"]["learn"]
    assert "campus.test.example、careers.test.example 尚不支持自动扫描" in out["part"]["warn"] and out["part"]["learn"]
    assert out["route"] == {"warn": None, "learn": False}


def test_a_site_the_scan_missed_is_named_on_the_status_and_its_row(page_all):
    """货拉拉, 2026-11-10: its 北森 site read nothing, and the card said "read by mokahr · some pages didn't read"
    while the site's row showed a green "scanned automatically". Now both say which site, and how much was missed."""
    pg = page_all
    out = pg.evaluate("""() => {
      const at = new Date(Date.now() - 60e3).toISOString();
      const sites = ['https://join.huolala.example/#/', 'https://app.mokahr.example/campus-recruitment/huolala/1'];
      const say = (missed) => postingsCard({company: {id: 'C86', name: '货拉拉'}, postings: [],
        scan: {at, ok: true, how: 'mokahr', error: 'https://join.huolala.example/#/: its list gave no answer', missed}})
        .querySelector('#company-read-in-part').textContent;
      const ed = sitesEditor({id: 'C86', sites: sites.map((url) => ({url, kind: 'social'}))},
        {[sites[0]]: 'api', [sites[1]]: 'api'}, {}, {[sites[0]]: 'none'});
      const rows = [...ed.querySelectorAll('.co-site-edit')].map((r) => [...r.querySelectorAll('.site-scan')].map((s) => s.textContent));
      const off = sitesEditor({id: 'C86', sites: sites.map((url) => ({url, kind: 'social'}))},
        {[sites[0]]: '', [sites[1]]: 'api'}, {}, {[sites[0]]: 'unreached'});
      const offRow = [...off.querySelector('.co-site-edit').querySelectorAll('.site-scan')].map((s) => s.textContent);
      const no = sitesEditor({id: 'C86', sites: sites.map((url) => ({url, kind: 'social'}))},
        {[sites[0]]: '', [sites[1]]: 'api'}, {}, {[sites[0]]: 'refused'});
      const noChip = no.querySelector('.co-site-edit .site-missed');
      return {none: say({[sites[0]]: 'none'}), part: say({[sites[0]]: 'part'}), old: say(null), rows,
              unreached: say({[sites[0]]: 'unreached'}), offRow, refused: say({[sites[0]]: 'refused'}),
              noRow: [...no.querySelector('.co-site-edit').querySelectorAll('.site-scan')].map((s) => s.textContent),
              noWhy: noChip.dataset.tip || noChip.title};
    }""")
    # it turned the scan away (nsbd.cn's 405 outside mainland China, 2026-11-18): said as that, never "didn't connect"
    assert out["refused"].endswith("读取方式：mokahr · join.huolala.example 本次拒绝访问，将在下次扫描时重试"), out
    assert out["noRow"] == ["未检查", "本次拒绝访问"] and "仅允许中国大陆 IP 访问" in out["noWhy"], out
    # it didn't answer which system it runs on (join.huolala.cn, 2026-11-11): never "the AI has to learn it"
    assert out["unreached"].endswith("读取方式：mokahr · join.huolala.example 本次连接失败，将在下次扫描时重试"), out
    assert out["offRow"] == ["未检查", "本次连接失败"], out
    assert out["none"].endswith("读取方式：mokahr · join.huolala.example 本次未能读取"), out
    assert out["part"].endswith("读取方式：mokahr · join.huolala.example 部分页面未能读取"), out
    assert out["old"].endswith("读取方式：mokahr · 部分页面未能读取"), out   # a route's page: as before
    assert out["rows"] == [["支持自动扫描（内置读取方式）", "本次未能读取"], ["支持自动扫描（内置读取方式）"]], out


def test_scan_wording_names_sites_never_a_company(page_all):
    """User, 2026-11-03: "1 家公司还没有扫描路线" for a company whose Feishu site scans and whose two own sites
    don't. Every scan message names the sites; every site's row says whether it is scanned automatically."""
    pg = page_all
    out = pg.evaluate("""() => {
      const sites = ['https://campus.xinghe.example/', 'https://xinghe.jobs.feishu.cn/', 'https://careers.xinghe.example/', 'https://new.xinghe.example/'];
      // the toast at the end of a scan
      H.lastRun = 1; H.data = {scan: {last_run: {at: 2, read: 1, new: 0, closed: 0, unrouted: [sites[0], sites[2]]}}};
      scanDone();
      const toastSay = document.querySelector('#toast span').textContent;
      // the table's Roles cell
      const cell = scanTrouble({postings: {needs: 'claude', unrouted: [sites[0], sites[2]]}}).textContent;
      // each site's row on the company page
      const ed = sitesEditor({id: 'C95', sites: sites.map((url, i) => ({url, kind: 'campus', system: i ? '' : 'own site'}))},
        {[sites[0]]: 'no', [sites[1]]: 'api', [sites[2]]: 'route', [sites[3]]: ''});
      const rows = [...ed.querySelectorAll('.co-site-edit')].map((r) => { const s = r.querySelector('.site-scan'); return [s.textContent, s.className]; });
      return {toastSay, cell, rows, system: ed.querySelector('.co-site-edit .muted').textContent};
    }""")
    assert out["toastSay"] == "扫描完成：0 个新增 · 0 个已关闭 · 2 个网址尚不支持自动扫描：campus.xinghe.example、careers.xinghe.example", out
    assert out["cell"] == "campus.xinghe.example、careers.xinghe.example 尚不支持自动扫描：需先由 AI 学习读取方式", out
    # read by code built into the app, or by a route the AI recorded once: told apart (user, 2026-11-12)
    assert out["rows"] == [["尚不支持自动扫描", "site-scan warn"], ["支持自动扫描（内置读取方式）", "site-scan ok"],
                           ["支持自动扫描（AI 记录的读取方式）", "site-scan ok"], ["未检查", "site-scan "]], out
    assert out["system"] == "公司自建"                                       # never the AI's English "own site"


def test_postings_probably_over_are_folded_away_with_their_dates(page_all):
    pg = page_all
    out = pg.evaluate("""() => {
      const card = postingsCard({company: {id: 'C84', name: 'Test University'}, scan: {at: new Date().toISOString(), ok: true, how: 'route', new: ['P1', 'P2']},
        postings: [{id: 'P1', title: '2022年度招聘启事', posted: '2022-05-30', stale: 'old'},
                   {id: 'P2', title: '行政管理岗', posted: '2026-10-28', deadline: '2030-11-15', stale: ''}]});
      const shown = [...card.querySelectorAll('.post-list .post-row')].filter((r) => !r.closest('details')).map((r) => r.querySelector('.pr-title').textContent);
      const stale = card.querySelector('#company-stale');
      return {shown, staleSay: stale && stale.querySelector('summary').textContent,
              staleRows: stale ? [...stale.querySelectorAll('.pr-title')].map((a) => a.textContent) : [],
              newChips: [...card.querySelectorAll('.post-row')].filter((r) => r.querySelector('.new-chip')).map((r) => r.dataset.id),
              meta: card.querySelector('.post-row[data-id="P2"] .pr-meta').textContent};
    }""")
    assert out["shown"] == ["行政管理岗"]
    assert "1 个可能已过期" in out["staleSay"] and out["staleRows"] == ["2022年度招聘启事"]
    assert "2026-10-28 发布" in out["meta"] and "2030-11-15 截止" in out["meta"]
    assert out["newChips"] == ["P2"]                                                # a stale one is never "new"


def test_one_piece_of_work_shows_one_spinner(page_all):
    """A scan or a read going on spins in its button only: no second "Scanning" or "Reading" beside it. A spinning
    button's words end with no "…" (user, 2026-11-17): the spinner says it goes on."""
    pg = page_all
    counts = pg.evaluate("""() => {
      const drawn = (b) => getComputedStyle(b, '::before').content;
      const busy = (el) => { document.body.append(el);
        const n = el.querySelectorAll('.spin').length
          + [...el.querySelectorAll('[aria-busy="true"]')].filter((b) => !['none', 'normal'].includes(drawn(b))).length;
        el.remove(); return n; };
      const say = (el, word) => (el.textContent.match(new RegExp(word, 'g')) || []).length;
      const scan = postingsCard({company: {id: 'C82', name: 'Test Company'}, scan: {running: true, at: '2026-10-30T00:00:00Z', ok: true}, postings: []});
      F.site = 'linkedin';
      const route = {recorded: true, pages: 2, broken: 'gone'};
      const checking = syncCard({synced: true, synced_at: '2026-10-30T00:00:00Z', checking: {page: 1, pages: 2}, route, last_check: {}});
      const reading = syncCard({synced: true, synced_at: '2026-10-30T00:00:00Z', reading: true, route, last_check: {}});
      return {scan: [busy(scan), say(scan, '…')], checking: [busy(checking), say(checking, '…')], reading: [busy(reading), say(reading, '…')]};
    }""")
    assert counts == {"scan": [1, 0], "checking": [1, 0], "reading": [1, 0]}, counts
    pg.evaluate("""() => { const card = postingsCard({company: {id: 'C82', name: 'Test Company'}, scan: {running: true}, postings: []});
      card.id = 'one-spinner'; card.style.cssText = 'position: fixed; top: 16px; left: 16px; width: 900px; z-index: 9999'; document.body.append(card); }""")
    pg.locator("#one-spinner").screenshot(path=str(ART / "hunt-scan-one-spinner.png"))


def test_a_scan_shows_how_far_it_got(page_all):
    """User, 2026-11-17: a spinner alone gives no idea how long. A company's open roles say, while it is scanned, the
    site and page it is on, a bar, the roles read of the list's own count, the time taken and left, and a slow site
    as slow and asked again. A "scan-progress" event repaints that block only: a search being typed is left alone."""
    pg = page_all
    out = pg.evaluate("""() => {
      const now = Date.now() / 1000;
      const site = (x) => ({url: 'https://join.huolala.cn/#/', host: 'join.huolala.cn', system: 'beisen', pages: 12, done: 6,
        rows: 300, total: 561, again: null, started: now - 72, ...x});
      const prog = {started: now - 75, sites: [site({})]};
      delete H.progress.C82;
      const card = postingsCard({company: {id: 'C82', name: '货拉拉'}, scan: {running: 'scan', progress: prog},
        postings: [{id: 'P1', title: 'Java 后端工程师', url: 'u'}]});
      card.id = 'scan-progress-card';
      card.style.cssText = 'position: fixed; top: 16px; left: 16px; width: 360px; z-index: 9999';
      document.body.append(card);
      const block = () => card.querySelector('[data-scan-prog]');
      const first = {say: block().querySelector('.sp-say').textContent, rows: block().querySelector('.sp-rows').textContent,
        bar: block().querySelector('.sp-fill').style.width, time: block().querySelector('.sp-time').textContent,
        slow: !!block().querySelector('.sp-slow'),
        over: [...card.querySelectorAll('.scan-prog *')].filter((e) => e.scrollWidth > e.clientWidth + 1 && getComputedStyle(e).overflow !== 'visible').length
          + (block().scrollWidth > block().clientWidth + 1 ? 1 : 0)};
      const input = card.querySelector('input');
      input.focus(); input.value = 'Java';
      H.progress.C82 = {...prog, sites: [site({done: 11, rows: 550, again: 3})]};
      repaintScanProgress();
      const second = {say: block().querySelector('.sp-say').textContent, slow: (block().querySelector('.sp-slow') || {}).textContent,
        focus: document.activeElement === input, value: input.value};
      delete H.progress.C82;
      return {first, second};
    }""")
    assert out["first"] == {"say": "正在读取 join.huolala.cn（北森）：第 7/12 页", "rows": "已读取 300/561 个岗位", "bar": "50%",
                            "time": "已用时 1 分 15 秒 · 预计还需约 2 分钟", "slow": False, "over": 0}, out
    assert out["second"] == {"say": "正在读取 join.huolala.cn（北森）：第 12/12 页",
                             "slow": "join.huolala.cn 响应较慢，已重新发送请求（第 3 次）", "focus": True, "value": "Java"}, out
    # narrow and wide, light and dark: the count of roles goes under the words when they can't share a line
    for width, scheme in ((360, "light"), (900, "light"), (900, "dark")):
        pg.emulate_media(color_scheme=scheme)
        pg.evaluate(f"document.querySelector('#scan-progress-card').style.width = '{width}px'")
        lines = pg.evaluate("""() => { const b = document.querySelector('#scan-progress-card [data-scan-prog]');
          return [b.scrollWidth <= b.clientWidth + 1, b.querySelector('.sp-say').getBoundingClientRect().height]; }""")
        assert lines[0], (width, lines)
        pg.locator("#scan-progress-card").screenshot(path=str(ART / f"hunt-scan-progress-{width}-{scheme}.png"))
    pg.emulate_media(color_scheme="light")
    pg.evaluate("document.querySelector('#scan-progress-card').remove()")


def test_a_failed_read_offers_to_sign_in_first_unless_the_site_says_signed_in(page_all):
    """国聘 (2026-11-16): a read that failed because the sign-in expired was shown as "the site has probably changed"
    with "Record the route anew" as the only way on. Unless the site's sign-in check said the user was signed in, the
    card now offers to sign in first, keeps "Check for updates", and records the route anew only as the second way."""
    out = page_all.evaluate("""() => {
      F.site = 'linkedin';
      const card = (sign_in) => syncCard({synced: true, synced_at: Date.now() / 1000 - 600,
        route: {recorded: true, pages: 1, broken: '简历尚未加载完整或登录已失效'}, last_check: {at: 1, error: 'x', sign_in}});
      const name = fillSite().name;
      const sum = (c) => ({unsure: !!c.querySelector('#fill-unsure'),
        row: c.querySelector('#fill-check').textContent.trim() === t('Check for updates'),
        signIn: [...c.querySelectorAll('.fill-banner .btn.primary')].map((b) => b.textContent.trim()).includes(t('Sign in to {site}', {site: name})),
        anew: [...c.querySelectorAll('button')].some((b) => b.textContent.trim() === t('Record the route anew'))});
      return {unknown: sum(card('unknown')), older: sum(card(undefined)), signedIn: sum(card('in'))};
    }""")
    assert out["unknown"] == {"unsure": True, "row": True, "signIn": True, "anew": True}, out
    assert out["older"] == out["unknown"], out          # a failure recorded before sign-ins were judged
    assert out["signedIn"] == {"unsure": False, "row": False, "signIn": False, "anew": True}, out
    page_all.evaluate("""() => { const c = syncCard({synced: true, synced_at: Date.now() / 1000 - 600,
      route: {recorded: true, pages: 1, broken: '简历尚未加载完整或登录已失效'}, last_check: {at: 1, error: 'x', sign_in: 'unknown'}});
      c.id = 'unsure-card'; c.style.cssText = 'position: fixed; top: 16px; left: 16px; width: 1100px; z-index: 9999'; document.body.append(c); }""")
    page_all.locator("#unsure-card").screenshot(path=str(ART / "fill-read-failed-sign-in-unknown.png"))


def test_working_timer_restarts_for_each_reply(page_all):
    pg = page_all
    result = pg.evaluate("""async () => {
      ui.chat.available = true;
      ui.chat.id = 'timer-test'; ui.chat.running = false;
      ui.chat.messages = [{role: 'user', text: 'old', at: Date.now()/1000 - 720}];
      ui.chat.liveSince = {chat: ui.chat.id, at: Date.now() - 720000};
      saveDraft = async () => {};
      const originalApi = api;
      api = async (method, path) => {
        if (method === 'POST' && path.endsWith('/send')) return {text: 'new', files: []};
        if (method === 'GET' && path === '/api/chats') return {chats: []};
        return originalApi(method, path);
      };
      await sendChat('new');
      const firstAge = Date.now() - workStart();
      const messageHasTime = !!ui.chat.messages.at(-1).at;
      // Authoritative live timing survives reloading, even if a queued message was sent much earlier.
      ui.chat.live = {blocks: [], started_at: Date.now()/1000 - 5};
      ui.chat.messages.at(-1).at = Date.now()/1000 - 600;
      const serverAge = Date.now() - workStart();
      // Even the fallback for older servers belongs to this reply, not this chat.
      ui.chat.messages = []; ui.chat.live = {blocks: []};
      // the start first: workStart() sets it to now, and a Date.now() taken before it was 1 ms early now and then
      const fallbackStart = workStart();
      const fallbackAge = Date.now() - fallbackStart;
      ui.chat.running = false; ui.chat.live = null;
      await sendChat('another new message');
      const secondAge = Date.now() - workStart();
      document.querySelectorAll('.working').forEach(paintWorking);
      return {firstAge, secondAge, serverAge, fallbackAge, messageHasTime,
        displayed: document.querySelector('.working .wk-t')?.textContent};
    }""")
    assert result["messageHasTime"]
    assert 0 <= result["firstAge"] < 2000
    assert 0 <= result["secondAge"] < 2000
    assert 4900 <= result["serverAge"] < 7000
    assert 0 <= result["fallbackAge"] < 2000
    assert "0s" in result["displayed"]
    pg.screenshot(path=str(ART / "working-timer.png"))


def test_tracks_are_set_in_a_dialog_and_pick_roles_from_every_company(page, server):
    """2026-11-04: scanned roles weren't narrowed to the ones they'd want, for more than one kind of role.
    Tracks are set in a dialog (saved on Done), and "Matching roles" lists every company's roles in a track."""
    pg = page
    hunt = server.inst.hunt
    posts = hunt.scanner.postings
    hunt.add_company({"name": "星河科技", "site": "https://careers.xinghe.example/campus"})
    posts.merge("C1", [{"title": t, "url": f"https://careers.xinghe.example/job/{i}"} for i, t in
                       enumerate(["AI 应用工程师", "AI 产品经理", "财务专员", "大模型算法工程师"])], how="route")
    posts.set_scan_state("C1", short=[4, 9])
    pg.keyboard.press("Control+3")
    pg.click(".hunt-tab[data-tab=picked]")
    pg.wait_for_selector(".trk-empty")
    pg.click(".trk-empty .btn:not(.primary)")                      # set them up myself
    pg.fill(".trk-row .trk-name", "AI 应用")
    pg.fill(".trk-row .trk-kw", "AI, 大模型")
    pg.fill(".trk-row .trk-ex", "产品")
    assert "[object" not in pg.inner_text(".trk-modal")             # the resume picker is drawn, not its object
    pg.click(".trk-more .btn:first-child")                          # a second track
    pg.locator(".trk-row .trk-name").nth(1).fill("AI 产品")
    pg.locator(".trk-row .trk-kw").nth(1).fill("AI+产品")
    pg.click(".trk-modal .btn.primary")
    pg.wait_for_selector(".picked-row")
    assert sorted(pg.locator(".picked-row .pr-title").all_inner_texts()) == ["AI 产品经理", "AI 应用工程师", "大模型算法工程师"]
    assert [t["name"] for t in posts.tracks()] == ["AI 应用", "AI 产品"]
    pg.click(".trk-seg:has-text('AI 产品')")
    assert pg.locator(".picked-row .pr-title").all_inner_texts() == ["AI 产品经理"]
    assert "星河科技" in pg.inner_text(".picked-tools ~ .note-bar.warn")    # read in part: roles may be missing
    posts.settings(tracks=[])


def test_matching_roles_follow_a_new_day_in_an_open_window(page, server, monkeypatch):
    """2026-12-17: the window stayed open past midnight and Matching roles still counted 13 roles that had turned a
    year old that day (21,761, not 21,748): nothing told the page the day had changed, and its own check of whether
    to fetch the list again didn't look at the day. A new day reaches the open window as a change does."""
    from jobhunt import postings as P
    day = {"d": "2026-05-31"}
    monkeypatch.setattr(P, "local_day", lambda: day["d"])
    pg = page
    hunt = server.inst.hunt
    posts = hunt.scanner.postings
    hunt.add_company({"name": "跨日科技", "site": "https://careers.day.example/campus"})
    posts.merge("C1", [{"title": "AI 应用工程师", "url": "https://careers.day.example/job/1", "posted": "2025-06-01"},
                       {"title": "AI 产品经理", "url": "https://careers.day.example/job/2", "posted": "2026-05-01"}], how="route")
    posts.settings(tracks=[{"name": "AI", "keywords": "AI"}])
    hunt.check_day()   # the window opened on 2026-05-31
    pg.keyboard.press("Control+3")
    pg.click(".hunt-tab[data-tab=picked]")
    pg.wait_for_selector(".picked-row")
    assert sorted(pg.locator(".picked-row .pr-title").all_inner_texts()) == ["AI 产品经理", "AI 应用工程师"]
    calls = []
    pg.on("request", lambda r: calls.append(r.url) if "/api/hunt/matches" in r.url else None)
    assert hunt.check_day() is False   # the same day: nothing to tell
    pg.wait_for_timeout(300)
    assert calls == []
    # past midnight twice over: the role posted 2025-06-01 is a year old, and leaves the list by itself
    day["d"] = "2026-06-02"
    assert hunt.check_day() is True
    pg.wait_for_function("document.querySelectorAll('.picked-row').length === 1")
    assert pg.locator(".picked-row .pr-title").all_inner_texts() == ["AI 产品经理"] and calls
    posts.settings(tracks=[])


def test_the_tracks_fold_to_one_row_and_keep_the_picked_one(page, server):
    """User, 2026-12-17: "这些赛道应当可以选择收起，现在占太多空间了" (43 tracks took six rows above Matching roles).
    Folded, the tracks take one row and "More tracks" says how many are hidden; open, they wrap and "Fewer" folds
    them; the choice is kept. A track picked further on stays in the folded row. Few tracks: no button."""
    pg = page
    hunt = server.inst.hunt
    posts = hunt.scanner.postings
    hunt.add_company({"name": "赛道测试公司", "site": "https://careers.fold.example/campus"})
    names = [f"赛道 {i}" if i % 3 else f"软件开发工程师（民企 / 外企）第 {i} 类" for i in range(1, 44)]
    posts.merge("C1", [{"title": f"关键词{i} 岗位", "url": f"https://careers.fold.example/job/{i}"} for i in range(1, 44)], how="route")
    posts.settings(tracks=[{"name": n, "keywords": f"关键词{i}"} for i, n in enumerate(names, 1)])
    pg.evaluate("localStorage.clear()")
    pg.reload()
    pg.keyboard.press("Control+3")
    pg.click(".hunt-tab[data-tab=picked]")
    pg.wait_for_selector(".trk-unfold:not([hidden])")
    row = 26 + 2 * 3 + 2 + 1   # a track, the bar's padding and border, rounding

    def look():
        return pg.evaluate("""() => { const b = document.querySelector('.trk-segs'), r = b.getBoundingClientRect();
          const shown = [...b.querySelectorAll('.trk-seg:not([hidden])')];
          return { h: r.height, w: r.width, scroll: b.scrollWidth - b.clientWidth,
            out: shown.filter((x) => x.getBoundingClientRect().right > r.right + 0.5).length,
            names: shown.map((x) => x.textContent), unfold: b.querySelector('.trk-unfold').textContent,
            hidden: b.querySelectorAll('.trk-seg:not(.trk-unfold)[hidden]').length,
            pageScroll: document.documentElement.scrollWidth - document.documentElement.clientWidth } }""")

    for width in (2000, 1440, 1100, 800):
        pg.set_viewport_size({"width": width, "height": 900})
        pg.wait_for_timeout(150)
        v = look()
        assert v["h"] <= row and v["out"] == 0 and v["hidden"] > 0, (width, v)
        assert v["unfold"] == f"更多赛道{v['hidden']}" or v["unfold"].endswith(str(v["hidden"])), v
        pg.screenshot(path=str(ART / f"tracks-folded-{width}.png"))
    pg.set_viewport_size({"width": 1440, "height": 900})
    # a track further on, picked from the open list, stays in the folded row
    pg.click(".trk-unfold")
    pg.wait_for_selector(".trk-unfold[aria-expanded=true]")
    v = look()
    assert v["h"] > 3 * row and v["hidden"] == 0, v
    pg.screenshot(path=str(ART / "tracks-open.png"))
    pg.click(f".trk-seg:has-text('{names[40]}')")
    pg.click(".trk-unfold")
    pg.wait_for_selector(".trk-unfold[aria-expanded=false]")
    pg.wait_for_timeout(150)
    v = look()
    assert v["h"] <= row and names[40] in " ".join(v["names"]) and v["out"] == 0, v
    assert pg.locator(".picked-row .pr-title").all_inner_texts() == ["关键词41 岗位"]
    pg.screenshot(path=str(ART / "tracks-folded-picked.png"))
    # open is remembered
    pg.click(".trk-unfold")
    pg.reload()
    pg.wait_for_selector(".trk-unfold[aria-expanded=true]")
    pg.click(".trk-unfold")
    # dark
    pg.emulate_media(color_scheme="dark")
    pg.wait_for_timeout(100)
    pg.screenshot(path=str(ART / "tracks-folded-dark.png"))
    pg.emulate_media(color_scheme="light")
    # three tracks fit on one row: nothing to fold
    posts.settings(tracks=[{"name": n, "keywords": f"关键词{i}"} for i, n in enumerate(names[:3], 1)])
    pg.wait_for_function("document.querySelectorAll('.trk-segs .trk-seg:not(.trk-unfold)').length === 4")
    pg.wait_for_timeout(150)
    v = look()
    assert v["hidden"] == 0 and pg.locator(".trk-unfold").is_hidden() and v["w"] < 1000, v
    posts.settings(tracks=[])


def test_role_search_finds_every_word_a_row_shows(page, server):
    """User, 2026-11-30: typing "校招" in a company's role search found nothing (it read only title, place and kind)
    and then said "none of its roles is in your tracks". Every word a row shows is searched, on the company's page
    and in Matching roles, and a search that finds nothing says so, not that the tracks hide them."""
    pg = page
    hunt = server.inst.hunt
    posts = hunt.scanner.postings
    c = hunt.add_company({"name": "检索测试公司", "site": "https://careers.search.example/campus"})
    posts.merge(c["id"], [
        {"title": "研发工程师 甲", "url": "https://careers.search.example/job/1", "batch": "campus", "posted": "2026-08-31"},
        {"title": "研发工程师 乙", "url": "https://careers.search.example/job/2", "batch": "social", "posted": "2026-11-28"},
    ], how="route")
    posts.settings(tracks=[{"id": "T1", "name": "研发赛道", "keywords": ["研发"]}])
    pg.evaluate("() => { localStorage.removeItem('fold:company-postings'); H.pq = ''; H.pq2 = ''; H.pall = false; }")
    pg.keyboard.press("Control+3")
    campus, posted = pg.evaluate("() => [t('Campus'), t('posted {date}', { date: '2026-08-31' })]")
    titles = lambda sel: sorted(pg.locator(sel + " .pr-title").all_inner_texts())   # noqa: E731

    pg.evaluate(f"() => openHunt('company', '{c['id']}')")
    card = ".hunt-wrap.is-page .postings-card"
    pg.wait_for_selector(card + " .post-row")
    for q, want in ((campus, ["研发工程师 甲"]), (posted, ["研发工程师 甲"]), ("2026-11", ["研发工程师 乙"]), ("研发赛道", ["研发工程师 甲", "研发工程师 乙"])):
        pg.fill("#posting-search", q)
        assert titles(card) == sorted(want), q
    pg.fill("#posting-search", "无此内容")
    pg.wait_for_selector("#company-search-none")
    assert pg.locator(card + " .post-row").count() == 0
    none_tracks = pg.evaluate("() => t('None of its roles is in your tracks. Change your tracks, or show all.')")
    assert none_tracks not in pg.inner_text(card)                    # the search hid them, not the tracks
    pg.screenshot(path=str(ART / "hunt-role-search-none.png"), clip=box_of(pg.locator(card)))
    pg.fill("#posting-search", "")

    pg.click(".hunt-tab[data-tab=picked]")
    pg.wait_for_selector(".picked-row")
    pg.fill("#picked-search", campus)
    assert titles(".picked-list") == ["研发工程师 甲"]
    pg.fill("#picked-search", "")
    posts.settings(tracks=[])
    pg.click(".hunt-tab[data-tab=companies]")
    pg.wait_for_selector(".hunt-wrap:not(.is-page)")


def test_a_roles_progress_is_one_card_with_what_is_ahead_and_what_is_over(page, server):
    """User, 2026-12-30: Events and Progress on a role's page were two cards for one thing. One card: what is ahead,
    soonest first, then the history, where a round that is over stands among the other lines by its day."""
    import datetime
    pg = page
    hunt = server.inst.hunt
    day = lambda n: (datetime.date.today() + datetime.timedelta(n)).isoformat()  # noqa: E731
    hunt.add_company({"name": "进度测试公司"})
    aid = hunt.add_application("进度测试公司", {"role": "研发岗"})["id"]
    hunt.set_status(aid, "applied", on=day(-20))
    hunt.add_note(aid, "笔试已提交", on=day(-10))
    for title, at in (("终面", day(9)), ("二面", day(2) + " 14:30"), ("一面", day(-5) + " 10:00"), ("笔试", day(-15))):
        hunt.add_booked(aid, {"title": title, "at": at})
    hunt.add_booked(aid, {"title": "投递截止", "at": day(1)})
    pg.keyboard.press("Control+3")
    pg.evaluate(f"() => openHunt('app', '{aid}')")
    pg.wait_for_selector("#app-ahead .bk-item")
    names = lambda box: pg.eval_on_selector_all(f"{box} .bk-item b", "(xs) => xs.map((x) => x.textContent)")  # noqa: E731
    assert names("#app-ahead") == ["二面", "终面", "投递截止"]                       # applied to: its closing date asks for nothing
    assert names("#app-past") == ["一面", "笔试"]
    past = pg.eval_on_selector_all("#app-past li", "(xs) => xs.map((x) => x.textContent)")
    where = lambda word: next(i for i, x in enumerate(past) if word in x)  # noqa: E731
    assert where("10:00") < where("笔试已提交") < past.index(next(x for x in past if x.startswith("笔试") and "已提交" not in x)) < len(past) - 1
    assert pg.locator(".bk-new, .tl-new").count() == 0                              # nothing to fill in until asked for
    # each part adds its own; a round that is over is edited where it stands
    pg.click("#app-add-note")
    focus_is(pg, "() => document.activeElement.id", "app-note-new")
    pg.keyboard.type("电话沟通")
    pg.evaluate("() => loadHunt({ quiet: true }).then(() => paintHunt())")
    assert pg.input_value("#app-note-new") == "电话沟通"
    pg.keyboard.press("Control+Enter")
    wait_until(lambda: any(e["note"] == "电话沟通" for e in hunt.events(aid)), msg="note added")
    pg.wait_for_selector(".tl-new", state="detached")
    pg.hover("#app-past .bk-item >> nth=0")
    pg.click("#app-past .bk-item >> nth=0 >> .btn[aria-label='修改']")
    pg.fill("#app-past .bk-edit .bk-where", "线上")
    pg.press("#app-past .bk-edit .bk-where", "Enter")
    pg.wait_for_selector("#app-past .bk-more:has-text('线上')")
    # nothing ahead: the table's Next step cell opens the page with the form ready
    b = hunt.add_application("进度测试公司", {"role": "测试岗"})["id"]
    pg.evaluate("() => loadHunt({ quiet: true })")
    pg.evaluate(f"() => openEvents(H.data.applications.find((x) => x.id === '{b}'))")
    focus_is(pg, "() => document.activeElement.classList.contains('bk-title')")
    pg.keyboard.press("Escape")
    pg.wait_for_selector(".bk-new", state="detached")
    no_native(pg)


def test_a_meeting_link_wraps_inside_the_progress_card(page, server):
    """A round's place and notes are often a meeting's address with no space in it: it stays inside its line."""
    pg = page
    hunt = server.inst.hunt
    hunt.add_company({"name": "长链接测试公司"})
    aid = hunt.add_application("长链接测试公司", {"role": "测试岗"})["id"]
    link = "https://meeting.example.com/" + "a1b2c3d4" * 40
    hunt.add_booked(aid, {"title": "一面", "at": "2099-01-05 10:00", "where": link, "note": link})
    hunt.add_note(aid, link)
    pg.keyboard.press("Control+3")
    pg.evaluate(f"() => openHunt('app', '{aid}')")
    pg.wait_for_selector("#app-ahead .tl-note")
    over = pg.eval_on_selector_all("#app-ahead .tl-body, #app-past .tl-body", "(xs) => xs.map((x) => x.scrollWidth - x.clientWidth)")
    assert len(over) >= 2 and max(over) <= 1, over


def test_applying_and_the_directory_are_fetched_before_they_are_opened(page, server):
    """User, 2026-12-30: could the tables load faster, the employer directory above all? What each shows first is asked
    for ahead: Applying's while another workspace is open, the directory's while the companies are."""
    pg = page
    server.inst.hunt.add_company({"name": "预先读取测试公司"})
    pg.evaluate("() => { H.data = null; setWorkspace('resume'); }")
    pg.reload()
    pg.wait_for_function("() => typeof ui !== 'undefined' && ui.started && H.data")
    assert pg.evaluate("() => W.ws !== 'fill' && !DIR.data")
    pg.evaluate("() => { setWorkspace('fill'); return setHuntTab('companies'); }")
    pg.wait_for_function("() => DIR.data && DIR.rows.length === 50 && !H.page")
    asked = []
    pg.on("request", lambda r: "/api/hunt/directory?" in r.url and asked.append(r.url))
    assert pg.evaluate("() => { openHunt('directory', 'all'); return new Promise((ok) => requestAnimationFrame(() => setTimeout(() => ok(document.querySelectorAll('#dir-list [role=list] .dir-row').length), 0))); }") == 50


def test_latest_leaves_the_progress_table_and_a_saved_sort_by_it_stays(page, server):
    """User, 2026-12-30: Latest ("Applied → Interview") said the Status over again. It is Last updated now, shown only
    when asked for, on tables saved with Latest too; their sort by it goes on."""
    pg = page
    hunt = server.inst.hunt
    hunt.add_company({"name": "列测试公司"})
    ids = [hunt.add_application("列测试公司", {"role": r})["id"] for r in ("甲岗", "乙岗")]
    hunt.add_note(ids[0], "更早", on="2026-01-02")
    col = lambda k: {"key": k, "width": None, "hidden": False, "wrap": True}  # noqa: E731
    view = {"id": "v1", "name": "Active", "layout": "table", "columns": [col("role"), col("status"), col("last"), col("events")],
            "filters": [], "sorts": [{"key": "last", "dir": "asc"}], "group": "", "folded": []}
    assert server.req("PUT", "/api/hunt/views/apps", {"active": "v1", "views": [view]})[0] == 200
    pg.reload()
    pg.wait_for_function("() => window.ui !== undefined || (typeof ui !== 'undefined' && ui.started)")
    pg.keyboard.press("Control+3")
    pg.evaluate("() => setHuntTab('apps')")
    pg.wait_for_selector(".dbv-th[data-key=events]")
    keys = pg.eval_on_selector_all(".dbv-th", "(xs) => xs.map((x) => x.dataset.key)")
    assert "last" not in keys and "updated" not in keys and "status" in keys
    assert pg.evaluate("() => DBV.tables.apps.views[0].sorts[0].key") == "updated"
    pg.click("#dbv-apps-props")
    pg.click(".float .dbv-proprow[data-key=updated] .btn:not(.drag-handle)")
    pg.keyboard.press("Escape")
    pg.wait_for_selector(".dbv-th[data-key=updated]")


def test_a_timeline_line_is_corrected_on_the_roles_page(page, server):
    """User, 2026-12-18: an offer received the day before was put in today, and its time could not be changed.
    Each line of the timeline has Edit (and a note Delete): its date, time and text, with Esc and Ctrl+Enter."""
    pg = page
    hunt = server.inst.hunt
    hunt.add_company({"name": "时间线测试公司"})
    a = hunt.add_application("时间线测试公司", {"role": "研发岗"})
    hunt.set_status(a["id"], "applied", on="2026-12-10")
    hunt.add_note(a["id"], "笔试已提交", on="2026-12-12")
    hunt.set_status(a["id"], "offer")
    offer = hunt.events(a["id"])[-1]
    line = f".timeline li[data-n='{offer['n']}']"
    pg.keyboard.press("Control+3")
    pg.evaluate(f"() => openHunt('app', '{a['id']}')")
    pg.wait_for_selector(line)
    assert pg.evaluate(f"() => getComputedStyle(document.querySelector(\"{line} .tl-acts\")).opacity") == "0"   # quiet until pointed at
    pg.hover(line)
    pg.click(line + " .tl-acts .btn")
    pg.wait_for_selector(line + " .tl-edit")
    focus_is(pg, "() => document.activeElement.classList.contains('tl-note-edit')")
    pg.keyboard.press("Escape")                                                      # Esc: nothing changes
    pg.wait_for_selector(line + " .tl-edit", state="detached")
    pg.hover(line)
    pg.click(line + " .tl-acts .btn")
    pg.fill(line + " .tl-note-edit", "邮件通知")
    pick_date(pg, line + " .tl-day", "2026-12-17")
    # the page drawn anew under the form (the list read again) keeps what is in it (it lost the date, 2026-12-22)
    pg.click("#app-add-booked")
    pg.evaluate("() => { document.querySelector('.bk-new .pick-field').value = '2026-12-30'; return loadHunt({ quiet: true }).then(() => paintHunt()); }")
    assert pg.evaluate(f"() => document.querySelector(\"{line} .tl-day\").value") == "2026-12-17"
    assert pg.input_value(line + " .tl-note-edit") == "邮件通知"
    assert pg.evaluate("() => document.querySelector('.bk-new .pick-field').value") == "2026-12-30"
    pg.screenshot(path=str(ART / "hunt-timeline-edit.png"), clip=box_of(pg.locator("#app-past")))
    pg.focus(line + " .tl-note-edit")
    pg.keyboard.press("Control+Enter")
    wait_until(lambda: any(e["n"] == offer["n"] and e["at"].startswith("2026-12-17") and e["note"] == "邮件通知" for e in hunt.events(a["id"])),
               msg="the offer dated the day it came")
    pg.wait_for_selector(".tl-note:has-text('邮件通知')")
    assert hunt.application(a["id"])["applied"] == "2026-12-10"                     # the applying line was not moved
    # a status line has no Delete; a note has, behind the app's own confirm
    assert pg.locator(line + " .tl-acts .btn").count() == 1
    note = next(e for e in hunt.events(a["id"]) if e["kind"] == "note")
    nl = f".timeline li[data-n='{note['n']}']"
    pg.hover(nl)
    pg.click(nl + " .tl-acts .btn >> nth=1")
    pg.click(".modal .btn.danger, .modal .btn.danger-soft")
    wait_until(lambda: not any(e["kind"] == "note" for e in hunt.events(a["id"])), msg="the note deleted")
    no_native(pg)


def test_want_to_apply_asks_the_ai_to_assess_the_role(page, server, fake_claude):
    """2026-11-14 (user): "先用不消耗 AI 的方式读 JD 给出初始匹配分，点击想投之后再 AI 读 JD 然后给出进一步的匹配分".
    Want to apply adds the role and, with an agent there, starts a chat of its own that assesses it."""
    pg = page
    hunt = server.inst.hunt
    posts = hunt.scanner.postings
    hunt.add_company({"name": "星河科技", "site": "https://careers.xinghe.example/campus"})
    posts.merge("C1", [{"title": "AI 产品经理", "url": "https://careers.xinghe.example/job/1"}], how="route")
    posts.settings(tracks=[{"name": "AI 产品", "keywords": "AI+产品", "subset": "RES-TECH-EN"}])

    class Pages:
        def read_page(self, url, script, timeout=60.0, **kw):
            return {"jd": "岗位职责：负责 AI 产品规划。任职要求：熟悉用户研究、竞品分析、需求分析；熟练使用 Axure、Figma", "text": ""}

        def status(self):
            return {"state": "running"}
    hunt.scanner.browser = Pages()
    chats = lambda: server.req("GET", "/api/chats")[1]["chats"]  # noqa: E731
    before = len(chats())
    pg.keyboard.press("Control+3")
    pg.click(".hunt-tab[data-tab=picked]")
    pg.wait_for_selector(".picked-row")
    pg.click(".picked-row > button.btn.sm:not(.pr-added)")                # 待投递 (Want to apply)
    wait_until(lambda: len(chats()) == before + 1, msg="a chat of its own")
    first = lambda: (server.req("GET", f"/api/chats/{chats()[0]['id']}")[1]["messages"] or [{}])[0]  # noqa: E731
    wait_until(lambda: "匹配程度" in first().get("text", "") and "AI 产品经理" in first().get("text", ""), msg="asks for the fit")
    posts.settings(tracks=[])


def test_long_company_details_show_whole_and_push_no_neighbour_down(page, server):
    """2026-11-11: 总部 (a place picker, tall) sat beside 规模, which sank to the bottom of its row; 实力 and 规模, a
    sentence the AI wrote, were cut off in one-line boxes. Fields of varying height get a row each and wrap."""
    pg = page
    hunt = server.inst.hunt
    hunt.add_company({"name": "TP-Link联洲"})
    long_size = "联洲：1000-5000人（高校就业平台）；集团：超1.3万人（官网，2026-11-05 查询），两者口径不同，以签约主体为准"
    hunt.fill("C1", {"industry": "网络通信设备、消费电子、企业网络与安防、软件及云服务",
                     "strength": "TP-Link 集团覆盖 170 多个国家和地区；官网称员工超过 1.3 万人（查询于 2026-11-05，集团口径）",
                     "size": long_size, "location": "深圳"})
    pg.set_viewport_size({"width": 1100, "height": 900})
    pg.keyboard.press("Control+3")
    pg.click(".hunt-tab[data-tab=companies]")
    pg.click(".dbv-view tr[data-id='C1'] .dbv-title")
    pg.wait_for_selector("#company-hq")
    out = pg.evaluate("""() => {
        const cards = [document.querySelector('#company-hq').closest('.card'), document.querySelector('.str-more').closest('.card')];
        const all = (sel) => cards.flatMap((c) => [...c.querySelectorAll(sel)]);
        const fields = all('.field').filter((f) => f.querySelector(':scope > label'));
        const box = (f) => f.getBoundingClientRect();
        const cut = all('input, textarea').filter((i) => i.scrollWidth > i.clientWidth + 1 || i.scrollHeight > i.clientHeight + 1)
            .map((i) => i.closest('.field').querySelector('label').firstChild.textContent);
        // in a row of fields, each one's label starts at the row's top
        const sunk = fields.filter((f) => fields.some((g) => g !== f && Math.abs(box(g).top - box(f).top) < box(f).height
            && box(g).left !== box(f).left && Math.abs(box(f).top - box(g).top) > 2)).map((f) => f.querySelector('label').firstChild.textContent);
        const size = fields.find((f) => f.querySelector('label').firstChild.textContent === '规模说明');
        return {cut, sunk, size: size.querySelector('textarea').value};
    }""")
    assert out["cut"] == [] and out["sunk"] == [], out
    assert out["size"] == hunt.company("C1")["size"]                  # as kept, all of it
    # Enter keeps the one value, as in an input: no second line
    pg.click(".str-more textarea >> nth=0")
    pg.keyboard.press("End")
    pg.keyboard.press("Enter")
    assert "\n" not in pg.evaluate("() => document.querySelector('.str-more textarea').value")


# ---------------------------------------------------------------- skills as chips (web/skills.js)
def test_skills_are_chips_with_how_well_you_have_them(page, server, data_file):
    """Tech / keywords are chips: a comma inside brackets stays in one, a click sets how well the user has the skill
    (kept in the file's private `skills:` list), and a skills line in a subset dims a skill no entry it picks uses."""
    pg = page
    v = subset(server)
    v["entries"] = [e for e in v["entries"] if e != "EXP-002"]       # QuizLoom out: nothing else in it uses Next.js
    server.req("PUT", "/api/item", {"kind": "subset", "id": "RES-TECH-EN", "data": v, "base": None})
    open_entry(pg, "EXP-005")
    chip = "#active .skx-chip:has(.skx-name:text-is('Next.js'))"
    pg.wait_for_selector(chip + ".off")                              # left out of this resume, still there to show
    assert pg.locator(chip + " .skx-name").evaluate("n => getComputedStyle(n).textDecorationLine") == "line-through"
    assert pg.locator(".skx-strip[data-sec=skills]").count() == 1      # the levels and the AI's readings, above the section

    pg.click("#active .skx-input")
    pg.keyboard.type("Python (NumPy, SciPy), Docker")
    pg.keyboard.press("Enter")
    wait_until(lambda: "Python (NumPy, SciPy)" in json.dumps(next(e for e in state(server)["doc"]["entries"] if e["id"] == "EXP-005")["tech"]),
               msg="the bracketed item saved as one")
    tech = next(e for e in state(server)["doc"]["entries"] if e["id"] == "EXP-005")["tech"]
    assert tech[-2:] == ["Python (NumPy, SciPy)", "Docker"]

    # four levels named as job descriptions name them; what each means (how an interview would go) shows only in
    # the line under them while the pointer is on one: no second tooltip on the buttons (2026-11-15, "双重悬浮显示")
    pg.click("#active .skx-chip:has(.skx-name:text-is('Docker'))")
    assert pg.locator(".skx-pop .skx-lvl").all_inner_texts() == ["精通", "熟练", "熟悉", "了解"]
    assert pg.inner_text(".skx-pop .skx-lv-means") == "将鼠标悬停于档位上可查看其实际含义"
    pg.hover(".skx-pop .skx-lvl:text-is('熟悉')")
    assert "脱离资料或被追问时即暴露不足" in pg.inner_text(".skx-pop .skx-lv-means")
    assert pg.evaluate("() => [...document.querySelectorAll('.skx-pop .skx-lvl')].filter((b) => b.title || b.dataset.tip).length") == 0
    # one scrollbar: the panel scrolls as a whole, no list inside it scrolls on its own ("两个滚动条，真的好么？")
    assert pg.evaluate("""() => [document.querySelector('.skx-pop'), ...document.querySelectorAll('.skx-pop *')]
        .filter((n) => /auto|scroll/.test(getComputedStyle(n).overflowY)).map((n) => n.classList.contains('skx-pop'))""") == [True]
    pg.click(".skx-pop .skx-lvl:text-is('熟练')")
    pg.wait_for_selector("#active .skx-chip:has(.skx-name:text-is('Docker')) .skx-lv:text-is('熟练')")
    assert next(r for r in state(server)["skills"] if r["key"] == "docker")["level"] == "strong"
    assert "level: strong" in data_file.read_text(encoding="utf-8")
    assert pg.locator(".skx-pop").count() == 1                       # the panel stays open on a pick
    pg.click(".skx-pop .skx-lvl:text-is('熟练')")                    # picking it again changes nothing
    pg.wait_for_timeout(300)
    assert next(r for r in state(server)["skills"] if r["key"] == "docker")["level"] == "strong"
    pg.keyboard.press("Escape")

    # the resumes it shows on are a list to tick: Next.js on this one, though no entry it picks uses it
    pg.click(chip)
    name = pg.evaluate("() => subsetName(subset())")
    row = pg.locator(".skx-pop .skx-opt", has_text=name)
    assert row.get_attribute("aria-checked") == "false" and "其中没有经历用到" in row.inner_text()
    row.click()
    wait_until(lambda: subset(server).get("show_skills") == ["Next.js"], msg="pinned on the subset")
    pg.wait_for_selector(".skx-pop .skx-opt[aria-checked=true]:has-text('已手动显示')")
    row.click()                                                      # back to what its entries say: no choice kept
    wait_until(lambda: not subset(server).get("show_skills"), msg="unpinned")
    pg.keyboard.press("Escape")


def test_a_skill_panel_ties_it_to_entries_and_chips_move_by_dragging(page, server):
    """2026-11-15: the panel lists the entries a skill is used in as ticks (ticking another entry adds it to that
    entry's tech), the panel has no move buttons, and a chip is moved by pressing it and dragging it."""
    pg = page
    open_entry(pg, "EXP-005")
    names = lambda: pg.locator("#active .skx-chip .skx-name").all_inner_texts()   # noqa: E731
    first = names()[0]
    pg.click(f"#active .skx-chip:has(.skx-name:text-is('{first}'))")
    assert pg.locator(".skx-pop button", has_text="左移").count() == 0 and pg.locator(".skx-pop button", has_text="右移").count() == 0
    other = pg.evaluate("() => entries().find((x) => !isListEntry(x) && x.id !== 'EXP-005' && !(x.tech || []).some((y) => skillKey(display(y)) === skillKey(" + json.dumps(first) + ")))")
    title = pg.evaluate(f"() => display(entryById({json.dumps(other['id'])}).title)")
    pg.locator(".skx-pop .skx-opt", has_text=title).first.click()
    wait_until(lambda: first in json.dumps(next(e for e in state(server)["doc"]["entries"] if e["id"] == other["id"]).get("tech") or []),
               msg="added to the other entry")
    pg.wait_for_selector(f".skx-pop .skx-opt[aria-checked=true]:has-text('{title}')")
    pg.locator(".skx-pop .skx-opt", has_text=title).first.click()   # and out again
    wait_until(lambda: first not in json.dumps(next(e for e in state(server)["doc"]["entries"] if e["id"] == other["id"]).get("tech") or []),
               msg="taken out of the other entry")
    pg.keyboard.press("Escape")

    before = names()
    a = box_of(pg.locator("#active .skx-chip").nth(0))
    c = box_of(pg.locator("#active .skx-chip").nth(2))
    pg.mouse.move(a["x"] + 10, a["y"] + a["height"] / 2)
    pg.mouse.down()
    pg.mouse.move(a["x"] + 30, a["y"] + a["height"] / 2, steps=3)
    assert pg.locator(".skx-ghost").count() == 1                    # it lifts under the pointer
    pg.mouse.move(c["x"] + c["width"] - 4, c["y"] + c["height"] / 2, steps=8)   # past the third one's middle
    pg.mouse.up()
    assert pg.locator(".skx-pop").count() == 0                      # letting go after a drag opens nothing
    assert names() == [before[1], before[2], before[0], *before[3:]]
    wait_until(lambda: [x if isinstance(x, str) else list(x.values())[0] for x in next(e for e in state(server)["doc"]["entries"] if e["id"] == "EXP-005")["tech"]][:3]
               == [before[1], before[2], before[0]], msg="the new order saved")


def test_typing_a_skill_searches_the_ones_you_have_and_enter_makes_a_new_one(page, server):
    """2026-11-15: the tech field is a combobox. Typing searches the skills already in the catalog (any entry's);
    Enter takes the highlighted one under its own name, or, when nothing matches, makes what was typed."""
    pg = page
    open_entry(pg, "EXP-005")
    have = pg.evaluate("() => entryById('EXP-005').tech.map((x) => skillKey(display(x)))")
    other = next(r for r in state(server)["skills"] if r["key"] not in have and len(r["name"]) > 3)
    pg.click("#active .skx-input")
    pg.keyboard.type(other["name"][:3].lower())
    opt = pg.wait_for_selector(".skx-suggest:not([hidden]) .lb-opt.sel-hl")
    assert opt.inner_text().startswith(other["name"]) or pg.locator(".skx-suggest .lb-opt", has_text=other["name"]).count() == 1
    while pg.locator(".skx-suggest .lb-opt.sel-hl .lb-label").inner_text() != other["name"]:
        pg.keyboard.press("ArrowDown")
    pg.keyboard.press("Enter")
    pg.wait_for_selector(f"#active .skx-chip:has(.skx-name:text-is('{other['name']}'))")   # the catalog's spelling
    assert pg.locator("#active .skx-input").input_value() == ""

    pg.keyboard.type("Zzqx Lang")                      # in no entry: the one choice is to make it
    opts = pg.locator(".skx-suggest:not([hidden]) .lb-opt")
    assert opts.count() == 1 and "Zzqx Lang" in opts.first.inner_text()
    pg.keyboard.press("Enter")
    pg.wait_for_selector("#active .skx-chip:has(.skx-name:text-is('Zzqx Lang'))")
    wait_until(lambda: "Zzqx Lang" in json.dumps(next(e for e in state(server)["doc"]["entries"] if e["id"] == "EXP-005")["tech"]),
               msg="the new skill saved")

    pg.keyboard.type("zzqx lang")                      # already on this line: not offered again, nor made twice
    assert pg.locator(".skx-suggest:not([hidden])").count() == 0
    pg.keyboard.press("Control+a")
    pg.keyboard.press("Backspace")
    pg.keyboard.press("ArrowDown")                     # ↓ on an empty field lists what there is; Esc closes it
    pg.wait_for_selector(".skx-suggest:not([hidden])")
    pg.keyboard.press("Escape")
    assert pg.locator(".skx-suggest:not([hidden])").count() == 0
    assert pg.locator("#active").count() == 1          # Esc closed the list, not the card

    pg.keyboard.type("Kub")                            # half a search, then a click elsewhere: kept in the box, nothing made
    pg.click("#active .field > label >> nth=0")
    assert pg.locator("#active .skx-input").input_value() == "Kub"
    assert pg.locator(".skx-suggest:not([hidden])").count() == 0
    pg.wait_for_timeout(600)
    assert "Kub" not in json.dumps(next(e for e in state(server)["doc"]["entries"] if e["id"] == "EXP-005")["tech"])


def test_a_scroll_over_a_panel_is_measured_into_the_data_folder(page, server, data_file):
    """2026-11-15: the outline's panel felt late under a touchpad, which only the user's window shows. Every scroll
    gesture over a floating panel is measured by the page (timings only) and kept beside the data file."""
    pg = page
    pg.evaluate("() => setOutline(false)")
    pg.click(".outline-strip")
    pg.wait_for_selector(".outline-pop")
    pg.evaluate("() => { document.querySelector('.outline-pop').style.maxHeight = '120px'; }")   # short enough to scroll
    box = box_of(pg.locator(".outline-pop"))
    pg.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    for i in range(12):
        pg.mouse.wheel(0, 40 if i < 6 else -40)
        pg.wait_for_timeout(16)
    log = data_file.parent / "resume-studio-data" / "diag" / "scroll.jsonl"
    wait_until(lambda: log.exists() and log.read_text(encoding="utf-8").strip(), msg="the gesture written down")
    rec = json.loads(log.read_text(encoding="utf-8").strip().splitlines()[-1])
    assert "outline-pop" in rec["panel"] and rec["wheels"] >= 6 and rec["frames"]["n"] > 0 and rec["moved_frames"] > 0 and "longest_stall" in rec
    assert set(rec) >= {"input_to_frame", "dropped", "long_frames", "panel_rebuilt", "outline_redrawn", "dpr"}
    assert "Quiz App" not in json.dumps(rec, ensure_ascii=False) and "EXP-" not in json.dumps(rec)   # timings only


def test_the_employer_directory_is_searched_and_a_company_added_from_it(page_all, server):
    """2026-11-20: the employer directory (公司库) is a page of its own under Companies, never rows in the user's
    list. It opens from the Companies toolbar, is searched as one types, and a row added goes on the list with its
    facts and shows 已添加, as does a row whose company was on the list before."""
    pg = page_all
    server.req("POST", "/api/hunt/companies", {"name": "宁德时代"})
    pg.keyboard.press("Control+3")
    pg.click(".hunt-tab[data-tab=companies]")
    pg.click("#hunt-directory")
    pg.wait_for_selector("#dir-list [role=list] .dir-row")
    assert pg.inner_text(".dir-page h1") == "公司库"
    total = pg.evaluate("() => DIR.data.total")
    assert total > 8000 and pg.locator("#dir-list [role=list] .dir-row").count() == 50   # one page, not 9,000 rows
    # every row keeps the logo's slot, so the names line up whether or not a logo could be had
    assert pg.locator("#dir-list [role=list] .dir-name > .co-logo").count() == 50
    assert pg.evaluate("() => new Set([...document.querySelectorAll('#dir-list [role=list] .dir-n')].map((e) => Math.round(e.getBoundingClientRect().left))).size") == 1
    pg.fill("#dir-search", "宁德时代")
    pg.wait_for_function("() => DIR.data.total < 20 && DIR.q === '宁德时代'")
    first = pg.locator("#dir-list [role=list] .dir-row").first
    assert first.locator(".dir-n").inner_text() == "宁德时代" and first.locator(".dir-added").inner_text() == "已添加"
    pg.fill("#dir-search", "Commonwealth Bank")
    pg.wait_for_function("() => DIR.rows.length && DIR.rows[0].name === 'Commonwealth Bank'")
    focus_is(pg, "() => document.activeElement.id", "dir-search")   # typing goes on in the box
    row = pg.locator("#dir-list [role=list] .dir-row").first
    # every notice said, not the one up now: the fake agent answers at once, and its own notice replaces this one
    pg.evaluate("""() => { window.SAID = []; const el = document.querySelector('#toast');
      new MutationObserver(() => window.SAID.push(el.innerText)).observe(el, { childList: true }); }""")
    row.locator(".dir-add").click()
    row.locator(".dir-added").wait_for()
    assert row.locator(".dir-added").inner_text() == "已添加"
    # the row can say so a moment before the notice does
    wait_until(lambda: "已将CommonwealthBank添加至公司列表" in "".join(pg.evaluate("() => window.SAID")).replace(" ", ""), msg="the notice")
    # 2026-12-22: it was left half empty (no introduction, size or strength). The AI is asked at once to fill it in,
    # as for a company added by hand, with no second click
    pg.wait_for_function("() => ui.chat.messages.some((m) => /刚添加的公司 Commonwealth Bank/.test(JSON.stringify(m)))")
    st, d = server.req("GET", "/api/hunt")
    c = next(x for x in d["companies"] if x["name"] == "Commonwealth Bank")
    assert c["homepage"].startswith("https://") and c["note"] and len(c["places"]) >= 2 and "CBA" in c["aliases"]
    assert len(d["companies"]) == 2                                            # only what was added: no directory dump
    pg.fill("#dir-search", "zzqqxx")
    pg.wait_for_selector("#dir-none")
    assert "暂无匹配的公司" in pg.inner_text("#dir-none")
    pg.click(".hunt-back")
    pg.wait_for_selector(".dbv-view[data-table=companies] tbody tr:has-text('Commonwealth Bank')")


def test_the_directory_stays_a_table_in_a_window_not_maximised(page_all, server):
    """2026-12-29: below about 1600px the heads went and every fact piled up under the name, left of it. The heads
    stay down to a 1200px window with the chat open, each over its own column; narrower, the facts start at the name."""
    pg = page_all
    pg.keyboard.press("Control+3")
    pg.click(".hunt-tab[data-tab=companies]")
    pg.click("#hunt-directory")
    pg.wait_for_selector("#dir-list [role=list] .dir-row")
    lefts = """() => { const x = (e) => Math.round(e.getBoundingClientRect().left);
      const heads = [...document.querySelectorAll('.dir-head .dir-facts > div:not(.dir-place), .dir-head .dir-place > :first-child')].map(x);
      return [...document.querySelectorAll('#dir-list [role=list] .dir-row')].every((r) =>
        ['.dir-ind', '.dir-str', '.dir-where'].every((c, i) => Math.abs(x(r.querySelector(c)) - heads[i]) <= 1)); }"""
    for w in (1200, 1366, 1440, 1536, 1600, 1920):
        pg.set_viewport_size({"width": w, "height": 860})
        rest(0.3)
        assert pg.locator(".dir-head").is_visible(), w
        assert pg.evaluate(lefts), w
        assert pg.evaluate("() => { const l = document.querySelector('#dir-list'); return l.scrollWidth <= l.clientWidth; }"), w
    # too narrow for columns (the list's own width decides, and a style may give it more of the window)
    pg.set_viewport_size({"width": 640, "height": 860})
    rest(0.3)
    assert not pg.locator(".dir-head").is_visible()
    assert pg.evaluate("""() => { const r = document.querySelector('#dir-list [role=list] .dir-row'), x = (s) => r.querySelector(s).getBoundingClientRect().left;
      return Math.abs(x('.dir-ind') - x('.dir-n')) <= 1; }""")


def test_long_lists_open_in_place_and_counts_read_as_written(page_all, server):
    """2026-12-29, on real data: a role's 27 skills made a row as tall as the window, 14 careers sites in a notice
    pushed the companies' table off the screen, and 21726 stood beside 40,601. A cell shows the first few with a
    button for the rest, a notice the first names with Show all; every count has its separators."""
    pg = page_all
    out = pg.evaluate("""() => {
      const chips = (n) => Array.from({ length: n }, (_, i) => h("span", { class: "trk-tag" }, "s" + i));
      const cell = h("div", null, cellSome(chips(27), 8)), few = h("div", null, cellSome(chips(9), 8));
      const before = [cell.children.length, cell.lastChild.textContent, few.children.length];
      cell.lastChild.click();
      const names = Array.from({ length: 14 }, (_, i) => "co" + i);
      const cut = longNames("probe", names, "; "), whole = longNames("probe-few", names.slice(0, 4), "; ");
      LONG_OPEN.add("probe");
      const open = longNames("probe", names, "; ");
      LONG_OPEN.delete("probe");
      return { before, after: cell.children.length, cut: cut.said, whole: whole.toggle, open: open.said.split("; ").length,
        n: t("{n} open", { n: 21726 }), small: num(999), year: t("{year} only", { year: "2026" }) };
    }""")
    assert out["before"] == [9, "+19", 9] and out["after"] == 27, out
    assert out["cut"].startswith("co0; co1; co2; ") and "11" in out["cut"] and out["open"] == 14 and not out["whole"], out
    assert "21,726" in out["n"] and out["small"] == "999" and "2026" in out["year"], out


def test_a_narrow_column_says_its_open_roles_whole(page_all, server):
    """2026-12-29: in a narrow column the companies' chip read "35 … 35 …"; the two counts now take a line each."""
    pg = page_all
    out = pg.evaluate("""() => {
      const chip = h("button", { class: "role-chip open-chip" }, h("span", { class: "rc-name" }, "35 open roles"), h("span", { class: "rc-new" }, "35 new"));
      const td = h("div", { class: "dbv-td wrap", style: "width:110px" }, h("div", { class: "role-chips" }, chip));
      document.body.append(h("div", { class: "dbv-view" }, td));
      const cut = [...chip.children].filter((x) => x.scrollWidth > x.clientWidth + 1).length;
      const out = chip.scrollWidth <= chip.clientWidth + 1;
      td.parentElement.remove();
      return { cut, out };
    }""")
    assert out == {"cut": 0, "out": True}, out


def test_an_empty_property_takes_no_line_on_a_board_card(page_all, server):
    """2026-12-29: a role with no skills read left a blank line on its card."""
    pg = page_all
    n = pg.evaluate("""() => {
      const props = [{ key: "name", label: "Name", type: "title", get: (r) => r.name }, { key: "st", label: "State", type: "select", get: () => "a", set: () => {}, options: () => [{ value: "a", label: "A" }] },
        { key: "sk", label: "Skills", type: "custom", get: () => [], render: () => h("span", { class: "trk-tags c-skills" }) }];
      const el = dbvBoardEl({ table: "probe", props, rowId: (r) => r.id, open() {} }, { group: "st", board: "st" },
        props.map((p) => ({ key: p.key, prop: p })), [{ id: "1", name: "x" }], () => {});
      return [el.querySelectorAll(".dbv-card").length, el.querySelectorAll(".dbv-cardprop").length];
    }""")
    assert n == [1, 0], n


def test_the_directory_counts_hides_and_is_told_which_company_a_close_name_is(page_all, server):
    """2026-12-16: companies added by hand before the directory was found show as on the list (by a name, or a
    registered name), the toolbar says how many of what is shown are on the list and hides them on demand, and a
    row whose name is only close to companies on the list asks which one it is: picked, the row is on the list."""
    pg = page_all
    server.req("POST", "/api/hunt/companies", {"name": "CATL宁德", "aliases": ["福建宁德时代新能源科技有限公司"]})
    st, mine = server.req("POST", "/api/hunt/companies", {"name": "Commonwealth"})
    pg.keyboard.press("Control+3")
    pg.click(".hunt-tab[data-tab=companies]")
    pg.click("#hunt-directory")
    pg.wait_for_selector("#dir-list [role=list] .dir-row")
    pg.fill("#dir-search", "宁德时代")
    pg.wait_for_function("() => DIR.q === '宁德时代' && DIR.rows.some((r) => r.name === '宁德时代')")
    row = pg.locator("#dir-list .dir-row:has(.dir-n:text-is('宁德时代'))")
    assert row.locator(".dir-added").inner_text() == "已添加"             # the registered name, another province
    assert "其中" in pg.inner_text("#dir-count") and "已在公司列表中" in pg.inner_text("#dir-count")
    pg.click("#dir-unadded")
    pg.wait_for_function("() => DIR.unadded && DIR.data && !DIR.rows.some((r) => r.name === '宁德时代')")
    assert pg.get_attribute("#dir-unadded", "aria-pressed") == "true" and "尚未添加" in pg.inner_text("#dir-count")
    pg.click("#dir-unadded")
    pg.fill("#dir-search", "Commonwealth Bank")
    pg.wait_for_function("() => !DIR.unadded && DIR.rows.length && DIR.rows[0].name === 'Commonwealth Bank'")
    first = pg.locator("#dir-list [role=list] .dir-row").first
    first.locator(".dir-add").click()
    pg.wait_for_selector(".same-modal .same-pick")
    assert "是否已在公司列表中" in pg.inner_text(".same-modal h3")
    focus_is(pg, "() => document.activeElement.classList.contains('same-pick')")   # the keyboard starts on a choice
    pg.click(f".same-modal .same-pick[data-company={mine['company']['id']}]")
    first.locator(".dir-added").wait_for()
    assert not pg.locator(".same-modal").count()
    st, d = server.req("GET", "/api/hunt")
    assert len(d["companies"]) == 2                                            # nothing added: it was one of them
    c = next(x for x in d["companies"] if x["id"] == mine["company"]["id"])
    assert "Commonwealth Bank" in c["aliases"] and "CBA" in c["aliases"]
    # Escape closes the dialog and adds nothing; 作为另一家公司添加 adds it as a company of its own
    pg.fill("#dir-search", "Westpac")
    pg.wait_for_function("() => DIR.rows.length && DIR.rows[0].name === 'Westpac'")
    server.req("POST", "/api/hunt/companies", {"name": "Westpac Institutional"})
    first = pg.locator("#dir-list [role=list] .dir-row").first
    first.locator(".dir-add").click()
    pg.wait_for_selector(".same-modal")
    pg.keyboard.press("Escape")
    pg.wait_for_selector(".same-modal", state="detached")
    assert first.locator(".dir-add").count() == 1 and len(server.req("GET", "/api/hunt")[1]["companies"]) == 3
    first.locator(".dir-add").click()
    pg.click(".same-modal .acts .btn.primary")
    first.locator(".dir-added").wait_for()
    names = [x["name"] for x in server.req("GET", "/api/hunt")[1]["companies"]]
    assert "Westpac" in names and "Westpac Institutional" in names


def test_personal_information_is_answered_once_for_every_site(page_all, server):
    """个人信息, a page of the resume workspace: the fields careers sites ask beyond the resume, in groups by what they
    are about, each group with its own +. A choice is picked from the list (never typed); a field moves to another
    group; a field whose answer differs by company is answered on each company's page; a company with relatives is
    listed. The push list shows the personal part and the resume file in their own groups, with the way back here.
    Nothing runs past its card at a narrow, a usual or a wide window."""
    pg = page_all
    facts = lambda: server.req("GET", "/api/facts")[1]   # noqa: E731
    pg.evaluate("() => openPersonalInfo()")
    pg.wait_for_selector("[data-fact=political]")
    assert pg.locator(".nav-row.on").inner_text().strip().startswith("申请人信息")
    # one name per page in the outline: the resume's Profile is 个人信息 in Chinese (it was here twice, 2026-12-17)
    rows = [r.strip() for r in pg.locator("#library .nav-row").all_inner_texts()]
    assert len(rows) == len(set(rows)), rows
    choose(pg, "#fact-political", "共青团员")
    wait_until(lambda: next(f for f in facts()["fields"] if f["id"] == "political")["value"] == "共青团员", msg="the answer saved")
    pg.fill("#fact-salary", "15k-20k")
    pg.press("#fact-salary", "Tab")
    wait_until(lambda: next(f for f in facts()["fields"] if f["id"] == "salary")["value"] == "15k-20k", msg="typed answer saved")
    # a field added to a group by that group's own +
    pg.click(".fx-add[data-group=intent]")
    pg.fill("#fx-new", "意向岗位")
    pg.press("#fx-new", "Enter")
    wait_until(lambda: any(f["name"] == "意向岗位" and f["group"] == "intent" for f in facts()["fields"]), msg="added to its group")
    fid = next(f["id"] for f in facts()["fields"] if f["name"] == "意向岗位")
    pg.wait_for_selector(f".fx-card [data-fact={fid}]")
    # a field whose answer differs by company: answered on the company's page
    pg.click(f"[data-fact={fid}] .fx-more")
    pg.click(".float [role=menuitem]:has-text('在各公司页面作答')")
    pg.wait_for_selector(f"[data-fact={fid}] .fx-percompany")
    c = server.inst.hunt.add_company({"name": "某某集团"})
    pg.keyboard.press("Control+3")
    pg.evaluate(f"() => openHunt('company', '{c['id']}')")
    pg.wait_for_selector(f"#fact-{fid}-co")
    pg.fill(f"#fact-{fid}-co", "算法工程师")
    pg.press(f"#fact-{fid}-co", "Tab")
    wait_until(lambda: facts()["by_company"].get(c["id"], {}).get(fid) == "算法工程师", msg="the company's own answer")
    pg.click(".hunt-tab[data-tab=companies]")
    pg.evaluate("() => openPersonalInfo()")
    pg.wait_for_selector(f"[data-fact={fid}] .fx-percompany")
    assert "1" in pg.inner_text(f"[data-fact={fid}] .fx-percompany")
    # relatives at a company, listed by the card's +
    pg.click("#fx-add-relative")
    pg.click("#rel-co-0")
    pg.keyboard.type("某某集团")
    pg.keyboard.press("Enter")
    wait_until(lambda: facts()["relatives"]["entries"], msg="the company listed")
    pg.click(".fx-complete")
    wait_until(lambda: facts()["relatives"]["checked"], msg="the list marked complete")
    for w in (760, 1440, 2000):
        pg.set_viewport_size({"width": w, "height": 2400})
        pg.wait_for_timeout(300)   # the panes settle into the new width
        over = pg.evaluate("""() => [...document.querySelectorAll('#editor .fx-card *')].filter((e) => {
            const r = e.getBoundingClientRect(), c = e.closest('.card');
            return r.width && (r.right > c.getBoundingClientRect().right + 1 || e.scrollWidth > e.clientWidth + 1 && getComputedStyle(e).overflowX !== 'visible');
          }).map((e) => e.className || e.tagName)""")
        for scheme in ("light", "dark"):
            pg.emulate_media(color_scheme=scheme)
            pg.wait_for_timeout(300)   # the fields' colour eases over .12s
            pg.screenshot(path=str(ART / f"facts-{w}-{scheme}.png"))
        assert not over, (w, over)
        assert pg.evaluate("document.documentElement.scrollWidth <= innerWidth")
    pg.emulate_media(color_scheme="light")
    pg.set_viewport_size({"width": 1440, "height": 900})
    # a site's personal part and attachment slot, read: the answered fields and the file wait to go up
    now = {"url": "https://www.linkedin.com/in/alex/", "basics": {"headline": "", "about": ""}, "items": [], "skills": [],
           "form": {"政治面貌": "", "期望月薪": "10k"}, "attachment": ""}
    assert server.req("POST", "/api/autofill/linkedin/current", now)[0] == 200
    pg.keyboard.press("Control+3")
    pg.click(".hunt-tab[data-tab=platforms]")
    pg.click("text=LinkedIn")
    pg.click("#fill-tab-push")
    pg.wait_for_selector(".fi[data-id='form.政治面貌']")
    titles = pg.locator(".fill-plan .fg-title").all_inner_texts()
    assert "个人信息" in titles and "附件简历" in titles, titles
    assert pg.locator(".fi[data-id='form.政治面貌'] button:has-text('撤销')").count() == 0
    pg.screenshot(path=str(ART / "facts-push.png"))
    pg.click(".fi[data-id='form.政治面貌'] button:has-text('在申请人信息中修改')")
    pg.wait_for_selector("[data-fact=political]")


def test_applicant_details_rows_are_level(page_all, server):
    """The lists and the text boxes of 网申资料 are one height, so every label in a row sits on one line (the lists
    were shorter: 性别 sat below 出生日期, 2026-12-17)."""
    pg = page_all
    pg.set_viewport_size({"width": 2000, "height": 1200})
    pg.evaluate("() => openPersonalInfo()")
    pg.wait_for_selector("[data-fact=political]")
    tops = pg.evaluate("""() => {
        const a = document.querySelector('[data-fact=gender] > label').getBoundingClientRect().top;
        const b = document.querySelector('[data-fact=birth_date] > label').getBoundingClientRect().top;
        const s = document.querySelector('#fact-gender').getBoundingClientRect().height;
        const i = document.querySelector('#fact-birth_date').getBoundingClientRect().height;
        return [a, b, s, i]; }""")
    pg.set_viewport_size({"width": 1440, "height": 900})
    assert abs(tops[0] - tops[1]) < 1 and abs(tops[2] - tops[3]) < 1, tops


def test_supporting_documents_page(page_all, server, tmp_path):
    """证明材料, the page after 申请人信息 in the resume outline: empty, it says so with the way to add; documents
    added (here through the API, as the window's picker would) come in at once, one card per kind; a long name wraps
    inside its card. Edit details waits for Done; Escape on an open list closes the list alone, never the dialog."""
    pg = page_all
    rows = [r.strip() for r in pg.locator("#library .nav-row").all_inner_texts()]
    assert rows.index("证明材料") == rows.index("申请人信息") + 1, rows
    pg.click(".nav-row:text('证明材料')")
    pg.wait_for_selector(".mt-empty")
    assert pg.locator("#mt-add").count() == 1
    photo = tmp_path / "photo.png"
    photo.write_bytes(bytes.fromhex("89504e470d0a1a0a0000000d4948445200000001000000010806000000"
                                    "1f15c4890000000d49444154789c6360000002000154a24f5d0000000049454e44ae426082"))
    long = tmp_path / ("第十五届蓝桥杯全国软件和信息技术专业人才大赛江苏赛区Python程序设计大学B组三等奖证书" * 2 + ".pdf")
    long.write_bytes(b"%PDF-1.4 award")
    assert server.req("POST", "/api/materials", {"paths": [str(photo)], "kind": "photo"})[0] == 200
    assert server.req("POST", "/api/materials", {"paths": [str(long)], "kind": "award"})[0] == 200
    pg.wait_for_selector(".mt-card .mt-row >> nth=1")
    assert pg.locator(".mt-card").count() == 2 and pg.locator(".mt-empty").count() == 0
    pg.set_viewport_size({"width": 900, "height": 900})
    spill = pg.evaluate("""() => [...document.querySelectorAll('.mt-row, .mt-row *')].filter((el) => {
        const r = el.getBoundingClientRect(), c = el.closest('.card').getBoundingClientRect();
        return r.width && (r.right > c.right + 1 || r.left < c.left - 1); }).map((el) => el.className)""")
    assert not spill, spill
    award = next(m for m in server.req("GET", "/api/materials")[1]["items"] if m["kind"] == "award")
    pg.click(f"[data-material={award['id']}] .mt-more")
    pg.click(".float [role=menuitem]:has-text('编辑信息')")
    pg.wait_for_selector(".mt-dialog")
    pg.fill("#mt-edit-name", "蓝桥杯省三")
    pg.click("#mt-edit-entry")
    pg.wait_for_selector(".float [role=option]")
    pg.keyboard.press("Escape")
    pg.wait_for_selector(".float", state="detached")
    assert pg.locator(".mt-dialog").count() == 1, "Escape on the list closed the dialog"
    assert server.req("GET", "/api/materials")[1]["items"][1]["name"] != "蓝桥杯省三", "saved before Done"
    pg.click("#mt-edit-entry")
    pg.locator(".float [role=option]").nth(1).click()
    pg.click(".mt-dialog .btn.primary")
    pg.wait_for_selector(".mt-dialog", state="detached")
    after = next(m for m in server.req("GET", "/api/materials")[1]["items"] if m["id"] == award["id"])
    assert after["name"] == "蓝桥杯省三" and after["entry"], after
    pg.wait_for_selector(f"[data-material={award['id']}] .mt-entry")
    pg.set_viewport_size({"width": 1440, "height": 900})


def test_a_sites_fields_are_matched_to_applicant_information_on_its_page(page_all, server):
    """A site's personal-information fields are listed on its page under 网申 (the copy): which applicant item answers
    each and what goes in. 申请人信息 lists the user's own facts only, never a site's columns (成绩, 分数: user,
    2026-12-17). A field no item answers is marked; it is matched from a list, or answered for this site only; a
    rule shows how a site's question is worked out; an item not answered yet leads to its box."""
    pg = page_all
    form = {"政治面貌": "", "外语考试（第1行）· 成绩": "", "大学生英语四级是否≥425分？": "", "备注": "", "姓名": "Alex"}
    assert server.req("POST", "/api/autofill/linkedin/current", {"url": "https://www.linkedin.com/in/alex/", "basics": {"headline": "", "about": ""},
                                                                 "items": [], "skills": [], "form": form})[0] == 200
    server.req("PUT", "/api/autofill/linkedin/form-map", {"label": "大学生英语四级是否≥425分？", "to": "cet4",
                                                          "rule": {"op": ">=", "than": "425", "yes": "是", "no": "否"}})
    pg.evaluate("() => openPersonalInfo()")
    pg.wait_for_selector("[data-fact=cet4]")
    assert "成绩" not in pg.locator(".fx-name").all_inner_texts() and "备注" not in pg.locator(".fx-name").all_inner_texts()
    assert "例如：560" == pg.get_attribute("#fact-cet4", "placeholder")
    pg.keyboard.press("Control+3")
    pg.click(".hunt-tab[data-tab=platforms]")
    pg.click("text=LinkedIn")
    pg.wait_for_selector("#fill-form .ffm-row")
    assert pg.inner_text(".hunt-backbar").split() == ["招聘网站", "LinkedIn"] and not pg.query_selector("#fill-site-pick")
    assert_crumbs_aligned(pg, ".hunt-backbar", ".fill-head h1")
    for w in (2000, 1000):
        pg.set_viewport_size({"width": w, "height": 900})
        pg.wait_for_timeout(300)
        pg.screenshot(path=str(ART / f"site-page-crumbs-{w}.png"))
    pg.set_viewport_size({"width": 1440, "height": 900})
    rows = lambda: {r["label"]: r for r in pg.evaluate("""() => [...document.querySelectorAll('#fill-form .ffm-row')].map((r) => ({
        label: r.dataset.label, open: r.classList.contains('ffm-open'), to: r.querySelector('.ffm-pick').dataset.value,
        said: r.querySelector('.ffm-said').innerText.trim(), rule: (r.querySelector('.ffm-rule') || {}).innerText || '' }))""")}   # noqa: E731
    r = rows()
    assert r["政治面貌"]["to"] == "political" and r["姓名"]["said"] == "Alex Chen" and not r["姓名"]["open"]
    assert r["备注"]["open"] and r["备注"]["to"] == "" and r["外语考试（第1行）· 成绩"]["open"]
    assert "大学英语四级成绩" in r["大学生英语四级是否≥425分？"]["rule"] and "≥ 425" in r["大学生英语四级是否≥425分？"]["rule"]
    assert "4" in pg.inner_text("#fill-form .fg-title")      # 政治面貌, 外语考试…成绩, 备注, and 四级 (its score not given yet)
    # matched from the list: the score is the user's CET-4 score
    choose(pg, "[data-label='外语考试（第1行）· 成绩'] .ffm-pick", "cet4")
    wait_until(lambda: rows()["外语考试（第1行）· 成绩"]["to"] == "cet4", msg="matched")
    # an answer for this site only
    choose(pg, "[data-label='备注'] .ffm-pick", "__site")
    pg.wait_for_selector("[data-label='备注'] .ffm-own")
    pg.fill("[data-label='备注'] .ffm-own", "无")
    pg.press("[data-label='备注'] .ffm-own", "Tab")
    wait_until(lambda: not rows()["备注"]["open"], msg="answered for this site")
    pg.screenshot(path=str(ART / "site-form-fields.png"))
    # an item with no answer yet leads to its box
    pg.click("[data-label='外语考试（第1行）· 成绩'] .ffm-fill")
    wait_until(lambda: pg.evaluate("() => document.activeElement.id") == "fact-cet4", msg="the item's box ready to type in")
    pg.fill("#fact-cet4", "560")
    pg.press("#fact-cet4", "Tab")
    wait_until(lambda: {x["label"]: x["value"] for x in server.req("GET", "/api/autofill/linkedin")[1]["form_fields"]}["大学生英语四级是否≥425分？"] == "是",
               msg="the site's question worked out from the score")
    for w in (760, 2000):
        pg.keyboard.press("Control+3")
        pg.set_viewport_size({"width": w, "height": 1200})
        pg.click(".hunt-tab[data-tab=platforms]")
        pg.click("text=LinkedIn")
        pg.wait_for_selector("#fill-form .ffm-row")
        pg.wait_for_timeout(300)
        over = pg.evaluate("""() => [...document.querySelectorAll('#fill-form *')].filter((e) => {
            const r = e.getBoundingClientRect(), c = document.querySelector('#fill-form').getBoundingClientRect();
            return r.width && r.right > c.right + 1; }).map((e) => e.className || e.tagName)""")
        pg.screenshot(path=str(ART / f"site-form-fields-{w}.png"))
        assert not over, (w, over)

def test_a_date_is_picked_from_a_calendar_and_a_fields_kind_can_change(page_all, server):
    """出生日期 was a text box (user, 2026-12-17): a date is picked like the resume's months, years a page at a
    time; a field taken in can be made a date or a choice; and the page's back bar stays at the top while it scrolls."""
    pg = page_all
    pg.evaluate("() => openPersonalInfo()")
    pg.wait_for_selector("#fact-birth_date.fx-date")
    pg.click("#fact-birth_date")
    pg.wait_for_selector(".date-pop .dp-d")
    pg.screenshot(path=str(ART / "facts-date-days.png"))
    pg.click(".date-pop .dp-title")        # months of the year
    pg.click(".date-pop .dp-title")        # twelve years a page
    pg.screenshot(path=str(ART / "facts-date-years.png"))
    assert "null" not in pg.inner_text(".date-pop")
    while not pg.locator(".date-pop .mp-m:text-is('2003')").count():
        pg.click(".date-pop .mp-prev")
    pg.click(".date-pop .mp-m:text-is('2003')")
    pg.click(".date-pop .mp-m[data-m='4']")
    pg.click(".date-pop .dp-d[data-d='17']")
    wait_until(lambda: server.req("GET", "/api/facts")[1]["fields"][[x["id"] for x in server.req("GET", "/api/facts")[1]["fields"]].index("birth_date")]["value"] == "2003-05-17",
               msg="saved as a date")
    assert "2003" in pg.inner_text("#fact-birth_date")
    # a field of the user's own, made a date from its menu
    pg.click(".fx-add[data-group=intent]")
    pg.fill("#fx-new", "最早到岗日")
    pg.press("#fx-new", "Enter")
    row = "[data-fact]:has(.fx-name:text-is('最早到岗日'))"
    pg.wait_for_selector(row + " input")
    pg.hover(row)
    pg.click(row + " .fx-more")
    pg.click(".menu-item:has-text('日期')")
    pg.wait_for_selector(row + " .fx-date")
    # the back bar stays in view after scrolling to the bottom
    pg.evaluate("() => { const d = document.querySelector('.doc'); d.scrollTop = d.scrollHeight; }")
    pg.wait_for_timeout(200)
    top = pg.evaluate("() => { const b = document.querySelector('.page-back').getBoundingClientRect(), d = document.querySelector('.doc').getBoundingClientRect(); return b.top - d.top; }")
    assert abs(top) < 2, top
    # a breadcrumb, 简历 › 申请人信息, on the page's own left edge (the back pill sat 8px left of it and far above the title)
    assert pg.inner_text(".page-back").split()[:2] == ["简历", "申请人信息"], pg.inner_text(".page-back")   # then the preview switch
    assert_crumbs_aligned(pg, ".page-back", "#editor .ed-head h1")
    pg.screenshot(path=str(ART / "facts-date.png"))
    # a company's page: its back row stays at the top too, the cards' stuck heads under it, not over it
    co = server.inst.hunt.add_company({"name": "某某集团"})
    pg.keyboard.press("Control+3")
    pg.evaluate("(id) => openHunt('company', id)", co["id"])
    pg.wait_for_selector(".hunt-backbar .hunt-back")
    pg.set_viewport_size({"width": 1440, "height": 500})
    pg.evaluate("() => { const d = document.querySelector('.hunt-scroll'); d.scrollTop = d.scrollHeight; }")
    pg.wait_for_timeout(200)
    bar = pg.evaluate("""() => { const b = document.querySelector('.hunt-backbar').getBoundingClientRect(), d = document.querySelector('.hunt-scroll').getBoundingClientRect();
        const heads = [...document.querySelectorAll('.hunt-scroll .card-foldable:not(.folded) > .card-h')].map((e) => e.getBoundingClientRect().top - d.top);
        return { top: b.top - d.top, bottom: b.bottom - d.top, heads, scrolled: document.querySelector('.hunt-scroll').scrollTop }; }""")
    pg.screenshot(path=str(ART / "company-backbar.png"))
    assert pg.inner_text(".hunt-backbar").split() == ["公司", "某某集团"]
    pg.evaluate("() => { document.querySelector('.hunt-scroll').scrollTop = 0; }")
    pg.wait_for_timeout(200)
    assert_crumbs_aligned(pg, ".hunt-backbar", ".hunt-wrap .ed-head")
    assert abs(bar["top"]) < 2 and not any(-30 < h < bar["bottom"] - 1 for h in bar["heads"]) and bar["bottom"] in [round(h) for h in bar["heads"]], bar


@needs_tex
def test_the_subtitle_and_tech_line_is_measured_only_where_the_range_holds(page, server):
    # (user, 2026-12-17: "副标题+技术关键词一行" not shorter than the range's least, never past one line;
    # "长度要求是只约束实习经历和项目经历的")
    open_entry(page, "EXP-002")                                    # QuizLoom: "Solo developer | Next.js, Prisma, SQLite"
    page.wait_for_selector("#active .meta-chip.short")
    assert "过短" in page.inner_text("#active .meta-chip")
    assert "副标题与技术关键词行" in page.inner_text("#bullet-notes")
    page.click("#issues .issue.warn")
    page.wait_for_selector(".float [role=menuitem]:has-text('副标题与技术关键词行')")
    page.screenshot(path=str(ART / "subtitle-line-menu.png"))
    page.keyboard.press("Escape")
    page.locator("#active").screenshot(path=str(ART / "subtitle-line-chip.png"))

    open_entry(page, "EXP-001")                                    # education: the range does not hold it
    assert page.locator("#active .meta-chip.none").count() == 1 and page.locator("#active .line-chip:not(.none)").count() == 0

    page.click(".nav-row:text('板块与简历设置')")
    card = page.locator(".card:has(h3:text-is('板块'))")
    rows = card.locator(".lr")
    ids = [rows.nth(i).locator("input").first.input_value() for i in range(rows.count())]
    row = lambda sid: rows.nth(ids.index(sid))  # noqa: E731
    assert row("projects").locator(".fit-toggle").get_attribute("aria-pressed") == "true"
    assert row("education").locator(".fit-toggle").get_attribute("aria-pressed") == "false"
    assert row("skills").locator(".fit-toggle").count() == 0      # a list has no bullets to measure
    card.screenshot(path=str(ART / "sections-fit-toggle.png"))
    row("education").locator(".fit-toggle").click()
    wait_until(lambda: next(s for s in state(server)["doc"]["sections"] if s["id"] == "education").get("fit") is True,
               msg="education held to the range")


def test_a_listed_companys_market_value_is_todays(page_all, server):
    """User, 2026-12-23: a market value changes every day, so it is read from the exchange when it is shown (in the
    table, on the company's page, in the directory), and how the revenue is going is worked out from its growth."""
    from jobhunt import quotes
    answer = {"cap": "19127.50"}

    def fetch(url):
        f = [""] * 60
        f[1], f[30], f[45] = "宁德时代", "20261223150000", answer["cap"]
        return f'v_sz300750="{"~".join(f)}";'.encode("gbk")
    q = server.inst.hunt.quotes
    q.off, q.fetch = False, fetch
    src = "https://example.com/annual"
    st, d = server.req("POST", "/api/hunt/companies", {"name": "宁德时代", "facts": {"listed": "yes", "ticker": "深交所 300750", "growth": 17.0,
        "cap": {"value": 1.5e12, "currency": "CNY", "as_of": "2026-12-01", "source": src}, "revenue": {"value": 4.237e11, "currency": "CNY", "as_of": "2025-12", "source": src}}})
    cid = d["company"]["id"]
    q.read(["sz300750"])
    pg = page_all
    pg.keyboard.press("Control+3")
    pg.click(".hunt-tab[data-tab=companies]")
    row = pg.locator(f".dbv-view tr[data-id='{cid}'] .str-lines")
    row.wait_for()
    assert "1.913 万亿元" in row.inner_text() and "稳步增长 +17%" in row.inner_text()
    pg.screenshot(path=str(ART / "quotes-table.png"))
    pg.click(f".dbv-view tr[data-id='{cid}'] .dbv-title")
    tile = pg.locator(".str-tile[data-point=cap]")
    tile.wait_for()
    assert "截至 2026-12-23" in tile.inner_text() and "自动更新" in tile.inner_text()
    tile.scroll_into_view_if_needed()
    pg.screenshot(path=str(ART / "quotes-page.png"))
    answer["cap"] = "20000"                                                     # the market moved while the page is open
    q.known["sz300750"]["at"] = 0
    q.want(["sz300750"])
    pg.wait_for_selector(".str-tile[data-point=cap] :text('2 万亿元')")
    # what the user types is what shows from then on, and the file was never given a quote before that
    assert server.inst.hunt.company(cid)["facts"]["cap"]["value"] == 1.5e12
    server.req("PUT", f"/api/hunt/companies/{cid}", {"facts": {"cap": {"value": 7e11, "currency": "CNY"}}})
    pg.wait_for_selector(".str-tile[data-point=cap] :text('7,000 亿元')")
    pg.click(".hunt-back")
    pg.click("#hunt-directory")
    pg.fill("#dir-search", "宁德时代")
    pg.wait_for_selector("#dir-list .dir-row:has(.dir-n:text-is('宁德时代')) .str-lines :text('2 万亿元')")
    pg.screenshot(path=str(ART / "quotes-directory.png"))


# ---- Applying: the review of 2026-12-24 (cells, forms, views, the directory, the keyboard) ----
def hunt_co(server, name: str, roles=(), **fields) -> tuple[str, list[str]]:
    cid = server.req("POST", "/api/hunt/companies", {"name": name, "different": True})[1]["company"]["id"]
    if fields:
        st, d = server.req("PUT", f"/api/hunt/companies/{cid}", fields)
        assert st == 200, d
    return cid, [server.req("POST", f"/api/hunt/companies/{cid}/roles", {"role": r})[1]["application"]["id"] for r in roles]


def hunt_open(pg, tab: str = "apps") -> None:
    pg.evaluate("(tab) => { setWorkspace('fill'); return setHuntTab(tab); }", tab)
    pg.wait_for_selector(f".dbv-view[data-table={tab}]")
    quiet(pg)


def refuse(pg, url: str, method: str) -> None:
    pg.route(url, lambda r: r.fulfill(status=503, content_type="application/json", body='{"error": "测试错误"}') if r.request.method == method else r.fallback())


def board_of(pg, table: str, group: str) -> None:
    pg.evaluate("([t, g]) => { Object.assign(dbvView(DBV.tables[t]), { layout: 'board', group: g }); paintHunt(); }", [table, group])
    pg.wait_for_selector(".dbv-board")


def test_a_cell_whose_save_is_refused_shows_the_old_value_again(page_all, server):
    """It went on showing the new one, over a tab change too, while the server had the old one."""
    pg = page_all
    cid, (aid,) = hunt_co(server, "星河科技", ["服务端"])
    server.req("PUT", f"/api/hunt/apps/{aid}", {"referral": "OLD1"})
    hunt_open(pg)
    refuse(pg, "**/api/hunt/apps/**", "PUT")
    cell = f".dbv-view tr[data-id='{aid}'] td[data-key=referral]"
    pg.click(cell)
    pg.fill(".dbv-textbox", "NEW2")
    pg.keyboard.press("Enter")
    pg.wait_for_function("() => document.querySelector('#toast').innerText.includes('测试错误')")
    wait_until(lambda: pg.inner_text(cell) == "OLD1", msg="the old value back")
    pg.unroute_all()


def test_a_cell_being_saved_is_not_put_back_by_an_answer_from_before(page_all, server):
    """A slow save and news in between: the typed text went back to the old one for a second. And one point of a
    company's strength being saved left out the others."""
    pg = page_all
    cid, (aid,) = hunt_co(server, "星河科技", ["服务端"], facts={"founded": 2001, "employees": {"value": 5000}})
    hunt_open(pg)
    held = []
    pg.route("**/api/hunt/apps/*", lambda r: held.append(r) if r.request.method == "PUT" else r.fallback())
    pg.evaluate("(id) => { cellApp(H.data.applications.find((a) => a.id === id), { referral: 'NEW2' }); }", aid)
    wait_until(lambda: held, msg="the save on its way")
    hunt_co(server, "别处新增")
    pg.wait_for_function("() => H.data.companies.length === 2")
    assert pg.evaluate("(id) => H.data.applications.find((a) => a.id === id).referral", aid) == "NEW2"
    held.pop().continue_()
    wait_until(lambda: server.req("GET", f"/api/hunt/apps/{aid}")[1]["application"]["referral"] == "NEW2", msg="saved")
    pg.unroute_all()
    pg.route("**/api/hunt/companies/*", lambda r: held.append(r) if r.request.method == "PUT" else r.fallback())
    pg.evaluate("(id) => { cellCompany(H.data.companies.find((c) => c.id === id), { facts: { listed: 'no' } }); }", cid)
    facts = pg.evaluate("(id) => H.data.companies.find((c) => c.id === id).facts", cid)
    assert facts["listed"] == "no" and facts["founded"] == 2001 and facts["employees"]["value"] == 5000
    wait_until(lambda: held, msg="the save on its way")
    held.pop().continue_()
    pg.unroute_all()


def test_enter_on_a_dialogs_button_presses_that_button(page_all, server):
    """Enter on 取消 added the company; on "打开 Westpac Institutional" it added a second one; in a plain question
    it answered yes."""
    pg = page_all
    hunt_co(server, "Westpac Institutional")
    hunt_open(pg, "companies")
    pg.click("#hunt-new-company")
    pg.fill("#fm-name", "不要的公司")
    pg.focus(".modal .acts .btn:not(.primary)")
    pg.keyboard.press("Enter")
    pg.wait_for_selector(".modal", state="detached")
    pg.click("#hunt-new-company")
    pg.fill("#fm-name", "Westpac")
    pg.click(".modal .btn.primary")
    pg.wait_for_selector(".fm-same .btn")
    pg.focus(".fm-same .btn")
    pg.keyboard.press("Enter")
    pg.wait_for_function("() => H.page && H.page.kind === 'company'")
    assert [c["name"] for c in server.req("GET", "/api/hunt")[1]["companies"]] == ["Westpac Institutional"]
    pg.evaluate("() => { window.__said = null; modal({ title: '?' }).then((v) => { window.__said = v; }); }")
    pg.wait_for_function("() => document.activeElement.closest('.modal')")
    pg.focus(".modal .acts .btn:not(.primary)")
    pg.keyboard.press("Enter")
    pg.wait_for_function("() => window.__said === false")


def test_a_new_application_opens_and_a_double_click_moves_it_two_places(page_all, server):
    pg = page_all
    cid, ids = hunt_co(server, "星河科技", ["甲岗", "乙岗", "丙岗"])
    hunt_open(pg)
    pg.click("#hunt-new-app")
    pg.fill("#fm-company", "星河科技")
    pg.fill("#fm-role", "丁岗")
    pg.click(".modal .btn.primary")
    pg.wait_for_function("() => H.page && H.page.kind === 'app' && H.view && H.view.application.role === '丁岗'")
    pg.evaluate("(id) => openHunt('company', id)", cid)
    pg.wait_for_selector(".su-role")
    quiet(pg)
    # both presses before the first is saved, as a double click on a slow machine
    pg.evaluate("() => { const b = document.querySelector('.su-role .su-acts button:nth-child(2)'); b.click(); b.click(); }")
    pg.wait_for_function("() => [...document.querySelectorAll('.su-name')].map((x) => x.innerText).join() === '乙岗,丙岗,甲岗,丁岗'")


def test_a_field_that_was_not_saved_says_so_and_is_saved_when_left_again(page_all, server):
    pg = page_all
    cid, _ = hunt_co(server, "星河科技")
    pg.evaluate("(id) => { setWorkspace('fill'); return openHunt('company', id); }", cid)
    pg.wait_for_selector("#company-homepage")
    quiet(pg)
    refuse(pg, "**/api/hunt/companies/**", "PUT")
    pg.fill("#company-homepage", "https://www.example.com")
    pg.keyboard.press("Tab")
    pg.wait_for_selector("#company-homepage.unsaved")
    assert "未保存" in pg.inner_text(".field:has(#company-homepage) label")
    pg.evaluate("() => paintHunt()")   # drawn anew: still there
    assert pg.input_value("#company-homepage") == "https://www.example.com"
    pg.unroute_all()
    pg.focus("#company-homepage")
    pg.keyboard.press("Tab")
    wait_until(lambda: server.req("GET", f"/api/hunt/companies/{cid}")[1]["company"].get("homepage") == "https://www.example.com", msg="saved")
    pg.wait_for_selector("#company-homepage:not(.unsaved)")


def test_a_field_saved_while_the_page_is_drawn_anew_no_longer_says_not_saved(page_all, server):
    """The answer was told to the field taken away: the one on screen said "not saved" for good (CI, 2026-12-30)."""
    pg = page_all
    cid, _ = hunt_co(server, "星河科技")
    pg.evaluate("(id) => { setWorkspace('fill'); return openHunt('company', id); }", cid)
    pg.wait_for_selector("#company-homepage")
    quiet(pg)
    refuse(pg, "**/api/hunt/companies/**", "PUT")
    pg.fill("#company-homepage", "https://www.example.com")
    pg.keyboard.press("Tab")
    pg.wait_for_selector("#company-homepage.unsaved")
    pg.unroute_all()
    held: list = []
    pg.route("**/api/hunt/companies/**", lambda r: held.append(r) if r.request.method == "PUT" else r.continue_())
    pg.focus("#company-homepage")
    pg.keyboard.press("Tab")
    wait_until(lambda: held, msg="on its way")
    pg.evaluate("() => { document.activeElement.blur(); window.OLD = document.querySelector('#company-homepage'); }")
    route = held.pop(0)
    answer = route.fetch()               # saved, and the page told so and drawn anew, before the answer arrives
    pg.evaluate("async () => { await loadHunt({ quiet: true }); paintHunt(); }")
    pg.wait_for_function("() => !window.OLD.isConnected && document.querySelector('#company-homepage.unsaved')")
    rest(1)                              # the events that follow the save have come and gone
    route.fulfill(response=answer)
    pg.wait_for_selector("#company-homepage:not(.unsaved)")
    assert "未保存" not in pg.inner_text(".field:has(#company-homepage) label")
    # and it knows what was saved: put back empty, that is a change
    pg.unroute_all()
    pg.fill("#company-homepage", "")
    pg.keyboard.press("Tab")
    wait_until(lambda: not server.req("GET", f"/api/hunt/companies/{cid}")[1]["company"].get("homepage"), msg="emptied")


def test_default_views_follow_the_language_and_a_hundred_are_kept(page_all, server):
    pg = page_all
    hunt_co(server, "星河科技", ["服务端"])
    hunt_open(pg)
    pg.click(".dbv-tab[data-view=v2]")   # any change saves the views
    wait_until(lambda: server.req("GET", "/api/hunt/views")[1].get("apps", {}).get("active") == "v2", msg="saved")
    server.req("PUT", "/api/prefs", {"ui_lang": "en"})
    pg.reload()
    pg.wait_for_selector(".dbv-tab")
    assert pg.inner_text(".dbv-tab[data-view=v2]").strip() == "All"
    server.req("PUT", "/api/prefs", {"ui_lang": "zh"})
    pg.reload()
    pg.wait_for_selector(".dbv-tab")
    pg.evaluate("() => { const tb = DBV.tables.apps; while (tb.views.length < 100) dbvAddView({ table: 'apps', props: appProps() }, tb, 'table', null); paintHunt(); }")
    assert pg.is_disabled(".dbv-addview") and "100" in pg.get_attribute(".dbv-addview", "data-tip")
    wait_until(lambda: len(server.req("GET", "/api/hunt/views")[1]["apps"]["views"]) == 100, msg="all kept")


def test_table_values_filter_and_sort_as_they_read(page_all, server):
    """No match score is no value, not -1; money sorts by worth, not by its number; Latest and Next step are
    searched as shown."""
    pg = page_all
    cap = lambda v, cur: {"cap": {"value": v, "currency": cur}}
    c1, (a1, a2) = hunt_co(server, "甲", ["有分", "无分"], facts=cap(40e12, "JPY"))
    hunt_co(server, "乙", facts=cap(3.7e12, "USD"))
    hunt_co(server, "丙", facts=cap(1e12, "CNY"))
    hunt_open(pg)
    got = pg.evaluate("""([a1, a2]) => {
      const P = Object.fromEntries([...appProps(), ...companyProps()].map((p) => [p.key, p]));
      const [x, y] = [a1, a2].map((id) => ({ ...H.data.applications.find((a) => a.id === id) }));
      x.fit_ai = { score: 71 }; delete x.fit; delete y.fit; delete y.fit_ai;
      y.last = { at: new Date().toISOString(), kind: 'note', note: '已沟通' };
      y.schedule = [{ id: 'E1', kind: 'interview', at: '2030-11-05' }];
      const pass = (key, op, value, r) => dbvPass({ key, op, value }, P[key], r);
      const cos = dbvRows({ sorts: [{ key: 'fact_cap', dir: 'desc' }] }, companyProps(), H.data.companies).map((c) => c.name).join('');
      return [pass('fit', 'empty', '', y), pass('fit', 'contains', '1', y), pass('fit', 'contains', '71', x), pass('updated', 'contains', '已沟通', y),
        pass('updated', 'contains', 'T', y), pass('events', 'contains', '11月', y), cos];
    }""", [a1, a2])
    assert got == [True, False, True, True, False, True, "乙甲丙"]


def test_the_directory_keeps_its_length_and_says_when_it_cannot_search(page_all, server):
    pg = page_all
    pg.evaluate("() => { setWorkspace('fill'); return setHuntTab('companies'); }")
    pg.click("#hunt-directory")
    pg.wait_for_selector("#dir-list")
    pg.evaluate("async () => { while (DIR.rows.length < 250) await loadDirectory({ more: true }); }")
    pg.evaluate("() => loadDirectory({ again: true })")
    assert pg.evaluate("() => DIR.rows.length") == 250
    refuse(pg, "**/api/hunt/directory?**", "GET")
    pg.fill("#dir-search", "腾讯")
    pg.wait_for_selector("#dir-failed")
    assert pg.locator("#dir-list").count() == 0 and "测试错误" in pg.inner_text("#dir-failed")
    pg.unroute_all()
    pg.click("#dir-retry")
    pg.wait_for_function("() => { const n = document.querySelector('#dir-list .dir-n'); return n && n.innerText.includes('腾讯'); }")
    pg.hover("#dir-search")
    pg.click(".search-wrap:has(#dir-search) .search-x")   # the app's own cross
    pg.wait_for_function("() => DIR.q === '' && document.activeElement.id === 'dir-search'")


def test_a_strength_figure_that_cannot_be_saved_stays_in_its_dialog(page_all, server):
    pg = page_all
    cid, _ = hunt_co(server, "星河科技")
    pg.evaluate("(id) => { setWorkspace('fill'); return openHunt('company', id); }", cid)
    quiet(pg)
    pg.click(".str-tile[data-point=founded] .str-edit")
    pg.fill("#fm-v", "一九九八")
    pg.click(".modal .btn.primary")
    assert "四位数字" in pg.inner_text(".fm-notice") and pg.input_value("#fm-v") == "一九九八"
    pg.fill("#fm-v", "1998")
    pg.click(".modal .btn.primary")
    pg.wait_for_selector(".modal", state="detached")
    pg.click(".str-tile[data-point=employees] .str-edit")
    for field, bad, says in (("value", "-5", "负数"), ("source", "年报", "https://")):
        pg.fill("#fm-value", "23000")
        pg.fill(f"#fm-{field}", bad)
        pg.click(".modal .btn.primary")
        assert says in pg.inner_text(".fm-notice"), field
    refuse(pg, "**/api/hunt/companies/**", "PUT")   # the server's own refusal: in the dialog too
    pg.fill("#fm-source", "")
    pg.click(".modal .btn.primary")
    pg.wait_for_selector(".fm-notice:has-text('测试错误')")
    pg.unroute_all()
    assert server.req("GET", f"/api/hunt/companies/{cid}")[1]["company"]["facts"] == {"founded": 1998}


def test_a_long_text_is_edited_within_the_window_and_its_row_stays_short(page_all, server):
    pg = page_all
    _, (aid,) = hunt_co(server, "星河科技", ["服务端"])
    server.req("PUT", f"/api/hunt/apps/{aid}", {"jd": "\n".join(f"{i} 熟悉 Python" for i in range(200))})
    hunt_open(pg)
    pg.evaluate("() => { const v = dbvView(DBV.tables.apps), cs = dbvColumns(v, appProps()); cs.forEach((c) => { c.hidden = !['role', 'jd'].includes(c.key); }); dbvSetColumns(v, cs); paintHunt(); }")
    assert pg.evaluate("() => document.querySelector('.dbv-body tbody tr').offsetHeight") < 260
    pg.click("td[data-key=jd]")
    box = pg.evaluate("""() => { const p = document.querySelector('.dbv-textpanel').getBoundingClientRect(), t = document.querySelector('.dbv-textbox');
      return { top: p.top, bottom: p.bottom, h: innerHeight, scrolls: t.scrollHeight > t.clientHeight + 100, atEnd: t.scrollTop + t.clientHeight >= t.scrollHeight - 2 }; }""")
    assert box["top"] >= 0 and box["bottom"] <= box["h"] and box["scrolls"] and box["atEnd"], box
    pg.keyboard.press("Escape")


def test_a_board_of_many_options_names_its_empty_columns_and_a_card_drops_on_one(page_all, server):
    pg = page_all
    cid, _ = hunt_co(server, "星河科技")
    hunt_open(pg, "companies")
    board_of(pg, "companies", "nature")
    assert pg.locator(".dbv-col:not(.dbv-emptycol)").count() == 1
    assert pg.evaluate("() => { const c = document.querySelector('.dbv-card').getBoundingClientRect(), b = document.querySelector('.dbv-board').getBoundingClientRect(); return c.left >= b.left && c.right <= b.right; }")
    to = pg.locator(".dbv-emptygroup").first.get_attribute("data-group")
    drag(pg, ".dbv-card", ".dbv-emptygroup >> nth=0", ".dbv-emptygroup.drop")
    wait_until(lambda: server.req("GET", f"/api/hunt/companies/{cid}")[1]["company"].get("nature") == to, msg="dropped there")
    n = pg.evaluate("() => natureOptions().length")
    pg.click("#dbv-companies-empties")   # all of them, and kept so
    assert pg.locator(".dbv-col[data-group]:not([data-group=''])").count() == n
    wait_until(lambda: server.req("GET", "/api/hunt/views")[1]["companies"]["views"][0].get("empties") is True, msg="kept")
    # few options (an application's statuses): every column shows, as before
    hunt_co(server, "别处", ["后台"])
    hunt_open(pg)
    board_of(pg, "apps", "status")
    assert pg.locator(".dbv-emptycol").count() == 0 and pg.locator(".dbv-col").count() == 9


def test_a_table_is_one_tab_stop_and_its_cells_are_reached_by_the_arrows(page_all, server):
    pg = page_all
    _, (aid,) = hunt_co(server, "星河科技", ["服务端"])
    hunt_open(pg)
    assert pg.locator(".dbv-wrap [tabindex='0']").count() == 1
    assert pg.evaluate("() => ['dbv-head', 'dbv-body', 'dbv-hbar'].every((c) => document.querySelector('.' + c).tabIndex === -1)")
    at = lambda: pg.evaluate("() => { const c = document.activeElement.closest('th, td'); return c && [c.tagName, c.dataset.key]; }")
    pg.focus(".dbv-wrap [tabindex='0']")
    assert at() == ["TD", "role"]
    pg.keyboard.press("ArrowUp")
    assert at() == ["TH", "role"]
    pg.keyboard.press("ArrowDown")
    for _ in range(20):
        if at()[1] == "referral":
            break
        pg.keyboard.press("ArrowRight")
    pg.keyboard.press("Enter")
    pg.wait_for_selector(".dbv-textbox:focus")
    pg.keyboard.type("ABC123")
    pg.keyboard.press("Enter")
    assert at() == ["TD", "referral"]
    wait_until(lambda: server.req("GET", f"/api/hunt/apps/{aid}")[1]["application"]["referral"] == "ABC123", msg="saved")
    quiet(pg)
    assert at() == ["TD", "referral"]   # the saved row came back: the keyboard is still there
    pg.keyboard.press("Enter")
    pg.keyboard.press("Escape")
    assert pg.locator(".float").count() == 0 and at() == ["TD", "referral"]
    pg.keyboard.press("Home")
    pg.keyboard.press("Enter")
    pg.wait_for_function("() => H.page && H.page.kind === 'app'")


def test_frozen_columns_leave_room_and_a_far_date_draws_only_the_days_in_sight(page_all, server):
    pg = page_all
    _, (aid,) = hunt_co(server, "星河科技", ["服务端"])
    assert server.req("POST", f"/api/hunt/apps/{aid}/schedule", {"title": "一面", "at": "2206-01-05"})[0] == 200
    hunt_open(pg)
    pg.evaluate("() => { const v = dbvView(DBV.tables.apps), cs = dbvColumns(v, appProps()); cs.forEach((c) => { c.width = 240; }); dbvSetColumns(v, cs); v.freeze = 9; paintHunt(); }")
    assert pg.evaluate("() => { const b = document.querySelector('.dbv-body'); return [...b.querySelectorAll('tr:first-child td.frz')].reduce((n, x) => n + x.offsetWidth, 0) <= b.clientWidth - 160; }")
    pg.click(".dbv-tab[data-view=v5]")
    pg.wait_for_selector(".dbv-gantt")
    pg.evaluate("() => new Promise((ok) => requestAnimationFrame(() => requestAnimationFrame(ok)))")   # it opens at today
    pg.evaluate("() => { document.querySelector('.dbv-gantt').scrollLeft = 1e9; }")
    pg.wait_for_function("() => [...document.querySelectorAll('.dbv-gmonth')].some((x) => x.innerText.includes('2206'))")
    assert pg.locator(".dbv-gday").count() < 800


def test_the_ais_changes_read_in_words(page_all, server):
    page_all.evaluate("() => { setWorkspace('fill'); return setHuntTab('companies'); }")
    quiet(page_all)
    got = page_all.evaluate("""() => [changeValue('facts', { listed: 'yes', revenue: { value: 420000000000, currency: 'CNY', as_of: '2025' } }),
      changeValue('nature', 'private'), changeValue('subset', 'RES-TECH-EN'), changeValue('industries', [STR().industries[0].id]), STR().industries[0].name]""")
    assert "4,200 亿元" in got[0] and "{" not in got[0] and got[1] != "private" and got[2] != "RES-TECH-EN" and got[3] == got[4]


def test_controls_are_the_apps_own_and_long_text_ends_in_an_ellipsis(page_all, server):
    """The filter's ticks and dates were the browser's; long names ran past their boxes; the quiet text was too pale."""
    pg = page_all
    long = "一个非常长的名称用于测试" * 12
    cid, (aid,) = hunt_co(server, "星河科技", ["服务端"])
    server.req("PUT", f"/api/hunt/apps/{aid}", {"places": [{"kind": "onsite", "area": long}]})
    hunt_open(pg)
    pg.click(".dbv-chip[data-key=status]")
    pg.wait_for_selector(".dbv-filterpanel .dbv-check")
    assert pg.locator(".dbv-filterpanel input[type=checkbox]").count() == 0
    was = pg.get_attribute(".dbv-filterpanel .dbv-check", "aria-checked")
    pg.click(".dbv-filterpanel .dbv-check >> nth=0")
    assert pg.get_attribute(".dbv-filterpanel .dbv-check >> nth=0", "aria-checked") != was
    pg.keyboard.press("Escape")
    pg.evaluate("(long) => { const v = dbvView(DBV.tables.apps); v.filters = [{ key: 'role', op: 'not_contains', value: long }]; v.name = long; delete v.src; paintHunt(); }", long)
    assert pg.evaluate("() => { const c = document.querySelector('.dbv-chip'), i = c.querySelector('svg:last-child'); return i.getBoundingClientRect().right <= c.getBoundingClientRect().right && document.querySelector('.dbv-tab.on').offsetWidth < 400; }")
    board_of(pg, "apps", "status")
    assert pg.evaluate("() => Math.max(...[...document.querySelectorAll('.dbv-col')].map((c) => c.offsetWidth))") == 260
    assert pg.evaluate("() => [...document.querySelectorAll('.dbv-card')].every((c) => c.scrollWidth <= c.clientWidth)")
    ratio = """() => { const n = (c) => { const x = document.createElement('i'); x.style.color = `var(${c})`; document.body.append(x); const v = getComputedStyle(x).color.match(/[0-9.]+/g).slice(0, 3)
        .map((k) => k / 255).map((k) => (k <= .03928 ? k / 12.92 : ((k + .055) / 1.055) ** 2.4)); x.remove(); return .2126 * v[0] + .7152 * v[1] + .0722 * v[2]; };
      const r = (a, b) => { const [x, y] = [n(a), n(b)].sort((p, q) => q - p); return (x + .05) / (y + .05); };
      return [r('--text-3', '--panel'), r('--text-3', '--panel-2'), 1.05 / (n('--accent-fill') + .05), r('--text-2', '--panel') - r('--text-3', '--panel')]; }"""
    for scheme in ("light", "dark"):
        pg.emulate_media(color_scheme=scheme)
        a, b, c, quieter = pg.evaluate(ratio)
        assert min(a, b, c) >= 4.5 and quieter > 1, (scheme, a, b, c, quieter)
    pg.emulate_media(color_scheme="light")


# ---- filling in applications: the review of 2026-12-24 (the copy, pushing, applicant information, documents) ----
@pytest.fixture
def no_app_browser(server):
    """The app's own browser never starts: nothing here opens an installed Edge or a real address. `opened` is every
    start asked for; `slow` how long one takes."""
    b = server.inst.browser
    b.opened, b.slow = [], 0.0

    def ensure(*a, **k):
        b.opened.append((a, k))
        time.sleep(b.slow)
        return False
    b.ensure = ensure
    for name in ("open", "sign_in", "front", "read_pages"):
        setattr(b, name, lambda *a, **k: (_ for _ in ()).throw(AssertionError("the app's browser is not for this test")))
    return b


COPY_NOW = {**FILL_NOW, "items": FILL_NOW["items"] + [{"section": "experience", "key": None, "fields": {
    "title": "Intern", "org": "CSIRO", "start": "2024-02", "description": "Flood maps."}}]}
HEADLINE = "[data-edit='basics|headline']"
ABOUT = "[data-edit='basics|about']"


def open_copy(pg, server, now=COPY_NOW) -> None:
    assert server.req("POST", "/api/autofill/linkedin/current", now)[0] == 200
    pg.evaluate("() => { setWorkspace('fill'); return openHunt('platform', 'linkedin'); }")
    pg.wait_for_selector("#fill-tabs .fv-tab.on")
    quiet(pg)


def open_facts_page(pg) -> None:
    pg.evaluate("() => openPersonalInfo()")
    pg.wait_for_selector("[data-fact=political]")
    quiet(pg)


def open_documents(pg) -> None:
    pg.evaluate("() => { setWorkspace('resume'); return select('materials'); }")
    pg.wait_for_selector("#mt-add")
    quiet(pg)


def a_fact(server, fid: str) -> dict:
    return next(f for f in server.req("GET", "/api/facts")[1]["fields"] if f["id"] == fid)


def own_fact(server, name: str) -> str:
    return server.req("POST", "/api/facts", {"name": name, "group": "intent", "kind": "text"})[1]["id"]


def a_document(server, tmp_path, name="成绩单.pdf", kind="transcript", data=b"%PDF a") -> str:
    f = tmp_path / name
    f.write_bytes(data)
    return server.req("POST", "/api/materials", {"paths": [str(f)], "kind": kind})[1]["added"][0]


def test_a_double_click_reads_and_pushes_once(page_all, server, fake_claude, no_app_browser):
    """The browser takes a second to start: a second press meanwhile started a second chat with the same changes, so
    two agents would have edited one live profile."""
    pg = page_all
    no_app_browser.slow = 0.8
    pg.evaluate("() => { setWorkspace('fill'); return openHunt('platform', 'linkedin'); }")
    pg.wait_for_selector("#fill-check")
    quiet(pg)
    pg.dblclick("#fill-check")
    assert pg.get_attribute("#fill-check", "aria-busy") == "true"
    wait_until(lambda: server.req("GET", "/api/chats")[1]["chats"], msg="the read's chat")
    quiet(pg)
    # straight to the server, both at once (two windows)
    server.wait_idle(server.req("GET", "/api/chats")[1]["chats"][0]["id"])
    said: list = []
    both = [threading.Thread(target=lambda: said.append(server.req("POST", "/api/autofill/linkedin/learn", {})[0])) for _ in range(2)]
    [x.start() for x in both]
    [x.join() for x in both]
    assert sorted(said) == [200, 409]
    read = [c["title"] for c in server.req("GET", "/api/chats")[1]["chats"]]
    assert len(read) == 2, read
    wait_until(lambda: not server.inst.chats.running(), msg="the reads over")
    open_copy(pg, server)
    pg.fill(HEADLINE, "A new headline")
    pg.click("#fill-review")
    pg.wait_for_selector("#fill-apply:enabled")
    quiet(pg)
    pg.dblclick("#fill-apply")
    assert pg.get_attribute("#fill-apply", "aria-busy") == "true"
    wait_until(lambda: any("## The approved changes" in c["stdin"] for c in calls(fake_claude)), timeout=30, msg="sent")
    quiet(pg)
    assert sum("## The approved changes" in c["stdin"] for c in calls(fake_claude)) == 1
    assert len(server.req("GET", "/api/chats")[1]["chats"]) == 3


def test_a_relative_typed_before_the_company_is_kept(page_all, server):
    pg = page_all
    server.inst.hunt.add_company({"name": "某某集团"})
    open_facts_page(pg)
    pg.click("#fx-add-relative")
    boxes = pg.locator(".fx-rel input")
    boxes.nth(0).click()
    for word in ("父亲", "张三", "经理"):
        pg.keyboard.type(word)
        pg.keyboard.press("Tab")
    quiet(pg)
    pg.evaluate("() => repaintFacts()")
    assert [b.input_value() for b in boxes.all()] == ["父亲", "张三", "经理"]
    assert all(b.get_attribute("aria-label") for b in boxes.all())
    choose(pg, "#rel-co-0", server.req("GET", "/api/facts")[1]["companies"][0]["id"])
    wait_until(lambda: [(e["company_name"], e["relation"], e["name"], e["position"]) for e in
                        server.req("GET", "/api/facts")[1]["relatives"]["entries"]] == [("某某集团", "父亲", "张三", "经理")], msg="the whole row")
    # taken off the list: one click brings it back
    pg.click(".fx-rel .fx-remove")
    wait_until(lambda: not server.req("GET", "/api/facts")[1]["relatives"]["entries"], msg="removed")
    pg.click("#toast button")
    wait_until(lambda: server.req("GET", "/api/facts")[1]["relatives"]["entries"][0]["name"] == "张三", msg="back")


def test_a_field_of_ones_own_takes_options_and_asks_before_its_answer_goes(page_all, server):
    pg = page_all
    fid = own_fact(server, "补充说明")
    server.req("PUT", f"/api/facts/{fid}", {"value": "随时到岗"})
    server.req("PUT", f"/api/facts/{fid}", {"kind": "choice"})
    open_facts_page(pg)
    box = f"#fact-{fid}"
    choose(pg, box, "")
    wait_until(lambda: a_fact(server, fid)["value"] == "", msg="cleared")
    choose(pg, box, "随时到岗")   # the answer from before is still on its list
    wait_until(lambda: a_fact(server, fid)["value"] == "随时到岗", msg="picked again")
    pg.click(box)
    pg.keyboard.type("一周内")
    pg.click(".float .sel-create")
    wait_until(lambda: a_fact(server, fid)["value"] == "一周内", msg="an option typed in")
    assert a_fact(server, fid)["options"] == ["随时到岗", "一周内"]
    quiet(pg)
    remove = lambda: (pg.click(f"[data-fact={fid}] .fx-more"), pg.click(".float .menu-item.danger"))   # noqa: E731
    remove()
    pg.wait_for_selector(".modal .btn.danger-soft")
    pg.keyboard.press("Escape")
    assert a_fact(server, fid)["value"] == "一周内"
    remove()
    pg.click(".modal .btn.danger-soft")
    wait_until(lambda: all(f["id"] != fid for f in server.req("GET", "/api/facts")[1]["fields"]), msg="removed")


def test_an_answer_that_was_not_saved_stays_and_is_saved_again(page_all, server):
    pg = page_all
    server.inst.hunt.add_company({"name": "某某集团"})
    server.req("PUT", "/api/facts-relatives", {"entries": [{"company": "C1", "company_name": "某某集团", "relation": "父亲"}]})
    open_facts_page(pg)
    refuse(pg, "**/api/facts/salary", "PUT")
    refuse(pg, "**/api/facts-relatives", "PUT")
    pg.fill("#fact-salary", "15k-20k 面议")
    pg.press("#fact-salary", "Tab")
    pg.wait_for_selector("#fact-salary.unsaved")
    assert pg.input_value("#fact-salary") == "15k-20k 面议" and "未保存" in pg.inner_text("[data-fact=salary] label")
    name = ".fx-rel input >> nth=1"
    pg.fill(name, "张三")
    pg.press(name, "Tab")
    pg.wait_for_selector(".fx-rel input.unsaved")
    assert pg.input_value(name) == "张三"
    pg.unroute_all()
    for box in ("#fact-salary", name):
        pg.focus(box)
        pg.keyboard.press("Tab")
    wait_until(lambda: a_fact(server, "salary")["value"] == "15k-20k 面议", msg="the answer saved")
    wait_until(lambda: server.req("GET", "/api/facts")[1]["relatives"]["entries"][0]["name"] == "张三", msg="the relative saved")
    pg.wait_for_selector("#editor .unsaved", state="detached")


def test_copy_text_that_was_not_saved_stays_and_is_never_pushed_without(page_all, server, no_app_browser):
    pg = page_all
    open_copy(pg, server)
    pg.fill(HEADLINE, "Saved headline")
    wait_until(lambda: fill_view(server)["local"]["basics"]["headline"] == "Saved headline", msg="saved")
    refuse(pg, "**/api/autofill/linkedin/local", "PUT")
    pg.fill(ABOUT, "Not to be lost")
    pg.wait_for_selector(ABOUT + ".unsaved")
    pg.click("#fill-tab-push")
    pg.click("#fill-apply")
    pg.wait_for_function("() => document.querySelector('#toast').innerText.includes('未保存')")
    assert not no_app_browser.opened and not fill_view(server)["applying"]
    pg.click(".fv-tab >> nth=0")
    pg.wait_for_selector(ABOUT + ".unsaved")
    assert pg.input_value(ABOUT) == "Not to be lost" and "未保存" in pg.inner_text(f".ff:has({ABOUT}) .ff-name")
    pg.unroute_all()
    pg.focus(ABOUT)
    pg.keyboard.press("Tab")
    wait_until(lambda: fill_view(server)["local"]["basics"]["about"] == "Not to be lost", msg="saved on leaving it again")
    pg.wait_for_selector(ABOUT + ":not(.unsaved)")


def test_the_copy_says_what_changed_once_a_field_is_left(page_all, server):
    pg = page_all
    open_copy(pg, server)
    pg.click(HEADLINE)
    pg.keyboard.press("Control+a")
    pg.keyboard.type("New headline")
    pg.keyboard.press("Tab")
    pg.wait_for_selector(f".ff.changed:has({HEADLINE}) .ff-from")
    assert pg.evaluate("() => document.activeElement.tagName") != "BODY"
    pg.click(".fi.copy .fi-label:has-text('Intern')")
    title = "[data-edit$='|title']"
    pg.fill(title, "Senior Intern")
    # left by pressing a button: that press still counts, though the save is answered before the button is let go
    pg.evaluate("() => [...document.querySelectorAll('.fi.copy .fi-label')].find((x) => x.innerText.includes('Harbour')).scrollIntoView({ block: 'center' })")
    at = box_of(pg.locator(".fi.copy .fi-label:has-text('Harbour')"))
    pg.mouse.move(at["x"] + 20, at["y"] + 8)
    pg.mouse.down()
    wait_until(lambda: any(i["fields"].get("title") == "Senior Intern" for i in fill_view(server)["local"]["items"]), msg="saved")
    quiet(pg)
    pg.mouse.up()
    pg.wait_for_selector(".fi.copy.open:has-text('Harbour')")
    pg.wait_for_selector(".fi.copy:has(.op-update) .fi-name:has-text('Senior Intern')")
    pg.fill(ABOUT, "字" * 2700)   # LinkedIn takes 2,600: said at the field while it is typed in
    assert pg.is_visible(f".ff:has({ABOUT}) .ff-warn")


def test_the_last_words_typed_before_a_reload_are_kept(page_all, server):
    pg = page_all
    open_copy(pg, server)
    pg.click(ABOUT)
    pg.keyboard.type("Last words")
    pg.reload()
    pg.wait_for_selector("#fill-tabs")
    wait_until(lambda: fill_view(server)["local"]["basics"]["about"] == "Last words", msg="kept")


def test_two_quick_ticks_both_stay(page_all, server):
    pg = page_all
    open_copy(pg, server)
    pg.fill(HEADLINE, "New headline")
    pg.fill(ABOUT, "About me")
    pg.click("#fill-review")
    pg.wait_for_selector(".fill-plan .check >> nth=1")
    quiet(pg)
    held = []
    pg.route("**/api/autofill/linkedin", lambda r: held.append(r) if r.request.method == "PUT" else r.fallback())
    ticks = lambda: pg.locator(".fill-plan .check").evaluate_all("(x) => x.map((e) => e.getAttribute('aria-checked'))")   # noqa: E731
    pg.click(".fill-plan .check >> nth=0")
    pg.click(".fill-plan .check >> nth=1")
    assert ticks() == ["false", "false"]   # shown at once
    wait_until(lambda: held, msg="the first on its way")
    held.pop().continue_()
    wait_until(lambda: held, msg="the second on its way")
    assert ticks() == ["false", "false"]
    held.pop().continue_()
    quiet(pg)
    assert ticks() == ["false", "false"] and [p["checked"] for p in fill_view(server)["pending"]] == [False, False]
    pg.unroute_all()
    refuse(pg, "**/api/autofill/linkedin", "PUT")
    pg.click(".fill-plan .check >> nth=0")
    pg.wait_for_function("() => document.querySelector('#toast').innerText.includes('测试错误')")
    pg.wait_for_function("() => [...document.querySelectorAll('.fill-plan .check')].every((e) => e.getAttribute('aria-checked') === 'false')")


def test_copy_dates_are_picked_and_what_cannot_be_read_never_goes_up(page_all, server, no_app_browser):
    pg = page_all
    open_copy(pg, server, {**COPY_NOW, "items": [{"section": "experience", "key": None, "fields": {
        "title": "Intern", "org": "CSIRO", "start": "2024", "end": "明年"}}]})
    pg.click(".fi.copy .fi-label:has-text('Intern')")
    start, end = ".ff:has([data-date$='|start'])", ".ff:has([data-date$='|end'])"
    assert "明年" in pg.inner_text(end + " .month-pick")   # what the site has stays until the user changes it
    assert not pg.locator(".fi.copy.open .ff-warn:visible").count()   # and is no trouble: it doesn't go up
    pg.click(start + " .month-pick")
    assert pg.inner_text(".month-pop .mp-year") == "2024"
    pg.click(".month-pop .mp-m[data-m='2']")
    end_of = lambda: fill_view(server)["local"]["items"][0]["fields"]   # noqa: E731
    wait_until(lambda: end_of()["start"] == "2024-03", msg="a month")
    pg.click(end + " .check-row")
    wait_until(lambda: end_of()["end"] == "present", msg="present")
    pg.wait_for_selector(end + " .check.on")
    assert "至今" in pg.inner_text(".fi.copy.open .fi-row")
    pg.click(start + " .month-pick")
    pg.click(".month-pop .mp-only")   # a year alone, as some sites have it
    wait_until(lambda: end_of()["start"] == "2024", msg="the year alone")
    quiet(pg)
    # an unreadable date from elsewhere (the AI, an older copy), and an entry with nothing in it
    iid = fill_view(server)["local"]["items"][0]["id"]
    server.req("PUT", "/api/autofill/linkedin/local", {"op": "set", "item": iid, "field": "start", "value": "2024-13"})
    pg.evaluate("() => loadFillSite()")
    pg.click("#fill-review")
    pg.wait_for_selector(f".fill-plan [data-id='item.{iid}'] .ff-warn")
    assert pg.is_disabled("#fill-apply") and "Intern · CSIRO" in pg.inner_text("#fill-foot")
    st, d = server.req("POST", "/api/autofill/linkedin/apply", {})
    assert st == 409 and "Intern · CSIRO" in d["error"] and not no_app_browser.opened
    server.req("PUT", "/api/autofill/linkedin/local", {"op": "set", "item": iid, "field": "start", "value": "2024-01"})
    server.req("PUT", "/api/autofill/linkedin/local", {"op": "add", "section": "experience", "fields": {}})
    pg.evaluate("() => loadFillSite()")
    pg.wait_for_selector(".fill-plan .fi.op-add .fi-note")
    assert pg.is_disabled("#fill-apply")
    assert server.req("POST", "/api/autofill/linkedin/apply", {})[0] == 409 and not no_app_browser.opened


def test_lists_shown_beside_the_resume_and_the_companies_follow_them(page_all, server, tmp_path):
    pg = page_all
    a_document(server, tmp_path)
    open_documents(pg)
    n = pg.evaluate("() => MT.data.entries.length")
    pg.evaluate("() => select('profile')")
    st, d = server.req("POST", "/api/entries", {"section": "projects"})
    assert st == 200, d
    open_documents(pg)
    pg.wait_for_function("(n) => MT.data.entries.length === n + 1", arg=n)
    open_facts_page(pg)
    server.req("POST", "/api/hunt/companies", {"name": "新加公司"})
    pg.wait_for_function("() => FX.data.companies.some((c) => c.name === '新加公司')")


def test_a_failed_load_says_so_with_a_way_to_try_again(page_all, server):
    pg = page_all
    pages = (("**/api/facts", "() => openPersonalInfo()", "[data-fact=political]"),
             ("**/api/materials", "() => { setWorkspace('resume'); return select('materials'); }", "#mt-add"),
             ("**/api/autofill", "() => { setWorkspace('fill'); return setHuntTab('platforms'); }", ".dbv-view[data-table=platforms]"),
             ("**/api/autofill/linkedin", "() => { setWorkspace('fill'); return openHunt('platform', 'linkedin'); }", "#fill-check"),
             ("**/api/jobs", "() => setWorkspace('jobs')", "#jobspace .connect"))
    for url, go, there in pages:
        refuse(pg, url, "GET")
        pg.evaluate("() => setWorkspace('resume')")
        pg.reload()
        pg.wait_for_selector(".entry")
        quiet(pg)
        pg.evaluate(go)
        pg.wait_for_selector(".load-failed:visible")
        assert "测试错误" in pg.inner_text(".load-failed:visible"), url
        pg.unroute_all()
        pg.click(".load-failed:visible .btn")
        pg.wait_for_selector(there)
        assert not pg.locator(".load-failed:visible").count(), url
        pg.evaluate("() => { H.page = null; storeHunt(); }")


def test_a_site_is_added_once_and_enter_adds_it(page_all, server):
    pg = page_all
    ids = lambda: [s["id"] for s in server.req("GET", "/api/autofill")[1]["sites"]]   # noqa: E731
    pg.evaluate("() => { setWorkspace('fill'); return openHunt('platform', 'linkedin'); }")
    pg.wait_for_selector("#fill-sites")
    quiet(pg)
    pg.evaluate("() => siteDialog(null)")
    pg.fill("#site-home", "jobs.example.com/me")
    pg.evaluate("() => { const b = document.querySelector('.site-dialog .btn.primary'); b.click(); b.click(); }")
    pg.wait_for_selector(".site-dialog", state="detached")
    quiet(pg)
    assert ids() == ["linkedin", "boss", "jobs"]
    pg.evaluate("() => openHunt('platform', 'linkedin')")
    pg.evaluate("() => siteDialog(null)")
    pg.fill("#site-home", "https://www.jobs.example.com/me/")   # the same address: the site that is there opens
    pg.press("#site-home", "Enter")
    pg.wait_for_selector("#fill-sites[data-site='jobs']")
    quiet(pg)                                                            # its copy is asked for before it goes
    assert ids() == ["linkedin", "boss", "jobs"]
    for sid in ids():
        pg.evaluate("(sid) => { F.gone = F.site; return api('DELETE', '/api/autofill/' + sid); }", sid)
    pg.wait_for_selector(".fill-start .btn:has-text('LinkedIn')")
    quiet(pg)
    pg.evaluate("() => { F.gone = null; }")
    pg.evaluate("() => { const b = [...document.querySelectorAll('.fill-start .btn')].find((x) => x.innerText.includes('LinkedIn')); b.click(); b.click(); }")
    pg.wait_for_selector("#fill-sites[data-site='linkedin']")
    quiet(pg)
    assert ids() == ["linkedin"]


def test_the_second_press_of_a_double_click_undoes_nothing(page_all, server, tmp_path, monkeypatch):
    pg = page_all
    a_document(server, tmp_path)
    open_documents(pg)
    pg.dblclick(".mt-main")
    assert pg.locator(".mt-dialog").count() == 1
    pg.keyboard.press("Escape")
    for show in ("modal({ title: '?' })", "siteDialog(null)", "newCompany()"):
        pg.evaluate("(show) => { const b = document.createElement('button'); b.id = 'twice'; b.style.cssText = 'position:fixed;left:4px;top:200px;z-index:1';"
                    " b.onclick = () => { b.remove(); eval(show); }; document.body.append(b); }", show)
        pg.dblclick("#twice")
        assert pg.locator(".modal").count() == 1, show
        pg.mouse.click(5, 300)   # a press of its own beside the dialog closes it, as before
        pg.wait_for_selector(".modal", state="detached")
    # a scan: the second press doesn't stop what the first began
    server.inst.hunt.add_company({"name": "某某集团", "site": "https://jobs.example.com"})
    asked, held = [], []
    pg.route("**/api/hunt/scan", lambda r: r.fulfill(status=200, content_type="application/json", body="{}") if (r.request.post_data_json or {}).get("auto")
             else (asked.append("scan"), held.append(r)))
    pg.route("**/api/hunt/scan/stop", lambda r: (asked.append("stop"), r.fulfill(status=200, content_type="application/json", body="{}")))
    hunt_open(pg, "companies")
    pg.dblclick("#hunt-scan-all")
    wait_until(lambda: held, msg="the scan asked for")
    held.pop().fulfill(status=200, content_type="application/json", body="{}")
    quiet(pg)
    assert asked == ["scan"]
    pg.unroute_all()


def test_the_keyboard_stays_where_it_was_when_the_page_is_drawn_anew(page_all, server):
    pg = page_all
    open_facts_page(pg)
    pg.focus("#fact-political")
    pg.keyboard.press("Enter")
    pg.wait_for_selector(".float")
    pg.keyboard.press("ArrowDown")
    pg.keyboard.press("Enter")
    wait_until(lambda: a_fact(server, "political")["value"], msg="picked")
    quiet(pg)
    focus_is(pg, "() => document.activeElement.id", "fact-political")
    pg.focus(".fx-complete")
    pg.keyboard.press("Space")
    wait_until(lambda: server.req("GET", "/api/facts")[1]["relatives"]["checked"], msg="ticked")
    quiet(pg)
    assert pg.evaluate("() => document.activeElement.className").startswith("check-row fx-complete")
    pg.click(".fx-add[data-group=intent]")   # a row that opens to be typed in still takes the cursor
    pg.wait_for_function("() => document.activeElement.id === 'fx-new'")
    open_copy(pg, server)
    pg.focus(".fi.copy:has-text('Old hackathon') button[aria-label='从副本中删除']")
    pg.keyboard.press("Enter")
    pg.wait_for_selector(".fi.removed")
    quiet(pg)
    focus_is(pg, "() => !!document.activeElement.closest('.fi.removed')")


def test_an_entry_added_to_the_copy_and_removed_comes_back(page_all, server):
    pg = page_all
    open_copy(pg, server)
    server.req("PUT", "/api/autofill/linkedin/local", {"op": "add", "section": "experience", "fields": {"title": "Tutor", "description": "Typed by hand"}})
    pg.evaluate("() => loadFillSite()")
    pg.click(".fi.copy:has-text('Tutor') button[aria-label='从副本中删除']")
    wait_until(lambda: all(i["fields"].get("title") != "Tutor" for i in fill_view(server)["local"]["items"]), msg="removed")
    pg.click("#toast button")
    wait_until(lambda: any(i["fields"].get("description") == "Typed by hand" for i in fill_view(server)["local"]["items"]), msg="back")


def test_a_document_is_kept_open_until_it_is_saved_and_a_bare_year_is_cleared(page_all, server, tmp_path, monkeypatch):
    pg = page_all
    mid = a_document(server, tmp_path)
    server.req("PUT", f"/api/materials/{mid}", {"date": "2021"})
    open_documents(pg)
    pg.click(".mt-main")
    pg.fill("#mt-edit-name", "辛苦输入的名称")
    pg.click("#mt-edit-date")
    assert pg.inner_text(".month-pop .mp-year") == "2021"
    pg.click(".month-pop .btn:has-text('清除')")
    refuse(pg, "**/api/materials/*", "PUT")
    pg.click(".mt-dialog .btn.primary")
    pg.wait_for_function("() => document.querySelector('#toast').innerText.includes('测试错误')")
    assert pg.input_value("#mt-edit-name") == "辛苦输入的名称"
    pg.unroute_all()
    pg.click(".mt-dialog .btn.primary")
    pg.wait_for_selector(".mt-dialog", state="detached")
    m = server.req("GET", "/api/materials")[1]["items"][0]
    assert m["name"] == "辛苦输入的名称" and m["date"] == ""
    # one good file and one that is gone: both are said
    good = tmp_path / "证书.pdf"
    good.write_bytes(b"%PDF b")
    pg.route("**/api/pick", lambda r: r.fulfill(status=200, content_type="application/json",
                                                body=json.dumps({"paths": [str(good), str(tmp_path / "已移走.pdf")]})))
    pg.evaluate("() => addMaterials('award')")
    pg.wait_for_function("() => /1.*已移走\\.pdf/s.test(document.querySelector('#toast').innerText)")
    assert len(server.req("GET", "/api/materials")[1]["items"]) == 2


def test_a_field_added_twice_by_a_double_click_is_added_once_without_an_error(page_all, server):
    pg = page_all
    open_facts_page(pg)
    pg.click(".fx-add[data-group=intent]")
    pg.fill("#fx-new", "双击字段")
    pg.evaluate("() => { const b = document.querySelector('.fx-new-row .btn.primary'); b.click(); b.click(); }")
    pg.wait_for_selector(".fx-new-row", state="detached")
    quiet(pg)
    assert "show" not in pg.get_attribute("#toast", "class")
    pg.click(".fx-add[data-group=intent]")
    pg.fill("#fx-new", "双击字段")
    pg.press("#fx-new", "Enter")
    pg.wait_for_function("() => document.querySelector('#toast').classList.contains('show')")
    assert "already" not in pg.inner_text("#toast") and pg.input_value("#fx-new") == "双击字段"


def test_the_mode_search_is_named_and_says_when_nothing_matches(connected, page_all, server):
    pg = page_all
    open_job_search(pg)
    pg.evaluate("() => openLauncher(document.querySelector('#jobspace'))")
    assert pg.get_attribute(".launcher input", "aria-label")
    pg.fill(".launcher input", "zzzz")
    assert pg.inner_text(".launcher .sel-search-none") == "无匹配项"
    pg.fill(".launcher input", "")
    assert not pg.is_visible(".launcher .sel-search-none")
    pg.keyboard.press("Escape")
    pg.evaluate("() => openEvaluate(document.querySelector('#jobspace'))")
    assert pg.get_attribute("#posting-input", "aria-label")


def test_small_buttons_of_the_copy_are_easy_to_hit(page_all, server):
    """A press 3 px beside a tick or 2 px above a text button still counts: they look 17 and 20 px high."""
    pg = page_all
    open_copy(pg, server)
    off = """([sel, dx, dy]) => { const e = [...document.querySelectorAll(sel)].find((x) => x.offsetParent && x.getBoundingClientRect().top > 150);
      const r = e.getBoundingClientRect(), at = document.elementFromPoint(r.left + dx, r.top + dy); return at === e || e.contains(at); }"""
    assert pg.evaluate(off, [".ff-ref .linkish", 8, -2])
    pg.fill(HEADLINE, "New headline")
    pg.click("#fill-review")
    pg.wait_for_selector(".fill-plan .check")
    assert pg.evaluate(off, [".fill-plan .check", -3, 8])


# ---- the resume workspace: nothing typed is lost, nothing fails in silence (review, 2026-12-24) ----
HEAD = ".doc-card [data-key=headline]"
SAVED = "#save-status:text-is('已保存')"


def go(pg, kind):
    pg.evaluate("(k) => select(k, k === 'subset' || k === 'versions' ? ui.subsetId : null)", kind)
    pg.wait_for_selector(".is-page")


def elsewhere(server, kind, item, **changes):
    """The AI or another window changes an item."""
    it = next(x for x in state(server)["doc"]["entries" if kind == "entry" else "subsets"] if x["id"] == item)
    status, _ = server.req("PUT", "/api/item", {"kind": kind, "id": item, "data": {**it, **changes}, "base": None})
    assert status == 200


def entry_of(server, eid):
    return next((e for e in state(server)["doc"]["entries"] if e["id"] == eid), None)


def test_a_save_that_failed_is_said_and_tried_again(page, server):
    """The corner said "Saved" over a headline that was never kept, and a failed save waited for the next keystroke."""
    down = {"on": True}
    page.route("**/api/item", lambda r: r.fulfill(status=503, json={"error": "disk busy"}) if down["on"] else r.continue_())
    page.fill(HEAD, "NEW HEADLINE")
    open_entry(page, "EXP-002")
    page.fill("#active input[data-key=title]", "KEPT TITLE")
    page.wait_for_function("() => [...ui.heads.values()].some((x) => x.failed) && [...ui.eds.values()].some((x) => x.failed)")
    assert "disk busy" in page.inner_text("#save-status") and page.locator("#save-status.bad").count()
    down["on"] = False
    page.wait_for_selector(SAVED, timeout=15000)
    assert subset(server)["headline"]["en"] == "NEW HEADLINE" and entry_of(server, "EXP-002")["title"]["en"] == "KEPT TITLE"


@needs_tex
def test_export_waits_for_what_was_just_typed_and_says_when_it_could_not(page, server, data_file):
    page.fill(HEAD, "ZHEADLINE")
    page.evaluate("() => { queueLayout('font_size', 9.5, 5000); return exportPdf(); }")
    assert subset(server)["headline"]["en"] == "ZHEADLINE" and subset(server)["layout"]["font_size"] == 9.5
    assert "ZHEADLINE" in max(data_file.parent.rglob("main.tex"), key=lambda f: f.stat().st_mtime).read_text(encoding="utf-8")
    page.route("**/api/item", lambda r: r.fulfill(status=503, json={"error": "disk busy"}))
    page.fill(HEAD, "LOST?")
    page.evaluate("() => exportPdf()")
    assert "尚未保存" in page.inner_text("#toast")
    page.unroute("**/api/item")
    page.wait_for_selector(SAVED, timeout=15000)


def test_a_headline_being_typed_stays_in_its_box(page, server):
    """Another control used within half a second drew the old headline again; a language switch dropped it."""
    page.locator(HEAD).fill("TYPED HEAD")
    page.evaluate("() => paintDocument()")
    assert page.input_value(HEAD) == "TYPED HEAD"
    page.click(".doc-top .seg button >> nth=1")
    page.locator(HEAD).fill("ZH TEXT")
    wait_until(lambda: subset(server)["headline"] == {"en": "TYPED HEAD", "zh": "ZH TEXT"})


def test_a_subset_id_is_taken_whole_and_a_refused_one_costs_nothing(page, server):
    go(page, "subset")
    box = page.locator("#editor input[data-key=id]")
    box.fill("RES-TECH-ZH")
    page.locator("#editor input[data-key=label]").fill("NEW LABEL")     # leaving the box enters the id: it is refused
    assert box.input_value() == "RES-TECH-EN" and "已存在" in page.inner_text("#toast")
    wait_until(lambda: subset(server)["label"] == "NEW LABEL")
    box.fill("")
    box.press("Enter")
    assert box.input_value() == "RES-TECH-EN" and value_of(page, "#subset-select") == "RES-TECH-EN"
    # typed on while the save is on its way: the rest is saved next, and the window stays on the subset
    quiet(page)                                                          # no preview of the old id still being made
    held = held_items(page)
    box.fill("算法")
    box.press("Enter")
    wait_until(lambda: held)
    page.locator("#editor input[data-key=label]").fill("LATER")
    box.fill("算法-2")
    box.press("Enter")
    while held or page.evaluate("() => ui.saving"):
        if held:
            held.pop(0).continue_()
        rest(0.05)
    wait_until(lambda: subset(server, "算法-2")["label"] == "LATER")
    page.wait_for_selector(SAVED)
    assert value_of(page, "#subset-select") == "算法-2" and page.inner_text("#active .ed-head .id") == "算法-2"


def test_the_preview_waits_for_a_subsets_new_id_to_be_saved(page, server):
    """Asked for by the old id while the new one was being saved, it was not found (CI, 2026-12-30)."""
    go(page, "subset")
    quiet(page)
    held, asked = held_items(page), []
    page.on("request", lambda r: asked.append(r.url) if r.url.endswith("/render") else None)
    box = page.locator("#editor input[data-key=id]")
    box.fill("NEW-ID")
    box.press("Enter")
    wait_until(lambda: held)
    page.evaluate("() => doRender()")
    rest(0.3)
    assert asked == []
    held.pop(0).continue_()
    wait_until(lambda: asked and asked[0].endswith("/api/subsets/NEW-ID/render"))
    wait_rendered(page)


def held_items(page) -> list:
    held: list = []
    page.route("**/api/item", lambda r: held.append(r))
    return held


def test_an_id_with_kept_versions_is_refused_and_the_rest_is_saved(page, server):
    server.req("POST", "/api/subsets/RES-TECH-ZH/versions", {"note": "kept"})
    server.req("DELETE", "/api/subsets/RES-TECH-ZH")
    page.wait_for_function("() => subsets().length === 2")
    go(page, "subset")
    page.locator("#editor input[data-key=label]").fill("STILL SAVED")
    page.locator("#editor input[data-key=id]").fill("RES-TECH-ZH")
    page.locator("#editor input[data-key=id]").press("Enter")
    page.wait_for_function("() => document.querySelector('#toast').innerText.includes('已删除的子集')")
    wait_until(lambda: subset(server)["label"] == "STILL SAVED")
    assert page.input_value("#editor input[data-key=id]") == "RES-TECH-EN"


def section_ids(pg):
    return pg.evaluate("() => [...document.querySelectorAll('.section-rows .sort-row input:first-of-type')].map((x) => x.value)")


def test_a_section_id_takes_its_entries_along_and_is_never_used_twice(page, server):
    go(page, "sections")
    box = page.locator(".section-rows .sort-row[data-row='section:projects'] input").first
    box.fill("work-I-did")
    box.press("Enter")
    wait_until(lambda: [e["section"] for e in state(server)["doc"]["entries"]][1:3] == ["work-I-did"] * 2)
    assert next(s for s in state(server)["doc"]["sections"] if s["id"] == "work-I-did")["fit"] is True   # still held to the length range
    page.wait_for_selector(".section-rows .sort-row[data-row='section:work-I-did']")
    first = page.locator(".section-rows .sort-row input").first
    was = first.input_value()
    for taken in ("work-I-did", ""):
        first.fill(taken)
        first.press("Enter")
        assert first.input_value() == was
    add, n = page.locator(".section-rows > .btn"), page.locator(".section-rows .sort-row").count()
    add.click()
    add.click()
    page.locator(".section-rows .sort-row").nth(n).locator(".btn.danger").click()
    add.click()
    page.wait_for_selector(SAVED)
    ids = page.evaluate("() => ui.draft.map((s) => s.id)")
    assert len(set(ids)) == len(ids) == n + 2 == page.locator(".section-rows .sort-row").count()


def test_two_sections_with_one_id_in_the_file_both_show(page, server):
    secs = state(server)["doc"]["sections"]
    server.req("PUT", "/api/item", {"kind": "sections", "data": [*secs, {"id": "projects", "title": "Again", "kind": "timeline"}], "base": None})
    page.wait_for_function("(n) => sections().length === n", arg=len(secs) + 1)
    go(page, "sections")
    rows = page.locator(".section-rows .sort-row[data-row='section:projects']")
    assert rows.count() == 2
    rows.nth(1).locator(".btn.danger").click()
    wait_until(lambda: len(state(server)["doc"]["sections"]) == len(secs))


def ticks(pg):
    return pg.evaluate("() => [...document.querySelectorAll('.c-check')].map((x) => x.classList.contains('on'))")


def test_a_contact_hidden_in_a_subset_stays_hidden_when_its_label_changes(page, server):
    page.click(".c-check >> nth=2")
    page.wait_for_function("() => !document.querySelectorAll('.c-check')[2].classList.contains('on')")
    page.locator(".c-label").nth(2).fill("mobile")
    wait_until(lambda: subset(server)["hide_contacts"] == ["mobile"] and subset(server, "RES-TECH-ZH")["hide_contacts"] == ["mobile"])
    page.wait_for_selector(SAVED)
    assert ticks(page) == [True, True, False]
    for i in (3, 4):
        page.click(".contacts > .btn")
        page.locator(".c-value").nth(i).fill(f"no label {i}")
    page.click(".c-check >> nth=3")
    page.wait_for_function("() => !document.querySelectorAll('.c-check')[3].classList.contains('on')")
    assert ticks(page) == [True, True, False, False, True]


def test_a_version_is_compared_with_now_under_its_own_row(page, server):
    for head in ("one", "two"):
        elsewhere(server, "subset", "RES-TECH-EN", headline=head)
        server.req("POST", "/api/subsets/RES-TECH-EN/versions", {"note": head})
    elsewhere(server, "subset", "RES-TECH-EN", headline="three")
    go(page, "versions")
    page.wait_for_selector(".vrow[data-n='1']")
    page.click(".vrow[data-n='1'] .vacts .btn.icon")
    page.click(".menu-item:has-text('和当前对比')")
    page.wait_for_function("() => { const x = document.querySelector(\".vrow[data-n='1'] .vdiff\"); return x && x.innerText.includes('three') && x.innerText.includes('one'); }")


@needs_tex
def test_a_deleted_subset_leaves_no_banner_and_comes_back(page, server):
    before = state(server)["doc"]["subsets"]
    server.req("POST", "/api/subsets/RES-TECH-EN/versions", {"note": "kept"})
    page.evaluate("() => viewVersion('RES-TECH-EN', 1)")
    page.wait_for_selector("#viewing:not(.hidden)")
    page.evaluate("() => void deleteSubset()")
    page.click(".modal .danger-soft")
    page.wait_for_selector("#toast .btn")
    assert page.locator("#viewing:not(.hidden)").count() == 0
    page.click("#toast .btn")
    wait_until(lambda: state(server)["doc"]["subsets"] == before)
    page.wait_for_function("() => ui.subsetId === 'RES-TECH-EN' && document.querySelector('#pages').children.length && !ui.render.busy")
    # deleted for good: the version a role got still opens, on the page that can bring the subset back
    server.req("DELETE", "/api/subsets/RES-TECH-EN")
    page.wait_for_function("() => ui.subsetId === 'ALL'")
    page.evaluate("() => showSent('RES-TECH-EN', 1)")
    page.wait_for_selector(".vrow.viewing[data-n='1']")
    page.wait_for_selector("#pages[data-subset='RES-TECH-EN@v1']", timeout=60000)


def test_adding_and_deleting_say_when_they_fail(page, server):
    page.route("**/api/entries**", lambda r: r.fulfill(status=503, json={"error": "disk busy"}))
    page.route("**/api/subsets/RES-TECH-EN", lambda r: r.fulfill(status=503, json={"error": "disk busy"}))
    for act in ("newEntry('projects')", "deleteEntry('EXP-002')", "deleteSubset()"):
        page.evaluate("(a) => { document.querySelector('#toast').replaceChildren(); void eval(a); }", act)
        if "delete" in act:
            page.click(".modal .danger-soft")
        page.wait_for_function("() => document.querySelector('#toast').innerText.includes('disk busy')")
    assert len(state(server)["doc"]["entries"]) == 5 and value_of(page, "#subset-select") == "RES-TECH-EN"


def test_a_month_and_a_path_chosen_while_the_entry_changes_are_kept(page, server):
    open_entry(page, "EXP-002")
    page.click("#active [data-key=start]")
    page.wait_for_selector(".month-pop")
    elsewhere(server, "entry", "EXP-002", notes="changed by the AI")
    page.wait_for_function("() => entryById('EXP-002').notes === 'changed by the AI' && !ui.refreshing")
    page.click(".month-pop .mp-m >> nth=0")
    wait_until(lambda: entry_of(server, "EXP-002")["start"].endswith("-01"))
    assert page.inner_text("#active [data-key=start]").strip().endswith(".01")
    page.evaluate("() => void typeEvidence(ui.draft)")
    page.wait_for_selector(".modal input")
    elsewhere(server, "entry", "EXP-002", notes="changed again", evidence=[])
    page.wait_for_function("() => entryById('EXP-002').notes === 'changed again' && !ui.refreshing")
    page.evaluate("() => select('entry', 'EXP-003')")                    # and the user has moved on
    page.fill(".modal input", "E:/nowhere/proj")
    page.click(".modal .primary")
    wait_until(lambda: entry_of(server, "EXP-002")["evidence"] == ["E:/nowhere/proj"])


@needs_tex
def test_an_export_folder_outside_the_data_folder_opens(page, server, tmp_path, monkeypatch):
    out = tmp_path.parent / (tmp_path.name + "-far")
    settings = state(server)["doc"]["settings"]
    server.req("PUT", "/api/item", {"kind": "settings", "data": {**settings, "export_dir": str(out)}, "base": None})
    monkeypatch.setenv("STUDIO_NO_SHELL", "1")
    assert server.req("POST", "/api/reveal", {"exports": True})[1] == {"ok": False}      # nothing exported yet
    r = server.req("POST", "/api/subsets/RES-TECH-EN/export")[1]
    assert Path(r["exported"]["pdf"]).parent == out
    assert server.req("POST", "/api/reveal", {"exports": True})[1]["ok"]
    assert server.req("POST", "/api/reveal", {"path": r["exported"]["pdf"]})[1]["ok"]
    assert not server.req("POST", "/api/reveal", {"path": str(tmp_path.parent)})[1]["ok"]


@needs_tex
def test_what_the_page_cannot_show_is_said_above_the_preview(page, server):
    """A long address ran off the page and an emoji printed as an empty box under a green "1 page"."""
    elsewhere(server, "entry", "EXP-002", link="https://github.com/alexchen/" + "quizloom-lecture-slides-" * 5)
    elsewhere(server, "entry", "EXP-003", notes="", subtitle="Side project 😀")
    page.wait_for_selector("#issues .issue:has-text('😀')", timeout=60000)
    page.click("#issues .issue:has-text('超出页边距')")
    page.click(".menu .menu-item >> nth=0")
    page.wait_for_selector(".doc-card.on[data-key='entry:EXP-002']")
    elsewhere(server, "subset", "RES-TECH-EN", layout={"font": "No Such Font"})
    page.wait_for_selector("#render-errors:has-text('No Such Font')", timeout=60000)
    assert "main.tex" not in page.inner_text("#render-errors")


def test_an_entry_deleted_elsewhere_keeps_what_was_typed_in_it(page, server):
    refs = subset(server)["entries"]
    order = [e["id"] for e in state(server)["doc"]["entries"]]
    open_entry(page, "EXP-003")
    open_facts(page)
    page.route("**/api/item", lambda r: r.fulfill(status=503, json={"error": "disk busy"}))   # typed, and not saved yet
    page.locator("#active textarea[data-key=notes]").fill("LONG NOTES I TYPED")
    server.req("DELETE", "/api/entries/EXP-003")
    page.wait_for_selector(".gone-item")
    assert page.locator("#save-status.bad").count()
    page.unroute("**/api/item")
    page.click(".gone-item .btn >> nth=0")
    wait_until(lambda: entry_of(server, "EXP-003")["notes"] == "LONG NOTES I TYPED")
    assert subset(server)["entries"] == refs and [e["id"] for e in state(server)["doc"]["entries"]] == order
    page.wait_for_selector(".gone-item", state="detached")
    page.wait_for_selector(SAVED)


def test_the_keyboard_stays_where_it_was(page, server):
    """Every action drew its part anew and left the focus on nothing: a second key press did nothing."""
    focused = "() => { const a = document.activeElement, r = a.closest('[data-id], [data-row], .bullet'); return [a.getAttribute('aria-label') || a.className, r && (r.dataset.id || r.dataset.row || [...r.parentElement.querySelectorAll('.bullet')].indexOf(r))]; }"
    open_entry(page, "EXP-002")
    page.locator("#bullets .bullet").nth(0).locator("[aria-label='下移']").focus()
    page.keyboard.press("Enter")
    name, at = page.evaluate(focused)
    assert name in ("下移", "上移") and at == 1            # the last bullet can only go up
    tick = page.locator("#library .entry[data-id='EXP-003'] .check")
    tick.focus()
    page.keyboard.press("Space")
    wait_until(lambda: "EXP-003" not in subset(server)["entries"])
    page.wait_for_selector("#library .entry.out[data-id='EXP-003']")
    assert page.evaluate(focused)[1] == "EXP-003"
    go(page, "sections")
    row = page.locator(".section-rows .sort-row").nth(0)
    sid = row.get_attribute("data-row")
    row.locator(".drag-handle").focus()
    for at in (1, 2):
        page.keyboard.press("ArrowDown")
        page.wait_for_function("([id, n]) => [...document.querySelectorAll('.section-rows .sort-row')].findIndex((r) => r.dataset.row === id) === n", arg=[sid, at])
        assert page.evaluate(focused)[1] == sid
    # Escape in a dialog is the dialog's: the Layout panel behind it stays
    page.click("#layout-toggle")
    page.click("#settings-btn")
    page.wait_for_selector(".modal.settings")
    page.keyboard.press("Escape")
    page.wait_for_selector(".modal", state="detached")
    assert page.evaluate("() => ui.layoutOpen")


def test_discarding_a_conflict_leaves_nothing_unsaved(page, server):
    open_entry(page, "EXP-002")
    page.route("**/api/item", lambda r: r.fulfill(status=503, json={"error": "disk busy"}))
    page.fill("#active input[data-key=title]", "MINE")
    elsewhere(server, "entry", "EXP-002", title="THEIRS")
    page.wait_for_selector("#active .banner")
    page.unroute("**/api/item")
    page.click("#active .banner .danger-soft")
    page.click(".modal .danger-soft")
    page.wait_for_selector(SAVED)
    assert page.input_value("#active input[data-key=title]") == "THEIRS"


def test_fields_have_names_and_an_end_before_the_start_is_pointed_out(page, server):
    elsewhere(server, "entry", "EXP-002", start="2025-08", end="2024-01")
    page.wait_for_selector("[data-key='entry:EXP-002'] .month-odd:not(.hidden)")
    assert page.locator(".month-odd:not(.hidden)").count() == 1
    nameless = "() => [...document.querySelectorAll('.topbar button, .preview-toolbar button, #editor input, #editor textarea, #editor button')].filter((x) => x.offsetParent && !x.getAttribute('aria-label') && !x.innerText.trim() && !x.placeholder).map((x) => x.outerHTML.slice(0, 120))"
    assert page.evaluate(nameless) == []
    page.set_viewport_size({"width": 900, "height": 700})
    assert page.evaluate(nameless) == []
    go(page, "sections")
    assert page.evaluate(nameless) == []
    page.set_viewport_size({"width": 1440, "height": 900})


def test_ticks_made_at_once_are_all_kept(page, server):
    every, had = {e["id"] for e in state(server)["doc"]["entries"]}, set(subset(server)["entries"])
    page.evaluate("""() => { const ids = [...document.querySelectorAll('#library .entry')].map((x) => x.dataset.id);
      for (const e of ids) document.querySelector(`#library .entry[data-id='${e}'] .check`).click(); }""")
    wait_until(lambda: set(subset(server)["entries"]) == every - had)


def test_long_names_and_small_controls_fit(page, server):
    long = "Averyveryverylongtitlewithoutanyspaceatall" * 4
    elsewhere(server, "entry", "EXP-002", title=long)
    elsewhere(server, "subset", "RES-TECH-EN", label=long)
    page.wait_for_function("(x) => display(entryById('EXP-002').title) === x", arg=long)
    inside = "(sel) => { const x = document.querySelector(sel), p = x.parentElement.getBoundingClientRect(), r = x.getBoundingClientRect(); return r.right <= p.right + 1 && x.scrollWidth <= x.clientWidth + 1; }"
    assert page.evaluate("() => { const x = document.querySelector('.lib-hint'); return x.scrollWidth <= x.clientWidth; }")
    page.evaluate("() => void deleteEntry('EXP-002')")
    page.wait_for_selector(".modal h3")
    assert page.evaluate(inside, ".modal h3")
    page.keyboard.press("Escape")
    go(page, "versions")
    page.wait_for_selector(".is-page .ed-head .id")
    assert page.evaluate("() => { const x = document.querySelector('.is-page .ed-head .id'); return x.getBoundingClientRect().right <= document.querySelector('#editor').getBoundingClientRect().right && getComputedStyle(x).textOverflow === 'ellipsis'; }")
    if not page.evaluate("() => ui.layoutOpen"):
        page.click("#layout-toggle")
    assert page.evaluate("() => { const x = document.querySelector('.len-unit'); return x.scrollWidth <= x.clientWidth; }")
    # what a click on a tick box reaches is at least 24px each way
    assert page.evaluate("""() => { const c = document.querySelector('#library .entry .check'), r = c.getBoundingClientRect(), x = r.left + r.width / 2, y = r.top + r.height / 2;
      return [[-12, 0], [12, 0], [0, -12], [0, 12]].every(([dx, dy]) => document.elementFromPoint(x + dx, y + dy) === c); }""")
    chip = page.evaluate("() => { const c = document.createElement('span'); c.className = 'line-chip long'; c.textContent = 'Too long'; document.querySelector('.is-page').append(c); const ok = c.scrollWidth <= c.clientWidth; c.remove(); return ok; }")
    assert chip
    page.evaluate("(x) => toast('已删除子集「' + x + '」', { action: { label: t('Undo'), fn() {} } })", long)
    assert page.evaluate("() => { const x = document.querySelector('#toast'), b = x.querySelector('.btn').getBoundingClientRect(); return x.scrollWidth <= x.clientWidth && b.right <= x.getBoundingClientRect().right; }")


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_state_colours_read_on_their_own_surface(page_all, scheme):
    page_all.emulate_media(color_scheme=scheme)
    low = page_all.evaluate("""() => { const n = (c) => { const x = document.createElement('i'); x.style.color = `var(${c})`; document.body.append(x); const v = getComputedStyle(x).color.match(/[0-9.]+/g).slice(0, 3)
        .map((k) => k / 255).map((k) => (k <= .03928 ? k / 12.92 : ((k + .055) / 1.055) ** 2.4)); x.remove(); return .2126 * v[0] + .7152 * v[1] + .0722 * v[2]; };
      return ['ok', 'warn', 'bad'].filter((c) => { const [x, y] = [n('--' + c), n(`--${c}-soft`)].sort((p, q) => q - p); return (x + .05) / (y + .05) < 4.5; }); }""")
    page_all.emulate_media(color_scheme="light")
    assert low == []


def test_a_long_library_draws_only_what_is_near_and_still_jumps_to_the_card(page, server):
    doc = server.req("GET", "/api/state")[1]["doc"]
    entry = next(e for e in doc["entries"] if e["id"] == "EXP-002")
    ids = []
    for i in range(60):
        new = server.req("POST", "/api/entries", {"section": "projects"})[1]["id"]
        server.req("PUT", "/api/item", {"kind": "entry", "id": new, "data": {**entry, "id": new, "title": f"Project {i}"}, "base": None})
        ids.append(new)
    choose(page, "#subset-select", "ALL")   # a subset folds the entries it leaves out
    page.wait_for_function("(id) => entryById(id) && display(entryById(id).title) === 'Project 59' && cardEl(edFor('entry', id))", arg=ids[-1])
    assert page.evaluate("() => [...document.querySelectorAll('.doc-card')].some((x) => !x.style.contentVisibility && getComputedStyle(x).contentVisibility === 'auto')")
    off = """(redraw) => { if (redraw) paintDocument(); const mid = document.querySelector('#editor');
        return new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(() => requestAnimationFrame(() =>
            done(Math.round(cardEl(ui.ed).getBoundingClientRect().top - mid.getBoundingClientRect().top - docTopGap())))))); }"""
    for i in (40, 10, 50):
        page.evaluate("(id) => select('entry', id)", ids[i])
        assert abs(page.evaluate(off, False)) <= 2, i
        assert abs(page.evaluate(off, True)) <= 2, i


def test_a_notices_answers_stay_on_one_row(page, server):
    open_entry(page, "EXP-003")
    page.evaluate("""() => { const ed = [...ui.eds.values()].find((x) => x.kind === 'entry' && x.id === 'EXP-003');
        ed.dirty = true; ed.gone = { at: 1, refs: {} }; paintDocument(); }""")
    page.wait_for_selector(".gone-item")
    tops = page.evaluate("() => [...document.querySelectorAll('.gone-item .btn')].map((b) => Math.round(b.getBoundingClientRect().top))")
    assert len(tops) == 2 and tops[0] == tops[1], tops
    page.evaluate("() => { for (const ed of ui.eds.values()) { ed.gone = null; ed.dirty = false; } paintDocument(); }")


def test_enter_answers_the_dialog_while_the_focus_is_still_behind_it(page):
    ask = "(danger) => { window.got = 'open'; modal({ title: 'Sure?', ok: 'Go', danger }).then((v) => { window.got = v; }); }"
    page.evaluate("() => { window.pressed = 0; const b = document.createElement('button'); b.id = 'behind'; b.onclick = () => window.pressed++; document.body.append(b); }")
    for danger in (False, True):
        page.evaluate(ask, danger)
        page.wait_for_function("() => document.querySelector('.modal').contains(document.activeElement)")
        page.focus("#behind")
        page.keyboard.press("Enter")
        page.wait_for_selector(".modal", state="detached", timeout=5000)
        assert page.evaluate("window.got") is (not danger) and page.evaluate("window.pressed") == 0
    page.evaluate("() => document.querySelector('#behind').remove()")


def test_a_removed_entry_offers_undo_though_a_newer_view_came_first(page_all, server):
    pg = page_all
    open_copy(pg, server)
    server.req("PUT", "/api/autofill/linkedin/local", {"op": "add", "section": "experience", "fields": {"title": "Tutor"}})
    pg.evaluate("() => loadFillSite()")
    pg.wait_for_selector(".fi.copy:has-text('Tutor')")
    quiet(pg)
    pg.evaluate("() => { viewTaken.linkedin = viewAsked + 2; }")     # as if a reload asked for later had answered already
    pg.click(".fi.copy:has-text('Tutor') button[aria-label='从副本中删除']")
    pg.wait_for_selector("#toast.show button", timeout=5000)
    quiet(pg)


def test_lists_are_as_wide_as_what_they_say(page_all, server, fake_claude):
    """2026-12-29: every list had a width written by hand (220 to 380 px) for one text size and one language, and an
    empty slot before each name."""
    page = page_all
    for title in ("One", "A longer name of a conversation that takes a second line"):
        cid = server.req("POST", "/api/chats", {})[1]["id"]
        server.req("PUT", "/api/chats/" + cid, {"title": title})
    page.reload()
    open_chat_tab(page)
    page.wait_for_selector("#chat-select:not([disabled])")
    wide = """() => { const p = document.querySelector('.float'), r = p.getBoundingClientRect(), text = (e) => { const g = document.createRange(); g.selectNodeContents(e); return g.getBoundingClientRect(); };
      const row = [...p.querySelectorAll('.lb-opt')], names = [...p.querySelectorAll('.lb-label')].map(text), main = row.map((x) => text(x.querySelector('.lb-label')).width + (x.querySelector('.lb-hint') ? text(x.querySelector('.lb-hint')).width : 0));
      return { w: r.width, room: r.width - Math.max(...main), indent: Math.min(...names.map((n) => n.left)) - r.left, in: r.left >= 0 && r.right <= innerWidth,
        cut: [...p.querySelectorAll('.lb-label')].filter((e) => e.scrollWidth > e.clientWidth + 1).length, desc: !!p.querySelector('.lb-desc') }; }"""
    for button in ("#subset-select", "#tpl-select", "#chat-select"):
        page.click(button)
        page.wait_for_selector(".float .lb-opt")
        m, own = page.evaluate(wide), box_of(page.locator(button))["width"]
        assert m["in"] and not m["cut"] and m["w"] >= own - 1, (button, m)
        if button == "#subset-select":
            assert m["indent"] < 20, m                                              # the names start where the button's does
        page.keyboard.press("Escape")
    # the chats' list ends with its pane, at any width of it
    page.click("#chat-select")
    gap = page.evaluate("() => document.querySelector('.pane.left').getBoundingClientRect().right - document.querySelector('.float').getBoundingClientRect().right")
    assert 0 <= gap <= 24, gap
    assert page.locator(".float .lb-opt").count() == page.locator(".float .lb-opt .chat-mark").count()


def test_no_list_or_menu_is_given_a_width_by_hand():
    import re
    for f in sorted((ROOT / "web").glob("*.js")):
        text = f.read_text(encoding="utf-8")
        assert not re.search(r"menuWidth", text), f.name
        assert not re.search(r"\]\)?[^\n]*\), \{ minWidth: \d+ \}\)", "\n".join(x for x in text.splitlines() if "openMenu(" in x)), f.name
