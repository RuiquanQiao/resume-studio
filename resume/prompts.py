"""What the UI adds on top of a normal Claude Code session.

Kept short on purpose: Claude Code's own system prompt, the user's CLAUDE.md
and the installed skills do the heavy lifting. This only says where Claude is
and what the user is looking at, plus the messages the editor's buttons send
on the user's behalf. No reply language is forced on a typed message.
"""
from __future__ import annotations

from contextvars import ContextVar
from pathlib import Path

from core import i18n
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
        return f"between {_pct(lo)}% and {_pct(hi)}% of one line (never onto a second line)"
    return f"between {_pct(lo)}% and {_pct(hi)}% of one line (it may run onto a second line up to {_pct(hi)}%)"


def render_cmd(subset_id: str, data_path: str, lang: str | None = None) -> str:
    return f'python "{RENDER}" {subset_id}' + (f" --lang {lang}" if lang else "") + f' --data "{data_path}"'


# Every task here, typed or a button's, answers for the whole resume (2026-12-17: a rewrite ended with
# the one-page check not run while 4 bullets were too short; whatever part is worked on, the whole must stay right)
WHOLE_RESUME = """**You answer for the whole resume, not only the part you were asked to change.** Every task here,
typed or started by a button, is one piece of the resume the user sends, and when you stop it must still be right in
every language you touched: a subset on one page (`ALL`, the full set, may run longer), every bullet within the
length range the user set under Layout, and the line with the subtitle and tech keywords (in Classic; the tech line
in other templates) filling at least that range's least and never past one line. The range holds experience,
internship and project entries (sections that fit, per section); education, awards and the like are short by
nature and are never padded to reach it. So after any change to the data
file, run the check command below for the subset on screen in each language you changed. It prints the pages and
every bullet or line under a title out of range. Fix what your
change put out of order, within what the task lets you change: the wording you were asked to write, then the
subset's layout (never drop entries from a subset yourself). Name in one line anything wrong that the task did not
let you touch. A check you did not run is work not done: never end with "I didn't check X" or "not sure whether Y";
run it, or show with evidence why it cannot be run. After a button's task the window runs the same check itself and
sends back whatever is still wrong."""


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
        WHOLE_RESUME,
        "",
        f"- Resume data file: `{data_path}`. The window watches it: after you edit it, the form and preview",
        "  refresh by themselves, so there is no need to compile or tell the user to reload.",
        f"- Data format, the multilingual rules and the fact-boundary editing rules: `{SKILL_MD}` (the",
        "  resume-studio skill). Read it before your first edit of the data file in this conversation.",
        f"- How to write what a recruiter sees (bullets, subtitles, the tech line, headlines, job-site profiles): `{WRITING}`.",
        "  Read it before you write any of them.",
        f"- The check: `{render_cmd('<SUBSET-ID>', data_path)}` (add `--lang <code>` for each other resume language;",
        "  same template and layout). It prints the page count, every bullet out of the Layout range and every",
        "  line under a title out of order (the subtitle and tech line among them).",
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
# A button's message works like a slash command: the chat shows only its name and what the user typed in the box
# (resume/api.py `shown`), and this text goes to the agent. So it is written for the agent, in English, short, and
# leans on the skill (SKILL.md), the writing rules and WHOLE_RESUME above rather than repeating them
# (2026-12-17: the prompt of a rewrite had grown far longer than the task needs). The agent replies in the interface language.
def reply_in() -> str:
    return f"Reply in {i18n.UI_LANGS.get(i18n.current(), 'English')}."


def writing_rules() -> str:
    return f"Write by the rules in `{WRITING}` (read it first)."


def check_line(codes: list[str], subset_id: str, data_path: str) -> str:
    """The length rule and the check, in the user's own numbers."""
    lo, hi = RANGE.get()
    cmds = ", ".join(f"`{render_cmd(subset_id, data_path, c)}`" for c in (codes or [None]))
    return (f"Every bullet must fill {range_text()}: a range, not a target, so leave a bullet already in range as it is,"
            f" bring a long one just under {_pct(hi)}% rather than down to {_pct(lo)}%, and lengthen a short one with"
            f" substance from the notes / evidence (scale, the lever, the result) or by merging two related ones, never"
            f" with filler. The line with the subtitle and tech keywords (Classic; the tech line in other templates)"
            f" fills {_pct(lo)}% to 100% of one line, never onto a second: adjust the subtitle or the keywords, never"
            f" with trivial keywords as filler. The range holds experience, internship and project entries only;"
            f" never pad an education or award entry."
            f" Check with {cmds} and repeat until it lists nothing and the resume is one page.")


def lang_independent() -> str:
    """The languages tell one story, not the same sentences (2026-11-15)."""
    return ("The languages are not paired bullet by bullet: they tell the same story overall, but each language's "
            "bullets are planned by its own line length (Chinese says the same in fewer characters, so its bullets "
            "carry more per line or there are fewer of them). Bullets are stored by position: a bullet only one "
            "language has keeps '' in the others.")


def writing_style(lang: str) -> str:
    """How a resume reads natively in `lang`."""
    if lang == "en":
        return ("English style: a strong past-tense verb first, no pronouns, numbers where the facts allow, "
                "rebuilt as natural English rather than translated word by word.")
    if langs.script(lang) in ("zh", "zh-tw"):
        return ("Chinese style: a verb first (主导, 搭建, 设计, 优化, 实现, 定位…), never \"I\", dense, technical terms, "
                "product names and numbers kept as they are; never translate an English bullet line for line: give "
                "each Chinese bullet a full line's substance, merge two into one, leave out one that doesn't matter.")
    return (f"{lang_name(lang)} style: as a native {lang_name(lang)} resume reads (verbs, tense, formality, length), "
            "technical terms, product names and numbers kept as they are, rebuilt rather than translated.")


def _extra(instruction: str) -> str:
    return f"\nThe user adds: {instruction.strip()}" if instruction.strip() else ""


def _end(instruction: str = "") -> str:
    return _extra(instruction) + "\n" + reply_in()


def polish_message(name: str, instruction: str, lang: str | None = None, subset_id: str | None = None,
                   data_path: str = "") -> str:
    """Polish: rewrite the visible layer from the facts, in the language being edited."""
    msg = (f"Polish the visible layer of the entry “{name}”" + (f" in {lang_name(lang)} (`{lang}`)" if lang else "")
           + " from its fact layer (notes, evidence; the project's code and README when needed). Change only this "
           "entry" + (" and this language" if lang else "") + "; leave notes and evidence alone. " + writing_rules())
    if subset_id and data_path:
        msg += "\n" + check_line([lang] if lang else [], subset_id, data_path)
    return msg + _end(instruction)


def translate_message(name: str, target: str, others: list[str], subset_id: str, data_path: str,
                      instruction: str = "") -> str:
    """Write another language's version: a native rewrite, not a translation."""
    keep = ", ".join(f"`{o}`" for o in others) or "`en`"
    return (f"Write the {lang_name(target)} version of “{name}”: fill in or rewrite `{target}` in every text field of "
            f"this entry, from its existing text and its fact layer. This is not a sentence-by-sentence translation. "
            f"{writing_style(target)} {writing_rules()}\n{lang_independent()} A bullet the {lang_name(target)} version "
            f"doesn't need gets `{target}: ''`; an extra one it needs gets '' in the other languages. Don't change "
            f"{keep}, notes or evidence; write only what the fact layer supports.\n"
            + check_line([target], subset_id, data_path) + _end(instruction))


def fit_message(name: str, lang: str, subset_id: str, data_path: str, bullets: list[dict],
                lines: list[dict] | None = None) -> str:
    """Bring the bullets out of the user's range back into it, and the lines under the title (service.meta_report),
    and touch nothing else."""
    def listed(rows: list[dict]) -> str:
        return "\n".join(f"  - bullet {b['index'] + 1} ({b['lines']} lines, the text fills {round(b['fill'] * 100)}% "
                         f"of a line): {b['text']}" for b in rows)
    lo, hi = RANGE.get()
    long = [b for b in bullets if not b.get("short")]
    short = [b for b in bullets if b.get("short")]
    parts = []
    if long:
        parts.append(f"These {lang_name(lang)} bullets of “{name}” are longer than {_pct(hi)}% of a line:\n" + listed(long))
    if short:
        parts.append(f"These {lang_name(lang)} bullets of “{name}” are shorter than {_pct(lo)}% of a line:\n" + listed(short))
    for m in lines or []:
        what = "The line with its subtitle and tech keywords" if m["kind"] == "tech" else "A line under its title"
        state = f"fills only {round(m['fill'] * 100)}% of a line" if m["short"] else \
            f"runs past one line ({m['lines']} lines, {round(m['fill'] * 100)}% of a line)"
        goal = f"to {_pct(lo)}–100% of one line" if m["kind"] == "tech" else "onto one line"
        parts.append(f"{what} {state} in {lang_name(lang)}; bring it {goal} by changing its subtitle or tech keywords "
                     "(by the writing rules: no trivial keywords as filler).")
    return ("\n".join(parts) + f"\nChange only `{lang}` of this entry, and only what is listed; don't change the "
            "facts, and don't touch the bullets already in range, other languages or other entries. "
            + lang_independent() + "\n" + check_line([lang], subset_id, data_path) + _end())


def read_project() -> str:
    """How an entry's project is read before its bullets are written: all of it, not the latest commits
    (2026-12-17: a rewrite that followed the new commits wrote about the small things)."""
    return ("Read the whole project first, as a technical interviewer sizing it up: README and docs, the code's layout "
            "and what each main part does, tests and CI, build and release, the git history in outline from the first "
            "commit (`git log --oneline --reverse`), and the entry's notes and evidence. Rank what it shows by how much "
            "it counts for this kind of role, and build the visible layer from the top of that ranking.")


def _every_language(codes: list[str]) -> str:
    return (f"Rewrite the visible layer (subtitle, bullets, tech line) in every resume language "
            f"({', '.join(lang_name(c) for c in codes)}), each written its own way rather than translated from another, "
            "and only what the notes, the evidence and the project itself support; leave notes and evidence alone.")


def sync_rules(codes: list[str], subset_id: str, data_path: str) -> str:
    return ("What changed is where to look first, never the whole story: read the new commits and the files they "
            "touched, then the project as a whole. " + read_project() + " Recent work earns a place only if it beats "
            "what is there: never just add the newest change. " + _every_language(codes) + " If nothing changes the "
            "picture, change nothing and say why. " + writing_rules() + "\n" + lang_independent() + "\n"
            + check_line(codes, subset_id, data_path))


def rewrite_message(name: str, codes: list[str], subset_id: str, data_path: str, instruction: str = "",
                    change_text: str = "") -> str:
    """Rewrite one entry in every resume language at once: the languages are not paired bullet by bullet, so
    rewriting one means planning them all again (2026-12-17)."""
    msg = (f"Rewrite the entry “{name}”. " + read_project() + " " + _every_language(codes) + " " + writing_rules()
           + "\n" + lang_independent() + "\n" + check_line(codes, subset_id, data_path))
    if change_text:
        msg += "\n\nFor reference, what changed in its folders since the AI last read them (a pointer, not the subject):\n" + change_text
    return msg + _end(instruction)


def sync_message(name: str, change_text: str, codes: list[str], subset_id: str, data_path: str) -> str:
    """Update from the project: the folder changed since Claude last read it."""
    return (f"The project folder of “{name}” changed since the last sync:\n{change_text}\n\n"
            + sync_rules(codes, subset_id, data_path) + _end())


def batch_message(kind: str, subset: dict, data_path: str, names: list[str], target: str | None = None,
                  others: list[str] | None = None) -> str:
    """Whole-subset actions from the subset menu."""
    vid = str(subset.get("id"))
    job = subset.get("label") or vid
    lst = ", ".join(f"“{n}”" for n in names)
    if kind == "translate":
        keep = ", ".join(f"`{o}`" for o in others or []) or "`en`"
        return (f"Write the {lang_name(target)} version of these entries in the subset {job}, one at a time: {lst}. "
                f"Fill in or rewrite `{target}` in every text field; not a sentence-by-sentence translation. "
                f"{writing_style(target)} {writing_rules()}\n{lang_independent()} Don't change {keep}, notes or "
                f"evidence.\n" + check_line([target], vid, data_path) + _end())
    if kind == "fit":
        return (f"These entries in the subset {job} have bullets out of the length range the user set: {lst}. Bring "
                "each such bullet into range, entry by entry, without changing facts, the bullets already in range or "
                "other languages.\n" + check_line([], vid, data_path) + _end())
    raise ValueError(kind)


def batch_sync_message(parts: list[str], codes: list[str], subset_id: str, data_path: str) -> str:
    return ("The project folders of these entries changed since the last sync; handle them one by one:\n\n"
            + "\n\n".join(parts) + "\n\n" + sync_rules(codes, subset_id, data_path) + _end())


def skills_message(names: list[str], data_path: str) -> str:
    """Read the fact layer for how well the user really has each skill; the user accepts each reading in the window."""
    lst = ", ".join(f"“{n}”" for n in names)
    return (f"The fact layer of these changed since you last read it for my skill levels: {lst}. Read their `notes` "
            "(and `profile.notes`; the evidence folders when the notes leave it open) and work out how well I really "
            "have each skill they name in `tech` or talk about.\n"
            "- Four levels, judged by how a written test or interview on the skill would go: `expert` (holds up at any "
            "depth, a senior practitioner; almost never a student or recent graduate), `strong` (holds up under a "
            "normal one: common tasks alone without references, a junior practitioner), `working` (gets it done with "
            "references open, but it shows when questioned further; a student who barely passed the course) or "
            "`none` (knows what it is for, can't answer a follow-up; AI or someone else wrote that part).\n"
            f"- Write each reading as `suggest: {{level: …, why: …}}` on the skill's record in the top-level `skills:` "
            f"list of `{data_path}` (format in the skill; add `- name: …` when the skill has none). `why` is one short "
            "line quoting where the notes say so. Never write `level`, `by` or `why` themselves: I accept or dismiss "
            "each reading in the window.\n"
            "- Only where the notes say something about the skill, and none that repeats the level it already has. "
            "Leave every other part of the file alone." + _end())


def interview_rules(lang: str) -> str:
    """How every mock-interview answer is written."""
    return ("Answers are what the user would say out loud, in the first person, about a minute each; behavioural "
            "questions in STAR order. Every fact, number and decision in an answer must come from this entry's "
            "bullets, notes or evidence (the project's code and README when needed); where the facts run out, write "
            f"a placeholder such as 【待补充：…】 saying what the user must supply, never invent it. Write in "
            f"{lang_name(lang)}. Change only this entry's `interview` (format in the skill): leave the bullets, notes "
            "and evidence alone, and keep the questions already there and the user's own answers.")


def mock_message(name: str, lang: str, instruction: str = "") -> str:
    """Mock interview: predict the questions about one entry, with answers and follow-ups."""
    return (f"Predict the questions an interviewer is most likely to ask about the entry “{name}”: first what the "
            "resume claims (every bullet, number and technology can be drilled into; start with the questions the "
            f"bullets were written to invite, the “Hooks” part of `{WRITING}`), then the reasons behind the decisions, "
            "the hardest problem, what you'd do differently, and the basics of the technology it names. Add about 8 "
            "new questions to its `interview`, most likely first, each with an answer and the one or two follow-ups "
            "an interviewer would ask next (with answers).\n" + interview_rules(lang) + _end(instruction))


def probe_message(name: str, question: str, path: str, lang: str, instruction: str = "") -> str:
    """Follow-up: what the interviewer asks after hearing one answer."""
    return (f"In the entry “{name}”, the interviewer has just heard the answer to “{question}” (`{path}`). Add 2 or 3 "
            "follow-ups they would ask next to its `follow_ups`, each digging into that answer (why this way, the "
            "alternatives, how you know it worked, what went wrong), with answers.\n" + interview_rules(lang)
            + _end(instruction))


def answer_message(name: str, question: str, path: str, lang: str, instruction: str = "") -> str:
    """The user wrote a question themselves: Claude answers it."""
    return (f"In the entry “{name}”, write the answer to the interview question “{question}” (`{path}`), which has "
            "none yet.\n" + interview_rules(lang) + _end(instruction))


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
