# Settings and the styles of the window

## Settings (web/settings.js)

The gear in the top bar, or Ctrl+,. One page at a time, picked on the left: Appearance and language, AI assistant,
Applying, Plugins, Data. They belong to this computer (`~/.resume-studio/prefs.json`), never to the resume.

- **Every pick takes effect at once and is saved.** There is no Done button, so nothing may wait for one. A pick waits in
  its `pending…` variable, is drawn, and goes out through `settingsSave()`; refused, it goes back and the reason shows.
- A new setting goes on the page it belongs to, built from the shared parts: `setRow` (a control on the right),
  `setSwitch` (on or off), `radioGroup` (one of several, all in sight), `setGroup` (a heading over a block).
- `openSettings("plugins")` opens a page; `openSettings("jobs")` opens career-ops' own page under Plugins.
- Another language reloads the window; Settings opens again on the same page.

- The title and the close button are a row of their own above what scrolls. Nothing floats over a scrolling pane without
  a ground of its own (`tests/e2e/layout_scrolled.js` scrolls every pane of every screen and looks).

## Lists and menus

A list, a menu or a card is **as wide as its longest line**, never narrower than the control that opened it, and never a
number written for one text size and one language. `openFloat` does it; do not pass a width to `uiSelect` or `openMenu`.

- What explains (`.lb-desc`, `.pk-desc`, `.cx-sub`) wraps to the width the names give and does not stretch it.
- What stretches (a scale, a bar) has a size of its own and never makes the card wider; the selectors of the top bar share one
  weight and one width.
- `max-width` in style.css (`.float`; 360px for a list) is the one limit; a searched list keeps the width it opened with (`hold`).
- `within: ".pane.left"`: from the control to the edge of its pane, for a list that belongs to the pane (the chats).
- `minWidth` in pixels is for panels with fields to fill in, which have no text to take a width from.
- A column of marks has one in every row: a chat at rest shows an empty circle, not an empty slot.

## The context card (web/chat.js `openContextPanel`)

Claude Code counts what fills a chat's context, part by part, over its control channel (`get_context_usage`): asked after
every reply while the process is still there (0.06 s), and by `GET /api/chats/{id}/context` when a chat has no count or its
model has changed. That one starts Claude Code with `--no-session-persistence` and sends no message, so neither the
conversation nor its session file changes. A version without the request, and the other agents, give the total only.
Each part keeps its colour (`CX_PARTS`), whatever its size.

## Scrolling

- `app-region` only on the top bar and its controls. It reaches every box inside what has it, `none` does not take it back,
  and the window is told each box's place whenever it moves: on a list of 49 rows a step of the wheel waited 65-99 ms.
  A panel over the top bar gets one `.bar-shield`. `tests/e2e/test_layout.py` looks for it in every state.
- `tests/e2e/test_speed.py` scrolls each kind of pane and limits the page's work a step.
- Every gesture in the real window is measured (`ScrollProbe`, ui.js) into `resume-studio-data/diag/scroll.jsonl`:
  `longest_stall` is how long the pane stood still while the wheel turned.

## Dialogs and the title bar

The shade behind a dialog starts below the top bar (`--bar-h`): the window's own buttons are painted by Windows' side
and can't be shaded, so the bar keeps its colour whole. A press on one of its buttons while a dialog is open counts as a
press beside the dialog; its empty part still drags the window. A dialog's height is `100vh - var(--bar-h)` less a margin.

## Icon sizes (web/style.css, `:root`)

`--ic-xs` 12 in a small round mark, `--ic-sm` 14 beside secondary text, `--ic-md` 16 beside a control's words, `--ic-lg`
18 for a control that is only an icon, `--ic-xl` 20 for the window's own. Never a number: tests/test_type_scale.py.

## Styles (web/looks.css, web/looks.js)

`<html>` carries `data-look` (notion, linear, pi, things, studio), `data-theme` (light, dark, sepia, mint; "follow the
system" is worked out to light or dark) and `data-text` (sm, md, lg). index.html sets them before the first frame.

- `studio` is the original look, in style.css. Every other style only gives other values to the same tokens, plus a few
  rules for its own shapes. A component never asks which style is worn: it uses the tokens.
- Corners are written `min(Npx, var(--r-cap))`, so a style can cap them; text on the accent is `--on-accent`.
- The window's own buttons are painted by native/TitleBar.cs, which is told the header's colours
  (`POST /api/window-colors`).
- **Another style**: its name in `LOOKS` (resume/app.py; the first is the default) and `LOOK_NAMES` (web/looks.js), its
  tokens for light and dark in looks.css. `test_every_style_can_be_read_in_every_light` measures its contrast.

The styles are modelled on the public pages of the products they are named after and are not affiliated with them.
