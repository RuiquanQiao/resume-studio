"""Work the job-hunt tracker from Claude Code (the window must be open): companies, their roles and progress.

    python scripts/hunt.py list [--status interview] [--company 星河科技]
    python scripts/hunt.py list --missing nature              # the companies whose nature isn't filled in yet
    python scripts/hunt.py show 星河科技                      # a company: its details, about, roles, recent events
    python scripts/hunt.py show 星河科技/服务端              # one application (or its id: A3)
    python scripts/hunt.py add-company "星河科技" --site https://careers.xinghe.example/campus --alias Xinghe
    python scripts/hunt.py directory 宁德时代 [--country cn] [--careers]   # the employer directory (公司库): search it
    python scripts/hunt.py directory --add cn-12 | --add 宁德时代         # add one to the list, with its facts
    python scripts/hunt.py edit-company 星河科技 --subset SUB-002 --industry 电商
    python scripts/hunt.py fill 星河科技 --stdin <<'JSON'   # Claude's research, every field at once (see `fill --help`)
    python scripts/hunt.py add-role 星河科技 "服务端研发工程师" [--url ...] [--channel site|platform|referral|other]
                                       [--platform boss] [--order 2] [--status saved] [--apply-by 2026-10-31]
                                       [--place 南京 --place 上海 --place "remote: 中国大陆" --place "hybrid: 悉尼"]
    python scripts/hunt.py edit-role 星河科技/服务端 [--role ...] [--url ...] [--referral <内推码>] [--order 1] [--note ...] [--apply-by ...]
                                       [--place ... (the whole list, again) | --no-places]
    python scripts/hunt.py status 星河科技/服务端 interview --note "一面 周三 14:00" [--on 2026-10-18]
    python scripts/hunt.py note 星河科技/服务端 "笔试已交" [--on 2026-10-18]
    python scripts/hunt.py jd 星河科技/服务端 --stdin <<'JD'   # the posting's full text (JD), kept on the role
    python scripts/hunt.py book 星河科技/服务端 一面 --at "2026-10-25 14:00" [--minutes 45] [--where 腾讯会议 123] [--note ..]
    python scripts/hunt.py rebook 星河科技/服务端 E2 [--title 二面] [--at ..] [--minutes ..] [--where ..] [--note ..]
    python scripts/hunt.py unbook 星河科技/服务端 E2        # (or its title: 二面)
    python scripts/hunt.py ics [星河科技/服务端]             # everything booked (apply-by dates too) as an .ics file
    python scripts/hunt.py where                            # every place in the tracker and where the map puts it
    python scripts/hunt.py pin "滨江" 30.21 120.21 | pin "滨江" --unpin   # put a place the map can't find (or got wrong)
    python scripts/hunt.py about 星河科技 --stdin <<'JSON'  {"summary": "...", "points": [{"topic": "...", "text": "...",
                                                       "sources": ["https://..."]}], "read_at": "2026-10-16"}  JSON
    python scripts/hunt.py logo 星河科技                      # look at its logo as the window shows it (a png to view)
    python scripts/hunt.py sent 星河科技                      # the sign-up on its site went out (every role not sent yet)
    python scripts/hunt.py sent 星河科技/服务端 [--subset SUB-002]
    python scripts/hunt.py scan [星河科技 ...]                # read the companies' sites for open postings now
    python scripts/hunt.py scan-route 星河科技 --stdin <<'JSON' ... JSON   # record how to read its job list, run it once
    python scripts/hunt.py no-list 星河科技 https://careers.xinghe.example/ --stdin   # it lists no roles: the evidence
    python scripts/hunt.py systems                         # APIs several companies' routes call: one system, to build a scan for
    python scripts/hunt.py postings 星河科技 --stdin [--partial]   # the postings you read yourself (no route possible)
    python scripts/hunt.py apply P12                        # the user goes for posting P12: it becomes an application
    python scripts/hunt.py keywords "算法, AI, Agent, 后端"  # the roles the user looks for (others are folded away)
    python scripts/hunt.py tracks [--stdin]               # the kinds of role the user goes for, each its own keywords

When to apply by is an event of the role, not a field, and only what the posting says: --apply-by 2026-10-31
gives the date it closes, --apply-by rolling says it closes once filled (招满即止, only when the posting says so),
and --apply-by "" drops it. No date known is no event: never guess one.

Statuses: saved (want to apply), applied, assessment (测评/笔试), interview (rounds are booked: `book`), offer, hired,
rejected, withdrawn, closed (the posting left the site before it was applied to: scans set it); Chinese words work too (一面 → interview, 笔试 → assessment, 挂 → rejected).
Every command prints what is there now. Options: --data PATH (default: $RESUME_STUDIO_DATA, else the
file the window last opened). Standard library only, no venv needed.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from _bootstrap import guard_args, read_input, resolve_data, server_state
from jobhunt import natures, strength  # noqa: E402  (after _bootstrap: it puts the app on the path)

CHANNELS = {"site": "its own site", "platform": "via {platform}", "referral": "referral", "other": "other"}
# built-in events keep no title (they read in the window's language): their names here
EVENT_NAMES = {"apply": "Apply by", "test": "Written test (笔试)", "assessment": "Assessment (测评)", "round1": "1st interview (一面)",
               "round2": "2nd interview (二面)", "round3": "3rd interview (三面)", "hr": "HR interview (HR 面)", "final": "Final interview (终面)"}


def event_name(e: dict) -> str:
    return e.get("title") or EVENT_NAMES.get(e.get("kind") or "", "")


def apply_when(e: dict) -> str:
    return e["at"] or ("until filled (招满即止)" if e.get("rolling") else "no date known")
TRACKS_HELP = """The kinds of role the user goes for (tracks), each with its own keywords; a posting in none of them
is folded away in the window and isn't news. With no input, prints them. With --stdin, the WHOLE list
(a track left out is removed; keep its id to keep it):

  {"tracks": [{"id": "T1", "name": "AI 应用工程师", "keywords": ["AI", "Agent", "大模型", "LLM", "算法+应用"],
               "exclude": ["销售", "售前"], "subset": "SUB-001"},
              {"name": "AI 产品经理", "keywords": ["AI+产品", "产品经理"], "subset": "SUB-002"}]}

A keyword matches a part of the title, case and accents aside; a 2-3 letter one (AI, ML) only as a whole word
(AI工程师 yes, Maintenance no); "AI+产品" needs both. `exclude` rules a title out. `subset`: the resume subset
that kind of role goes out with.

`natures` (optional) makes a track for some kinds of company only: a role is in it only when its company's
nature (`fill` sets it) is one of them. A kind (soe) takes every country's subtypes of it; a country's own
subtype (cn.central_soe) only itself. Left out or [], the track is for every company. A company whose nature
isn't filled in yet is in none of these tracks (`show` says which tracks can't judge it): fill its nature in,
never guess it. A track for China's state employers:

  {"id": "T4", "name": "信息科技（国央企）", "keywords": ["研发", "开发工程师"],
   "natures": ["cn.central_soe", "cn.local_soe", "cn.state_finance", "cn.public"]}

""" + natures.help_text()

FILL_HELP = """Claude's research on a company, every field at once, as JSON on stdin:

  {"name": "Xinghe Technology Ltd.",                      # its official name (kept as an alias; the user's name stays)
   "aliases": ["星河科技", "Xinghe", "Nebula"],
   "industries": ["ecommerce", "logistics"],         # what it does, 1 to 4 ids of the list below, the main one first;
                                                     # never who owns it (that is its nature)
   "industry": "Online marketplace, parcel delivery and cloud services",   # its business in words. industry and about:
                                                     # in the language `show` names ("write … in"), whatever the chat's
   "nature": "cn.private",                           # what kind of employer the entity that hires is, by how one
                                                     # prepares to apply: a country's own kind when the list below has
                                                     # one for its country, else a kind. Read from who owns it now (an
                                                     # old owner is not the owner: a studio ByteDance sold is not
                                                     # ByteDance's); a local subsidiary of a foreign group is foreign.
                                                     # Needs sources.nature; not sure: leave it out, never guess
   "facts": {"listed": "yes", "ticker": "NASDAQ: XHT", "founded": 1998, "growth": 11.2, "standing": ["global500"],
             "employees": {"value": 23000, "as_of": "2025", "source": "https://…"},
             "cap": {"value": 160000000000, "currency": "USD", "as_of": "2026-10-17", "source": "https://…"},
             "revenue": {"value": 41200000000, "currency": "USD", "as_of": "2025", "source": "https://…"}},
                                                     # its strength, point by point (all of them are below), each figure
                                                     # with its date and source. A point you didn't find: leave it out
   "hq": "Shanghai",                                 # the city of its headquarters: a city's name, nothing more
   "places": ["Shanghai", "北京", "深圳", "remote: 中国大陆"],    # every city it hires in (`add-role --help` has the forms)
                                                     # cities and regions are looked up in the list of places, by a
                                                     # name in any language; one it doesn't know is looked up on
                                                     # OpenStreetMap, else kept as written
   "sites": [{"url": "https://careers.xinghe.example/campus", "kind": "campus", "system": "own site"},
             {"url": "https://careers.xinghe.example/intern", "kind": "intern", "system": "own site"},
             {"url": "https://jobs.xinghe-games.example/list", "kind": "social", "system": "own site",   # another domain:
              "owner": "Run by 星河游戏, Xinghe's games arm: its footer names it, and the group's careers page links here",
              "owner_source": "https://careers.xinghe.example/about"}],   # owner and its source, or fill refuses it
   "logo_url": "https://.../logo.png",                # downloaded once into the data folder
   "sources": {"industry": "https://...", "nature": "https://...", "hq": "https://..."},
   "about": {"summary": "...", "points": [{"topic": "...", "text": "...", "sources": ["https://..."]}], "read_at": "2026-10-18"}}

Every key is optional; send what you found. Fields the user edited in the window are theirs and are left as
they are (the reply says which). site kinds: campus, intern, social, other.

""" + strength.help_text() + """

Natures:
""" + natures.help_text()


LOOK = ("look at the logo as the window shows it (on white): {path}\n"
        "  if it is blank, someone else's icon, cut off or a blur, send another logo_url with `fill`. Leave the png: "
        "Resume Studio clears these itself.")


def server_url(data: Path) -> str:
    state = server_state(data)
    try:
        return json.loads(state.read_text(encoding="utf-8"))["url"]
    except (OSError, ValueError, KeyError):
        sys.exit(f"Resume Studio isn't open for {data} (no {state}). Open the window first.")


SCAN_WAIT = 3600   # seconds: a route has at most 20 pages of 2 minutes each, and several companies may be scanned


def call(url: str, cmd: str, args: dict, timeout: float = 120) -> dict:
    # the chat's id (the window sets it): the history says which chat changed what
    data = json.dumps({"cmd": cmd, "args": args, "chat": os.environ.get("RESUME_STUDIO_CHAT", "")}, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url.rstrip("/") + "/api/hunt/do", data=data, method="POST",
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            res = json.loads(r.read().decode("utf-8"))
        if res.get("change"):
            print(f"kept as change {res['change']} (wrong? `undo {res['change']}` puts back what it replaced)")
        return res
    except urllib.error.HTTPError as e:
        try:
            msg = json.loads(e.read().decode("utf-8")).get("error")
        except ValueError:
            msg = str(e)
        sys.exit(f"error: {msg}")
    except TimeoutError:
        sys.exit(f"error: no answer within {int(timeout)} s; Resume Studio may still be working on it (`show` the company to see)")
    except OSError as e:
        sys.exit(f"error: can't reach Resume Studio at {url} ({e}). Is the window open?")


def place_text(p: dict) -> str:
    """A place as the tracker keeps it: one from the list of places by its English name, one it doesn't know as
    written, marked so (it reads the same in every interface language, and only a pin puts it on the map)."""
    area = p["area"] + ("" if p.get("id") else " [not in the list of places]")
    return {"remote": f"remote: {area}", "hybrid": f"{area} (hybrid)"}.get(p.get("kind") or "onsite", area)


def app_line(a: dict, company: str = "") -> str:
    ch = a.get("channel") or "site"
    how = CHANNELS.get(ch, ch).format(platform=a.get("platform") or "a platform")
    if ch == "site" and a.get("order"):
        how += f", choice {a['order']}"
    parts = [f"{a['id']:<5} {(company + ' / ') if company else ''}{a['role']}", f"[{a['status']}]", f"({how})"]
    if a.get("sent"):
        s = a["sent"][-1]
        parts.append(f"sent {s['at'][:10]}: {s['subset']} v{s['n']}")
    if a.get("places"):
        parts.append("in " + "; ".join(place_text(x) for x in a["places"]))
    due = next((e for e in a.get("schedule") or [] if e.get("kind") == "apply"), None)
    if due and a.get("status") == "saved":
        parts.append(f"apply by {apply_when(due)}")
    soon = [e for e in a.get("schedule") or [] if e["at"] and e.get("kind") != "apply" and e["at"][:10] >= time.strftime("%Y-%m-%d")]
    if soon:
        parts.append(f"next: {event_name(soon[0])} {soon[0]['at']}")
    if a.get("referral"):
        parts.append(f"referral code {a['referral']}")
    if a.get("url"):
        parts.append(a["url"])
    return "  ".join(parts)


def event_line(e: dict) -> str:
    what = {"created": f"added as {e['to']}", "status": f"{e['from']} → {e['to']}", "sent": f"sent ({e['from']} → {e['to']})",
            "note": "note"}.get(e["kind"], e["kind"])
    return f"  {e['at'][:16].replace('T', ' ')}  {e['app']:<5} {what}" + (f": {e['note']}" if e.get("note") else "") + f"  [{e['source']}]"


def show_company(v: dict) -> None:
    c = v["company"]
    print(f"{c['id']} {c['name']}" + (f" (also: {', '.join(c['aliases'])})" if c.get("aliases") else ""))
    r = c.get("research") or {}
    if r.get("lang"):
        place = r.get("place_name") or ""
        why = {"applying": f"the user applies in {place}", "hq": f"its headquarters is in {place}",
               "fallback": f"{place} speaks none of the resume's languages",
               "unknown": "where it is isn't known yet: once you know its headquarters, the language there if the "
                          "resume has it, else this"}.get(r.get("why") or "", "")
        print(f"  write industry and about in: {r.get('lang_name') or r['lang']} ({r['lang']}; {why})"
              + (f"\n  what is there now is in {r.get('rewrite_name') or r['rewrite']}: write it again in "
                 f"{r.get('lang_name') or r['lang']} (same facts and sources) and send it with `fill`" if r.get("rewrite") else ""))
    src = c.get("sources") or {}
    kept = set(c.get("kept") or [])
    if c.get("places"):
        print("  hires in: " + "; ".join(place_text(x) for x in c["places"]) + ("  [" + src["places"] + "]" if src.get("places") else "")
              + ("  (the user's: fill leaves it)" if "places" in kept else ""))
    if c.get("nature"):
        print(f"  nature: {natures.label(c['nature'])}" + (f"  [{src['nature']}]" if src.get("nature") else "")
              + ("  (the user's: fill leaves it)" if "nature" in kept else ""))
    short = {"citizen": "its roles take citizens of {cc} only, and the user's profile says they aren't one",
             "resident": "its roles take citizens or permanent residents of {cc} only, which the user's profile says they aren't",
             "work": "its roles need the right to work in {cc}, which the user's profile doesn't list"}
    if c.get("short_of"):
        print("  the user can't apply as they are: " + short[c["short_of"]].format(cc=c.get("country") or "?"))
    if c.get("industries"):
        print("  industries: " + ", ".join(f"{i} ({strength.industry_name(i)})" for i in c["industries"])
              + ("  (the user's: fill leaves it)" if "industries" in kept else ""))
    for line in strength.say(c.get("facts") or {}):
        print("  " + line + ("  (the user's: fill leaves it)" if "facts." + line.split(":")[0] in kept else ""))
    for k, label in (("industry", "business"), ("strength", "other notes on its strength"), ("hq", "headquarters"), ("size", "size"),
                     ("site", "careers site"), ("homepage", "homepage"), ("account", "account"), ("subset", "filled from")):
        if c.get(k):
            value = place_text(c[k]) if k == "hq" else c[k]
            print(f"  {label}: {value}" + (f" ({c.get('subset_label')})" if k == "subset" and c.get("subset_label") else "")
                  + (f"  [{src[k]}]" if src.get(k) else "") + ("  (the user's: fill leaves it)" if k in kept else ""))
    reads = {"api": "a provider reads it: leave it to the scan", "route": "the recorded route reads it",
             "no": "no scan reads it yet: learn it (see the instructions)", "": "not checked by a scan yet",
             "none": "shown to list no roles: the scan leaves it alone"}
    odd = set(c.get("owner_missing") or [])
    for x in c.get("sites") or []:
        how = ((v.get("scan") or {}).get("sites") or {}).get(x["url"], "")
        print(f"  site ({x['kind'] or 'kind not set yet: say it with `fill` sites once you have seen the site'}"
              f"{', ' + x['system'] if x.get('system') else ''}): {x['url']}"
              + (f" -> its list: {x['list']}" if x.get("list") else "") + f"  [{reads.get(how, how)}]")
        if x.get("owner"):
            print(f"    whose: {x['owner']}" + (f"  [{x['owner_source']}]" if x.get("owner_source") else ""))
        elif x["url"] in odd:
            print("    whose: not said, and it is under another domain than the company's: send it again with `fill` "
                  "sites, with \"owner\" and \"owner_source\" (who runs it, how it is the company's); not the "
                  "company's: take it out")
        if (x.get("no_list") or {}).get("at"):
            print(f"    lists no roles (recorded {x['no_list']['at']}): {x['no_list']['evidence']}")
    print("  logo: " + ("saved" if c.get("logo") else "none yet") + ("  (the user's)" if "logo" in kept else ""))
    missing = [k for k in ("industries", "industry", "nature", "facts", "hq", "site", "logo") if not c.get(k)]
    if missing:
        print("  not filled yet: " + ", ".join(missing) + " (research it and send them with `fill`)")
    if c.get("note"):
        print("  notes: " + c["note"].replace("\n", "\n         "))
    ab = c.get("about")
    if ab:
        print(f"  about (read {ab.get('read_at', '?')}): {ab.get('summary') or ''}")
        for p in ab.get("points") or []:
            print(f"    - {p.get('topic') + ': ' if p.get('topic') else ''}{p['text']}" + (f"  [{', '.join(p['sources'])}]" if p.get("sources") else ""))
    else:
        print("  about: nothing yet (research it and send it with `fill`)")
    print(f"  roles ({len(v['applications'])}):" if v["applications"] else "  roles: none yet")
    for a in v["applications"]:
        print("    " + app_line(a))
    if v["events"]:
        print("  recent events:")
        for e in v["events"][-12:]:
            print("  " + event_line(e))
    sc = v.get("scan") or {}
    listed = [p for p in v.get("postings") or [] if not p.get("closed")]
    ps = [p for p in listed if not p.get("stale")]
    trs = [tr for tr in v.get("tracks") or [] if tr.get("keywords")]
    if sc.get("at"):
        print(f"  last scan {sc['at'][:16].replace('T', ' ')} by {sc.get('how') or '?'}: "
              + (f"{sc.get('found', 0)} found" if sc.get("ok") else f"failed: {sc.get('error')}")
              + ("; the route is recorded" if sc.get("recorded") else ""))
    if sc.get("short"):
        print(f"  read in part: the route read {sc['short'][0]} different roles and the site says it lists {sc['short'][1]}: "
              "fix the route (see the instructions) and send it again with `scan-route`")
    if sc.get("needs") == "claude":
        missing = sc.get("unrouted") or []
        print(("  no scan reads " + ", ".join(missing) if missing else "  a careers site has no read route yet")
              + ": learn only these (see the instructions: a list on Feishu, Moka and the like goes on the site as its"
              " `list`, read by a provider; a route only for a list no provider reads)"
              + ("; the company has a route for its other sites, so send only the new pages, with \"add\": true"
                 if sc.get("recorded") else ""))
    elif sc.get("needs") == "sites":
        print("  no careers site known yet: find them and send them with `fill` (sites)")
    if ps:
        from jobhunt.postings import tracks_of
        name = {tr["id"]: tr.get("name") or ", ".join(tr["keywords"][:2]) for tr in trs}
        mine = [(p, tracks_of(p["title"], trs, c.get("nature") or "")) for p in ps]
        mine = [(p, ts) for p, ts in mine if ts or not trs]
        print(f"  open postings: {len(ps)}" + (f", {len(mine)} in the user's tracks ("
                                                + "; ".join(f"{name[tr['id']]}: {', '.join(tr['keywords'])}" for tr in trs) + ")" if trs else "") + ":")
        for p, ts in mine[:60]:
            print(f"    {p['id']:<6} {p['title']}" + (f" [{', '.join(name[x] for x in ts)}]" if ts and len(trs) > 1 else "")
                  + (f" · {p['location']}" if p.get("location") else "")
                  + (f" · {p['batch']}" if p.get("batch") else "") + (f" · posted {p['posted']}" if p.get("posted") else "")
                  + (f" · closes {p['deadline']}" if p.get("deadline") else "")
                  + (f" · applied as {p['app']}" if p.get("app") else ""))
        if len(mine) > 60:
            print(f"    … and {len(mine) - 60} more")
    held = [tr for tr in trs if tr["id"] in (v.get("held_back") or [])]
    if held and ps:
        print("  its nature isn't filled in yet, so these tracks (for some kinds of company only) take none of its roles: "
              + ", ".join(tr.get("name") or tr["id"] for tr in held) + ". Research it and send nature with `fill` (`fill --help` lists the natures and where to read who owns a company)")
    if len(listed) > len(ps):
        print(f"  probably over, still listed (closing date passed, or no date and posted over a year ago): "
              f"{len(listed) - len(ps)}, folded away in the window")


def show_app(v: dict) -> None:
    a, c = v["application"], v["company"]
    print(app_line(a, c["name"]))
    if a.get("note"):
        print("  notes: " + a["note"].replace("\n", "\n         "))
    if a.get("jd"):
        print("  JD:\n    " + a["jd"].replace("\n", "\n    "))
    else:
        print("  JD: not kept yet (`jd` saves the posting's text)")
    if a.get("skills"):
        print("  skills it asks for (by rules): " + ", ".join(a["skills"]))
    f = a.get("fit") or {}
    if f:
        print(f"  fit by the rules: {f['score']}/100 against {f['subset']}; in the resume: {', '.join(f.get('hit') or []) or '-'};"
              f" not: {', '.join(f.get('miss') or []) or '-'}")
    elif not a.get("subset"):
        print("  resume it goes out with: none set (its track's is used; `edit-role --subset` sets one)")
    ai = a.get("fit_ai") or {}
    if ai:
        kind = (" a broad posting" + (f", fits {ai['direction']} best" if ai.get("direction") else "")) if ai.get("scope") == "broad" else ""
        print(f"  fit read by AI ({ai.get('at', '')}): {ai['score']}/100 against {ai.get('subset') or '-'}{';' + kind if kind else ''}: {ai.get('why', '')}")
        for k in ("have", "gaps"):
            if ai.get(k):
                print(f"    {k}: " + "; ".join(ai[k]))
    for s in a.get("sent") or []:
        print(f"  sent {s['at'][:16].replace('T', ' ')}: {s['subset']} v{s['n']}")
    print("  booked:" if a.get("schedule") else "  booked: nothing")
    for e in a.get("schedule") or []:
        when = apply_when(e) if e.get("kind") == "apply" else e["at"]
        print(f"    {e['id']:<4} {when}  {event_name(e)}" + (" [when to apply by]" if e.get("kind") == "apply" else "")
              + (f" ({e['minutes']} min)" if e.get("minutes") else "")
              + (f" @ {e['where']}" if e.get("where") else "") + (f": {e['note']}" if e.get("note") else ""))
    print("  events:" if v["events"] else "  events: none")
    for e in v["events"]:
        print(event_line(e))


FIT_HELP = """How well a role fits the user, read by you after they chose Want to apply, as JSON on stdin:

  {"score": 72,                                  # 0-100: how likely this resume gets them an interview, and the offer
   "scope": "specific",                          # "specific": one job; "broad": one posting for several jobs
   "direction": "",                              # broad only: the job inside it this resume fits best
   "subset": "JOB-001",                          # the resume it goes out with (the role's, else its track's)
   "why": "Two or three sentences: what the role really is (the product, the team, the level), how it is
           likely screened, and how the resume stands against that.",
   "have": ["RAG pipeline in the quiz app", ...],  # what in the resume answers its main asks (at most 8)
   "gaps": ["No production Kubernetes", ...]}    # what it asks that the resume doesn't show (at most 8)

Read the description (`show <role>`; if it has none, read the posting's page and keep it with `jd` first) and the
resume itself, not a summary of it. Write in the language `show` names.

First say what kind of posting it is, since that decides who screens and interviews, and so what to score:
- specific: one job (one team's opening, its own duties and stack). Its hiring manager or a senior engineer of the
  team interviews, and asks in depth. Judge it as they would: what the role must have weighs more than a
  nice-to-have, a skill shown in a real project more than one listed.
- broad: one posting for several jobs (研发岗 listing 软件开发、测试、硬件、结构…; 技术类、管培生、综合岗), often a
  campus batch screened by degree, major and graduation year, with a general interview and the direction chosen or
  assigned after the offer. Signs: several distinct jobs listed under one title, requirements that are mostly
  学历/专业/届别, a large or unstated headcount, one set of rounds for all. Then score the chance of passing that
  general screen (degree, major, graduation year, the projects as a whole, general ability), and name the job inside
  it the resume fits best as `direction`; one job's specific demands (a language, a protocol) are gaps for that
  direction, not reasons to score the posting low. Several jobs under one title raise the odds of a general screen
  without proving it: a company that sends each hire to a team's own technical interview after an HR screen is
  scored as that direction's job would be, and `why` says which you judged and why.
- The skill levels the user rated are not on the resume: they weigh on passing the interview, never on whether the
  resume gets one."""


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--data")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("list"); p.add_argument("--status"); p.add_argument("--company")
    p.add_argument("--missing", metavar="FIELD", help="the companies with this field empty (nature, industries, industry, facts, hq), "
                   "one a line, to fill in turn: `list --missing nature`")
    p = sub.add_parser("show"); p.add_argument("ref")
    for name in ("add-company", "edit-company"):
        p = sub.add_parser(name); p.add_argument("ref" if name == "edit-company" else "name")
        if name == "edit-company":
            p.add_argument("--name")
        else:
            p.add_argument("--different", action="store_true", help="its name is close to one on the list, but it is another company")
        p.add_argument("--industries", help="ids of the list in `fill --help`, separated by commas, the main one first")
        for opt in ("site", "homepage", "industry", "nature", "strength", "hq", "size", "account", "subset", "note"):
            p.add_argument("--" + opt, *(["--location"] if opt == "hq" else []),
                           **({"help": "the city of its headquarters"} if opt == "hq" else
                              {"help": "a nature's id from `fill --help` (cn.central_soe, private…; \"\" to clear)"} if opt == "nature" else {}))
        p.add_argument("--alias", action="append", help="another name it goes by (repeat for more; on edit-company "
                       "the flags are the whole list, so leave one out to drop it)")
        if name == "edit-company":
            p.add_argument("--no-aliases", action="store_true", help="it goes by no other name")
        p.add_argument("--place", action="append", help='a city it hires in, or "remote: <region>" (repeat; the whole list)')
    for name in ("add-role", "edit-role"):
        p = sub.add_parser(name)
        if name == "add-role":
            p.add_argument("company"); p.add_argument("role")
        else:
            p.add_argument("ref"); p.add_argument("--role")
        for opt in ("url", "referral", "channel", "platform", "order", "note", "subset", "apply-by") + (("status",) if name == "add-role" else ()):
            p.add_argument("--" + opt)
        p.add_argument("--place", action="append", help='where it is: a city, "remote: <region it is open to>" or "hybrid: <city>" '
                       "(repeat for each; on edit-role the list replaces the old one)")
        if name == "edit-role":
            p.add_argument("--no-places", action="store_true", help="it no longer says where")
    p = sub.add_parser("directory", description="The employer directory (公司库) shipped with the app: thousands of employers "
                       "in China, Australia, Singapore, Hong Kong and more, each with its nature, headquarters, cities, careers "
                       "site and recruiting system. Search it before adding a company by hand; --add puts one on the user's "
                       "list with every fact it has (only when the user wants that company).")
    p.add_argument("words", nargs="*", help="words of its name, another name, industry or city")
    p.add_argument("--country", help="two letters: cn, au, sg, hk…")
    p.add_argument("--careers", action="store_true", help="only employers with a confirmed careers site")
    p.add_argument("--limit", type=int, default=20)
    p.add_argument("--add", metavar="ID|NAME", help="add this employer (its id, like cn-12, or its whole name) to the list")
    p.add_argument("--different", action="store_true", help="its name is close to one on the list, but it is another company")
    p = sub.add_parser("status"); p.add_argument("ref"); p.add_argument("status"); p.add_argument("--note", default="")
    p.add_argument("--on", default="")
    p = sub.add_parser("note"); p.add_argument("ref"); p.add_argument("text"); p.add_argument("--on", default="")
    for name in ("book", "rebook"):
        p = sub.add_parser(name); p.add_argument("ref")
        if name == "book":
            p.add_argument("title"); p.add_argument("--at", required=True)
        else:
            p.add_argument("event"); p.add_argument("--title"); p.add_argument("--at")
        for opt in ("minutes", "where", "note"):
            p.add_argument("--" + opt)
    p = sub.add_parser("unbook"); p.add_argument("ref"); p.add_argument("event")
    p = sub.add_parser("ics"); p.add_argument("ref", nargs="?", default="")
    p = sub.add_parser("where")
    p = sub.add_parser("pin"); p.add_argument("area"); p.add_argument("lat", nargs="?", type=float); p.add_argument("lon", nargs="?", type=float)
    p.add_argument("--unpin", action="store_true", help="back to where the city list puts it")
    p = sub.add_parser("jd"); p.add_argument("ref"); p.add_argument("--stdin", action="store_true"); p.add_argument("--file")
    p = sub.add_parser("logo", description="Look at a company's logo as the window shows it: a png drawing of it, and what is wrong with it.")
    p.add_argument("ref")
    p = sub.add_parser("about"); p.add_argument("ref"); p.add_argument("--stdin", action="store_true"); p.add_argument("--file")
    p = sub.add_parser("fit", description=FIT_HELP, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("ref"); p.add_argument("--stdin", action="store_true"); p.add_argument("--file")
    p = sub.add_parser("fill", description=FILL_HELP, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("ref"); p.add_argument("--stdin", action="store_true"); p.add_argument("--file")
    p = sub.add_parser("sent"); p.add_argument("ref"); p.add_argument("--subset")
    p = sub.add_parser("scan"); p.add_argument("companies", nargs="*")
    p = sub.add_parser("scan-route"); p.add_argument("ref"); p.add_argument("--file"); p.add_argument("--stdin", action="store_true")
    p = sub.add_parser("no-list", description="A careers site of the company lists no roles (only categories and a mailbox, "
                       "or an empty list), shown with evidence on stdin: each address you tried (https://…), what you sent "
                       "and what came back. The scan then leaves the site alone for 90 days and the window says so on its row. "
                       "Never for a site that has a list you couldn't read: learn that one.")
    p.add_argument("ref"); p.add_argument("url"); p.add_argument("--stdin", action="store_true"); p.add_argument("--file")
    p.add_argument("--clear", action="store_true", help="take the mark off: the site is to be learned again")
    sub.add_parser("systems", description="APIs the recorded routes of several companies call: likely one recruiting "
                   "system, which one built-in scan could read for all of them with no AI (as for 北森 and 飞书).")
    p = sub.add_parser("postings"); p.add_argument("ref"); p.add_argument("--file"); p.add_argument("--stdin", action="store_true")
    p.add_argument("--partial", action="store_true", help="you read only some of the lists: nothing missing is closed")
    p = sub.add_parser("apply"); p.add_argument("ref")
    p = sub.add_parser("keywords"); p.add_argument("keywords")
    p = sub.add_parser("tracks", description=TRACKS_HELP, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--stdin", action="store_true"); p.add_argument("--file")
    p = sub.add_parser("history", description="What chats changed in the tracker, newest first, each with the id to undo it.")
    p.add_argument("ref", nargs="?", default="", help="one company or application only")
    p = sub.add_parser("undo", description="Put back what one change replaced (fields changed since stay as they are).")
    p.add_argument("change", help="its id in `history`, like H12")
    args = ap.parse_args()
    guard_args()
    url = server_url(resolve_data(args.data))
    c = args.cmd
    pick = lambda *names: {n: getattr(args, n) for n in names if getattr(args, n, None) not in (None, "")}  # noqa: E731

    if c == "list":
        r = call(url, "list", {})["list"]
        if args.missing:   # the companies still to fill in: id, name, where it is and its first site
            todo = [x for x in r["companies"] if not x.get(args.missing)]
            for x in todo:
                site = next((s.get("url") for s in x.get("sites") or [] if s.get("url")), "")
                print("  ".join(v for v in (x["id"], x["name"], x.get("hq") or "", site) if v))
            print(f"{len(todo)} of {len(r['companies'])} companies have no {args.missing}")
            return 0
        names = {x["id"]: x["name"] for x in r["companies"]}
        rows = r["applications"]
        if args.status:
            rows = [a for a in rows if a["status"] == args.status]
        if args.company:
            k = args.company.casefold()
            rows = [a for a in rows if k in names.get(a["company"], "").casefold()]
        if not rows:
            print("no applications" + (" like that" if args.status or args.company else " yet"))
        for a in sorted(rows, key=lambda a: (names.get(a["company"], ""), a.get("order") or 0)):
            print(app_line(a, names.get(a["company"], "")))
        lone = [x for x in r["companies"] if not x["roles"]]
        if lone and not (args.status or args.company):
            print("companies with no roles yet: " + ", ".join(f"{x['name']} ({x['id']})" for x in lone))
        return 0
    if c == "show":
        r = call(url, "show", {"ref": args.ref})
        show_company(r["company"]) if "company" in r else show_app(r["app"])
        return 0
    if c == "directory":
        if args.add:
            r = call(url, "directory", {"add": args.add, "different": args.different})
            print("added from the directory:")
            show_company(r["company"])
            return 0
        r = call(url, "directory", {"q": " ".join(args.words), **pick("country", "limit"), "careers": args.careers})["directory"]
        for x in r["rows"]:
            site = x.get("campus_site") or ""
            facts = [", ".join(strength.industry_name(i) for i in x.get("industries") or []) or x.get("industry") or "", x.get("business") or "", x.get("hq") or "", natures.label(x["nature"]) if x.get("nature") else "",
                     (site + (f" ({x['system']})" if x.get("system") else "")) if site else "no careers site known"]
            print(f"{x['id']}  {x['name']}" + (f" / {x['full_name']}" if x.get("full_name") and x["full_name"] != x["name"] else "")
                  + "  " + "; ".join(f for f in facts if f)
                  + (f"  [on the list: {x['added']['name']} ({x['added']['id']})]" if x.get("added") else "")
                  + (f"\n      who may apply: {x['notes']}" if x.get("notes") else ""))
        print(f"{r['total']} in the directory" + (f", {len(r['rows'])} shown" if r["total"] > len(r["rows"]) else "")
              + (": add one with `directory --add <id>`" if r["rows"] else ": none matches; add it by hand with add-company"))
        return 0
    if c in ("add-company", "edit-company"):
        a = pick("site", "homepage", "industries", "industry", "nature", "strength", "hq", "size", "account", "subset", "note")
        if getattr(args, "nature", None) == "":
            a["nature"] = ""
        if c == "add-company":
            a.update(name=args.name, different=args.different)
        else:
            a.update(ref=args.ref, **pick("name"))
        if args.alias or getattr(args, "no_aliases", False):
            a["aliases"] = args.alias or []
        if args.place:
            a["places"] = args.place
        r = call(url, c, a)
        print(r["text"] + ":")
        show_company(r["company"])
        return 0
    if c in ("add-role", "edit-role"):
        a = pick("url", "referral", "channel", "platform", "order", "note", "subset", "status")
        if args.apply_by is not None:   # a date, "rolling" (招满即止), or "" to drop it: not known
            a["apply_by"] = args.apply_by
        if args.place or getattr(args, "no_places", False):
            a["places"] = args.place or []
        if c == "add-role":
            a.update(company=args.company, role=args.role)
        else:
            a.update(ref=args.ref, **pick("role"))
        r = call(url, c, a)
        print(r["text"] + ":")
        show_app(r["app"])
        return 0
    if c == "status":
        r = call(url, "status", {"ref": args.ref, "status": args.status, "note": args.note, "on": args.on})
    elif c == "note":
        r = call(url, "note", {"ref": args.ref, "note": args.text, "on": args.on})
    elif c in ("book", "rebook"):
        r = call(url, c, {"ref": args.ref, **({"title": args.title} if c == "book" else {"event": args.event, **pick("title")}),
                          **pick("at", "minutes", "where", "note")})
    elif c == "unbook":
        r = call(url, c, {"ref": args.ref, "event": args.event})
    elif c == "where":
        r = call(url, c, {})
        for pid, w in sorted((r.get("places") or {}).items(), key=lambda x: x[1]["name"]):
            print(f"  {w['name']} ({pid}{', ' + w['detail'] if w.get('detail') else ''})"
                  + (f": {w['lat']}, {w['lon']}" + (" (pinned)" if w.get("pinned") else "") if w.get("lat") is not None else ""))
        for area, w in sorted(r["geo"].items()):
            print(f"  {area} [not in the list of places]: " + (f"{w['lat']}, {w['lon']} ({'pinned' if w.get('pinned') else w['name'] + ', ' + w['country']})" if w
                                   else "not on the map: pin it (hunt.py pin)"))
        return 0
    elif c == "pin":
        if not args.unpin and (args.lat is None or args.lon is None):
            sys.exit("error: give its latitude and longitude, or --unpin")
        r = call(url, c, {"area": args.area, "lat": None if args.unpin else args.lat, "lon": None if args.unpin else args.lon})
        w = r["where"]
        print(f"{args.area}: " + (f"{w['lat']}, {w['lon']}" + (" (pinned)" if w.get("pinned") else f" ({w.get('name')})") if w else "not found"))
        return 0
    elif c == "ics":
        r = call(url, c, {"ref": args.ref})
        print(f"written: {r['path']} (opening it imports it into the user's calendar app)")
        return 0
    elif c == "jd":
        raw = read_input(args)
        if not raw.strip():
            sys.exit("error: give the JD's text with --stdin or --file")
        r = call(url, "edit-role", {"ref": args.ref, "jd": raw})
    elif c == "fit":
        try:
            got = json.loads(read_input(args))
        except ValueError as e:
            sys.exit(f"error: that isn't valid JSON ({e})")
        r = call(url, "edit-role", {"ref": args.ref, "fit_ai": got})
        f = r["app"]["application"].get("fit_ai") or {}
        print(f"saved: {r['app']['application']['role']} fits {f.get('subset') or 'its resume'}: {f.get('score')}/100")
        return 0
    elif c in ("about", "fill"):
        raw = read_input(args)
        try:
            got = json.loads(raw)
        except ValueError as e:
            sys.exit(f"error: that isn't valid JSON ({e})")
        r = call(url, c, {"ref": args.ref, ("about" if c == "about" else "fields"): got})
        if r.get("kept"):
            print("left as the user set them: " + ", ".join(r["kept"]))
        if r.get("logo_error"):
            print("logo not saved: " + r["logo_error"] + "\n  not done: find another picture of it and send it as logo_url: its "
                  "campus or careers page on its hiring system (Moka, 北森…), Wikimedia, 百度百科, its app's store icon, "
                  "news photos of its sign. Tell the user it is missing only after several of these failed, naming them")
        if r.get("lang_error"):
            print("language: " + r["lang_error"])
        print("saved:")
        show_company(r["company"])
        if r.get("logo_look"):
            print(LOOK.format(path=r["logo_look"]))
        return 0
    elif c == "logo":
        r = call(url, "logo", {"ref": args.ref})
        if not r["logo"]:
            print(f"{r['company']}: no logo yet. Find its real logo on the web and send it as logo_url with `fill`.")
            return 0
        if r.get("problem"):
            print(f"{r['company']}: its logo won't do: {r['problem']}. Find another picture and send it as logo_url with `fill`.")
        elif not r.get("checked"):
            print(f"{r['company']}: not checked (the window isn't open). The file: {r['file']}")
        if r.get("look"):
            print(LOOK.format(path=r["look"]))
        return 0
    elif c in ("scan", "scan-route", "postings"):
        # a scan answers once every page is read: a slow site's route takes minutes (up to 2 per page), and giving
        # up sooner left it running in the window, so a retry read "already being scanned" as a stuck scan
        if c in ("scan", "scan-route"):
            print("scanning: a slow site can take several minutes; this waits for the answer", flush=True)
        if c == "scan":
            r = call(url, "scan", {"companies": args.companies}, timeout=SCAN_WAIT)
        else:
            raw = read_input(args)
            try:
                got = json.loads(raw)
            except ValueError as e:
                sys.exit(f"error: that isn't valid JSON ({e})")
            if c == "scan-route":
                r = call(url, c, {"ref": args.ref, "route": got}, timeout=SCAN_WAIT)
            else:
                rows = got.get("postings") if isinstance(got, dict) else got
                r = call(url, c, {"ref": args.ref, "postings": rows, "partial": args.partial})
        for x in r["scanned"]:
            if x.get("busy"):
                print(f"{x['company']}: still being scanned ({x.get('since', 0)} s so far), not stuck: its result shows "
                      "on the company once it ends. Wait and `show` it rather than scanning again or restarting")
            elif x.get("error"):
                print(f"{x['company']}: failed: {x['error']}" + (" (signed out: the user signs in with the button on its row)" if x.get("signed_out") else ""))
            elif "found" in x:
                print(f"{x['company']}: {x['found']} open, {x['new']} new, {x['closed']} closed, {x['changed']} changed"
                      + (f"; still needs: {x['needs']}" if x.get("needs") else ""))
                if x.get("short"):
                    got, want = x["short"]
                    print(f"  not done: the route read {got} different roles and the site says it lists {want}. Find "
                          "where the rest go missing (pages it stops before, a filter, two roles kept as one because "
                          "they share a title, a page that timed out), fix the route and send it again with "
                          "`scan-route`. Roles not read are not closed meanwhile.")
                if c == "scan-route":
                    for g in x.get("kin") or []:
                        print(f"  same system as others, likely: this route calls {', '.join(g['paths'])}, as the routes of "
                              f"{len(g['companies'])} other companies do ({', '.join(g['companies'][:8])}"
                              f"{' …' if len(g['companies']) > 8 else ''}; on {', '.join(g['sites'][:4])}). Tell the user in "
                              "one line: these companies are probably on one recruiting system, and one built-in scan "
                              "could read all of them with no AI and no route (as for 北森 and 飞书).")
                if c == "scan-route" and x.get("needs_page"):
                    pages = "; ".join(f"{p['url']} ({p['why']})" if p.get("why") else p["url"] for p in x["needs_page"])
                    print(f"  not done: these pages read only in the browser: {pages}. Every scan then opens them in a "
                          "browser, which is slow. Find the API the page gets its list from (its network requests) "
                          "and call it with fetch, returning {postings, total} from the JSON, with no document, "
                          "DOMParser, XMLHttpRequest or h.waitFor; send the route again. Only when no API gives the "
                          "list (it is in the page's HTML alone, or every call is signed by the page's code) keep "
                          "reading the page, and say so to the user in one line.")
                if c == "scan-route" and x.get("no_total"):
                    print("  not checked: no page of the route says how many roles the site lists. Return "
                          "`{postings, total}` with the number the site itself gives (its \"448 个职位\", or the "
                          "API's total_count) so every scan can tell a whole read from a part; send the route again.")
                if c == "postings" and x.get("needs") == "claude":
                    print("  not done: these postings were read by hand, so the next scan can't read the site. Record its "
                          "route with `scan-route` now; if no script can read it, tell the user which step failed and why")
            else:
                print(f"{x['company']}: needs {x.get('needs') or 'claude'} (no site could be read without you)")
        if r.get("company"):
            show_company(r["company"])
        return 0
    elif c == "no-list":
        evidence = "" if args.clear else read_input(args).strip()
        if not args.clear and not evidence:
            sys.exit("error: give the evidence with --stdin or --file (or --clear to take the mark off)")
        r = call(url, c, {"ref": args.ref, "url": args.url, "evidence": evidence})
        print(("recorded: " if evidence else "taken off: ") + args.url)
        show_company(r["company"])
        return 0
    elif c == "systems":
        gs = call(url, "systems", {})["systems"]
        if not gs:
            print("no API is called by the routes of several companies: every shared system has a built-in scan")
        for g in gs:
            print(f"{len(g['companies'])} companies call {', '.join(g['paths'])}: {', '.join(g['companies'])}")
            print(f"  on {', '.join(g['sites'])}")
        return 0
    elif c == "apply":
        r = call(url, "apply", {"ref": args.ref})
    elif c == "tracks":
        if args.stdin or args.file:
            try:
                got = json.loads(read_input(args))
            except ValueError as e:
                sys.exit(f"error: that isn't valid JSON ({e})")
            r = call(url, "tracks", {"tracks": got.get("tracks") if isinstance(got, dict) else got})
        else:
            r = call(url, "show-tracks", {})
        trs = r["settings"]["tracks"]
        if not trs:
            print("tracks: none (every posting counts)")
        if trs:
            print("(each track is shown to the user by its name; the id after it is for commands only: never say it to the user)")
        for tr in trs:
            print(f"「{tr.get('name') or '(no name)'}」 [{tr['id']}]: {', '.join(tr['keywords']) or '(no keywords)'}"
                  + (f"; not: {', '.join(tr['exclude'])}" if tr.get("exclude") else "")
                  + (f"; resume {tr['subset']}" if tr.get("subset") else "")
                  + (f"; only at: {', '.join(natures.label(x) for x in tr['natures'])}" if tr.get("natures") else ""))
        return 0
    elif c == "keywords":
        r = call(url, "keywords", {"keywords": args.keywords})
        print("keywords: " + (", ".join(r["settings"]["keywords"]) or "none (every posting counts)"))
        return 0
    elif c == "history":
        r = call(url, c, {"ref": args.ref})
        print("\n".join(r["lines"]) if r["lines"] else "no changes from chats yet")
        return 0
    elif c == "undo":
        r = call(url, c, {"change": args.change})
        e = r["entry"]
        print(f"undone {e['id']} ({e['cmd']} {e['name']}): " + ("it is gone again" if r["restored"] == ["*"] else
              "put back " + (", ".join(r["restored"]) or "nothing")) + (f"; changed since, so left as they are: {', '.join(r['kept'])}" if r["kept"] else ""))
        return 0
    else:   # sent
        r = call(url, "sent", {"ref": args.ref, **pick("subset")})["sent"]
        print(f"sent with {r['subset']} v{r['n']}: {', '.join(r['sent'])}" + (f"; {r['copied']} copied to career-ops" if r.get("copied") else ""))
        return 0
    print(r["text"] + ":")
    show_app(r["app"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
