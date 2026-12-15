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
- **Categories**: self-introduction, experience deep-dives, technical basics, behavioural, company and role,
  and questions to ask the interviewer. The deep-dives are grouped by the resume's sections, because these
  are not alike. Work and projects come first and stay open, since interviewers drill into them most. Awards
  come next. Education comes last and is folded with the hint "seldom drilled into". It opens by itself
  once it has questions.
- **Each question** has an answer, follow-up questions nested to any depth, and a status: not prepared
  (the default, never written), needs work, or prepared. Only the user sets the status. The AI never does.
  A question can also carry `asked: ["一面", …]`, the rounds that really asked it. These tags are written
  by a review.
- **Records** (`sessions`) sit beside the questions, with ids `S1`, `S2`… that are never reused.
  - A **mock interview** is the AI's record: each question, what the user said, a 1–5 score, feedback,
    and the `ref` of the bank question it was. It also has a score out of 100 and a summary.
  - A **real round** is the user's record: the round's name, its date, each question with the answer
    given and how it went (went well / all right / badly), and notes.
  - A real round belongs to an application. The general preparation has none.
  - A review adds the AI's feedback beside the user's words and never replaces them
    (`interview/store.py merge_review`).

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

The middle column has three tabs: **Question bank**, **Mock interviews** and **Reviews**. Reviews is
hidden for the general preparation, since it has no real rounds.

- **Mock interviews**: choose how many questions (5 / 8 / 12) and where they come from (not prepared
  yet, the whole bank, or new questions). The AI then interviews the user in the chat, one question at a
  time, with follow-ups. **End and score** asks it to score and record. The button counts as done only
  when a new record has come in. The list below shows past mock interviews with their scores. Opening
  one shows each answer's score and feedback, with a link to its question in the bank.
- **Reviews**: lists the rounds booked in Applying. A past round opens its record and creates it on
  first open. A future round is greyed "Not yet held". A round that is already recorded shows
  "Reviewed". **Record another round** covers a round that was not booked.
  - On the right, the user types the questions, a rough answer to each, and how each went.
  - **Add to the question bank** files a question under a category, marked as asked in this round.
  - **Review it with the AI** asks the AI to comment on every answer, write what to prepare next, and
    tag or add the questions to the bank.
- A question in the bank shows its "Asked" badge and **How it went before**: its scores in mock
  interviews and how it went in real rounds.

### Linked both ways with Applying

- The top bar has **one** picker. It is searchable and grouped:
  - General preparation first.
  - Then the applications by status (interviewing, assessment, applied…), each with its status mark,
    whether or not it has an interview yet. Picking one that has none creates it.
  - Deleted applications whose interview was kept come last.
  - The menu beside the picker holds "Open the application" and "Delete this interview's preparation".
- Applying's progress table has an **Interview preparation** column: a bar with "n/N" for an
  application that has an interview, and "Prepare" for one that does not. Either opens the interview.
  The application's page has the same button.
- The application's status is one designed mark everywhere: the table, the page, the picker and the
  filters. It is a ring that fills as the application moves on: dashed when it is only saved, a quarter
  when applied, half at assessment, three quarters at interview, a tick at offer, a cross when rejected.
  Each status also has its own colour.

- **Hide answers** turns the page into practice: each answer stays covered until it is opened.
- The list's width is dragged at the gutter. A double-click resets it.
- In Resume, each entry ends with one line ("Interview questions: N questions, N prepared") and a button
  that opens the entry's questions here.

## The AI

All the actions go through the shared chat. The prompts are in `interview/prompts.py`.

- **Predict**: questions for this interview, from the job description and the subset's entries (their
  evidence folders included), with an optional focus typed beside the button. The button counts as done
  only when questions really came in (`docs/AI_BUTTON_CHECKS.md`).
- **Answer it / Follow up** on one question.
- **Mock interview** (`iv_mock`) and **Review** (`iv_review`) are described above.
- The AI writes through `scripts/interviews.py` (`list`, `show`, `add`, `follow`, `answer`, `tag`, `session`,
  `record`, `review`), never by editing
  the JSON by hand. `answer` refuses a question that already has an answer, so the user's words are
  never overwritten.
- Answers use facts from the resume and the fact layer only. Anything missing is left as `【待补充：…】`
  for the user to fill in.

## Phases

1. **Done**: the workspace, the store and API, the CLI, creating an interview from Applying, and the
   resume entry line.
2. **Done**: mock interviews, scored against the prepared answers and recorded.
3. **Done**: reviews of real rounds, fed back into the question bank as asked questions. Applying links
   to the interview through its column and the application's page. The interview picker is one grouped
   list.
