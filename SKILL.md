---
name: resume-studio
description: Resume builder with its own window. An experience library with a private fact layer, subsets of it per kind of role (each with its own version history), LaTeX templates, a live one-page preview and PDF export, all in one resume.yaml that the user edits in the window while Claude reads and writes the same file. Resumes can be written in any number of languages; the interface speaks the user's language. Use when the user wants to make or edit a resume / CV, open the resume window, mentions resume studio or resume.yaml, the experience library, exporting a resume PDF, fitting a resume on one page, polishing an entry, or updating their LinkedIn / BOSS直聘 or any other job-site profile from the resume (the Applying workspace drives its own browser), or tracking applications, companies and 网申 sign-ups. Triggers also on 简历, 改简历, 经历库, 履歴書, 이력서, Lebenslauf, CV.
---

# Resume Studio

A skill with a window: the user edits and previews in a local page, and Claude edits `resume.yaml`
directly. Both sides change the same file; the window watches it and refreshes and re-renders by itself.

`<skill>` below is the folder this SKILL.md is in.

## When invoked

- **`/resume-studio` with no arguments**, or the user asks to open the resume window: don't ask
  anything first. Open the window (next section), say it is open, and stop there.
- **`/resume-studio <task>`**, e.g. `/resume-studio polish QuizLoom` or `/resume-studio fit SUB-001 on one
  page`: edit `resume.yaml` following the rules below. If the window is open it refreshes by itself;
  there is no need to open it.
- Data file: the one the user names (add `--data`); otherwise the one last opened in the window
  (`"data"` in `~/.resume-studio/prefs.json`); otherwise `Documents/Resume Studio/resume.yaml`. The
  scripts resolve this the same way when `--data` is left out. Never edit a `resume.yaml` just
  because the current directory happens to have one.
- Reply in the language the user writes in.

## Opening the window

Users normally double-click `<skill>/Resume Studio.exe` (or its Start pin). To open it for them, run
this with the Bash tool and `run_in_background: true`:

```bash
python "<skill>/scripts/studio.py" --window
```

- The window is its own process: it stays open when the session ends or the user switches accounts.
- If a window for the same data file is already open, the script only brings it to the front. Calling
  it again is safe.
- A missing data file is created as an empty skeleton in the computer's language (resume language and
  default section titles). For another file add `--data <absolute path>`; it applies to this run only.
  In the window, Settings → Data shows the file and opens or starts another one (remembered).
- Without a desktop (or when the user asks for the browser) drop `--window`: it opens in the browser
  and prints `UI running at http://...`.
- Every dependency lives in `<skill>/.venv` and pip's cache in `<skill>/.cache`; the first run creates
  them and touches nothing global. LaTeX needs `xelatex` on the system (TeX Live or MiKTeX).
- The window's language follows the computer (English, 简体中文, 日本語, 한국어, Español, Français,
  Deutsch; others fall back to English). The user can pick another in Settings (the gear in the top
  bar, Ctrl+,). That choice belongs to the computer and lives in `~/.resume-studio/prefs.json`, not in resume.yaml.

## The chat in the window is Claude Code

The window has one chat, on the left of all three workspaces (Resume, career-ops, Applying, Plan, plus any plugins). Every chat
in it is a real Claude Code session: `claude -p --resume <session>`, run in the data file's folder, loading
the user's CLAUDE.md and installed skills, with no replaced system prompt and no forced reply language. The
window only appends a short note with `--append-system-prompt-file`: whether the user is looking at ALL or a
subset, which entry is being edited, what else is on screen (a company, an application, a platform, a
career-ops page), where the data file and this SKILL.md are, and the tracker's and the browser's commands
(below). So when called from the window, just follow the rules below; "this" in a message usually means
what is on screen. (A chat started in the career-ops workspace runs in career-ops' folder instead, see below.)

**The app's own code is read-only to the window's chats** (`core/codeguard.py`). Whatever the request, a chat
changes the user's data only: the data file, `resume-studio-data/`, `~/.resume-studio` and `.cache/`. Claude Code runs
with a PreToolUse hook (`scripts/codeguard_hook.py`) that refuses Edit / Write / NotebookEdit on any other path
inside the app folder and Bash / PowerShell commands that write there, in every permission mode. Codex runs in
the data folder with the app folder outside its sandbox's writable roots, and the window answers its approvals:
a change to the code is declined, one to the data file accepted. When a request seems to need a change to the
app, change the data that drives it, or tell the user what you found.

The window talks to Claude Code over the SDK's two-way stream-json channel (`--input-format
stream-json --permission-prompt-tool stdio`), so everything the terminal has is there: permission
prompts appear as allow / deny cards; AskUserQuestion shows option cards; in plan mode, ExitPlanMode
shows approve / keep-refining cards; the user can stop at any time (a real interrupt), send images and
files, call commands and skills with `/`, and pick the model, effort and permission mode. When the user
has to decide something, just use AskUserQuestion rather than listing options in text.

The editor's buttons (polish, write another language, adjust bullet length, update from the project) send
their request as a message in the user's interface language; follow it like any other message.

## Checking results without the window

```bash
python <skill>/scripts/render.py --data <path>                    # render ALL and every subset, report pages
python <skill>/scripts/render.py SUB-001 --data <path>            # one subset
python <skill>/scripts/render.py SUB-001 --lang de --data <path>  # same template and layout, another resume language
python <skill>/scripts/render.py SUB-001 --export                 # also copy the PDF and .tex to the export folder
python <skill>/scripts/render.py --check                          # validate the data only
```

- `OVER ONE PAGE` means more than one page.
- Every render lists the **bullets out of the subset's length range** (the user sets it under Layout,
  `layout.bullet_min` / `bullet_max` in %, 70-100 by default): the ones longer than the most
  (`EXP-002 "QuizLoom" bullet 2: 2 line(s), text is 117% of one line`) and the ones shorter than the least
  (`bullet 3: 1 line(s), text is 48% of one line`). This is measured from LaTeX's actual typesetting, not
  estimated from character counts; 117% is 17% more than a full line. Bullets it doesn't list are fine as
  they are.
- `missing <lang> text` lists entries that lack text in that language and fall back to another one.

## Data format (resume.yaml)

The core idea is "full set → subsets": `entries` is the experience library (the full set: everything the
user really did); every item in `subsets` except `ALL` is a **subset**: the resume for one kind of role
(AI Agent Engineer, HPC, graduate programme…), made by picking part of the library. Files before
schema 2 called them `versions`; the window renames the key by itself when it opens such a file.

```yaml
schema_version: 3
settings:
  languages: [en, de]        # resume languages, any number; the first is the default for new subsets
  export_dir: exports        # export folder, relative to resume.yaml (or a full path)
  project_roots: [D:/Projects]  # optional: where the user keeps their own projects
profile:
  name: {en: Alex Chen, de: Alex Chen}
  contacts:                  # every contact; a subset can hide some of them
    - {label: email, value: a@b.com, url: 'mailto:a@b.com'}
  notes: ...                 # fact layer
  work:                      # never rendered: the countries the user looks for work in (ISO codes), with their status there
    rights:                  # one record per country; status: citizen | resident | work | study (a visa's work rights)
      - {country: CN, status: citizen}       # employers that take citizens only (APS, 公务员) are open to them
      - {country: AU, status: work, visa: Temporary Graduate visa (subclass 485), from: 2027-07~, until: 2029-07~}
                             # visa: the government's own name, as in jobhunt/visas.py when listed there
                             # months (or years); a trailing ~ = only roughly known (EDTF); an exact end passed = no longer counts
sections:                    # the sections every resume shares; each subset decides their order
  - {id: projects, title: {en: Projects, de: Projekte}, kind: timeline}   # timeline | list
    # optional fit: true/false: whether the length range holds this section's bullets and subtitle and tech line.
    # Default: on for experience, internship(s), work, projects; off for education, awards and the rest.
entries:                     # the library: every real experience, never limited to one page
  - id: EXP-002              # internal id: stable, independent of sections, never shown in the window
    section: projects
    title: ...               # company / school / project; in a list section, the category
    subtitle: ...            # position / degree / role
    location: ...
    start: 2025-08           # YYYY-MM; the end may be "present" (Chinese renders "2025.08至今", no dash)
    end: present
    expected: true           # optional: the end month isn't reached yet ("2027.06（预计）", "Jun 2027 (expected)")
    link: https://...
    tech: [Next.js 16, Prisma]   # skills by name (in a list section, the items); see `skills:` below
    bullets:
      - {en: 'Built a **multi-stage** pipeline ...', de: 'Mehrstufige Pipeline **aufgebaut** ...'}
      - {en: 'Wrote the onboarding docs', de: ''}    # '' = left off the German resume
    notes: |                 # fact layer: what really happened, never rendered; first person, the user's voice
      ...
    evidence: [D:/Projects/quiz-app]   # fact layer: local paths to read (the user adds them with "Choose project folder")
    interview:               # this entry's interview questions (the Interviews workspace), private like notes: never rendered, never in a version
      - q: Why a multi-stage pipeline instead of one prompt?
        a: ...               # what the user would say, first person; 【to fill in: …】 where the facts run out
        status: ready        # optional, set by the user: todo (left out) | weak (needs work) | ready; never set it yourself
        asked: [一面]         # optional: the real rounds it came up in (the user's review of a round)
        follow_ups:          # what the interviewer asks after hearing that answer; may nest further
          - {q: How did you know each stage worked?, a: ...}
skills:                      # fact layer, never rendered: how well the user really has each skill
  - name: Next.js            # one record per skill; every name in `tech` is an instance of one, matched without
    aliases: [NextJS]        #   case or a trailing version ("Next.js 16" is Next.js) or by an alias
    level: none              # shown as 精通/熟练/熟悉/了解, meaning how an interview on it would go: expert (any depth) | strong (holds up normally) | working (does not hold up) | none (not started)
    by: user                 # user: picked by the user; ai: an AI reading the user accepted
    why: 前端全是 AI 写的      # one line: where the level comes from
    suggest: {level: strong, why: ...}  # an AI reading of the notes waiting for the user; never write level/by/why yourself
subsets:
  - id: ALL                  # reserved: the full-set preview, always first, can't be deleted or renamed
    label: All entries
    lang: en
    template: classic
    headline: ''             # no entries: always shows every entry (library order) and every contact, any length
    sections: [skills, experience, projects, education]   # ALL's section order; new subsets copy it
    layout: {}
  - id: SUB-001              # a subset: refers to entries, never copies them (older files: JOB-001)
    label: AI Agent Engineer
    lang: en                 # the language this resume is previewed and exported in
    template: classic        # classic | modern | timeline (see resume/templates/latex)
    headline: {en: 'AI Agent Engineer · LLM tooling', de: 'KI-Agent-Engineer · LLM-Tooling'}
    entries: [EXP-001, EXP-002]   # the chosen entries; within a section they appear in this order
    sections: [education, projects]   # this subset's own section order; unlisted sections go last
    hide_sections: [awards]  # optional
    hide_contacts: [phone]   # optional: hide contacts by label (one that shares its label, or has none, by its id)
    show_skills: [Kotlin]    # optional: a list section (专业技能) shows a skill only when an entry this subset picks
    hide_skills: [Docker]    #   names it in `tech` (or no entry of the library does); these show / hide one anyway
    postings: [{tool: career-ops, id: '12'}]   # optional: the evaluated postings this resume is sent to
                                               # (older files may have one `posting: {…}`; same meaning)
    layout: {font_size: 10, margin_x: 1.4, margin_y: 1.2, line_spread: 1.0,
             section_sep: 6, entry_sep: 3, item_sep: 1, accent: 1F4E79, paper: a4,
             font: '', cjk_font: ''}   # keys left out use the defaults
```

- **A subset's versions** are kept by themselves: whenever the subset goes out to a role (marked sent in
  the window), what it says then is kept and numbered, so it is known later exactly what an employer got.
  Nobody keeps or numbers one by hand. A version freezes
  what the subset renders: its own settings plus the visible layer of the entries it picks (the library
  is shared, so editing an entry changes every subset that uses it). The fact layer is never kept in a
  version. They live in `resume-studio-data/subsets/<subset id>.json` next to the data file; don't edit them. To
  see what was sent, read that file (each version's `content` is a small data file of its own); going
  back to one, previewing and exporting it are done in the window (Versions page).
  Only what went out is numbered (`sent: true`): the major number moves when the entries it picks, their
  order or the sections' order / hiding differ from the last one sent; the minor number counts the different
  wordings sent under that major (v2.3 is the third). A send that says what an earlier one said is that
  version again. A copy kept before going back to a version is never sent and has no number. In the file each
  version keeps its running `n` (1, 2, 3…), which is what an application's `sent` record points at; `names`
  in the status maps n to "2.3".
- **Resume languages** are codes from `resume/langs.py`: Latin-script languages (en, de, fr, es, it, pt,
  nl, the Nordic and Central European languages, tr, vi, id, ms…), Greek, Cyrillic (ru, uk, bg), and
  Chinese (zh, zh-TW), Japanese (ja) and Korean (ko). Right-to-left scripts are not supported by the
  templates. Each language gets a fitting font, date format ("Aug 2025", "08/2025", "2025.08") and word
  for an ongoing end date by itself; CJK resumes use that language's own CJK font.
- **Text fields** are a plain string (shared by every language) or a map like `{en: ..., de: ...}`.
  Change only the language you were asked to; keep the others as they are.
- **Bullets** are stored by position, each one a map with one key per language. The position is only storage:
  the languages are not paired sentence by sentence (rule 9), so a bullet may exist in one language only.
  - A missing key (e.g. only `en`) = not written yet: that language's resume shows another language there
    for now, and the window marks it as missing.
  - A key with an empty string (`de: ''`) = this bullet is **not on** the German resume. So languages can
    have different numbers of bullets.
- `settings.project_roots`: the folders where the user keeps their projects (e.g. `D:/Projects`). Look there
  when the user says "look at my projects".
- **Inline markup**: `**bold**`, `*italic*`, `[text](link)`. Everything else is literal; the renderer does
  the LaTeX escaping, so never write LaTeX commands in the YAML.

## Editing rules (Claude must follow these)

1. **Edit resume.yaml directly** and only where the task needs it. Keep the other entries, comments, key
   order and style (inline `{}` or block). Before every save the previous version goes to
   `resume-studio-data/history/` next to the data file; look there to roll back.
2. **Fact boundary**: every fact, number, responsibility or scale in the visible layer (title, subtitle,
   bullets…) must be backed by `notes` or `evidence`. When unsure, leave it out or phrase it
   conservatively, and tell the user what information is missing. The notes are what the user would tell
   their lawyer: present them well, never invent.
3. **Don't edit the fact layer**: leave `notes`, `evidence` and the skills' `level` / `by` / `why` alone unless
   the user asks (what you read about a skill goes into its `suggest`), and never copy
   notes verbatim into bullets. When the user does ask you to write into `notes`, write them as the user's
   own notebook: first person, in the user's words and language ("后端是我一个人写的",
   "I led the backend"), never as a third-party record ("用户指定：…", "用户自述：…", "本人…", "The user
   says…"). Write the fact itself, not an instruction to the resume ("按 … 计算"), and
   keep what it means exact: an end date the user picks for the resume is the date the resume shows, not
   when the work stops ("简历上结束时间写 2026 年 11 月；实际的发布、优化和推广还会继续"). `interview` changes only when the user asks for mock-interview questions,
   and then keep the questions already there and the user's own answers.
4. **Stable IDs**: never change an existing entry's `id`, not even when it moves section. New entries take
   the next global `EXP-xxx`. When deleting, update every subset's `entries`. IDs are for references only and
   the user never sees them: in replies, call entries by name (or "Projects #2", the number inside its
   section), never EXP-xxx.
5. **Full set and subsets**: new experiences go into the library only (`ALL` includes them by itself);
   whether a subset gets them is the user's call. Never give `ALL` an `entries` list, and don't put the job
   target into `profile`: it belongs in each subset's `headline`.
6. **One page** applies to subsets only: to fit a subset on one page, first adjust its `layout` (font size,
   spacing, margins), then tighten the bullets' wording, and only then suggest picking fewer entries.
   Which entries go in is the user's decision: never drop entries from a subset's `entries` yourself. `ALL`
   running to several pages is normal.
7. Tasks started from the window need no PDF compile from you: the window re-renders by itself. In the
   terminal, check pages with `render.py`.
8. **Every bullet within the length range the user set under Layout** (70–100% of a line by default; a
   user who accepts two lines may set 70–150%). It is a range, not a target: never shorter than the least,
   never longer than the most, any length between is fine. After writing or changing bullets, check with
   `render.py <subset> --lang <code>` and change only what it lists: trim a long one just under the most
   (drop modifiers and repetition → shorter phrasing → drop secondary details; never down to the least),
   lengthen a short one (more substance from notes / evidence: scale, the lever, the result; or merge two
   related short bullets). Leave bullets already in range alone. Never pad with filler and never change facts.
9. **Languages are rewritten, not translated, and not paired**: write each language the way a native resume
   in it reads (English: strong past-tense verbs, no pronouns, quantify where the facts allow; Chinese: start
   with a verb, never "我", no articles or clauses, technical terms and numbers kept, dense; other languages:
   the verbs, tense, formality and length local recruiters expect). The languages tell the same story
   overall, but each language's bullets are planned by its own line length: their number, split and order may
   differ (a bullet missing in one language is `''` there, see above). Never write a bullet as a translation of
   the other language's bullet at the same position: a Chinese line translated from a full English one fills
   about half a line. Change only the target language.
10. **Adding a resume language**: append its code to `settings.languages`; the window then fills in the
    default sections' titles in that language. Write entries in it only when the user asks.
11. **Answer for the whole resume.** Whatever part a task changes, the subset must still be one page with every
    bullet in range, and the line with the subtitle and tech keywords (Classic; the tech line in the other
    templates) filling at least the range's least and never past one line, in each language the task touched
    (any other line under a title only stays on one line): run the check for each of them before you stop, fix what
    the change broke, and name in one line what is wrong elsewhere. Never end with "I didn't check …".

## Common tasks

- **How to write**: everything a recruiter sees (bullets, subtitles, the tech line, headlines, job-site
  profiles) follows [references/resume-writing.md](references/resume-writing.md): you are the user's
  defence counsel, the notes hold the whole truth, the page shows the best defensible version of it, no
  naive items (a vendor API is not a technology), and every bullet invites a question the user can answer.
- **Add a new experience**: interview one question at a time and make it safe to tell the whole story
  (what AI wrote, what they don't understand); write it into `notes` first, then draft bullets from the notes.
- **Polish one entry**: read its notes and evidence (and the repository and README when needed), then
  rewrite the entry by the writing rules, one line per bullet (check with render.py).
- **Mock interview**: predict what an interviewer asks about one entry, starting from what the resume
  claims (every bullet, number and technology can be drilled into), then the reasons behind decisions, the
  hardest problem and the basics of the tech it names. Answers are spoken, first person, about a minute,
  STAR for behavioural questions, and stay inside the fact boundary like bullets do: where the facts run
  out, leave 【to fill in: …】 instead of inventing. Follow-ups go under the answer they react to.
- **A project changed**: the window records each evidence folder's state when Claude last read it (git
  HEAD + uncommitted changes, or a file list, in `resume-studio-data/evidence.json`) and tells the user when it
  changes. "Update from project progress" sends only the folder, the commit range and how much changed;
  read the commits and code yourself, then re-judge the whole entry as the project stands now and rewrite
  it by the writing rules (never just append the newest work), in every resume language.
- **Write another language**: rule 9. The window's buttons send the request together with the check
  command.
- **A new subset**: append to `subsets` with the next `SUB-xxx`, a `label` and `headline`, `lang` (usually
  the first of `settings.languages`), ALL's `sections` order, and the chosen entry IDs in `entries`.

## Job postings (career-ops, an optional plugin)

The window connects a job-posting tool. Today that is
[career-ops](https://github.com/santifer/career-ops) (MIT, by santifer), installed in
`~/.resume-studio/providers/career-ops` or a folder the user picked. It is an optional plugin: Settings → Plugins
turns it off (`~/.resume-studio/prefs.json` `career_ops.on`), which hides its tab and every link to it, stops its
interface and sends no rows to its tracker; its folder and data stay. Resume Studio never copies its logic:

- **The career-ops workspace** (its tab in the top bar, Ctrl+2) shows career-ops' own web interface (its `web/` app, built and run by the window on loopback,
  through a proxy that only lets the window's frame in). The user sees everything career-ops' interface
  shows there; what it lacks runs as chats. A posting's page (verdict, fit, the subset that goes out) opens
  in Resume, next to the preview.
- **Its chats run in its folder.** Evaluating a posting, setup, any of its modes ("All of career-ops" lists
  every one, read from `modes/`), interview prep and the like are Claude Code chats whose working directory
  is the career-ops checkout. Its own CLAUDE.md / AGENTS.md and modes apply there, and the window adds a
  short note. Those chats may still edit resume.yaml (the data folder is an `--add-dir`); the rules above
  apply.
- **`cv.md` and `article-digest.md` in career-ops come from resume.yaml.** Before each message they are
  written from the library (ALL, in one resume language; the entries' notes become the proof points). They
  are never written over edits made on career-ops' side: those show as a conflict the user resolves. To
  change the CV, edit resume.yaml, not those files.
- **career-ops' targeting profile comes from the fact layer.** Its setup chat fills `config/profile.yml`,
  `modes/_profile.md` and `portals.yml`'s title filters from `profile` (name, contacts), `profile.notes`
  (the job-search background, constraints and preferences) and the subsets' labels and headlines (the kinds
  of role applied for), asking only what is missing. `profile.notes` is private: use it to target and score,
  never copy it into anything an employer reads. When it or the subsets change, the window offers an update.
- **A subset is a resume for a kind of role, never for one company.** For a posting the user picks one of
  the existing subsets (the window ranks them by how much of the posting they cover) and it is linked in that
  subset's `postings`; one posting is linked to one subset. Only when none fits does a chat adjust a subset or
  start a new one: then the user has asked you to pick its `entries` (an exception to rule 6), write its `headline` for
  that kind of role and keep it to one page. Never put a company's name, or anything only true of one
  posting, into a resume. Library bullets stay as they are (every subset shares them); propose rewordings and
  let the user decide.
- **Statuses go through career-ops' own writer** (`set-status.mjs`); the tracker and reports are read as
  career-ops documents them.
- **What went out to a career-ops posting** is pinned in `resume-studio-data/applications.json` (don't edit it): when the
  user marks a posting sent, its linked subset is kept as a version (unless it already is one) and `{subset, n}`
  is pinned on it. Read that version in `resume-studio-data/subsets/<subset>.json`.

## The plan (the Plan workspace, Ctrl+4)

One Markdown document the user works out with Claude: where they stand, the easiest way forward, and their
progress against what they committed to (design: `docs/PLAN.md`). It has **no fixed
shape**: no template, no form, no ratings. It lives in `resume-studio-data/plan/plan.md`. Rewrites are kept as versions
with their reason in `resume-studio-data/plan/versions.json`. Work it through `scripts/plan.py`; the window needn't be
open:

```bash
python scripts/plan.py show                                   # the plan and its latest versions
python scripts/plan.py write --stdin --why "算法比预想慢，先砍掉 CV" <<'MD' ... MD   # the whole plan, a new version
python scripts/plan.py note "做了 2 道双指针" [--under 进展]      # a dated line of progress (into the latest version)
python scripts/plan.py done "每天 2 道题" [--undo]               # tick the box with those words
```

When the user talks about what worries them, what they want or how they are doing, sort it out in the chat
and put it in the plan, then say in one line what changed. Never delete their words. Never invent figures.
Before working out or reworking a plan, read `skills/planning/SKILL.md`: the method (measure where they stand,
work back from the nearest live deadline, small checkable commitments, when to replan) and the hiring
calendars to check today's date against (China's 校招 rounds and 届, Australia's internships, graduate
programs and work rights). When the user doesn't know what to aim for, or is torn between paths, read
`skills/direction/SKILL.md` first: it weighs their evidence against the market, from dated sources, and ends in
a direction, a fallback and checkpoints. To find the companies and roles to go for, read
`skills/openings/SKILL.md`. To check a posting, a company or an offer for traps (scams, outsourcing under a
brand, trial periods and penalties beyond the law, 三方), read `skills/risks/SKILL.md`.

## The job-hunt tracker (the Applying workspace, Ctrl+3)

Resume Studio's own tracker (design and the user's vision: `docs/JOB_HUNT.md`). Three tables under tabs:
**applications** (one per company + role, with its status, how it goes in, what was sent and what is booked: tests, 一面, 二面…),
**companies** (logo, industry, strength, its open roles and the user's applications; on its page its careers
sites, the subset it is filled from and the About) and **platforms** (the online profiles below). The data lives
in `resume-studio-data/hunt/` (`companies.json`, `applications.json`, `postings.json`, `scans.json`, `logos/`, and
`events.tsv`, an append-only ledger of status changes, notes and sends). Work it only through
`scripts/hunt.py`, with the window open (every command prints what is there now):

```bash
python scripts/hunt.py list [--status interview]          # applications
python scripts/hunt.py show 星河科技                         # a company (or 星河科技/服务端 for one application)
python scripts/hunt.py add-company 星河科技 --site https://careers.xinghe.example/campus --alias Xinghe
python scripts/hunt.py add-role 星河科技 服务端研发工程师      # --channel site|platform|referral|other
python scripts/hunt.py edit-role 星河科技/服务端 --place 南京 --place "remote: 中国大陆"   # where it is: never in the role's name
python scripts/hunt.py where                              # every place and where the world map puts it
python scripts/hunt.py pin "滨江园区" 30.21 120.21          # one the map can't find (or got wrong)
python scripts/hunt.py status 星河科技/服务端 interview --note "一面 周三 14:00"
python scripts/hunt.py note 星河科技/服务端 "二面约在下周二"
python scripts/hunt.py book 星河科技/服务端 二面 --at "2026-10-28 14:00"   # a round with its time: on the calendar
python scripts/hunt.py ics                                # every round and apply-by date as an .ics for the user's calendar
python scripts/hunt.py fill 星河科技 --stdin <<'JSON' ... JSON    # research: every field at once, each with a source
python scripts/hunt.py sent 星河科技                         # the user submitted the sign-up on its site
python scripts/hunt.py scan [星河科技]                        # read the companies' sites for open postings
python scripts/hunt.py scan-route 星河科技 --stdin <<'JSON' ... JSON   # record how to read a site's job list (once)
python scripts/hunt.py no-list 星河科技 <its url> --stdin   # a site shown to list no roles, with the evidence
python scripts/hunt.py apply P12                          # the user goes for posting P12
```

- **A company fills itself** (docs/JOB_HUNT.md, 2026-10-18): when one is added or asked about, research it and
  send everything with one `fill` (official name, aliases, industries, business, nature, strength, HQ, its careers sites and
  their hiring systems, a logo link, the About), never only the About. Fields the user edited stay theirs.
  **Nature** is what kind of employer the entity that hires is, by how one prepares to apply to it
  (`jobhunt/natures.py`; `fill --help` lists them): a kind every country has (government, public, soe, academic,
  nonprofit, intl_org, private, foreign, other) or, for a country the catalog has, its own (cn.central_soe 央企,
  cn.public 事业单位, cn.foreign 外企 / 合资, au.aps…), which is preferred there. 外企 is the local entity's own fact: a
  foreign group's subsidiary (wholly owned or a joint venture) is `foreign` wherever the user is from. Read who owns
  it now from the business register or a listed parent's filings (`fill --help` names each country's: 企查查,
  Companies House, ASIC, SEC EDGAR…), with that page as `sources.nature` (`fill` refuses it without one). A former
  owner is not the owner (a studio ByteDance sold on is not 字节's). Not sure: leave it out, never guess; tracks for
  some kinds only take none of a company's roles until its nature is in.
  **Industries** are 1–4 ids of the shared list (`fill --help`), the main one first; what it does in words is `industry`.
  Who owns it (央企, 外企…) is its nature, never an industry. **Strength is data** (`facts`): listed or not and its code, market
  value (or valuation and funding round), employees, revenue, profit, total assets, year founded, standing. Every figure
  carries its currency, date and source, and `fill` refuses one without a source: never write a figure from memory.
  Industry and the About are written in the language `show` names (where the user applies, else
  the headquarters' country, among the resume's languages; else English), never the chat's or the window's.
  Every `fill` sends a `logo_url`, also when the company has a careers site (a careers site's icon is often blank,
  tiny or the hiring system's): its main site, its press kit, Wikimedia Commons (the direct upload link), else a
  web search; its square mark (site or app icon) when it has one, since the tables show a small square. `fill`
  refuses a blank, plain-colour or blurry picture; once one is saved it prints a png of how the window shows
  it: look at it yourself and send another if it is wrong (leave the png: the app clears it). `hunt.py logo <company>` looks
  at one already there. A logo is the company's real picture: never draw one, never write into
  `resume-studio-data/hunt/logos/` yourself, and never leave a company without one: if every source fails, say which you tried.
  When to apply by is an event of the role (every role starts with its 投递 event), never a field and never the
  company's: `--apply-by 2026-10-31` when the posting gives a date; no date means 招满即止. What each country's rounds (27秋招…) mean and when they run is in
  [references/hiring-calendars.md](references/hiring-calendars.md) (27秋招 runs in 2026: the year is the graduation
  year; a 2027 Graduate Program starts in 2027). A posting's link: read it, add or fill the company, add the role with its
  apply-by date.
- **Open postings** are scanned, never typed: career-ops' providers (Moka, Feishu/ByteDance, Tencent, Meituan,
  Alibaba, Greenhouse, Lever, Ashby…) read public job APIs; any other site gets a read route Claude records
  once in the browser (`scan-route`), replayed with no Claude. A route's script calls the site's own JSON
  API with `fetch` (relative to the page) whenever there is one, never reading the drawn page: such a script
  runs with no browser at all on every scan; `scan-route` says which pages still need the browser. `tracks` are the kinds of role the user goes for, each with its own title keywords, and optionally `natures`:
  the kinds of company it is for (a kind takes every country's subtypes of it; a "（国央企）" track is
  `["cn.central_soe", "cn.local_soe", "cn.state_finance", "cn.public"]`; `tracks --help`); a route returns the site's own `total`, so a scan that reads fewer roles is reported as not done.

- **Statuses**: saved (wants to apply), applied, assessment (测评/笔试), interview, offer, hired, rejected,
  withdrawn; the user's own words work (一面 → interview). Interview rounds are notes, not statuses.
- **A company's own site (网申)** is one profile filled once there, with several roles applied to from it in
  an order of preference (志愿, `order` 1, 2, …). `sent <company>` keeps the company's subset as a version
  (unless it already is one) and pins `{subset, n}` on every role there not sent yet. Submitting on the site
  is always the user's own click; mark it sent only when they say so.
- **Which tracker**: Settings → Applying → Applications tracker. With career-ops chosen, roles marked sent also get a
  row in its tracker through its own path (`reserve-report-num.mjs`, a headed TSV per row in
  `batch/tracker-additions/`, `merge-tracker.mjs`); the Applying workspace shows Resume Studio's either way.
- Never delete a company or an application yourself: that is the user's, in the window.

## Online profiles (the Applying workspace's Platforms tab)

The window keeps a **local copy** of each of the user's online profiles, on the sites the user lists
there: LinkedIn and BOSS直聘 come with a guide, and any other site can be added by its address (with
the user's own notes for you, which every read and push passes on). The user edits the copy in the
window, or the profile on the site; the two are kept in sync like a working copy with its remote.
There is no browser extension: Resume Studio starts **its own browser** (Google Chrome, else Microsoft
Edge) with a profile of its own in `~/.resume-studio/browser/` and drives it over the DevTools protocol
(`core/browser.py`). The user signs in to each site there once, by hand; it stays signed in.

- **Three copies per site** (`autofill/sync.py`): what the site said at the last sync (`base`), the
  user's copy (`local`), and a fresh read. "Check for updates" merges a read in: what changed only on
  the site comes into the copy, what changed only in the copy waits to be pushed, and a field changed
  on both sides is a conflict the user settles in the window. Dates are kept as `YYYY-MM` / `present`.
- **The read route** (`autofill/route.py`): the first time (or when the site has changed), a chat reads
  the site and **records how to read it**: per page, a short read-only script `async (h) => ({basics,
  items, skills})` that finds things by headings, roles, labels and text, never by generated class
  names. Test a script on the open page with `browser.py extract`, save the route with `browser.py
  route <site>` (it runs once and prints what it read), then `browser.py sync <site>`. After that,
  "Check for updates" runs the route by itself, without you. A route that fails, or reads a section
  that had items as empty, counts as broken, and the window offers a chat to record it anew. Only when
  a part can't be scripted, send that reading once with `browser.py profile <site>`. For a site the user
  added, the route (or the reading) also says what the site has (`"site": {sections, basics, limits,
  lacks}`); the window keeps it.
- **Pushing** ("Make these changes"): the user ticks and confirms every change. A kind of change that has
  a recorded **write recipe** (`autofill/recipe.py`) goes up without you: Resume Studio replays the
  recipe in its own tab, reads the section back with the read route, and marks the change done only when
  the site shows it. Every other change goes to a chat, which gets exactly those changes and makes them
  one at a time, **recording a recipe for each kind as it goes** (the chat's note explains the format):
  explore the editor, save the recipe with `browser.py recipe <site> <kind> --stdin` (kinds:
  `experience.update|add|remove` and the same for education, projects, awards; `basics.headline`,
  `basics.about`; `skills.add`, `skills.remove`), try it with `browser.py push <site> <id> --dry` (fills
  the dialog, doesn't save), then `browser.py push <site> <id>`, which makes the change by the recipe,
  reads it back and reports it. A kind that really can't be scripted is made by hand and reported
  (`browser.py report <site> <id> doing|done|failed`). Recipe steps find controls by role and label
  (never class names) and type with real input events; a static dropdown's options are stored so a value
  is checked before anything is touched; a searchable picker (school, company, city) types the value and
  takes only the suggestion that reads exactly that. A recipe that fails stops that change and says at
  which step; nothing is retried. A recipe the site no longer fits (or whose save the read-back doesn't
  show) is marked broken and the window offers "Let the AI do it and record the recipe anew". A sign-in
  page during a replay stops the whole push and shows the sign-in banner. A recipe never presses
  anything that applies, messages, greets, or changes 求职状态 (`Site.forbids`, `NEVER_PRESS` in
  `autofill/sites.py`), and never types into a password or code field. Never touch anything else.
- **The resume is a reference, not the source.** The window shows, next to the copy, where the chosen
  resume subset words a field differently and which of its entries the copy lacks; the user takes
  them with a click. A profile may say things the resume doesn't.
- Sign-ins, verification codes and captchas are always the user's, and never end the reply: ask in one
  line, run `browser.py wait-signed-in [<site>]` (the chat shows the user it waits; run it again while it
  says "not signed in yet") and go on once it returns. The tab is the user's meanwhile: your commands on it
  are refused until they choose "I've signed in" (on the page's bar or in the chat), or the site's recorded
  sign-in check (`browser.py sign-in-check`, found with `browser.py requests`) says so; a site that answers
  who is signed in only to a POST gets `"post": ["<its path>"]` beside the script, and the check may POST
  there (where the page itself does, never to an address that changes something) and nowhere else. Never type a
  password. `browser.py signed-out <site>` makes the window show its sign-in banner.
  **Sign-in recipes** (`autofill/autologin.py`): once the user has let Resume Studio's browser save a site's
  password, signing in again is a few clicks that Resume Studio replays by itself, with no AI and no window
  (国聘's sign-in lasts 8 hours). On a sign-in page with no recipe recorded (the command's note says so),
  record one before asking the user: `browser.py sign-in-recipe --stdin` with `{"steps": [{"do": "open",
  "url": ...}, {"do": "click", "name": "密码登录"}, {"do": "fill", "field": "<account field>"}, {"do": "tick",
  "field": "<terms box>"}, {"do": "submit", "name": "登录"}]}`. Clicking the account field makes the browser
  fill the saved account and password; the recipe holds neither and the code reads only whether the password
  field is filled. It is run at once; without a saved password it is kept for next time and the user signs in
  (and saves the password when the browser offers). A recipe belongs to the recruiting system (no open step)
  or the domain, like a sign-in check. It never presses "send code", "register", "forgot password", WeChat or
  QR-code controls, never solves a captcha, and is not tried again after the site refused the password.
  Session cookies (北森's `italent-sessionid`) are kept across browser restarts, DPAPI-protected.
  Some sites drop a sign-in from a driven browser (their risk check sees `navigator.webdriver`; Xinghe's
  "send the code" silently never arrives). Then the user can choose "No code arriving?" in the window, which
  reopens the same browser profile without remote control; only the user switches to it. Never try to hide
  that the browser is driven.
- While you work, a bar at the bottom of the page says what you are doing, with "Take over" and "Stop". The
  user takes the tab with it, or by clicking or typing in the page: your next command says "paused"; run
  `browser.py wait` and take a new snapshot once it returns.
- The browser has no window while it only reads (scans, lookups, your `open`/`snapshot`/`text`): nothing
  pops up or flashes while the user works elsewhere. It gets a window when the user should see it: run
  `front` when they should look at or finish something there (a sign-in, a captcha), and **before you
  start filling a form or changing anything on a site for them** (an application form, a profile edit):
  `front` reopens the browser with a window, so text typed into a page before it is lost. Never click
  the final submit of an application yourself; ask the user.
- A browser started for work (a scan, a check, your commands) closes itself a minute after the work is
  done (no reply running, no scan or check). One the user opened stays open, and so does one you show
  them with `front`.
- Each chat drives a tab of its own (the app gives the agent `RESUME_STUDIO_CHAT`, which the browser command
  sends), and so does each check for updates, so a scan chat and a push chat at the same time never land on
  each other's page. `tab <n>` refuses a tab that other work is using right now.
- **The browser command** (standard library only; the window must be open):

```bash
python <skill>/scripts/browser.py open <url>        # also: back, tabs, tab <n>, front
python <skill>/scripts/browser.py snapshot          # the whole page, a [ref] on every control; --dialog, --in <ref>
python <skill>/scripts/browser.py click <ref>       # real mouse / keyboard input, the way a person's arrives
python <skill>/scripts/browser.py hover <ref>       # menus that open on hover; `click` on a "(shows on hover)" button hovers its row first
python <skill>/scripts/browser.py type <ref> --text "..."   # or --stdin with a quoted heredoc for long text
python <skill>/scripts/browser.py select <ref> "<option>"   # native selects; custom pickers: click, then click
python <skill>/scripts/browser.py press Enter       # Escape, Tab, ArrowDown, ctrl+a…
python <skill>/scripts/browser.py screenshot        # prints a PNG path to open with Read
python <skill>/scripts/browser.py upload <ref> <file>       # only files inside the data folder (exported PDFs)
python <skill>/scripts/browser.py extract --stdin <<'JS' ... JS   # run a read script on the open page, print its JSON
python <skill>/scripts/browser.py route <site> --stdin <<'JSON' ... JSON   # save the read route and run it once
python <skill>/scripts/browser.py sync <site>       # check for updates now, by the route
python <skill>/scripts/browser.py recipe <site> <kind> --stdin <<'JSON' ... JSON   # save a write recipe (checked first)
python <skill>/scripts/browser.py push <site> <id> [--dry]   # make an approved change by its recipe, read back, reported
```

- Every message in an Autofill chat carries a note on how to use the browser, so a user's own request
  there ("add my newest project to LinkedIn") works the same way: one change, checked, then report.
- State per data file is in `resume-studio-data/autofill/`: `sites.json` (the user's list, in their order) and
  `<site>.json` per site (the copy, the last sync, the route, ticks, how pushing went; it stays when a
  site is taken off the list). The presets and their guides are in `autofill/sites.py`.

## Layout of this folder

- `Resume Studio.exe`: double-click to open the window (source in `launcher/`, icon in `assets/`, rebuilt
  with `scripts/build_launcher.py`).
- The user's data is not in this folder: `Documents/Resume Studio` has `resume.yaml`, `resume-studio-data/`
  (records, chats, history) and `exports/` (PDFs); `~/.resume-studio` has this computer's part (docs/DATA.md).
  Older versions kept them here in `data/` and `.local/`; the window moves them out on its next start
  (`scripts/studio.py` `settle`). `resume-studio-data/.cache/` is what the app rebuilds itself (builds, screenshots,
  agents' info, the open window's address): never the user's work. An old `.studio/` becomes
  `resume-studio-data/` on the next start.
- `core/`: the resume-independent "skill + window" layer: YAML store, file watcher, SSE, HTTP server,
  Claude Code sessions (`chat.py`), interface language (`i18n.py`), hosting a skill's own web interface in
  the window (`webhost.py`), and the browser it drives (`browser.py` over `cdp.py`, pages read by `snapshot.js`).
- `resume/`: the resume itself: data model, resume languages (`langs.py`), renderer (`render/`, LaTeX
  today, with room for Typst), templates (`templates/latex/*.tex.j2`), API, app assembly (`app.py`).
- `jobs/`: the job-posting tool behind the career-ops workspace and a posting's page in Resume: the contract any tool implements (`base.py`),
  the career-ops connector (`career_ops.py`), resume.yaml as the Markdown CV such tools read
  (`cv_markdown.py`), and its routes (`api.py`).
- `autofill/`: local copies of online profiles: the sites (`sites.py`), the profile shape and what a resume subset
  suggests (`profile.py`), the sync (`sync.py`), the recorded read routes (`route.py`), per-file state (`service.py`),
  what Claude is told (`prompts.py`) and the routes (`api.py`).
- `web/`: the build-free front end; `web/i18n/<lang>.json` are the interface translations (keys are the
  English text). `python scripts/i18n_keys.py` lists missing or broken translations.
- `scripts/`: `studio.py` (start; `--window` for the native window), `render.py` (command-line render),
  `browser.py` (Claude's hands in the Autofill browser).
- `tests/` and `TESTING.md`: automated tests and the manual checklist. Run them before handing over
  code changes.
