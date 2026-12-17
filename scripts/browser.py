"""Drive Resume Studio's browser from Claude Code (the window must be open).

    python scripts/browser.py open https://www.linkedin.com/in/me/
    python scripts/browser.py snapshot                 # the whole page, with a [ref] on every control
    python scripts/browser.py snapshot --dialog        # only the open dialog
    python scripts/browser.py click 12
    python scripts/browser.py type 13 --text "AI Agent Engineer"
    python scripts/browser.py type 14 --stdin <<'EOF'  # long or multi-line text
    python scripts/browser.py type 16 --fact "政治面貌"   # the user's saved answer (个人信息), typed by Resume Studio
    python scripts/browser.py upload 17 "E:/.../exports/attachments/co-x/张三_简历.pdf"   # a file field
    python scripts/browser.py facts                      # the user's applicant details (申请人信息) and this site's fields
    python scripts/browser.py materials                  # the user's documents (证件照, 成绩单, 证书) and their paths to upload
    python scripts/browser.py fact "大学英语四级成绩" --value "560"     # save the user's answer to a field of theirs
    python scripts/browser.py fact "大学英语专业四级成绩" --new --group education   # a fact about the user in general
    python scripts/browser.py map "婚恋情况" --to marital               # which fact answers one of the site's fields
    python scripts/browser.py map "大学生英语四级是否≥425分" --to cet4 --if ">=425" --yes 是 --no 否
    python scripts/browser.py map "备注" --value "无"                    # an answer for this site only
    python scripts/browser.py select 15 "March"
    python scripts/browser.py press Enter
    python scripts/browser.py screenshot               # prints the PNG's path (open it with Read)
    python scripts/browser.py extract --stdin <<'JS' ... JS  # run a read script on the open page, print its JSON
    python scripts/browser.py route linkedin --stdin <<'JSON' ... JSON   # save the read route and run it once
    python scripts/browser.py sync linkedin             # check for updates now, by the route
    python scripts/browser.py profile linkedin --stdin <<'JSON' ... JSON   # what the site's profile says now
    python scripts/browser.py report linkedin item.i3 done
    python scripts/browser.py recipe linkedin experience.update --stdin <<'JSON' ... JSON   # save a write recipe
    python scripts/browser.py push linkedin item.i3 [--dry]   # make an approved change by its recipe, read it back
    python scripts/browser.py wait-signed-in [linkedin]   # the page asks to sign in: the tab is the user's until they have
    python scripts/browser.py wait                        # the user took over the tab: wait until they hand it back
    python scripts/browser.py requests [--all]            # the calls the page made (find its "who is signed in" call)
    python scripts/browser.py sign-in-check --stdin <<'JSON' ... JSON   # record how to ask the site who is signed in
    python scripts/browser.py sign-in-recipe --stdin <<'JSON' ... JSON  # record how to sign in with the saved password

Every command prints what happened. The browser is a real Chrome or Edge with its own profile, which
the window starts; this script only talks to the window (standard library only, no venv needed).
Options: --data PATH (default: $RESUME_STUDIO_DATA, else the file the window last opened)
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

from _bootstrap import guard_args, read_input, resolve_data, server_state


def server_url(data: Path) -> str:
    state = server_state(data)
    try:
        return json.loads(state.read_text(encoding="utf-8"))["url"]
    except (OSError, ValueError, KeyError):
        sys.exit(f"Resume Studio isn't open for {data} (no {state}). Open the window first.")


def call(url: str, method: str, path: str, payload: dict | None = None) -> dict:
    data = json.dumps(payload or {}, ensure_ascii=False).encode("utf-8") if method != "GET" else None
    headers = {"Content-Type": "application/json"}
    if os.environ.get("RESUME_STUDIO_CHAT"):   # the chat running this: it works in a browser tab of its own
        headers["X-Resume-Studio-Chat"] = os.environ["RESUME_STUDIO_CHAT"]
    req = urllib.request.Request(url.rstrip("/") + path, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=180) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            msg = json.loads(e.read().decode("utf-8")).get("error")
        except ValueError:
            msg = str(e)
        sys.exit(f"error: {msg}")
    except OSError as e:
        # a window that answers a quick question is open, only this command took too long: say that, never
        # "is the window open?" (2026-11-04: the AI read that as "Resume Studio is broken" and gave up)
        try:
            with urllib.request.urlopen(url.rstrip("/") + "/api/browser", timeout=5):
                pass
        except OSError:
            sys.exit(f"error: can't reach Resume Studio at {url} ({e}). Is the window open?")
        sys.exit(f"error: Resume Studio is open, but this command got no answer within 3 minutes ({e}). That is the "
                 "page or the browser being slow, not the site being unreadable: run it again, take a screenshot, "
                 "or open the page anew. Don't call the site unreadable until a screenshot shows it blank.")


def read_text(args: argparse.Namespace) -> str:
    if getattr(args, "stdin", False) or getattr(args, "file", None):
        return read_input(args).rstrip("\n")
    if getattr(args, "text", None) is not None:
        return args.text
    sys.exit("error: give the text with --text, --stdin or --file")


def show(r: dict) -> None:
    if "lines" in r:
        print(f"{r.get('title', '')} — {r.get('url', '')}")
        print("\n".join(r["lines"]))
        if r.get("truncated"):
            print("(cut off here: use `snapshot --in <ref>` for one part, or `text`)")
        if r.get("note"):
            print("note: " + r["note"])
        return
    if "text" in r and len(r) <= 3 and "url" not in r:
        print(r["text"])
        return
    if "tabs" in r:
        for tab in r["tabs"]:
            print(f"{'*' if tab['current'] else ' '} {tab['index']}: {tab['title']} — {tab['url']}")
        return
    parts = [f"ok: {r.get('title', '')} — {r.get('url', '')}"]
    if r.get("target"):
        parts.append("target: " + r["target"])
    if "value" in r:
        parts.append("the field now holds: " + json.dumps(r["value"], ensure_ascii=False))
    if r.get("path"):
        parts.append("saved: " + r["path"])
    if r.get("text"):
        parts.append(r["text"])
    if r.get("note"):
        parts.append("note: " + r["note"])
    print("\n".join(parts))


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--data")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("open"); p.add_argument("url"); p.add_argument("--new-tab", action="store_true")
    p = sub.add_parser("snapshot"); p.add_argument("--dialog", action="store_true"); p.add_argument("--in", dest="within"); p.add_argument("--max", type=int)
    sub.add_parser("text")
    p = sub.add_parser("click"); p.add_argument("ref")
    p = sub.add_parser("hover", help="put the mouse over an element (menus and buttons that show on hover)"); p.add_argument("ref")
    p = sub.add_parser("type"); p.add_argument("ref"); p.add_argument("--text"); p.add_argument("--stdin", action="store_true")
    p.add_argument("--file"); p.add_argument("--append", action="store_true", help="keep what the field holds and add to it")
    p.add_argument("--fact", help="type the user's saved answer to this applicant-details field (个人信息) instead of text")
    p.add_argument("--stay", action="store_true",
                   help="keep the focus in the field (to pick from its suggestions next); by default typing leaves the "
                        "field, as a person does, since many sites save a field's text only once it is left")
    p = sub.add_parser("select"); p.add_argument("ref"); p.add_argument("option")
    p = sub.add_parser("press"); p.add_argument("key")
    p = sub.add_parser("scroll"); p.add_argument("ref", nargs="?"); p.add_argument("--down", type=int, default=600)
    p = sub.add_parser("upload"); p.add_argument("ref"); p.add_argument("files", nargs="+")
    p = sub.add_parser("screenshot"); p.add_argument("--full", action="store_true")
    sub.add_parser("tabs")
    p = sub.add_parser("tab"); p.add_argument("index", type=int)
    sub.add_parser("back")
    sub.add_parser("front")
    p = sub.add_parser("extract", help="run a read script on the open page"); p.add_argument("--stdin", action="store_true"); p.add_argument("--file")
    p = sub.add_parser("route", help="save a site's read route and run it once"); p.add_argument("site")
    p.add_argument("--stdin", action="store_true"); p.add_argument("--file")
    p = sub.add_parser("sync", help="check for updates now, by the route"); p.add_argument("site")
    p = sub.add_parser("profile", help="send what the site's profile says now"); p.add_argument("site")
    p.add_argument("--stdin", action="store_true"); p.add_argument("--file")
    p = sub.add_parser("report", help="how one approved change went"); p.add_argument("site"); p.add_argument("id")
    p.add_argument("state", choices=["doing", "done", "failed", "skipped"]); p.add_argument("--note", default="")
    p = sub.add_parser("signed-out", help="the site wants the user to sign in"); p.add_argument("site")
    p = sub.add_parser("wait-signed-in", help="hand the tab to the user to sign in; back (up to 90 s a run) once they have")
    p.add_argument("site", nargs="?", default="")
    sub.add_parser("wait", help="the user took over the tab: back (up to 90 s a run) once they hand it back")
    p = sub.add_parser("requests", help="the calls the page made lately (its API calls; --all for everything)")
    p.add_argument("--all", action="store_true"); p.add_argument("--max", type=int, default=60)
    p = sub.add_parser("sign-in-check", help="record the script that asks the site whether the user is signed in")
    p.add_argument("--stdin", action="store_true"); p.add_argument("--file")
    p = sub.add_parser("sign-in-recipe", help="record the clicks that sign in with the password the browser saved; run at once")
    p.add_argument("--stdin", action="store_true"); p.add_argument("--file")
    sub.add_parser("facts", help="the user's applicant details (申请人信息), and which of them answers each of this site's fields")
    sub.add_parser("materials", help="the user's supporting documents (证明材料: ID photo, transcripts, certificates) and their paths to upload")
    p = sub.add_parser("fact", help="save the user's answer to a field of theirs, or add a field (--new) for a fact about them in general")
    p.add_argument("label", help="the field's id or name (with --new: a name that says what it holds, never a site's column)")
    p.add_argument("--value"); p.add_argument("--new", action="store_true")
    p.add_argument("--group", choices=["basic", "identity", "emergency", "intent", "education", "other"])
    p.add_argument("--kind", choices=["text", "choice", "date"]); p.add_argument("--example", help="the format, e.g. \"e.g. 560\"")
    p.add_argument("--options", help="the choices, separated by |"); p.add_argument("--sensitive", action="store_true")
    p.add_argument("--per-company", dest="per_company", action="store_true", help="its answer differs by company")
    p = sub.add_parser("map", help="record which of the user's facts answers one of this site's personal-information fields")
    p.add_argument("label", help="the site's field, as `facts` lists it"); p.add_argument("--to", help="a field's id or name, or name/phone/email/degree/school/graduation/relatives")
    p.add_argument("--if", dest="cond", help="a yes/no worked out from it: \">=425\", \"=是\", \"filled\"")
    p.add_argument("--yes"); p.add_argument("--no")
    p.add_argument("--as", dest="as_", help="the site's wording of answers: \"共青团员=中国共产主义青年团团员|群众=普通群众\"")
    p.add_argument("--value", help="an answer that holds for this site only")
    p = sub.add_parser("recipe", help="save a write recipe for one kind of change (experience.update, basics.about…)")
    p.add_argument("site"); p.add_argument("key"); p.add_argument("--stdin", action="store_true"); p.add_argument("--file")
    p = sub.add_parser("push", help="make one approved change by its recipe, read it back and report it")
    p.add_argument("site"); p.add_argument("id"); p.add_argument("--dry", action="store_true", help="fill it in, don't save")
    args = ap.parse_args()
    guard_args()

    url = server_url(resolve_data(args.data))
    c = args.cmd
    if c in ("profile", "route"):
        raw = read_text(args)
        try:
            data = json.loads(raw)
        except ValueError as e:
            sys.exit(f"error: that isn't valid JSON ({e})")
        show(call(url, "POST", f"/api/autofill/{args.site}/{'current' if c == 'profile' else 'route'}", data))
        return 0
    if c == "sync":
        show(call(url, "POST", f"/api/autofill/{args.site}/sync", {}))
        return 0
    if c == "recipe":
        try:
            data = json.loads(read_text(args))
        except ValueError as e:
            sys.exit(f"error: that isn't valid JSON ({e})")
        show(call(url, "POST", f"/api/autofill/{args.site}/recipe", {"key": args.key, "recipe": data}))
        return 0
    if c == "push":
        show(call(url, "POST", f"/api/autofill/{args.site}/push", {"id": args.id, "dry": args.dry}))
        return 0
    if c == "facts":
        show(call(url, "POST", "/api/browser/facts", {}))
        return 0
    if c == "materials":
        show(call(url, "POST", "/api/browser/materials", {}))
        return 0
    if c == "fact":
        show(call(url, "POST", "/api/browser/fact", {"label": args.label, "value": args.value, "new": args.new, "group": args.group,
                                                    "kind": args.kind, "example": args.example, "options": args.options,
                                                    "sensitive": args.sensitive, "per_company": args.per_company}))
        return 0
    if c == "map":
        if not args.to and args.value is None:
            sys.exit("error: give --to <field> or --value \"...\"")
        show(call(url, "POST", "/api/browser/map", {"label": args.label, "to": args.to, "if": args.cond, "yes": args.yes, "no": args.no,
                                                   "as": args.as_, "value": args.value}))
        return 0
    if c == "extract":
        r = call(url, "POST", "/api/browser/do", {"cmd": "extract", "script": read_text(args)})
        out = json.dumps(r.get("data"), ensure_ascii=False, indent=1)
        print(out if len(out) <= 30000 else out[:30000] + "\n(cut off: the script's answer is longer)")
        return 0
    if c == "report":
        show(call(url, "POST", f"/api/autofill/{args.site}/report", {"id": args.id, "state": args.state, "note": args.note}))
        return 0
    if c == "signed-out":
        show(call(url, "POST", f"/api/autofill/{args.site}/signed-out", {}))
        return 0
    if c == "wait":
        show(call(url, "POST", "/api/browser/wait", {}))
        return 0
    if c == "sign-in-check":
        raw = read_text(args)
        try:
            data = json.loads(raw)
        except ValueError:
            data = {"script": raw}   # the script itself, not wrapped in JSON
        show(call(url, "POST", "/api/browser/sign-in-check", data if isinstance(data, dict) else {"script": raw}))
        return 0
    if c == "sign-in-recipe":
        try:
            data = json.loads(read_text(args))
        except ValueError as e:
            sys.exit(f"error: that isn't valid JSON ({e})")
        show(call(url, "POST", "/api/browser/sign-in-recipe", {"recipe": data}))
        return 0
    if c == "wait-signed-in":
        # a listed site by its id; any other (a company's careers site, a page the AI found) by the open tab
        show(call(url, "POST", f"/api/autofill/{args.site}/wait-signed-in" if args.site else "/api/browser/wait-signed-in", {}))
        return 0
    payload: dict = {"cmd": c}
    if c == "open":
        payload.update(url=args.url, new_tab=args.new_tab)
    elif c == "requests":
        payload.update(all=args.all, max=args.max)
    elif c == "snapshot":
        payload.update(dialog=args.dialog, within=args.within, max=args.max)
    elif c in ("click", "hover", "select", "type", "upload", "scroll"):
        payload["ref"] = args.ref
    if c == "type":
        payload.update(text="" if args.fact else read_text(args), fact=args.fact, append=args.append, stay=args.stay)
    elif c == "select":
        payload["option"] = args.option
    elif c == "press":
        payload["key"] = args.key
    elif c == "scroll":
        payload["dy"] = args.down
    elif c == "upload":
        payload["files"] = [str(Path(f).resolve()) for f in args.files]
    elif c == "screenshot":
        payload["full"] = args.full
    elif c == "tab":
        payload["index"] = args.index
    show(call(url, "POST", "/api/browser/do", payload))
    return 0


if __name__ == "__main__":
    sys.exit(main())
