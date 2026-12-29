# Where the user's things are kept

Resume Studio is a cloned repository, so its own folder is the wrong place for anything of the user's: what lies among
the code can be committed, zipped or deleted with it, by the developer as much as by anyone. Nothing of theirs is written
there. `core/places.py` decides the places, for the window and for every script.

| What | Where by default | Part of an export |
| --- | --- | --- |
| The user's data: the data file, `resume-studio-data/` (companies, applications, the plan, interviews, plugin records, chats, attachments, history), `exports/` | `Documents/Resume Studio` | yes |
| This computer's part: `prefs.json`, `plugins/`, `providers/` (career-ops), `browser/` (the app's browser with its sign-ins), `webview/`, `logs/` | `~/.resume-studio` | no |
| The agents' own copies of the conversations | `~/.claude/projects/…`, `~/.codex/sessions` | no: the agents keep them |

`~/.resume-studio` stands beside `~/.claude` and `~/.codex`. It is not in `%APPDATA%` because a packaged desktop app gives
the programs it starts a private copy of that folder: a script run by an agent there would write what the window never sees.

## Changing the place

Settings → Data shows each place, what is in it and how much, and moves it.

- **The data** moves at once (`resume/datafolder.py` `move_to`).
- **This computer's part** is in use while the window is open, so it moves on the next start. `~/.resume-studio/location.json`
  keeps where it went (`path`) or where it is to go (`next`).
- `$RESUME_STUDIO_DATA`, `$RESUME_STUDIO_LIBRARY` and `$RESUME_STUDIO_PREFS` set the data file, the default data folder and
  this computer's part from outside; the tests use them.

A move never loses anything (`core/relocate.py`): every file is copied, read back and compared, and only then does the old
folder go, into the recycle bin on Windows. If anything fails, the old place stays in use and the half-made copy is removed.
Claude Code looks for a conversation under the folder it ran in, so its transcripts are copied to the new folder's name and
the chats go on.

## From an older version

Until 2026-12-29 both parts lay in the app's folder (`data/` and `.local/`, before that loose files). The first start after
the update moves them out before the window opens (`scripts/studio.py` `settle`), unless a window still has them open. It
happens once: data the user later puts back into the app's folder on purpose stays there, and Settings says what that risks.
