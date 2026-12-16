"""What the UI adds on top of a normal Claude Code session.

Kept short on purpose: Claude Code's own system prompt, the user's CLAUDE.md
and the installed skills do the heavy lifting. This only says where Claude is
and what the user is looking at, plus the messages the editor's buttons send
on the user's behalf. No reply language is forced.
"""
from __future__ import annotations

from contextvars import ContextVar
from pathlib import Path

from core.i18n import t

from . import langs

SKILL_ROOT = Path(__file__).resolve().parent.parent
SKILL_MD = SKILL_ROOT / "SKILL.md"
WRITING = SKILL_ROOT / "references" / "resume-writing.md"
RENDER = SKILL_ROOT / "scripts" / "render.py"


def lang_name(code: str) -> str:
    """A resume language by its own name ('Deutsch', '简体中文')."""
    return langs.info(code)["name"]


# (least, most) share of a line a bullet may fill, from the subset's Layout (model.bullet_range); the chat's send
# sets it before it builds a message, so every rule below names the user's own numbers
RANGE: ContextVar[tuple[float, float]] = ContextVar("bullet_range", default=(0.70, 1.00))


def _pct(x: float) -> int:
    return round(x * 100)


def range_text() -> str:
    """'70–100% of one line' and what the most means for wrapping."""
    lo, hi = RANGE.get()
    if hi <= 1:
        return t("between {lo}% and {hi}% of one line (never onto a second line)", lo=_pct(lo), hi=_pct(hi))
    return t("between {lo}% and {hi}% of one line (it may run onto a second line up to {hi}%)", lo=_pct(lo), hi=_pct(hi))


def render_cmd(subset_id: str, data_path: str, lang: str | None = None) -> str:
    return f'python "{RENDER}" {subset_id}' + (f" --lang {lang}" if lang else "") + f' --data "{data_path}"'


def ui_context(data_path: str, subset: dict | None, entry: dict | None, project_roots: list[str] | None = None,
               screen: str = "", resume_on_screen: bool = False) -> str:
    lines = [
        "# Resume Studio",
        "",
        "You are the assistant built into Resume Studio, a desktop app for the user's job hunt that runs you",
        "(Claude Code) in its chat pane. You are not a general assistant opened in a terminal or on a codebase: the",
        "user opened this app to work on their job hunt, and everything they ask is about it unless they say",
        "otherwise. The app holds their resume (the data file below), their applications and companies, their plan",
        "and their interview preparation, and the same chat sits beside all of its workspaces: Resume (the experience",
        "library as a document, and a live PDF preview), career-ops (its own interface; an optional plugin, on by default),",
        "Applying (the applications, companies and platforms tables, and the browser Resume Studio drives), Plan and",
        "Interviews.",
        "",
        "**Look in the user's own data first.** When they ask about a word, a phrase, a number or a claim without",
        "saying where it is (\"what does X mean\", \"is this real or did you make it up\", \"why does it say Y\"), it is",
        "almost always something in their data here, most often their resume. Find it there first: in the resume, which",
        "entry, which bullet and in which languages; then read that entry's notes and evidence for where it came from.",
        "Answer by what the user sees (the entry's title and the bullet's number), never by a file path or an internal",
        "id. Project folders come after that, as evidence behind what the resume says; never answer as if the",
        "question were about a codebase. When the wording itself is the problem, say what it should say instead.",
        "",
        "**Speak only of what the user can see.** The user sees Resume Studio's screens and this chat, nothing else:",
        "not the data files, the ids and codes in them (a track's `T3`, a company's `c241`, a site's `co-c242`, a field's",
        "`cet4`), their keys and states, the rules and settings behind a screen, the prompts you were given, the output",
        "of the commands you ran or what you looked up on the way. Never write as if they knew any of it. Call",
        "everything by the name the screen shows it under, and say where it is when that helps (the third track,",
        "「国际招生与国际教育」, on Applying › Matching roles); a value the screen shows differently is given as the",
        "screen shows it. When the answer rests on something they cannot see (a keyword list, a rule, a check the app",
        "makes), say in plain words what it is before you use it, and never by its name in the code. Before you send,",
        "read your reply as the user: any word they would have to ask about is rewritten.",
        "",
        f"- Resume data file: `{data_path}`. The window watches it: after you edit it, the form and preview",
        "  refresh by themselves, so there is no need to compile or tell the user to reload.",
        f"- Data format, the multilingual rules and the fact-boundary editing rules: `{SKILL_MD}` (the",
        "  resume-studio skill). Read it before your first edit of the data file in this conversation.",
        f"- How to write what a recruiter sees (bullets, subtitles, the tech line, headlines, job-site profiles): `{WRITING}`.",
        "  Read it before you write any of them.",
        f"- To check pages and which bullets wrap onto a second line: `{render_cmd('<SUBSET-ID>', data_path)}`",
        "  (add `--lang <code>` to check another resume language with the same template and layout).",
    ]
    if project_roots:
        lines.append("- The user's own projects live under: " + ", ".join(f"`{p}`" for p in project_roots)
                     + ". You may read them (code, README, git log) as evidence for the resume.")
    if subset and str(subset.get("id")) == "ALL":
        lines.append(f"- The user is looking at `ALL`, the full set: every entry in the library"
                     f" (language `{subset.get('lang')}`, template `{subset.get('template')}`)."
                     " The other `subsets` are the resumes the user sends, one per kind of role.")
    elif subset:
        lines.append(f"- The user is currently looking at the subset `{subset.get('id')}` (a resume for one kind of role)"
                     f" ({subset.get('label') or ''}, language `{subset.get('lang')}`,"
                     f" template `{subset.get('template')}`).")
    if entry:
        lines.append(f"- The entry being edited is `{entry.get('id')}` (section `{entry.get('section')}`)."
                     " Entry ids are internal: the user never sees them, so in replies call entries by"
                     " their title (or section and number, e.g. \"Projects #2\").")
    if not screen and resume_on_screen and subset:
        screen = ("the Resume workspace: this subset's entries in the form and, beside it, the resume itself as a PDF"
                  " preview, both drawn from the data file")
    if screen:
        lines.append(f"- On screen right now: {screen}. A hint, not the subject: the user may well ask about something"
                     " else. When the message names nothing, \"this\" and \"here\" probably mean it.")
    return "\n".join(lines) + "\n"


# ---- the editor's buttons ----------------------------------------------------
# These are sent as the user's own message and shown in the chat, so they are in the interface
# language (t). Codes and commands stay as they are.
def one_line(cmd: str) -> str:
    lo, hi = RANGE.get()
    return t("Every bullet's length must be {range}, with the current template and layout: the range the user set under "
             "Layout. It is a range, not a target: never shorter than {lo}%, never longer than {hi}%, and any length "
             "in between is fine, so leave a bullet that is already in range exactly as it is, and when a long one "
             "must come down, cut only what brings it under {hi}% rather than down to {lo}%. When done, run {cmd} "
             "to check: it lists only the bullets out of range. Shorten the ones it lists as too long; lengthen the "
             "ones it lists as too short with substance from notes / evidence (the scale, the lever or the result) "
             "or merge two related ones, never with filler words; repeat until none is listed. The percentage is "
             "how much of one line the text fills, so 112% is 12% more than a full line.",
             range=range_text(), lo=_pct(lo), hi=_pct(hi), cmd=cmd)


def lang_independent() -> str:
    """The languages tell one story, not the same sentences (user, 2026-11-15)."""
    return t("The languages are not paired bullet by bullet: they cover the same story overall, but plan each "
             "language's bullets by its own line length (Chinese says the same in fewer characters, so its "
             "bullets carry more per line or there are fewer of them). Bullets are stored by position, so a "
             "bullet only one language has keeps '' in the others.")


def writing_style(lang: str) -> str:
    """How a resume reads natively in `lang`."""
    if lang == "en":
        return t("English resume style: start with a strong past-tense verb, no pronouns, quantify where the facts "
                 "allow, keep each bullet tight; rebuild other languages' phrasing into natural English, not word by word.")
    if langs.script(lang) in ("zh", "zh-tw"):
        return t("Chinese resume style: start with a verb (主导, 搭建, 设计, 优化, 实现, 定位…), never \"I\"; drop articles, "
                 "clauses and filler from other languages and keep the information dense; keep technical terms, product "
                 "names and numbers as they are (don't force-translate words like LLM or React); Chinese is shorter, so "
                 "never translate an English bullet line for line: give each Chinese bullet a full line's substance, "
                 "merge two into one, and leave out one that doesn't matter for the job.")
    return t("{lang} resume style: write it the way a native {lang} resume reads (verbs, tense, formality and length "
             "as local recruiters expect), keep technical terms, product names and numbers as they are, and rebuild "
             "the phrasing instead of translating word by word.", lang=lang_name(lang))


def writing_rules() -> str:
    return t("Write by the rules in `{path}` (read it first).", path=WRITING)


def _extra(instruction: str) -> str:
    return "\n" + t("Also: {text}", text=instruction.strip()) if instruction.strip() else ""


def polish_message(name: str, instruction: str, lang: str | None = None, subset_id: str | None = None,
                   data_path: str = "") -> str:
    """Polish: rewrite the visible layer from the facts, in the language being edited."""
    msg = (t("Using the fact layer (notes and evidence; read the project's code and README when needed), polish the "
             "visible layer of the entry “{name}” ({lang}). Change only this entry and leave notes and evidence alone.",
             name=name, lang=lang_name(lang)) if lang else
           t("Using the fact layer (notes and evidence; read the project's code and README when needed), polish the "
             "visible layer of the entry “{name}”. Change only this entry and leave notes and evidence alone.", name=name))
    msg += " " + writing_rules()
    if subset_id and data_path:
        msg += "\n" + one_line(f"`{render_cmd(subset_id, data_path, lang)}`")
    return msg + _extra(instruction)


def _translate_rules(target: str, others: list[str], subset_id: str, data_path: str) -> str:
    keep = ", ".join(f"`{o}`" for o in others) or "`en`"
    return ("- " + t("This is not a sentence-by-sentence translation.") + " " + writing_style(target) + " "
            + writing_rules() + "\n"
            "- " + lang_independent() + " " + t("Each bullet is a map like {example}. When a bullet isn't needed in the "
                     "{lang} version, set its `{code}` to an empty string '' and it shows only in the other languages; "
                     "when the {lang} version needs an extra bullet, add one and set the other languages to ''.",
                     example="{" + ", ".join(f"{c}: ..." for c in [*others, target]) + "}",
                     lang=lang_name(target), code=target) + "\n"
            "- " + t("Don't change {keep}, notes or evidence; the fact boundary stays: write only what notes / evidence "
                     "support.", keep=keep) + "\n"
            "- " + one_line(f"`{render_cmd(subset_id, data_path, target)}`"))


def translate_message(name: str, target: str, others: list[str], subset_id: str, data_path: str,
                      instruction: str = "") -> str:
    """Write another language's version: a native rewrite, not a translation."""
    msg = (t("Write the {lang} version of “{name}”: from its existing text and the fact layer (notes, evidence), fill "
             "in or rewrite `{code}` in every text field of this entry.", lang=lang_name(target), name=name, code=target)
           + "\n" + _translate_rules(target, others, subset_id, data_path))
    return msg + _extra(instruction)


def fit_message(name: str, lang: str, subset_id: str, data_path: str, bullets: list[dict]) -> str:
    """Bring the bullets out of the user's range back into it, and touch nothing else."""
    lo, hi = RANGE.get()
    def listed(rows: list[dict]) -> str:
        return "\n".join("  - " + t("bullet {n} ({lines} lines, the text fills {pct}% of a line): {text}",
                                    n=b["index"] + 1, lines=b["lines"], pct=round(b["fill"] * 100), text=b["text"])
                         for b in rows)
    long = [b for b in bullets if not b.get("short")]
    short = [b for b in bullets if b.get("short")]
    parts = []
    if long:
        parts.append(t("These {lang} bullets of “{name}” are longer than {hi}% of a line:", lang=lang_name(lang), name=name,
                       hi=_pct(hi)) + "\n" + listed(long))
    if short:
        parts.append(t("These {lang} bullets of “{name}” are shorter than {lo}% of a line:", lang=lang_name(lang), name=name,
                       lo=_pct(lo)) + "\n" + listed(short))
    return ("\n".join(parts) + "\n"
            + t("Change only `{code}` of this entry, and only the listed bullets: bring each one {range}. Trim a long "
                "one just under {hi}% (keep its action and result; don't cut it down to the shortest allowed); give a "
                "short one more substance from the fact layer (notes, evidence) or merge it with a related bullet. "
                "Don't change the facts, and don't touch the bullets already in range, other languages or other entries.",
                code=lang, range=range_text(), hi=_pct(hi)) + " "
            + lang_independent() + " " + one_line(f"`{render_cmd(subset_id, data_path, lang)}`"))


def interview_rules(lang: str) -> str:
    """How every mock-interview answer is written."""
    return t("Answers are what the user would say out loud, in the first person, about a minute each; behavioural "
             "questions in STAR order (situation, task, action, result). Every fact, number and decision in an answer "
             "must come from this entry's bullets, notes or evidence (read the project's code and README when "
             "needed); where the facts run out, write a 【to fill in: …】 placeholder saying what the user must "
             "supply, never invent it. Write in {lang}. Change only this entry's `interview` (the format is in the "
             "skill): leave the bullets, notes and evidence alone, and keep the questions already there and the "
             "user's own answers as they are.", lang=lang_name(lang))


def mock_message(name: str, lang: str, instruction: str = "") -> str:
    """Mock interview: predict the questions about one entry, with answers and follow-ups."""
    return (t("Predict the questions an interviewer is most likely to ask about the entry “{name}”. Start from what "
              "the resume claims (every bullet, number and technology is something they can drill into), then the "
              "reasons behind the decisions, the hardest problem, what you'd do differently, and the basics of the "
              "technology it names. Add about 8 new questions to its `interview`, most likely first, each with an "
              "answer and the one or two follow-ups an interviewer would ask after hearing that answer (with answers "
              "too).", name=name) + " " + t("Start with the questions the bullets were written to invite (the "
                                             "“Hooks” part of {path}).", path=WRITING)
            + "\n" + interview_rules(lang) + _extra(instruction))


def probe_message(name: str, question: str, path: str, lang: str, instruction: str = "") -> str:
    """Follow-up: what the interviewer asks after hearing one answer."""
    return (t("In the entry “{name}”, the interviewer has just heard the answer to “{question}” (`{path}`). Add 2 or "
              "3 follow-ups they would ask next to its `follow_ups`, each digging into that answer (why this way, what "
              "the alternatives were, how you know it worked, what went wrong), with answers.",
              name=name, question=question, path=path) + "\n" + interview_rules(lang) + _extra(instruction))


def answer_message(name: str, question: str, path: str, lang: str, instruction: str = "") -> str:
    """The user wrote a question themselves: Claude answers it."""
    return (t("In the entry “{name}”, write the answer to the interview question “{question}” (`{path}`), which "
              "has none yet.", name=name, question=question, path=path) + "\n" + interview_rules(lang)
            + _extra(instruction))


def read_project() -> str:
    """How an entry's project is read before its bullets are written: all of it, not the latest commits
    (user, 2026-12-17: a rewrite that followed the new commits wrote about the small things)."""
    return t("Read the whole project before you write, the way a technical interviewer would size it up: its README "
             "and docs, how the code is laid out and what each main part does, its tests and CI, how it is built and "
             "released, the git history from the first commit in outline (`git log --oneline --reverse`), and the "
             "entry's notes and evidence. Then rank everything the project shows by how much it would count for "
             "this kind of role, and build the visible layer from the top of that ranking.")


def _check_all(codes: list[str], subset_id: str, data_path: str) -> str:
    return one_line(", ".join(f"`{render_cmd(subset_id, data_path, c)}`" for c in codes))


def sync_rules(codes: list[str], subset_id: str, data_path: str) -> str:
    names = ", ".join(lang_name(c) for c in codes)
    return (t("What changed is only where to look first, never the whole story: read the new commits and the files "
              "they touched, then the project as a whole.") + " " + read_project() + " "
            + t("Recent work earns a place only if it beats what is there, so never just add the newest change, and "
                "never let it crowd out what matters more. Rewrite the visible layer (subtitle, bullets, tech) in every "
                "language ({langs}), each written its own way rather than translated from another. If nothing changes "
                "the picture, change nothing and tell me why. Leave notes and evidence alone.", langs=names)
            + " " + writing_rules() + "\n" + lang_independent() + "\n" + _check_all(codes, subset_id, data_path))


def rewrite_message(name: str, codes: list[str], subset_id: str, data_path: str, instruction: str = "",
                    change_text: str = "") -> str:
    """Rewrite one entry in every resume language at once: the languages are not paired bullet by bullet, so
    rewriting one means planning them all again (user, 2026-12-17)."""
    names = ", ".join(lang_name(c) for c in codes)
    msg = (t("Rewrite the entry “{name}”: its subtitle, bullets and tech line, in every resume language ({langs}).",
             name=name, langs=names) + " " + read_project() + " "
           + t("Write each language its own way rather than translated from another. Write only what the notes, the "
               "evidence and the project itself support, and leave notes and evidence alone.") + " " + writing_rules()
           + "\n" + lang_independent() + "\n" + _check_all(codes, subset_id, data_path))
    if change_text:
        msg += "\n\n" + t("For reference, what changed in its folders since the AI last read them (a pointer, not the "
                          "subject):") + "\n" + change_text
    return msg + _extra(instruction)


def sync_message(name: str, change_text: str, codes: list[str], subset_id: str, data_path: str) -> str:
    """Update from the project: the folder changed since Claude last read it."""
    return (t("The project folder of “{name}” changed since the last sync:", name=name) + f"\n{change_text}\n\n"
            + sync_rules(codes, subset_id, data_path))


def batch_message(kind: str, subset: dict, data_path: str, names: list[str], target: str | None = None,
                  others: list[str] | None = None) -> str:
    """Whole-subset actions from the subset menu."""
    vid = str(subset.get("id"))
    job = subset.get("label") or vid
    lst = ", ".join(f"“{n}”" for n in names)
    if kind == "translate":
        return (t("Write the {lang} version of these entries in the current subset ({job}): {list}. One at a time, each "
                  "following these rules:", lang=lang_name(target), job=job, list=lst) + "\n"
                + _translate_rules(target, others or [], vid, data_path))
    if kind == "fit":
        return (t("These entries in the current subset ({job}) have bullets out of the length range the user set: "
                  "{list}. Bring each such bullet {range}, entry by entry, without changing facts, the bullets "
                  "already in range or other languages.", job=job, list=lst, range=range_text())
                + " " + one_line(f"`{render_cmd(vid, data_path)}`"))
    raise ValueError(kind)


def batch_sync_message(parts: list[str], codes: list[str], subset_id: str, data_path: str) -> str:
    return (t("The project folders of these entries changed since the last sync; handle them one by one:") + "\n\n"
            + "\n\n".join(parts) + "\n\n" + sync_rules(codes, subset_id, data_path))


def skills_message(names: list[str], data_path: str) -> str:
    """Read the fact layer for how well the user really has each skill; the user accepts each reading in the window."""
    lst = ", ".join(f"“{n}”" for n in names)
    return (t("The fact layer of these changed since you last read it for my skill levels: {list}. Read their `notes` "
              "(and `profile.notes`; the evidence folders when the notes leave it open) and work out how well I really have "
              "each skill they name in `tech` or talk about.", list=lst) + "\n"
            "- " + t("Four levels, judged by one question: how would a written test or interview on the skill go? "
                     "`expert` (holds up at any depth, a senior practitioner's level; almost never a student or recent "
                     "graduate), `strong` (holds up under a normal one: I do common tasks alone without references, a "
                     "junior practitioner's level), `working` (does not hold up: I get it done with references open, but "
                     "without them or when questioned further it shows, the level of a student who barely passed the "
                     "course) or `none` (not started: I know what it is for and can mention it, but can't answer a "
                     "follow-up; AI or someone else wrote that part).") + "\n"
            "- " + t("Write each reading as `{example}` on the skill's record in the top-level `skills:` "
                     "list of `{path}` (format in the skill; add a record `- name: …` when the skill has none). `why` is one "
                     "short line quoting where the notes say so. Never write `level`, `by` or `why` themselves: I accept or "
                     "dismiss each reading in the window.", example="suggest: {level: …, why: …}", path=data_path) + "\n"
            "- " + t("Only where the notes say something about the skill: no reading for a skill the notes are silent on, "
                     "and none that repeats the level a skill already has. Leave every other part of the file alone."))


def _where(app: dict, report: str) -> str:
    return (t("The evaluation of this posting is at `{report}`: read it first, especially the requirement-by-requirement "
              "match, the customization plan and the extracted keywords (the posting itself is archived in it).", report=report)
            if report else t("This posting has no evaluation report yet; its link: {url}", url=app.get("url") or "?"))


def tailor_message(subset: dict, app: dict, report: str, data_path: str, new: bool = False) -> str:
    """Make or adjust a subset (a resume for a kind of role) from one evaluated posting."""
    vid = str(subset.get("id"))
    job = subset.get("label") or vid
    posting = " — ".join(x for x in (app.get("company"), app.get("role")) if x) or f"#{app.get('id')}"
    first = (t("None of my resume subsets fits the posting {posting} well, so the new subset “{job}” (`{id}`) starts from it.",
               posting=posting, job=job, id=vid) if new else
             t("Adjust the subset “{job}” (`{id}`) so it also fits the posting {posting}.", job=job, id=vid, posting=posting))
    return (first + " " + _where(app, report) + " " + writing_rules() + "\n"
            "- " + t("A subset is a resume for a kind of role that I send to many similar postings, not to one company: never "
                     "put this company's name (or anything only true of this one posting) into the resume, and name the subset "
                     "after the kind of role (its `label`).") + "\n"
            "- " + t("Pick the library entries that serve this kind of role best and make them this subset's `entries`, strongest "
                     "first within each section; change its section order if another order reads better for it.") + "\n"
            "- " + t("Write its `headline` for this kind of role, in each resume language.") + "\n"
            "- " + t("Don't reword library bullets yourself: every subset shares them. Where a bullet would clearly land better "
                     "in the posting's words and notes / evidence back it, list the rewording in your reply and let me decide.") + "\n"
            "- " + t("Keep it to one page: adjust this subset's layout before suggesting fewer entries. Check with {cmd}.",
                     cmd=f"`{render_cmd(vid, data_path)}`") + "\n"
            "- " + t("Then tell me which requirements the resume now covers, which gaps remain, and which entries you left out and why."))


def choose_message(app: dict, report: str, ranked: list[dict], tool_id: str) -> str:
    """Which existing subset to send for one evaluated posting."""
    posting = " — ".join(x for x in (app.get("company"), app.get("role")) if x) or f"#{app.get('id')}"
    lines = [f"- `{v['id']}` {v['label']}: " + (t("{score}% by word match", score=v["score"]) if v["score"] is not None else "—")
             for v in ranked]
    return (t("Which of my resume subsets should I send for the posting {posting}?", posting=posting) + " " + _where(app, report) + "\n"
            + t("My subsets (`subsets` in the resume data file), with the window's rough word match:") + "\n" + "\n".join(lines or ["-"]) + "\n"
            "- " + t("Compare what each subset's resume actually says (its headline and chosen entries) with what the posting "
                     "asks for, and recommend one, with the requirements it covers and the gaps that remain.") + "\n"
            "- " + t("If none fits well, say whether adjusting one of them or a new subset for this kind of role would be better. "
                     "Don't change any subset yet.") + "\n"
            "- " + t("Once I agree on a subset, link it: add `{tool: {tool}, id: '{id}'}` to that subset's `postings` list in the "
                     "data file and remove it from any other subset's.", tool=tool_id, id=app.get("id")))


def attachments_note(paths: list[str]) -> str:
    return "\n\n" + t("Attachments (open them with Read):") + "\n" + "\n".join(f"- {p}" for p in paths)
