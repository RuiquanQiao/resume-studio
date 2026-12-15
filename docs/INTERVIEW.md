# Interviews: one workspace for every interview's questions

## Why (2026-12-15)

- Interview questions used to live in a fold under each resume entry (the "mock interview"). That only
  covered questions about one entry. Self-introduction, technical basics, behavioural questions, "why us"
  and the questions to ask back were not covered, and nothing tied the questions to a particular
  application.
- Making it a plugin was considered and turned down. Plugins are data only (a manifest and a guide, no
  code) and are off by default. Interview practice needs its own screen, saving as you type, and AI
  follow-ups.
- So Interviews is a core workspace (Ctrl+5), level with Resume, Applying and Plan.

## The model

- **One interview per application.** It is made from Applying, either with the "Prepare for the
  interview" button on an application's page or from the row menu. It carries the company, the role, the
  job description, the next booked round and the subset the application goes out with.
- **General preparation** is always there. It holds questions that most interviews ask, prepared against
  the whole resume.
- **Categories**: self-introduction, experience deep-dives (one group per resume entry), technical basics,
  behavioural, company and role, and questions to ask the interviewer.
- **Each question** has an answer, follow-up questions nested to any depth, and a status: not prepared
  (the default, never written), needs work, or prepared. Only the user sets the status. The AI never does.

### Where the questions are kept

| Questions | Stored in | Why |
|---|---|---|
| About one resume entry | `resume.yaml`, the entry's `interview` list | the same experience is asked about in every interview, so its answers are reused |
| Everything else | `<data>/resume-studio-data/interview/interviews.json` | they belong to one application, or to the general preparation |

Interview ids (`I1`, `I2`…) are never reused. The general preparation is `G` and cannot be deleted.
Deleting an interview keeps the entries' questions.

## The screen

```
| chat (shared) | question list               | the question open                      |
|               | company / role, next round  | category · entry link                  |
|               | progress, Predict (+ focus) | the question (large, editable)         |
|               | filter: all / todo / weak / | status: not prepared / needs work /    |
|               |   ready, hide answers       |   prepared                             |
|               | groups by category, entries | your answer, AI: answer it / follow up |
|               |   one group each            | basis: the entry as the resume tells   |
|               |                             |   it + its fact layer, or the JD       |
|               |                             | follow-ups, nested                     |
```

- The top bar picks the interview (searchable when there are more than six), starts one for an
  application that has none yet, and holds a menu with "open the application" and "delete".
- **Hide answers** turns the page into practice: each answer stays covered until it is opened.
- The list's width is dragged at the gutter. A double-click resets it.
- In Resume, each entry ends with one line ("Interview questions: N questions, N prepared") and a button
  that opens the entry's questions here.

## The AI

All three actions go through the shared chat. The prompts are in `interview/prompts.py`.

- **Predict**: questions for this interview, from the job description and the subset's entries (their
  evidence folders included), with an optional focus typed beside the button. The button counts as done
  only when questions really came in (`docs/AI_BUTTON_CHECKS.md`).
- **Answer it / Follow up** on one question.
- The AI writes through `scripts/interview.py` (`list`, `show`, `add`, `follow`, `answer`), never by editing
  the JSON by hand. `answer` refuses a question that already has an answer, so the user's words are
  never overwritten.
- Answers use facts from the resume and the fact layer only. Anything missing is left as `【待补充：…】`
  for the user to fill in.

## Phases

1. **Done**: the workspace, the store and API, the CLI, creating an interview from Applying, and the
   resume entry line.
2. Mock interview mode: the AI asks one question at a time, listens to the answer, follows up and scores
   it against the prepared answer.
3. Review after each round: the questions actually asked, what went well and what did not, fed back into
   the question bank.
