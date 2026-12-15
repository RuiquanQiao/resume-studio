"""What the AI is told about interview preparation (docs/INTERVIEW.md): the note every chat gets, and the messages the
Interviews workspace's buttons send."""
from __future__ import annotations

from typing import Any

from core.i18n import t
from resume import prompts as rp

CLI_PATH = rp.SKILL_ROOT / "scripts" / "interviews.py"
HUNT = rp.SKILL_ROOT / "scripts" / "hunt.py"

# how each category is asked for, in the order the window lists them
CAT_WHAT = {
    "intro": "self-introduction: the one-minute and the three-minute versions, built for this role",
    "tech": "the technical fundamentals the role and the resume's skills invite (principles, trade-offs, a whiteboard question)",
    "behavior": "behavioural questions (teamwork, conflict, failure, pressure, learning something fast), answered in STAR order",
    "company": "about the company and the role: why them, why this role, what the user knows of their product and business",
    "reverse": "the questions the user asks at the end: specific to this team and role, never what the posting already says",
}


# where a mock interview's questions come from
MOCK_SCOPES = ("todo", "all", "new")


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
- `{j} tag <id> <number> --round "一面"` — mark a question of the interview as asked in a real round; on an entry's
  own question, add `asked: ["一面"]` to it in the resume data file.
- `{j} session <id> --stdin` — record a mock interview you ran: {{"items": [{{"q", "a" (what the user answered),
  "ref" (the bank question: "3", "3.0" or "EXP-002/1"), "score" (1-5), "feedback"}}], "score" (0-100), "summary"}}.
- `{j} record <id> --stdin` — record a real round the user told you about: {{"round", "at", "items": [{{"q", "a" (what
  they said), "went" (good | ok | poor), "feedback", "ref"}}], "notes" (the user's own words), "summary" (yours)}}.
- `{j} review <id> <record> --stdin` — your pass over a record the user wrote (`show` lists them, S3): {{"items":
  [{{"n": 0, "feedback", "ref"}}, …, {{"q", "a", "went"}} (no n: a question they forgot to note)], "summary"}}. The
  user's questions, answers and notes are kept as they are.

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
- Feedback is concrete: what the answer got right, what it missed (a number, the reason behind a decision, the result),
  and a better answer in a sentence or two, built from the user's own facts.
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


def mock_message(iv_id: str, info: dict, count: int, scope: str, entries: list[str], instruction: str = "") -> str:
    """A mock interview, run in the chat: one question at a time, then scored and recorded."""
    j = cli(info["data"])
    where = {
        "todo": t("questions from the bank (`{cmd}`, and the entries' own) that are not marked prepared, the ones marked "
                  "needs work first", cmd=f"{j} show {iv_id}"),
        "all": t("questions from the whole bank (`{cmd}`, and the entries' own), most likely first", cmd=f"{j} show {iv_id}"),
        "new": t("new questions of your own that are not in the bank yet, the way this interviewer would ask them"),
    }[scope]
    ents = "\n".join(f"- {x}" for x in entries) or "- " + t("(no entries)")
    return (t("Run a mock interview with me for {about}. You are the interviewer.", about=_about(info)) + "\n\n"
            + t("- Ask {n} questions: {where}. The entries this application goes out with:", n=count, where=where) + "\n" + ents + "\n"
            + t("- One question per message, as the interviewer would say it; never show a prepared answer. Wait for my "
                "answer. Then either follow up once or twice on what I said (as a real interviewer would: why, how do you "
                "know, what went wrong) or move on.") + "\n"
            + t("- After the last question, or as soon as I ask to end it: score each answer 1-5 with concrete feedback "
                "(compared with the prepared answer and the facts in my resume), give an overall score out of 100 and the "
                "three things to work on first, and record it all with `{cmd}`, each item with the `ref` of the bank "
                "question it was (none for a new one).", cmd=f"{j} session {iv_id} --stdin") + "\n"
            + t("- Add the new questions you asked to the bank (`add`), with an answer built from my facts.") + "\n"
            + t("Start now with the first question.")
            + rp._extra(instruction))


def review_message(iv_id: str, info: dict, rec: dict, instruction: str = "") -> str:
    """The AI's pass over the user's review of a real round."""
    j = cli(info["data"])
    rnd = rec.get("round") or t("a round")
    if not rec.get("items"):
        start = t("The record has no questions yet. Ask me in one message what I was asked and how I answered (in any "
                  "order, as much as I remember), and wait for my answer; then record each question as a new item.")
    else:
        start = t("Read the record with `{cmd}`.", cmd=f"{j} show {iv_id}")
    return (t("I am reviewing {round} of {about} (record {sid} of interview {id}).", round=rnd, about=_about(info),
              sid=rec["id"], id=iv_id) + " " + start + "\n\n"
            + t("1. With `{cmd}`, give each question feedback (what worked, what to say instead, built from my facts) and "
                "the `ref` of the bank question it matches; add the questions I mention that are not in the record yet; "
                "write a summary: what this round tested, how it went, what to prepare before the next one.",
                cmd=f"{j} review {iv_id} {rec['id']} --stdin") + "\n"
            + t("2. Every question I was asked goes into the bank, marked with the round: a new one with `add` (with "
                "\"asked\": [\"{round}\"] and a better answer from my facts), one already there with `{tag}`.",
                round=rnd, tag=f"{j} tag {iv_id} <number> --round \"{rnd}\"") + "\n"
            + t("Keep my own words in the record as they are.")
            + rp._extra(instruction))
