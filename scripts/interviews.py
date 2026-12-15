"""Read and write the user's interview preparation from Claude Code (docs/INTERVIEW.md). The window needn't be open:
the interviews are a file in the data folder, and an open window shows every change by itself.

    python scripts/interviews.py list
    python scripts/interviews.py show I2                      # or the application's id: show A3
    python scripts/interviews.py add I2 --stdin <<'JSON'      # questions: [{"cat", "q", "a", "follow_ups": [{"q", "a"}]}]
    python scripts/interviews.py follow I2 3 --stdin           # follow-ups of question 3 (3.0: of its first follow-up)
    python scripts/interviews.py answer I2 3.1 --stdin         # the answer of a question that has none, as plain text
    python scripts/interviews.py tag I2 3 --round 一面          # asked in a real round
    python scripts/interviews.py session I2 --stdin           # a mock interview: {"items": [{q, a, ref, score, feedback}], score, summary}
    python scripts/interviews.py record I2 --stdin            # a real round: {round, at, items: [{q, a, went, feedback, ref}], notes, summary}
    python scripts/interviews.py review I2 S3 --stdin         # feedback on the user's record: {"items": [{"n": 0, feedback, ref}, {q, a, went}], summary}

The categories: intro, tech, behavior, company, reverse. The questions about one resume entry go on the entry itself
(`interview` in the resume data file), not here. Options: --data PATH (default: $RESUME_STUDIO_DATA, else the file the
window last opened). Standard library only, no venv needed.
"""
from __future__ import annotations

import argparse
import json
import sys

from _bootstrap import PREFS_DIR, guard_args, read_input, resolve_data

from core import i18n
from core.store import data_dirs
from interview.store import CATS, GENERAL, Interviews, count, node

STATUS_WORDS = {"todo": "", "weak": " [needs work]", "ready": " [ready]"}


def lines(items: list, prefix: str = "", depth: int = 0) -> list[str]:
    out = []
    for i, q in enumerate(items):
        n = f"{prefix}{i}"
        pad = "  " * depth
        cat = f"({q['cat']}) " if q.get("cat") else ""
        asked = f" [asked: {', '.join(q['asked'])}]" if q.get("asked") else ""
        out.append(f"{pad}{n}. {cat}{q.get('q') or '(no question)'}{STATUS_WORDS.get(q.get('status') or 'todo', '')}{asked}")
        a = (q.get("a") or "").strip()
        out.append(f"{pad}   A: {a if a else '(no answer yet)'}")
        out += lines(q.get("follow_ups") or [], n + ".", depth + 1)
    return out


def session_lines(sessions: list) -> list[str]:
    out = []
    for s in sessions:
        head = f"{s['id']}  {'mock interview' if s['kind'] == 'mock' else 'real round'}"
        head += f"  {s.get('round') or ''}  {s.get('at') or ''}" + (f"  score {s['score']}/100" if s.get("score") is not None else "")
        out.append(head.rstrip())
        if s.get("notes"):
            out.append(f"   the user's notes: {s['notes']}")
        if s.get("summary"):
            out.append(f"   summary: {s['summary']}")
        for i, it in enumerate(s.get("items") or []):
            tags = " ".join(x for x in (f"ref {it['ref']}" if it.get("ref") else "", f"score {it['score']}/5" if it.get("score") else "",
                                         f"went {it['went']}" if it.get("went") else "") if x)
            out.append(f"   {i}. {it.get('q') or '(no question)'}" + (f"  [{tags}]" if tags else ""))
            out.append(f"      A: {it.get('a') or '(not noted)'}")
            if it.get("feedback"):
                out.append(f"      feedback: {it['feedback']}")
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--data")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list")
    p = sub.add_parser("show"); p.add_argument("ref")
    for name in ("add", "follow", "answer", "session", "record", "review"):
        p = sub.add_parser(name); p.add_argument("ref")
        if name in ("follow", "answer", "review"):
            p.add_argument("number")
        p.add_argument("--stdin", action="store_true"); p.add_argument("--file")
    p = sub.add_parser("tag"); p.add_argument("ref"); p.add_argument("number"); p.add_argument("--round", required=True)
    args = ap.parse_args()
    guard_args()
    i18n.set_lang(i18n.Prefs(PREFS_DIR).ui_lang())
    ivs = Interviews(data_dirs(resolve_data(args.data))[0])

    try:
        if args.cmd == "list":
            for iv in ivs.all():
                what = "general preparation" if iv["id"] == GENERAL else f"application {iv['app']}"
                print(f"{iv['id']}  {what}  {count(iv['questions'])} questions and follow-ups")
            return 0
        iv = ivs.get(args.ref)
        if args.cmd == "show":
            print(f"{iv['id']}  " + ("general preparation" if iv["id"] == GENERAL else f"application {iv['app']}"))
            print("\n".join(lines(iv["questions"])) or "(no questions yet)")
            if iv.get("sessions"):
                print("\nRecords (mock interviews and real rounds):")
                print("\n".join(session_lines(iv["sessions"])))
            return 0
        if args.cmd == "tag":
            q = node(iv["questions"], args.number)
            ivs.edit(iv["id"], args.number, {"asked": [*(q.get("asked") or []), args.round]})
            print(f"tagged {args.number}: asked in {args.round}")
            return 0
        raw = read_input(args)
        if not raw.strip():
            sys.exit("error: send it on stdin (--stdin) or in a file (--file)")
        if args.cmd == "answer":
            q = node(iv["questions"], args.number)
            if (q.get("a") or "").strip():
                sys.exit("error: that question has an answer already; the user's answers are kept as they are")
            ivs.edit(iv["id"], args.number, {"a": raw.strip()})
            print("answered")
            return 0
        try:
            items = json.loads(raw)
        except ValueError as e:
            sys.exit(f"error: send a JSON list ({e})")
        if args.cmd in ("session", "record", "review"):
            if not isinstance(items, dict):
                sys.exit("error: send a JSON object with items")
            if args.cmd == "review":
                ivs.review(iv["id"], args.number, items)
                print(f"reviewed {args.number}")
            else:
                rec = ivs.add_session(iv["id"], items, kind="mock" if args.cmd == "session" else "real")
                print(f"recorded {rec['id']}: {len(rec['items'])} questions")
            return 0
        if isinstance(items, dict):
            items = [items]
        n = ivs.add(iv["id"], items, args.number if args.cmd == "follow" else None)
        print(f"added {n}; interview {iv['id']} now has {count(ivs.get(iv['id'])['questions'])} questions and follow-ups")
        return 0
    except (KeyError, ValueError) as e:
        sys.exit("error: " + str(e).strip("'\"") + (f" (categories: {', '.join(CATS)})" if "categor" in str(e) else ""))


if __name__ == "__main__":
    sys.exit(main())
