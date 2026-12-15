"""What the AI is told about interview preparation (docs/INTERVIEW.md): the note every chat gets, and the messages the
Interviews workspace's buttons send."""
from __future__ import annotations

from typing import Any

from core.i18n import t
from resume import prompts as rp

CLI_PATH = rp.SKILL_ROOT / "scripts" / "interview.py"
HUNT = rp.SKILL_ROOT / "scripts" / "hunt.py"

# how each category is asked for, in the order the window lists them
CAT_WHAT = {
    "intro": "self-introduction: the one-minute and the three-minute versions, built for this role",
    "tech": "the technical fundamentals the role and the resume's skills invite (principles, trade-offs, a whiteboard question)",
    "behavior": "behavioural questions (teamwork, conflict, failure, pressure, learning something fast), answered in STAR order",
    "company": "about the company and the role: why them, why this role, what the user knows of their product and business",
    "reverse": "the questions the user asks at the end: specific to this team and role, never what the posting already says",
}


def cli(data_path: str) -> str:
    return f'python "{CLI_PATH}" --data "{data_path}"'


def tools_note(data_path: str, interviews: Any) -> str:
    j = cli(data_path)
    n = len(interviews.all()) - 1
    cats = "\n".join(f"  - `{k}`: {v}" for k, v in CAT_WHAT.items())
    return f"""\
## Interview preparation

The window's Interviews workspace (Ctrl+5) holds the user's interview preparation: one interview per application of
the tracker ({n} so far), plus the general preparation `G` that needs no application. Each has a question bank, sorted
by category; the questions about one resume entry are not in it but on the entry itself (`interview` in the resume
data file, format in the skill), so they serve every application the entry goes out with.

- `{j} list` — every interview: id, application, how many questions.
- `{j} show <id>` — one interview's questions with their numbers (2 is the third question, 2.0 its first follow-up).
- `{j} add <id> --stdin` — add questions: a JSON list of {{"cat", "q", "a", "follow_ups": [{{"q", "a"}}]}} on stdin.
- `{j} follow <id> <number> --stdin` — add follow-ups to a question: a JSON list of {{"q", "a"}}.
- `{j} answer <id> <number> --stdin` — write the answer to a question that has none (the answer's text on stdin).

The categories (`cat`):
{cats}

An interview's application (`A3`) has the company, the role, its description and the booked rounds: read them with
`python "{HUNT}" --data "{data_path}" show A3`; never copy them into the interview.

Rules for every question and answer:
- Answers are what the user would say out loud, in the first person. Every fact, number and decision in one must come
  from the resume data file (bullets, notes, evidence) or what the user told you; where the facts run out, write a
  【to fill in: …】 placeholder saying what the user must supply. Never invent experience.
- Keep the questions already there and the user's own answers as they are; add, never rewrite, unless asked.
- Never set a question's status: only the user says how ready they are.
- Write in the language the user writes to you in.
"""


def _about(info: dict) -> str:
    if not info.get("app"):
        return t("the general preparation (no particular application): prepare from the resume as a whole, for the kind "
                 "of role it aims at")
    return t("the interview for {role} at {company} (application {app}; read its description and booked rounds with "
             "`{cmd}`)", role=info.get("role") or "?", company=info.get("company") or "?", app=info["app"],
             cmd=f'python "{HUNT}" --data "{info["data"]}" show {info["app"]}')


def predict_message(iv_id: str, info: dict, entries: list[str], instruction: str = "") -> str:
    """The whole interview: questions in every category, and the entries' own questions."""
    j = cli(info["data"])
    cats = "; ".join(f"`{k}`: {v}" for k, v in CAT_WHAT.items())
    ents = "\n".join(f"- {x}" for x in entries) or "- " + t("(no entries)")
    return (t("Predict the questions for {about}.", about=_about(info)) + "\n\n"
            + t("1. Add the questions an interviewer is most likely to ask to interview {id} with `{cmd}`, most likely "
                "first, each with an answer and the one or two follow-ups an interviewer would ask after hearing it "
                "(with answers too). Roughly 2 intro, 8 tech, 5 behavior, 4 company and 4 reverse questions, fewer where "
                "the role gives less to go on. The categories: {cats}.", id=iv_id, cmd=f"{j} add {iv_id} --stdin", cats=cats)
            + "\n"
            + t("2. For the entries an interviewer will drill into, add about 5 questions each to the entry's own "
                "`interview` in the resume data file (format in the skill), starting from what the resume claims "
                "(every bullet, number and technology), the reasons behind the decisions, the hardest problem and what "
                "they would do differently. These entries go out with this application:") + "\n" + ents + "\n"
            + t("Skip a question already there (in the interview or on the entry), even worded differently.") + " "
            + t("Answers follow the rules in the chat's note on interview preparation: facts only from the resume, "
                "【to fill in: …】 where they run out.")
            + rp._extra(instruction))


def probe_message(iv_id: str, info: dict, question: str, number: str, instruction: str = "") -> str:
    j = cli(info["data"])
    return (t("In {about}, the interviewer has just heard the answer to “{question}” (question {n} of interview {id}). "
              "Add 2 or 3 follow-ups they would ask next with `{cmd}`, each digging into that answer (why this way, what "
              "the alternatives were, how the user knows it worked, what went wrong), with answers.",
              about=_about(info), question=question, n=number, id=iv_id, cmd=f"{j} follow {iv_id} {number} --stdin")
            + rp._extra(instruction))


def answer_message(iv_id: str, info: dict, question: str, number: str, instruction: str = "") -> str:
    j = cli(info["data"])
    return (t("In {about}, write the answer to “{question}” (question {n} of interview {id}), which has none yet, with "
              "`{cmd}`.", about=_about(info), question=question, n=number, id=iv_id, cmd=f"{j} answer {iv_id} {number} --stdin")
            + rp._extra(instruction))


def for_role(info: dict) -> str:
    """An entry's question asked from an interview: what it is for."""
    if not info.get("app"):
        return ""
    return " " + t("These are for {about}: weigh what this role will drill into.", about=_about(info))
