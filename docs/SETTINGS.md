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
- `max-width` in style.css (`.float`) is the one limit; a searched list keeps the width it opened with (`hold`).
- `within: ".pane.left"`: from the control to the edge of its pane, for a list that belongs to the pane (the chats).
- `minWidth` in pixels is for panels with fields to fill in, which have no text to take a width from.
- A column of marks has one in every row: a chat at rest shows an empty circle, not an empty slot.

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
