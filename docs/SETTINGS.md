# Settings and the styles of the window

## Settings (web/settings.js)

The gear in the top bar, or Ctrl+,. One page at a time, picked on the left: Appearance and language, AI assistant,
Applying, Plugins, Data. They belong to this computer (`.local/prefs.json`), never to the resume.

- **Every pick takes effect at once and is saved.** There is no Done button, so nothing may wait for one. A pick waits in
  its `pending…` variable, is drawn, and goes out through `settingsSave()`; refused, it goes back and the reason shows.
- A new setting goes on the page it belongs to, built from the shared parts: `setRow` (a control on the right),
  `setSwitch` (on or off), `radioGroup` (one of several, all in sight), `setGroup` (a heading over a block).
- `openSettings("plugins")` opens a page; `openSettings("jobs")` opens career-ops' own page under Plugins.
- Another language reloads the window; Settings opens again on the same page.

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
