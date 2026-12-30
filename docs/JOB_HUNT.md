# Job hunt: applications, companies and platforms

Status (2026-10-18): **step 1 is built** (the three tables, the data, `scripts/hunt.py`, the tracker choice
in Settings; see "Building it, in order"). On 2026-10-18 the user asked for the tracker to find things itself
(next section); steps A–C come first, then the old steps 2–5.

## The vision (2026-10-16)

Recorded so it is never asked again. The rest of this file is the design that answers it.

- Build our own tracker for 网申 sign-ups and application progress, next to career-ops rather than
  instead of it, with every operation open to an agent like Claude.
- Applications are one table, companies another (what a company is, its prospects, and a way into
  updating its resume fields), recruiting platforms a third. The chat on the left updates progress and
  answers questions about companies.
- One page holds the tables, switched by tabs. A company's "fill in my resume" button opens a page that
  shows each field's change git-style.

And, the same day, about signing in:

- Signing in must not be a chat request every time, and a button must name the site it acts on (it said
  "Open LinkedIn" while the browser was signed in elsewhere). Platforms and companies' careers sites
  need one clear model.

Earlier decisions this builds on (same day, see also SKILL.md):

- Chinese 秋招网申 means filling a profile once on each company's own careers site, then applying to
  several roles with it, ordered like 高考志愿.
- A resume is a **subset** of the experience library, and a subset has git-like **versions**. Every
  application records which subset and which version went out.
- A company site is filled straight from the chosen subset version.
- career-ops stays. A tracker of our own is an alternative, chosen in Settings.

What the user wants, point by point:

1. **Our own tracker**, next to career-ops (not replacing it): applications per company and role, with
   their progress.
2. **Claude can do every operation** on it, the way career-ops' scripts let an agent work: from the chat
   on the left the user updates progress ("Xinghe 一面过了") and asks about companies.
3. **Three tables**, one page with tabs:
   - **Applications** (投递进度): one row per company + role.
   - **Companies** (公司): what the company is, its prospects, the user's notes, and a way into its
     careers site's resume fields.
   - **Platforms** (招聘平台): LinkedIn, BOSS直聘 and the like.
4. **Filling a company's resume**: a "填简历" button on a company opens a page that shows, git-style,
   how each field would change.
5. **Signing in is a button**, owned by the company or platform it belongs to, never a chat request.
6. The buttons always name the site they act on (the "Open LinkedIn" while on Xinghe must not happen).

## 2026-10-18: the tracker finds things itself

The request, after Claude had researched a company and written only its About:

- The About text is wanted, but its facts must also be parsed into the fields.
- Ideally the user never gives the careers-site URL: they add a role, and Claude works out the company
  and everything behind it.
- Open roles are detected from the site, not typed in by hand.
- The Companies table has only a few fields: the name with the company's real logo, its industries, its
  strength (whether it is listed, market value or valuation, revenue, employees), and its roles as a Notion-style relation that
  links to each one. A company has no deadline of its own.
- The workflow: add a company's careers site; Claude signs in with its browser tools and reads the
  roles. One button scans every company, so each day shows what is new. Reuse career-ops' code where
  it fits.
- Far less for the user to manage by hand.

The design below was approved as proposed: write it into docs/JOB_HUNT.md first, then build company
auto-fill and the table, link parsing, and the open-roles scan, in that order.

### Why it was not agent enough

1. **Only the About.** Claude's instructions (`jobhunt/prompts.py`) said "research the company, save it
   with `about`", and `about` touches no field. Claude did what it was told; the instruction was wrong.
2. **Roles typed by hand.** The tracker was designed as a ledger of what the user applies to, not a source
   of what is open. Finding postings was in no step of the plan.
3. **A company deadline, no logo.** Deadlines belong to a batch or a role; a company is a company.
4. **The careers site asked of the user.** Claude can find it, and which hiring system it runs on.

### The design

**A company fills itself.** The user gives a name, a careers site or a posting link. Claude researches and
fills every field, each with its source, in one command (`hunt.py fill <company> --stdin`):

- official name and aliases;
- **logo**, downloaded once into `resume-studio-data/hunt/logos/` (from the site's icon or a reputable page), shown
  from there, never hot-linked;
- **industries**: 1–4 of one shared list of 90 (`jobhunt/data/industries.tsv`), the main one first, plus its business in
  words. Who owns it is its nature, never an industry (2026-12-22);
- **strength**, as data and not a paragraph (`jobhunt/strength.py`, 2026-12-22): listed or not, exchange and code, market
  value or valuation and funding round, employees, revenue (with growth), net profit, total assets, year founded, and
  standing (Fortune Global 500, 专精特新…). Each figure carries its currency, date and source, one without a source is
  refused, and each point is the user's own once they edit it. A paragraph written before that stays as notes;
- headquarters;
- careers sites (campus / social / intern) and the hiring system behind each (own site, Moka, 北森,
  飞书, Greenhouse, Lever, Ashby…);
- the About, as before.

Every field stays editable. A field the user edited is theirs: Claude's later fills leave it alone (it is
listed as "kept yours" in the reply), so the user never fights the agent.

**The companies table has four columns**:

1. logo + name;
2. industry;
3. strength;
4. **open roles**, as chips like a Notion relation: each opens that posting; the user's own applications
   stand out.

The deadline leaves the company: it lives on postings and applications. An existing company deadline moves
to that company's roles that have none. HQ, notes and the account hint stay on the company's page.

**Postings and applications are two layers.**

- **Open postings** (在招岗位): what the company's sites list now: title, category, location, batch
  (校招 / 实习 / 社招), deadline, link, first and last seen. Found by scanning, never typed.
- **Applications** (my roles): what the user goes for. "要投" on a posting makes it an application (linked
  to the posting); an application can still be added by hand.

Xinghe alone lists seven categories and dozens of roles, so they can't all be applications.

**Paste a link.** A posting link, pasted on the Companies tab or in the chat: Claude reads the page, finds
the company (creating and filling it when new), adds the posting with its details, and offers to apply.

**Scanning** (`hunt.py scan`, the **Scan all** button on the Companies tab, a Scan button per company):

- Greenhouse, Lever and Ashby sites are read through their public APIs, with code taken from career-ops'
  `scan.mjs` (MIT, credited in the file), no browser and no Claude.
- **北森** portals (`<x>.zhiye.com`, or a company's own domain on it, found by its page naming a portal whose list
  answers) are read by the scan itself (`jobhunt/beisen.py`): the list API, every page to the end, each portal
  once and whole, checked against the list's own `Count`. Before (2026-11-05) each needed an AI-written route,
  and 鹏芯微's read the drawn page, which shows 20 of its 24 roles and sometimes none. A role kept under a route's
  older spelling of its link keeps that link.
- **飞书** tenants on any domain (`jobhunt/feishu.py`, 小米's `xiaomi.jobs.f.mioffice.cn`) and **HotJob** portals
  (`jobhunt/hotjob.py`, 2026-11-11: `wecruit.hotjob.cn`, `<x>.hotjob.cn` or a company's own domain, any address
  under a `/SU<24 hex>/` portal id) are read the same way. HotJob's school, social and interns pages are each a
  list of its own (`recruitType` 1, 2, 12, as each page's script asks); its first page comes in the tenant's own
  size whatever is asked, so later pages are asked in that size (asked for 50, one campus list lost 37 of its 49 roles).
- **Routes with no browser** (`jobhunt/replay.py`, `jobhunt/route_node.mjs`, 2026-11-16): most scripts the AI
  records call the site's own JSON API with `fetch` (304 of 343 pages on 2026-11-16). Such a script runs in node,
  as on the page: `location` is the page's address, `fetch` resolves against it and sends the page as Referer
  (Origin for a POST), and the cookies the page sets on opening go with the calls. The first scan of a route
  page runs it both ways and keeps it for node only when node reads the same roles (`verdict`); then every scan
  runs it in node alone, and a run that fails or reads far fewer roles (more than 2, or 2%) goes back to the
  browser that time and is compared again. A script that touches the drawn page (`document`, `DOMParser`,
  `XMLHttpRequest`, `h.waitFor`) stays in the browser, tried in node again after a week; `scan-route` tells the
  AI which pages those are, to call the API instead. What is known is in `hunt/replay.json`, by page address and
  script. The scripts are data, so node runs with its permission model (no file writes, no reads beyond the job,
  no child processes or workers); the vm context only narrows their globals.
- **Several at once** (2026-11-16): a run scans 6 companies side by side (`WORKERS`); pages read in the
  browser take at most 2 tabs at a time (`BROWSER_TABS`).
- **One system, many routes** (`jobhunt/systems.py`, 2026-11-11): the AI learns one site at a time, so it never
  sees the site it is on is the seventh on the same system; 北森 got about 120 route pages, one company at a time,
  before `beisen.py`. So the code compares: each route page's script comes down to the API paths it calls (a
  tenant id as `*`, the pages a role's link is built on left out), and a path the routes of 3 companies call, that
  no built-in scan reads, is a system worth one. `scan-route` says so when a new route joins such a group, and
  the AI passes it on to the user; `hunt.py systems` lists every group. On 2026-11-11 that found HotJob (7
  companies, read by the scan since) and one group's own talent sites (`/position/search`, 5 companies).
- **Reported to the developer** (`jobhunt/report.py`, 2026-11-12): systems.py sees one user's routes only, so a
  system shared by a few companies of each user's is never seen by anyone. The Companies table offers to report
  each API path the routes of 2 or more of the user's companies call (and the hosts 2 or more of them call it on):
  the user reads the whole text, in their language, then submits it as a GitHub issue filled in for them (needs a
  GitHub account) or copies it to send any other way, or ignores it; `hunt/reported.json` keeps it from being
  offered again. Only what companies share goes out: in a real tracker, one company's API host
  (`job-api.<company>.com`) and one path (`/indexes/<company>_jobs/query`) named the company, and a host on
  another domain than the company's sites was still the company's own. No company name, note or account.
- **阿里's talent sites** (`jobhunt/alitalent.py`, 2026-11-11, the second system `systems.py` found): a company's
  `talent.<x>` domain for its social list, and the group's shared `campus-talent.alibaba.com` for campus and
  intern lists. Read with no page opened: the API's CSRF check is double-submit, so any token sent as both the
  `XSRF-TOKEN` cookie and the `x-xsrf-token` header passes. A site whose addresses start with a language asks
  that language's API (`/zh/position/search`: 301 roles where the plain one gave 8). The shared campus site is
  read only for a company its address names (`circleCode=`, or a `filterParams` department), in every batch,
  a role in two batches once; one with no company named stays with its route, and the AI is told to name it.
  A list whose every page came, the last not full, is whole at what it gave (one said 8 and gave 7).
- **国聘's company pages** (`jobhunt/iguopin.py`, 2026-11-12): many state-owned companies and banks hire on an
  exclusive page of 国聘, `<x>.iguopin.com`, told by the address alone (nothing asked). The page's settings
  (`gp-api.iguopin.com/api/activity/exclusive/v1/info?domain=<x>`) name its company and the projects each job
  list shows; `/api/jobs/v1/project-job` lists their roles with a `total`, no sign-in. A list with roles of several
  of the company's units (a bank's head office and branches, all listing 信息科技类) names the unit in each title.
  Before, two companies had AI routes calling these APIs, one with its project id written in, so next season's
  project would have gone unread.
- Any other site (Xinghe's own site…) is read in Resume Studio's browser by a **recorded route**,
  as profiles are (`autofill/route.py`): the first scan lets Claude find the job list, sign-in included (the
  user signs in with the row's button), and record read-only page scripts; later scans replay them with no
  Claude. A route that stops working asks Claude to record it again. A route has at most 20 pages, each with
  2 minutes; a page that doesn't read (a slow site timing out, 2026-10-29) is named on the company, and what
  the other pages read is kept, closing nothing. A user abroad reads sites on the far side of the world
  (2026-11-02): a page gets 90 s to open and two more tries after 5 s and 15 s, pages in a row on one address
  share one opened page, and the company says how many of the route's pages didn't read.
- **How long a scan waits** is decided in one place, `jobhunt/patience.py`, for every reader (北森, Feishu, a
  route's pages): each reader's numbers are what a site near the user gets; across the Great Firewall (the
  computer's time zone outside mainland China and the site in it, or the other way round) a request waits at
  least 90 s with two more tries, and a site that answered slowly before is waited for three times its slowest
  recent answer (up to 5 minutes), with two more tries if it missed lately. Its answers are kept in
  `hunt/net.json`, and the system found reading each address in `hunt/providers.json`, so a restart forgets
  neither. A site that doesn't answer which system it runs on is "didn't connect, the next scan tries again",
  never "the AI has to learn it" (join.huolala.cn, 2026-11-11).
- Postings are matched across scans by a fingerprint (company, title, location, link; after career-ops'
  `listing-fingerprint.mjs`): new ones are marked **new**, gone ones **closed**, changed deadlines shown. A
  posting kept without a link that a later scan finds with one stays the same posting.
- **Today's changes**: after a scan the Companies tab says what is new, closed or changed, per company.
- **Only when asked** (2026-11-16): a scan starts from Scan all, a company's Scan, or the AI the user asked.
  A site added to a company is only checked (which system reads it), never scanned by itself. **Daily**: off
  until the user turns it on in Settings; then the window scans once a day when it opens (routes and APIs,
  never Claude).
- **Stop**: a running Scan all, or a company's Scan, stops at a click on the same button. As a download
  manager stops: the companies still waiting are dropped, the one being read is let go at once (its node
  process killed, its page reads abandoned) and nothing it read is merged, so no role is closed by a list read
  half-way; the companies already scanned keep their results.

### Building it, in order (before steps 2–5 below)

- **A. Companies fill themselves**: the fields above, logos, `hunt.py fill`, the four-column table, the
  deadline moved to roles, user-edited fields kept.
- **B. Paste a link**: a posting link becomes a filled company + a posting.
- **C. Open postings**: the postings layer, scanning by API and by recorded route, Scan all, today's
  changes, the daily scan.

All three were built on 2026-10-18. Choices made on the way:

- *Built:* career-ops' providers are **called, not copied**. career-ops already reads Moka (`mokahr.mjs`), Feishu
  (ByteDance's jobs.bytedance.com and `*.jobs.feishu.cn`), Tencent, Meituan, Alibaba, Greenhouse, Lever, Ashby,
  Workday and about a hundred more. `jobs/co_scan.mjs` loads its `providers/` from its own install through its
  `_registry.mjs`, the way its `scan.mjs` does, so its updates keep coming (the swappable-provider rule this
  project keeps). Without career-ops installed, every site is read by a route. A live check read 2,000 Tencent
  postings in seconds; Xinghe's own site has no provider, so it gets a route.
- *Changed 2026-11-12:* the providers are now **copied in**, since career-ops is to be removed. career-ops is MIT,
  so its code may be copied and changed, with its copyright and license notice kept beside it:
  `jobs/vendor/career-ops/` holds `providers/` and the dozen files they import, its `LICENSE`, `SOURCE.txt` (the
  commit) and js-yaml (MIT, the one package they need). The scan needs only Node.js, no career-ops install.
  `python scripts/update_career_ops.py` brings in career-ops' newest copy (it follows the providers' imports, and
  stops if they start needing a package not kept here); then run `scripts/check.py`.
- *Fixed 2026-11-14:* **a list a provider read in part closes nothing.** Most providers (Tencent, Workday, Lever,
  Moka…) keep the rows of the pages read when a later page fails, and say so only in a warning ("keeping the 192
  jobs collected so far"); the scan took that for the whole list and closed 800 of Tencent's roles. `co_scan.mjs`
  now keeps each provider's warnings while it reads and marks a list `partial` when one says so (a page failed, a
  cap was hit), and the scan keeps what came and closes nothing. Each request waits as long as `patience.py` says
  for that site (careers.tencent.com answers in 9 s from Australia; the providers' own limit was 10 s) and is asked
  again once when it doesn't answer; the answers it took are kept for the next wait.
- *Built:* **keywords** (career-ops' title filter): the roles the user looks for, on the Companies tab. Postings
  without one are kept but folded away, and don't count as news. Tencent alone lists thousands.
- *Built:* the **daily scan** never opens the browser by itself: sites read by a route wait for a scan the user
  starts (or are read when the browser is open already); providers run either way. It never starts Claude.
- *Built:* a site that needs Claude (no provider, no route yet) or a company with no known site is listed under
  "Today" with one button that asks Claude, for all of them at once.
- *Built:* adding a company in the window asks Claude to fill it in right away (in the open chat). A posting the
  user already applies to (same role name) is linked to that application, not offered again.
- *Built (2026-10-18 evening):* **the logo doesn't wait for Claude.** The user's Xinghe showed a grey "星" box:
  Xinghe was added before fills existed, nobody asked Claude, and the table stood a made-up initial in for the
  logo (user: "你他妈懂不懂什么叫公司logo？！"). Now a company with a site gets its logo from that site by
  itself, in the background (`jobhunt/logos.py`): the icon its pages declare (apple-touch-icon, then the
  largest icon), else `/favicon.ico`. It runs when a company is added, edited or filled, and once for every
  company when the window starts. Sites on a hiring system (Moka, Feishu, Greenhouse…) are skipped, since
  their icon is the vendor's. The logo's source is recorded, and Claude's `logo_url` or the user's own logo
  still replaces it. **A company without a logo shows no logo**, never an invented letter: the table keeps an
  empty slot so the names line up.
- *Built (2026-11-15):* **the Platforms table shows each platform's logo** the same way. The same finder reads the
  platform's own address (hiring-platform hosts are not skipped here: LinkedIn's icon is LinkedIn's), and the
  window looks at it before it is kept. A site that shows a script only a sign-in check or a 16 px icon (BOSS直聘)
  has its App Store app named in its preset (`app_store: "cn:<id>"`, the id stays when the picture's address
  changes), and the app's icon is used. Kept in the cache folder (`platform-logos/`, it can always be found
  again) with the address it came from: changing a platform's address drops the old logo and looks for the new one.
- *Fixed (2026-10-22):* **a logo changed from outside shows without a restart.** The panel's Claude drew an SVG
  "logo" and then wrote an official PNG next to it with its own script, around `hunt.py`: the record still named
  the SVG, and the picture's address was versioned by the record's `updated`, so the window kept its cached copy
  until it was reopened, and then showed the drawn one. Now the address is versioned by the picture file itself,
  the logos folder is watched (a change there refreshes the window), and both prompts say a logo is a real
  picture sent as `logo_url`, never drawn and never written into `resume-studio-data` directly.
- *Fixed (2026-10-23):* **a logo is looked at before it is kept.** New companies often came in with a blank
  logo. Two causes: the panel's prompt told Claude it could skip the logo once a company had a careers site
  (the site's icon would come by itself), and nothing ever looked at a picture before keeping it. A careers
  site's icon is often blank, 16×16, or the hiring system's own under the company's domain (ByteDance's system
  on `campus.dewu.com`). Now:
  - every `fill` sends a `logo_url` (main site, press kit, Wikimedia Commons' direct upload link, else a web
    search), and the prompt says never to leave a company without one;
  - before a picture is kept, the window draws it at 128 px (`checkLogo` in `web/hunt.js`, any format: png,
    ico, svg, jpg) and reports how much of it shows on a white page; `logos.verdict` refuses a blank one (under
    1.5 % shows), a plain block of one colour with no mark (F1 Solutions' site icon is a red square), or a raster
    under 32 px, and the logo the company had stays. The background icon finder passes
    such icons over for the next candidate. With no window open, only the size a png or ico states is checked;
  - once a logo is saved, `fill` writes the window's drawing to `resume-studio-data/.cache/logo-look/<id>.png`; Claude looks at it
    and leaves it: the app deletes the ones older than an hour (2026-10-27: Claude deleting it asked the user to
    approve a delete for every company, since deletes always ask). `hunt.py logo <company>` gives the same look at a logo already
    there;
  - a company's square mark (its site or app icon) is preferred to its wordmark: the tables show the logo in a
    26 px square, where a wide wordmark (Trip.com Group, Optiver, Metro Finance) shrank to a faint line. A
    wordmark is kept only where the company has no square mark (Infosys, F1 Solutions, xFusion).
- *Fixed (2026-10-23):* **a change shows while the user types.** The Applying workspace skipped every repaint
  while the cursor was in any of its boxes and never caught up, so a change from Claude waited for a switch of
  views. Now every change repaints at once (`repaintKeeping` in `web/ui.js`): the box being typed in comes back
  in the new page with its text, caret and focus. The rebuilt page's own box is kept (its buttons read it), and
  the typed text is copied into it. Only while an IME is mid-word does the repaint wait for the finished word.

## 2026-10-19: tables that work like a Notion database

The request:

- Progress holds only roles the user can apply for. Putting every scanned posting there wastes
  attention.
- The Applying tables should edit like a Notion database: columns that move, and select fields such
  as status that switch with a click in the table itself. Compare with Notion's docs and match them.

Progress already holds only applications (roles the user chose with "想投" or added); scanned postings stay on
the company's page. That stays the rule. Compared with Notion's help pages (Table view; Views, filters, sorts &
groups; Database properties), the tables lacked: moving, resizing and hiding columns, editing a cell where it
is, header menus, filters, groups, several views, and a board. > A 和 B 一起做：就地编辑、拖列调宽隐藏，加上筛选、分组、多个视图标签和按状态的看板视图。

### The design

One component (`web/dbview.js`) draws all three tables (Progress, Companies, Platforms) from a list of
**properties**, each with a type: `title`, `text`, `select`, `date`, `relation`, or a read-only `custom`.

- **Editing in place**, as in Notion: a select cell (status, how it goes in) opens its options under the cell;
  a date cell opens a date field; a text cell becomes a text box (Enter or leaving it saves, Esc cancels).
  The title cell opens the row's page; read-only cells open it too. A status change made in the table is the
  same event as one made on the role's page (it goes into the timeline).
- **Columns**: drag a heading to move it, drag its right edge to resize it. Clicking a heading opens its menu:
  sort ascending / descending, filter by it, group by it (selects), wrap text, hide. A **Properties** menu
  lists every property with an eye to hide or show it, and they can be dragged into order there too.
- **Filters**: rules like "Status is Applied, Tests", "Company contains 星", "Deadline is before …", "is
  empty"; all rules must hold (AND). Shown as chips above the table; each opens to be changed or removed.
- **Sort**: one or more sorts, in order; none keeps the table's natural order (company, then 志愿).
- **Group**: by a select property; each group has a heading with its count and folds away.
- **Views**: each table has several views as tabs, each with its own layout, columns, filters, sort and group.
  A view can be added (Table or Board), renamed, duplicated or deleted (the last one stays). Progress starts
  with "Active" (open statuses), "All" and "Board"; the others with one table view.
- **Board**: one column per option of the group property (status by default), cards showing the title and the
  shown properties; dragging a card to another column changes that value.
- Views live with the data in `resume-studio-data/hunt/views.json` (like a Notion database's views, they belong to the
  data, not to one window), through `GET/PUT /api/hunt/views`.

Built the same day (`web/dbview.js`, `jobhunt/views.py`). Choices made on the way:

- *Built:* **a table at its defaults fits its pane.** Notion's columns keep their pixel widths and the table
  scrolls; here, until the user sizes a column, every column is scaled to the pane from its own width, none
  below a readable minimum for its type, and long text wraps. The first column the user drags to a new width
  turns the view's widths into its own (the others keep what they had on screen), and from then on the table
  may run wider than the pane, as in Notion. A board always runs sideways (a column per status).
- *Built:* the **title** cell (the role, the company, the platform) opens the row's page; read-only cells open it
  too; the others edit in place.
- *Built:* on a **board card**, a date says which date it is (no heading above it there).
- *Built:* only one floating panel is open at a time, so a choice inside a panel (a filter's condition, a sort's
  property) unfolds within the panel; there is still no native `<select>` anywhere.
- Not built (Notion has them; not asked for): calculations under a column, ticking several rows to edit them
  together, conditional colour, side peek, the user's own properties, AND/OR filter groups.

## 2026-10-21: what is booked, on a calendar and a Gantt chart

The request: drop the next step and its date; instead, a role keeps **events**, added with a "+ Add" like the
timeline's, because interviews come in rounds (一面, 二面, 三面…) and each has its time. The usual rounds are offered
as choices. Progress gets a **Gantt** view and a **calendar** view, and the events can be exported (.ics) into the
user's own calendar app, such as Outlook. In the same pass: every page in Applying uses the whole width of its pane
(a role's page had been capped narrower than the table).

- **Data**: `schedule` on the application: `[{id: "E1", title, at: "YYYY-MM-DD[ HH:MM]", minutes, where, note}]`,
  kept in date order. Unlike the ledger it is edited and deleted freely (an interview that moves just moves).
  The old `next` / `due` fields move in once: with a date they become one of these, without one a line in the notes.
- **The role's page**: an Events card on top. Chips for the usual ones (笔试, 测评, 一面, 二面, 三面, HR 面, 终面, then
  any title the user has used), a date and an optional time, Add. Each event edits in place (how long, where,
  notes), can be deleted, and has its own "Add to my calendar".
- **The table**: an Events column with the next one coming (and how many more).
- **Calendar** (a view layout): a month, Monday first, with the events and the deadlines on their days; a click
  opens the role. **Gantt** (a view layout): a bar per role from when it went in (or was added) to today, or to
  its last event once it is over, with its events and deadline on it; it opens with today in sight. Both keep
  the view's filters; neither has columns or groups. Any table whose rows have dates can have them (`o.dated`).
- **.ics** (`jobhunt/ics.py`): every event and deadline, one role's, or one event, written to the export folder
  and opened, which on Windows hands it to the calendar app's import. Times are floating (no time zone): a 14:00
  interview stays at 14:00. Each entry keeps its UID, so importing again updates instead of duplicating.
  A subscribed live feed was not built: Outlook only subscribes to addresses it can reach, not this computer's.
- **Claude**: `hunt.py book / rebook / unbook / ics`; told to book a round whenever the user mentions one with a
  date or time.

## 2026-10-21: where a role is

The request: the location had been written into the role's name ("算法工程师（上海）"). It gets a field of
its own, with several values (one posting is often open in many cities), and remote as a value. Remote often has a
region limit, so a remote one must say which region.

- **Data**: `places` on the application: `[{kind: "onsite" | "hybrid" | "remote", area}]`. `area` is the city, or
  for remote the region it is open to (中国大陆, APAC…). A remote place without a region is refused; "不限" says
  anywhere. Hybrid was added next to the two asked for because postings say it as often as remote.
- **The window**: a Location column of chips (city with a pin, remote with a globe, hybrid with a house); a click
  opens the editor over the cell, saved when it closes. The same editor is on the role's page: the kind
  (on site / hybrid / remote), a box (several cities at once: 南京、上海), Add, and the places the user's other
  roles have, one click away. Search and filters ("Location contains 南京") read them.
- **Postings**: applying to a scanned posting turns its location into places ("北京/深圳" is two); one that can't be
  read as places (a bare "Remote", with no region) stays in the note as before.
- **Claude**: `add-role / edit-role --place 南京 --place "remote: 中国大陆" --place "hybrid: 悉尼"` (on edit-role the
  flags are the whole list; `--no-places` clears it), and is told never to put the place in the role's name.

## 2026-10-21: the world map

The request: Progress gets a world-map view of where its roles are; Companies gets one too, which needs Claude to
find out, when it fills a company in, which cities it hires in.

- **Companies hire in places**: `places` on a company, the same shape as a role's. It is one of the fields Claude
  fills (with a source, and told to always look it up); edited in the window it becomes the user's, like the others.
  A "Hires in" column and a field on the company's page, with the same editor as a role's.
- **Where a name is** (`jobhunt/geo.py`), worked out on this computer, never by an online service: GeoNames'
  list of every place of 15,000 people or more (CC BY 4.0), with its Chinese, Japanese and Korean names, built
  into `jobhunt/data/cities.tsv.gz` (1.1 MB) by `scripts/build_geo.py`. "杭州·余杭区" is found by its parts,
  "北京市海淀区" by its start; of two places with one name, the bigger wins. `GET /api/hunt` carries `geo`:
  every area in the tracker → `{lat, lon, name, country}` or null.
- **Pinning**: what the list doesn't know (a park, a campus), or puts wrong, the user places by a click on the map
  (from "Not found on the map", or a pin's "wrong place?") and Claude with `hunt.py pin "<area>" <lat> <lon>`.
  Pins live in `resume-studio-data/hunt/geo.json` and win over the list. `hunt.py where` shows where everything landed.
- **The map** (a view layout, `o.located` on a table, like `o.dated` for the calendar): Natural Earth's land
  (public domain, 50m) drawn as one SVG path in the Miller projection, `web/geo/land.txt` (285 KB, fetched when a
  map first shows). Coastlines only, no country borders: borders are disputed, and the user's question is "where
  are my roles", which cities answer. A pin per city with how many rows are there; pins that would overlap join
  ("上海 +2") and a click on a join zooms in; a click on a pin lists its rows. Wheel zooms where the pointer is,
  dragging pans, "Show every place" fits them all. A company's headquarters is a hollow pin when it doesn't hire
  there too. Beside the map: remote rows by region, places not found, and rows with no place yet. Filters apply;
  sort, group and properties don't show.

## 2026-10-21: the deadline is an event; the batch (removed 2026-10-30)

(Superseded in part by "no deadline column; the next step" below: no `rolling` flag, no Deadline column.)

The request: a role's deadline was a field of its own, set once and never changed, and many roles have none
(招满即止: they close when filled). Roles already keep events with times, so the deadline becomes one of them,
which every new role starts with. A date field that can say "rolling" was asked for too. And a **batch** (27秋招,
27寒假实习, 27春招) to manage roles together, without being specific to China: abroad the same thing is a 2027
Graduate Program or a Summer Internship intake.

- **The deadline** is the event of kind `apply` in `schedule`: `{id, kind: "apply", title: "投递截止", at, rolling}`.
  `at` is when applications close, or empty; `rolling: true` says it closes when filled, with no date. Rolling is
  a flag beside the date, not a value inside it: everything that reads a date (sorting, the calendar, .ics,
  "late") stays a date, and only the screens show the two as one field. No start date: it was proposed and turned
  down (the day a round opens is worth a note at most).
  - Every new role gets one, its date unknown. It can be deleted ("Add a deadline" brings it back); there is at
    most one per role. Without a date it is on neither the calendar nor the .ics; with one it keeps the UID the
    field had, so importing again updates it.
  - `deadline` stays the word the window and Claude send to set it: a date, `rolling` (or 招满即止 / 滚动招聘),
    or "" to clear. The old field moves into the event once (`Hunt.migrate`).
  - The table's Deadline column reads it: a date (red once past while the role is open), or "滚动招聘 · 招满即止".
    Its cell has a date box, a "rolling" choice and Clear. On the role's page it is the first row of Events; its edit
    has the same rolling choice, and a date ends it.
- **The batch** is `batch` on the application, the user's own words. Nothing is built in, so no country's rounds are
  forced on another. The column is a select whose options are the batches the user's roles already have: type to
  find one, or type a new one and Enter. Group by it, or filter by it ("Batch is 27秋招"), to work a round as a
  whole. On the role's page it is a box offering the same names.
- **Claude**: `add-role / edit-role --deadline YYYY-MM-DD|rolling --batch 27秋招`, told to reuse the batch names the
  user has rather than invent a scheme.

## 2026-10-21: no deadline column; the next step

The complaint: the deadline field was meant to be gone, events alone. The data had no field any more, but the table
still had a Deadline column (it read the 投递 event), so on screen it was still a field of the role. And "no date
yet" was a third state beside a date and 招满即止, where the user meant two: a date read from the posting, or none,
and none is 招满即止.

- **One column for one thing to do: 下一步 (Next step)**, what CRMs call the next activity (Pipedrive, HubSpot): what
  and when in one cell, like an entry in a calendar, so a date never reads as a field of the role. It shows the
  soonest thing still ahead: the 投递 event while the role is not applied to yet (with "还有 N 天", or "已过 N 天" in
  red), then each round to come. "+N more" when there are others; the full list is on the role's page, which a
  click on the cell opens at its events. Sorting by it is sorting by date, 招满即止 last. The Deadline column is gone,
  and the old Events column became this one; saved views put it where the Deadline column was (`views.clean_view`).
- **The 投递 event has a date or none**: none is 招满即止. The `rolling` flag is dropped (`Hunt.migrate`), and so is
  "no date yet". Its edit has "不设日期（招满即止）", which clears the date.
- **Claude** sets it with `--apply-by YYYY-MM-DD` (the field is `apply_by`), only when the posting gives a date.
  A scanned posting's closing date goes into the new role's 投递 event the same way.

## 2026-12-30: one Progress card, no Latest column, tables that open at once

- **The role's page had two cards for one thing**: Events (what is booked) and Progress (what happened). A round that is
  over is history as much as "Applied" is. One card, **Progress**, in two parts: **Upcoming**, soonest first, and
  **History**, newest first, where past rounds stand among the other lines by their day. Each part has its own button to
  add to it (Add to schedule, Add a note); the form opens in place. "Apply by" is one of the common ones in that form.
  An apply event of a role already applied to is kept, quiet, after what is still ahead.
- **Status and Latest said the same thing**: Latest showed the last event, which is mostly the status change itself.
  Status stays (it is what is filtered, grouped and dragged on the board), Next step stays, and Latest became **Last
  updated**: only when, not shown until asked for. Saved views follow (`OLD_KEYS` in web/dbview.js): the column goes,
  a sort or filter by it goes on.
- **Speed**: the overview copied the whole resume once per field of every site's form (35 copies a look: 0.43 s, now
  0.09 s); a page of the employer directory was held 1.5 s for the day's market values, which now come after the rows;
  the user's list is matched to the directory once per change of either. The window asks for Applying's data and the
  directory's first page before they are opened.

## 2026-10-21: booking a round moves the status

The question: are the status and the events linked? They weren't: setting Interviewing booked nothing, and booking
一面 left the status at Applied. They mean the same thing, so now:

- **Booking moves the status forward** (`Hunt._advance`). An interview (a title with 面, or "interview")
  moves the role to Interviewing; a test (笔试, 测评, 机试, OA, assessment…) moves it to Tests. It only goes forward
  along Want to apply → Applied → Tests → Interviewing, never back, and never off an outcome (offer, rejected…).
  A title it can't read (宣讲会) changes nothing; the deadline never does. A renamed event counts too (笔试 → 一面).
  The ledger gets the status line ("约了一面", by window or chat). The window says "状态已改为面试中" with Undo.
- **A status doesn't book anything.** An undated 一面 would be noise (it may not be arranged yet, or it is already
  the second round). Instead the Add row on the role's page has the next round ready: in interviews the first of
  一面 / 二面 / 三面 / 终面 not booked yet, in tests 笔试 or 测评. Only a date is missing.
- **No automatic outcome**: a round whose time has passed says nothing about how it went, so it changes nothing.
- **"Late" is for roles not applied to yet**: a deadline past on a role already applied to no longer shows red.
- **Claude** is told booking does the status, so `status` is for outcomes or when nothing was booked.

## 2026-10-21: a mock interview on every entry

Interviewers ask about what the resume says, so the preparation lives with the entry, under its bullets:
`interview: [{q, a, follow_ups: [{q, a, follow_ups…}]}]`. It is private like `notes`: never rendered, never in a
subset's versions, kept when a version is restored.

- **Predict the questions** (`mock`): Claude reads the entry's bullets, notes and project folders and adds about 8
  questions, most likely first, each with an answer and one or two follow-ups. An optional line says the role or
  JD to aim at. It adds; it never rewrites questions already there or answers the user wrote.
- **Answers stay inside the fact boundary**: first person, about a minute, STAR for behavioural questions, and
  where the facts run out a 【to fill in: …】 says what the user must supply. A made-up number is worse in an
  interview than on paper, because the follow-up finds it.
- **Follow up** (`probe`) on any answered question: the 2–3 things the interviewer asks after hearing that answer.
  **Answer it** (`answer`) on a question the user wrote.
- **Hide answers** to practise: each answer opens on its own; the choice is remembered in this window.
- Claude's change shows in the usual before/after card (the questions as an outline) with Undo.
- The questions are written in the resume language being edited, so an English and a Chinese set can sit side
  by side.

## 2026-10-21: a role reads its own page; links leave the window; what Claude fills, the user can change

Found in use: "Want to apply" added a role with an empty JD; clicking a careers site's link blanked the whole
window and loaded the site inside it; the careers sites Claude found could not be changed; one company's
Feishu site scanned "OK" with 0 roles while it had 37 open.

- **A role with a link reads its page** (`jobhunt/reader.py`, no Claude): whenever a role gets a link and has
  no JD (Want to apply, a link typed in, `add-role --url`), its page is opened in Resume Studio's browser, in a
  tab of its own in a window off the screen (not minimized: a minimized window stops painting and script-drawn
  sites never draw the posting), and closed again. The JD is the smallest part of the page holding the most
  section headings (岗位职责, 任职要求, Responsibilities…); without headings, the longest run of text, and only a
  long one (a short notice must never replace a JD). The location and the apply-by date are taken from labelled
  lines, and only where the role has none. The JD card says "read from its page" with the date, "Read its page
  again" replaces it after asking, a JD edited by hand drops the mark, and a page that didn't read says so and
  offers Claude. Checked on Moka, 北森 (zhiye), Feishu and Workday postings.
- **Links open in the computer's own browser.** One handler in `web/ui.js` catches every link to another site
  (left or middle click), anywhere in the window. Before, only the chat and the plan caught theirs; any other
  link replaced Resume Studio with the site. "Open its site" uses the everyday browser too; Resume Studio's
  browser is in the menu, for signing in and for Claude's work.
- **The careers sites are the user's to change**: each row's kind and address, removed, or one added; an edit
  makes them the user's (`kept`), so Claude's next fill leaves them. The field below is now "Where you sign up".
  The same for the logo: change it (a picture from the computer) or remove it, and it stays so.
- **Feishu portals**: a Feishu tenant has a portal per kind of hiring, named by the first part of its address
  (`/123456` campus, `/index` experienced), and its search API answers for the portal in a `website-path`
  header, with nothing at all without it. career-ops' provider sends none; `jobs/co_scan.mjs` adds it from the
  site's address (career-ops' file is left alone, so its updates keep flowing) and points each role's link at
  that portal. An address that is no portal now reports an error instead of an empty "OK".
- **Nothing silent**: a scan that read fine and found nothing says so and where to look; a role already added
  shows a tick and its status, so it never reads like the "+ Want to apply" button next to it.

## 2026-10-22: a company added twice

A company the user forgot they had added came in a second time when its name was written another way: the
check compared the new name with the names on the list only, never with their aliases (where Claude puts the
official and English names), and never caught 字节 next to 字节跳动有限公司.

- **The same company** (its name or one of its aliases, any case and spacing) is refused: in the window, in
  "Add an application" (there the role goes to that company), from Claude (`add-company`), and as a new name
  for another company. The form stays open with what was typed and names the company, with the date it was
  added and a button that opens it.
- **A close name** (one inside the other: 字节 / 字节跳动有限公司, ByteDance / ByteDance Ltd) asks, never refuses:
  the company it may be with a button to open (or use) it, and the dialog's main button turns into "Add anyway"
  (for the very same company, into "Open <company>"): the main button always says what it does now, never one
  that does nothing while the way on hides in the notice. A click within 0.4 s of the notice (a double-click on
  Add) doesn't count; changing a field puts "Add" back. Claude adds such a company with `--different` only when
  it really is another one.
- **A company's arm in a country is another company**: its own careers site, its own hiring. When what the
  longer name adds starts or ends with a country or region (McDonald's Australia Pty Ltd, Siemens Deutschland,
  日本マクドナルド, 麦当劳（中国）有限公司, McDonald's APAC), nothing is asked. The names are every country,
  territory and region in 29 languages from Unicode CLDR, plus the regions companies are run by (APAC, EMEA,
  DACH, 大中华区…), built by `scripts/build_regions.py` into `jobhunt/data/regions.txt` and used offline. Short
  names that are parts of ordinary words (US in campus, タイ in タイヤ) are left out, and a name in the middle
  of what was added doesn't count.

## 2026-10-26: no closing date made up; built-in events follow the language

Every new role got an apply event with no date, and no date was shown as "滚动招聘 · 招满即止": a whole column
said the roles close once filled when the posting had only not said when it closes. The empty Add row under it
also had today's date filled in, which read like a deadline someone had set. And an event's name was saved in
the language of the day it was made, so the same list said 投递截止 on some roles and "Apply by" on others.

- **A closing date only from what the posting says.** A role gets an apply event when the posting (a scan,
  Claude reading its page, or the user) gives a date, or says it closes once filled: then `rolling: true`.
  Not knowing is no event, and the Next step cell stays empty. `apply_by: ""` drops the event. Claude is told
  never to guess a date or call a role 招满即止 (`jobhunt/prompts.py`).
- **招满即止 is its own state again**, set by the posting's words (rolling, 招满即止, 滚动招聘…) or by the user's
  "不设日期（招满即止）" toggle in the event's edit. The 2026-10-21 rule "no date is 招满即止" is gone.
- **The Add row's date starts empty**: the user picks it.
- **Built-in events read in the interface's language**: the apply event and the usual rounds (笔试, 测评, 一面,
  二面, 三面, HR 面, 终面) are saved by `kind` with no title, and shown by name in whichever language the window
  is in (as Gmail shows Inbox in the user's language while the user's own labels stay as written). A title
  the user types, or renames one to, is theirs and stays as written. The chips are the built-in names in the
  interface's language, then the user's own titles.
- **Once, on old data** (`Hunt._builtin_events`): titles that name a built-in event in any interface language
  become that kind, and the dateless apply events made for every role are dropped, unless the user put a note,
  a place or their own name on one.

## 2026-10-26: a long table scrolls with its page; the heading row stays

To keep the heading row on screen, the table had been made a box that scrolls on its own and takes "the height
the page has left". That only worked where a toolbar alone stands above the table. On the Companies tab the
Today card took most of the window: the table became a 345px slot (275px, two companies, in a 700px window),
the page no longer scrolled, and in short windows the frame's foot was cut off and two scrollbars were nested.

- **The page scrolls, as everywhere else**, and the table is as long as its rows.
- **The heading row is a box of its own** (`.dbv-head`) that sticks to the top of the page while the table
  passes under it. A sticky box sticks to the nearest box that scrolls, and the rows' box must scroll sideways,
  so the heading row and the rows are two tables with the same columns (as in AG Grid and Notion's inline tables).
- **Sideways**: the rows' box scrolls, with frozen columns kept at its left. The heading row and a scrollbar
  that stays at the foot of the window (`.dbv-hbar`) move with it. Resizing a column resizes both tables.
- **A repaint keeps the table where it was**, down the page and sideways (`DBV.scrollX`, per view).
- Checked by `test_a_long_table_scrolls_with_its_page_under_a_heading_row_that_stays` (every tab, a 650px
  window) and two layout states (scrolled both ways; the Companies tab scrolled to its end).

## 2026-10-27: places are picked from a list; research is in the language of where the user goes

A place was the text someone typed, so one table said 悉尼 on one row and Sydney on the next, whichever language
the window (or the chat) was in at the time. Company research had the same flaw: Claude wrote it in whatever
language the examples it was shown were in, so an Australian firm could be described in Chinese while the chat
answered in English.

- **A place is picked from a list and kept by its id** (`jobhunt/geo.py`), as LinkedIn's and Workday's location
  boxes do: a city by its GeoNames id (every place of 15,000 people or more, with its name in every interface
  language), a country or region by its CLDR code, and hiring's own regions (不限, APAC, 中国大陆…). It reads in
  the window's language everywhere. Typing suggests places (the bigger first, told apart by state and country);
  text written before is looked up once (`Hunt._place_ids`, the files kept as `*.before-place-ids.json`).
  A company's `location`, free text, became its headquarters city, `hq`.
- **Text is matched carefully.** A city after its province is the city (湖南长沙 is 长沙, not 湖南, a town in
  Japan; `Hunt._place_ids_again` redid the lookups the first pass got wrong, on rows not changed since), and a
  name in brackets counts ("美国加州卡尔弗城(Culver City)"). Any other ending is not trusted.
- **What the list doesn't have is looked up on OpenStreetMap**, in the background after every change: the
  name alone goes to Nominatim, one request a second at most and each name once (its usage policy; never while
  typing). A hit must carry the name that was asked for: Nominatim once offered Brisbane, USA, for 纳拉布里
  (Narrabri). Found places (雄安 is 雄安新区, Xiong'an New Area) are kept in `resume-studio-data/hunt/places.json` with their names
  in every language and their state, and from then on behave like the list's own: suggested, on the map, read
  in the window's language. What isn't found stays as written, marked, and can be pinned.
- **Company research is written in the language of where the user goes for the company**, never the window's
  (the user switches it) or the chat's (`jobhunt/writing.py`): the country of the roles they apply for there,
  else of its headquarters, when their resume is written in one of its official languages (CLDR, most spoken
  first); else English. So a German company's office in Sydney is in English, a German one in Germany is in
  German only for a user with a German resume, and simplified and traditional Chinese stand in for each other.
  `show` names the language and why; `fill` answers when what was sent is in another one, and Claude sends it
  again. Research written before (or for another place) shows a bar on the company and over the table, with a
  button that asks Claude to write it again: nothing is rewritten without the user asking.
- **Claude leaves the logo preview png alone.** It was told to delete it after looking, and a delete usually needs
  the user's approval in Claude Code, so each company research stopped to ask. The
  app clears the ones older than an hour itself.

## 2026-10-30: no batch; roles follow their postings; the version that went out is picked

Asked for: drop the Batch column. The daily scan already reads every company's site, so the roles in Progress need
no round to be sorted by: a role whose posting is taken down should change status by itself. And the Resume sent
cell should let the user pick which resume went out, where they click, instead of opening the role's page (which,
for a role on the company's own site, the default, had no picker at all).

- **The batch is gone**: from the table, the role's page, `hunt.py add-role / edit-role` and Claude's instructions.
  Old values stay in `applications.json` unread. The postings' own kind (campus, intern) is the site's, and stays.
- **A role follows its posting** (jobhunt/postings.py `_follow`). Roles are linked to postings by their link, or by
  their name (as before). When a scan that read every list finds the posting gone: a role at Want to apply becomes
  **Posting closed** (a new status, not open, so it leaves Active; `discarded` in career-ops), with a timeline line
  from the scan. A role already applied to, in tests or interviewing only gets the timeline line: postings are often
  taken down once they have enough applicants, while their interviews go on, so it says nothing about that role. A
  posting back on the site puts a role it closed back to Want to apply.
- **Resume sent** is edited over its cell: the subset, then the version (as it is now, kept as a new one if it
  changed, or an older one that went out before it was marked here), Mark as sent, and the sends so far. The role's
  page has the same picker for every channel; a role on a company's site can still be marked with all its others
  from the company's page.

## 2026-11-03: what an AI changes is checked on the way in, named exactly, and can be undone

What happened: Codex, on Windows, ran its commands in Windows PowerShell 5.1, which pipes text into a program as
ASCII (`$OutputEncoding`). Every Chinese letter it sent with `--stdin` arrived as "?": a company's official name was
saved as the alias "??????????". A later chat researching 九牧集团 sent the company's name as "????" the same way,
the lookup took a unique part of a name as enough, "????" was part of that alias, and 九牧's research was written
over 智加科技's. Nothing kept what had been there; it came back only from Codex's own session log.

Industry practice for an agent with write access is: validate input at the boundary, address writes exactly, and
keep an audit log every change can be reverted from. So:

- **Text whose letters were lost is refused** (core/lost_text.py): pure ASCII with runs of "?" where words were. The
  scripts check their stdin, `--file` and arguments (scripts/_bootstrap.py `read_input`, `guard_args`; a UTF-16
  file from PowerShell's Out-File is read, a file in the code page is refused); the window checks every request
  to `/api/hunt/do` the same way. The refusal tells the agent how to send it: a UTF-8 file with `--file`, or JSON
  with `\uXXXX`. Agents on Windows are told this up front, and the Python they run speaks UTF-8 (`PYTHONUTF8=1`).
- **A change names its company exactly**: its id, or its whole name or alias (any case and spacing). A part of a
  name is still enough to read (`show`), never to change; the refusal lists the companies it could be. A role
  inside a company named exactly may still be a unique part of its name.
- **Every change from a chat is kept** (jobhunt/history.py, `hunt/history.json`, the latest 1000): the fields it
  changed, before and after, which chat, when; a logo picture it replaced is kept by its sha1. **Undo** puts back
  only the fields that still hold what that change left: one the user or a later chat changed since stays, and the
  undo says so. A company or role a chat added goes, unless it changed since. The window shows them under **What
  the AI changed** (the Companies toolbar, and More on a company or a role); the agent sees `kept as change H12`
  after each change and has `hunt.py history` / `hunt.py undo H12`, to fix its own mistake at once. A scan's
  postings and a sent resume aren't kept here: scans are read again, sends keep their own versions.
- **A logo a site won't hand a script** (九牧's site closed the connection) is fetched by Resume Studio's own browser,
  off the screen. When that fails too, the agent is told where else to look rather than to stop.

## 2026-11-04: a read is checked against the site's own count; tracks pick the roles

What happened: a careers site said 448 roles; the scan kept 381, and only the agent's own last sentence said the
numbers differed. Two causes, one in our code and one in the process:

- **Our code dropped them.** `same_once` (jobhunt/scan.py) treats "same title + same long number in the link" as one
  role read twice (a Feishu board under two addresses). Hotjob puts the *company's* tenant id in every link, so
  every title posted twice (the same trainee role in two cities) collapsed into one: 67 real roles gone. A number
  shared by three or more different titles is now the company's, never a role's id.
- **Nothing checked the result.** A cheaper model can stop early and say "done". A route now returns
  `{total, postings}`, `total` read from the site on every run ("共 448 个职位", an API's total_count). Each scan
  compares it with the different roles read: short by more than 2% (or 2) is `short: [read, total]` on the
  company, said in the companies table ("381/448 read"), on its page with **Let AI read the rest**, on Picked for
  you, and to the agent as "not done" by `scan-route` and `show`. A short read closes nothing. A route with no
  `total` is told it can't be checked.
- **A route was kept before it was checked** (鹏芯微, 2026-11-05: 20 of 24 kept, then the next scan read none and
  the window blamed the site). `scan-route` now runs the route once first and keeps it only when it reads roles,
  as many as its site says; otherwise the AI is told why and the company keeps the route it had. The scan right
  after uses what that try read. A page whose script reads no roles is read once more, 8 s later (a list that
  draws itself late), and a route that still reads none says so, never "the site has probably changed".

Then **tracks**: a user goes for several kinds of role at once, and a scan of a big company lists hundreds of roles,
so "the roles you look for" (one list of keywords) became tracks, after career-ops' `title_filter` (its matching
rules copied, so the two agree: case and accents folded, 2-3 letter acronyms only as whole words with a CJK letter
as a word edge, `+` joins words that must all appear, `exclude` rules titles out). Each track has a name, keywords,
exclusions and the resume subset it goes out with. No AI runs per posting: it is free and instant on every scan.

- **Matching roles** (a tab): every company's open roles in a track, newest first, switched by track, "New this
  week", "Show added", one click to Want to apply. A company read in part is named above the list.
- A company's page tags each role with its tracks and folds away the rest; the table counts only those.
- **Let AI set them up**: the agent builds tracks from the resume subsets (one subset is one kind of role) and the
  words real titles use, then checks them against a company's titles. The old `keywords` list became track 1.
- **A picked role's description checks its track and names its skills** (2026-11-14, `jobhunt/skills.py`, no AI).
  Screening stays on titles alone. Once a role is picked (Want to apply) and its description is read:
  - *Skills*: the phrases a requirement names after 熟悉 / 掌握 / 精通 / 有…经验 / "experience with" / "proficient
    in", the tool-like Latin words in it, and every skill learned from earlier descriptions (`hunt/skills.json`,
    named in two at least). No word list made for one field: a 会计 role gets CPA, 税务筹划, 合并报表, SAP. A
    requirement about a degree names subjects, never skills. The progress table has a Skills column; the role's
    page lists them, a wrong one is taken off (and never named again, on any role), a missing one typed in (and
    looked for in every description).
  - *Track*: when the duties use another track's words in far more of their lines (3 at least, twice its own
    track's), the role's page says which, with the counts, and offers "Move to …" or "Keep it"; the table shows a
    dot. Nothing is moved for the user. A role put in a track is in that one only, in Matching roles too.
- **Two match scores: the rules' first, the AI's after Want to apply** (2026-11-14, `jobhunt/rank.py`, `hunt.py fit`).
  The rules' score is the share of a description's skills (the extractor above, any field) that the resume it goes
  out with names; a skill written with more around it counts by its core ("Python编程开发" by Python). It used to
  count Latin words and a fixed list of IT terms, so a product manager's description had no score. Want to apply
  then asks the window's AI, in a chat of its own, to read the description against the resume and keep a score,
  why, what the resume has for it and what it lacks; a new description drops it. The role's page has a Match score
  card with both; the progress table a Match score column (the AI's when there is one).
- **The rules' score is two numbers: coverage and mastery** (2026-11-14, `jobhunt/rank.py`, `resume/skills.py`).
  Many projects were written with AI, so a skill in a resume says nothing about whether the user can use it.
  *Coverage* is the score above (does the resume pass a keyword screen); a skill is matched as a word of its own,
  so Java is no longer found in JavaScript. *Mastery* reads the skill catalog's levels (named 精通 / 熟练 / 熟悉 /
  了解, judged by how an interview on the skill would go: expert and strong count in full, working 0.3, none nothing): of the description's skills, the ones rated, and the ones the resume doesn't
  name at all (nothing says the user has them). A skill the resume names without a level is left out of it and
  listed as not rated; none rated yet, no mastery (a 0 would read as "can't do any of it"). Picked roles sort by
  mastery when there is one. The levels are set on the skill chips of the resume, or accepted from the AI's
  reading of the fact layer (the Skills section's strip).
- **Resume Studio.exe always opens its own window** (2026-11-14). An instance on the same data file served to a
  browser (a dev server, a tab) is asked to stop (`/api/yield`) and the window opens; a window never yields.
- **A company's nature list** offers the kinds of the company's own country when it has a list (else those of each
  country in the profile), then only the common kinds those lists leave out (Australia names no private company).
  Claude finds the companies still to fill with `hunt.py list --missing nature`.

### What comes next (a flow review, as an agent engineer)

The flow today: add a company → AI fills it → scan → (now) picked roles → Want to apply → JD read → resume subset →
fill the site → submit → track progress. What still costs the user attention, most valuable first:

1. **Rank inside a track, not just filter.** *Done 2026-11-04, first version; changed 2026-11-07:* a scan only reads
   the sites' job lists and picks roles by title (no browser pages, no AI). A role's own page is read when the user
   clicks Want to apply (its description goes on the application). *Changed 2026-11-15:* after a scan, the matching
   roles of the companies it scanned have their pages read in the background and are scored as each comes in (at
   most 80 a scan, newest first; the daily scan only with the browser open), and a track change reads the roles it
   takes in; scanning one company still never opens another's pages (2026-11-07). "Read and score" reads every
   matching role left, newest first, and can be stopped (`jobhunt/rank.py`, one page a second, kept in
   `hunt/jds.json`). A score is never stored: it is worked out from the description, the tracks and the resume as
   they are now, so a resume or skill level change scores every role again without reading anything. Then the skills its description names are compared with the skills the track's resume subset
   names: "86% fit" on the row, the words matched and missing on hover, and a "Best fit first" order. Still to do:
   hard constraints (city, batch, graduation year) and the AI's written note for the top few.
   Original note:  A title match says "this kind of role", not "a good one for me". After
   the cheap filter, score each picked role locally against its track's subset (`jobs/fit.py` already counts a
   JD's keywords in a subset; give it the JD, which `read` fetches) and the user's hard constraints (city, batch,
   graduation year, deadline). Only the top few per day go to the AI for a written fit/gap note. Filter free, rank
   cheap, judge with AI only where it changes a decision.
2. **A daily brief instead of tables to scan.** "Today" becomes: N new roles in your tracks, the 5 best with why,
   3 deadlines this week, 2 sites that read short or broke, 1 interview tomorrow. One screen, each line one click.
3. **Every agent task ends with a program check, generalised.** Done here for scans (`total`), before for routes,
   fills and JDs (docs/AI_BUTTON_CHECKS.md). Remaining: a check per AI button run by the server, not the window, so
   a chat the user started by typing is checked too; and a retry budget (a second try with "here is what is still
   missing", then a stronger model when the user allows it), so a weak model's early stop costs no attention.
4. **Deadlines as the driver.** Many campus postings carry no date on the list but do on the JD page. Read the JD for
   every picked role (not only applied ones), so the apply-by calendar is complete and the brief can warn in time.
5. **Learn from what the user does.** Roles the user adds vs. ignores in Matching roles are labels. Suggest a missing
   keyword ("you added 4 roles with 智能体 that no track caught") or an exclusion, never change tracks silently.
6. **Batch the 网申 itself.** One sign-up per company covers several roles; once the subset and the choices are
   known, the agent pre-fills the form from the subset version and stops before Submit, for many companies in a
   row, each awaiting one click.

## 2026-11-15: pushing a profile change needs no AI after the first time

Before: "Check for updates" already read a profile with no AI (a read route the AI recorded once), but every
push of a change ("Make these changes") opened an AI chat. That was slow and spent quota on the same clicks each
time. Now each kind of change is pushed by a **write recipe** (`autofill/recipe.py`), recorded once by the AI:

- **What a recipe is.** A list of steps for one kind of change: one recipe per section and operation
  (`experience.update`, `experience.add`, `experience.remove`, …, `basics.about`, `skills.add`). A step opens a
  page, finds an item by its current text, clicks a control by its role and label, types into a labelled field,
  chooses in a dropdown, sets a date picker, or saves. Values come from the change: `{title}` is the new title,
  `{site.title}` the one the site has now (to find the item), `{start.year}` / `{start.month}` are parts of a
  date. Recipes are stored next to the read route in the site's state file.
- **Recording.** The first time a kind of change is pushed, it goes to the AI as before. The AI now also writes
  the recipe (`browser.py recipe`), tries it without saving (`push --dry`), and makes the change through it
  (`push`). The first push of that kind therefore already proves the recipe on the real site.
- **Replay.** Later pushes of that kind run the recipe in Resume Studio's own browser tab, one change at a time,
  with real input events, so React / Vue / AntD fields take the value. After saving, the read route reads that
  section again, and the change counts as done only when the site shows it. The list says for each change
  whether it goes "By recipe, no AI" or "By the AI". A push where every change has a recipe needs no AI at all.
- **Dropdowns.** A dropdown with a fixed list (a degree, a city as a native select) has its options stored with
  the recipe. A value not on the list fails before the browser is touched. A searchable or async picker (a
  school or company that suggests as you type) types the value and takes only the suggestion that reads exactly
  that; anything else is a failure, never a guess. (The user's proposal was to store every dropdown's options.
  That is right for fixed lists only: a searchable picker's options depend on what is typed, so there the check
  is an exact match on the suggestion.)
- **Failures stop.** Each failure stops that change and says at which step (shown as "Stopped at step 2 (click
  “编辑”): …"); the change is never retried on its own. Before saving, the open dialog is cancelled, so nothing is
  saved. A recipe the site no longer fits (a redesign renamed a button) or whose save the read-back doesn't show
  is marked broken. The next push of that kind goes to the AI, and the failed change offers "Let the AI do it and
  record the recipe anew", the same pattern as a broken read route. A value the site has no option for leaves
  the recipe as it is. A sign-in page during a replay stops the whole push and shows the sign-in banner.
- **Safety.** A recipe is checked when the AI saves it and again on every click: it never presses anything that
  applies, messages, greets a recruiter or changes 求职状态 (`NEVER_PRESS` in `autofill/sites.py`, plus each
  site's own list; on a company's careers site also a bare 提交 / submit). Only a remove recipe may press a
  delete. It never types into a password or verification-code field, and it must start by opening a page of
  that site.
- **Tests.** `tests/fake_sites/editor/profile.html` is a fake online resume editor: an edit dialog per item with
  React-like fields, a native select, an AntD-like dropdown, searchable company and school pickers whose
  suggestions arrive late, year-and-month date pickers, a delete confirmation, and 立即沟通 / 求职状态 buttons
  that must never be pressed. `tests/test_autofill_write.py` records five kinds through fake Claude, then pushes
  an edit, an add, a delete, a custom-dropdown pick and an about with no AI call. It also covers a value not on
  a list, a search with no exact suggestion, a save the site drops, a redesign, and a sign-in during the push.

## 2026-11-20: the employer directory (公司库)

- The open campus-employers database (its own public repository) ships with the app: `scripts/sync_directory.py`
  copies its compact per-country files (`docs/data/index.json`, `<cc>.json`) into `jobhunt/data/directory/`, so a
  fresh install has every employer offline. At most once a day, off the start and never waited for, the app reads
  index.json on GitHub raw; when it is newer (by its build time, `version`, else its day, `updated`: two copies
  built the same day differ only by version), the country files whose `sha` differs from the file in hand (all
  of them when the index gives none) go into `<data>/.cache/directory/`, and the newer copy is read. A failure goes to
  `update.log` there, nothing else (`jobhunt/directory.py`).
- Thousands of employers would bury the few the user applies to, so the directory is a page of its own (Companies
  toolbar → 公司库), read-only, paged by the server 50 rows at a time, searched by name, alias, industry or city
  and filtered by country, industry, nature and a confirmed careers site. It replaced the summary-table (xlsx)
  import, which relied on bought tables the user rejected.
- 添加 maps a record into `Hunt.add_company`: name, the registered name and other names as aliases, industry,
  nature in the app's own list (a `<cc>.company` with a parent group is left unclassified for the AI rather than
  guessed private or foreign), headquarters and cities through the place list, the careers site with its system,
  the homepage as its own field (`homepage`, never a careers site the scan reads), and the notes (citizenship,
  work rights). A row whose name or alias is on the list shows 已添加; a close name asks first, as any new company does.
- 2026-12-22, companies added from the directory were left half empty. Adding one now asks the AI to fill it in, as
  adding by hand always did (`askFill`). Each row names its logo (`logo`, a file in the database's `docs/logos/`): the
  window asks `GET /api/hunt/directory/logos/<file>`, which keeps it in `<data>/.cache/directory/logos/` the first
  time it is shown (tens of thousands of pictures are too many to ship), and the added company takes it. A company's own
  logo is looked for on its homepage before its careers sites: those are often a hiring system's, which are skipped.
- The in-app agent: `hunt.py directory <words>` and `directory --add <id|whole name>` (recorded, undoable).
- 2026-12-16, companies added by hand before the directory was found: a row is on the list when one of its names
  is a company's, as written or as a registered name without the place in front and the legal form behind
  (`directory.Matcher`, `core_name`: 福建宁德时代新能源科技有限公司 = 宁德时代新能源科技股份有限公司; 北京银行
  and 南京银行 stay apart). Nothing looser marks a row: on a real list, close names and a shared official or careers
  site marked rows that were nearly all another employer of the same group, or a job board. The toolbar
  counts the rows on the list among those shown and hides them on demand (仅显示未添加). Adding a row whose name is
  close to companies on the list asks which one it is: picked, the company takes the row's names as other names
  (`directory.same`, `POST /api/hunt/directory/same`) and the row is on the list from then on.

## Scan state and tracks in the data

- `scans.json` `tracks: [{id, name, keywords, exclude, subset}]`; `keywords` stays as the union for older readers.
- `scans.json` `companies.<id>.short: [read, total] | null`.
- `GET /api/hunt/matches`: the picked roles; `hunt.py tracks [--stdin]` for the agent.
- `hunt/jds.json` `{posting id: {jd, read, deadline?, error?}}`; `POST /api/hunt/matches/read` reads the unread ones, `POST /api/hunt/matches/stop` stops that after the page being read.
- A role's link is its key. `same_once` makes two links one role only when they differ in their first path segment
  alone with the same title (a Feishu board's sections); the earlier guess from long numbers in links dropped roles.


The Autofill page is organised around **the selected profile site**: LinkedIn and BOSS直聘 are its tabs,
and every button in the page acts on the selected one. Xinghe is not one of its sites, so nothing on the
page knows about it. The browser itself was on Xinghe (the dot shows Xinghe's page title), but "Open
LinkedIn" belongs to the LinkedIn tab, not to the browser. It is not a one-line bug: the page has no
place for a company's site. The design below gives every site a row of its own and puts the buttons
on that row.

## Design

### One idea under all three tables: a site where you have a profile

A platform (LinkedIn) and a company careers site (Xinghe) are the same kind of thing for Resume Studio:
an account the user signs in to, holding a profile that should say what a subset version says. The
Autofill engine that exists today already handles this: a local copy, a recorded read route, a
three-way sync, git-style diffs, Claude making one ticked change at a time. It just only knows
platforms. The design generalises it:

| | Platform | Company site |
|---|---|---|
| Examples | LinkedIn, BOSS直聘, 牛客, 实习僧 | Xinghe, ByteDance, Tencent |
| Profile | one, seen by many companies | one per company, its 网申 resume |
| Filled from | the subset the user picks for it | the subset version the sign-up uses |
| Applications through it | many companies | that company's roles (志愿) |

So `sites` gets a `kind` (`platform` | `company`). Everything else about a site — the sign-in state,
whether it refuses a driven browser, the read route, the local copy — is shared.

### The data (our own provider, in the data folder)

Plain files in `resume-studio-data/hunt/`, git-ignored with the rest of the data. Our own schema, so switching
trackers later loses nothing.

- **`companies.json`**: one per company.
  - Basics: name, aliases, careers site, industry, size, HQ.
  - **About** (written by Claude, every claim with its source link and the date it was read): what it
    does, business lines, how it is doing, prospects, culture, pay and hiring notes. Refreshed on request.
  - The user's own notes, deadlines and batches (提前批 / 正式批), account hint (which phone or email;
    never a password).
  - Its site: a `sites` entry of kind `company`, with the subset it is filled from.
- **`applications.json`**: one per company + role.
  - Role, link, channel (the company's site, a platform, a referral), 志愿 order within the company.
  - Status (below), applied date, its 内推码 (`referral`, empty: none), what is booked (`schedule`, below).
  - **Sent**: subset id + version number, kept when it went out (exists today, `jobs/signups.py`).
- **`events.tsv`**: append-only, like career-ops' `status-log.tsv`: date, application, from, to, source
  (window / chat / import), note. Interviews, tests, emails and notes are events too. The application's
  status is the last status event; the log is never edited, corrections are new lines.
- **Platforms** are the existing Autofill sites (`resume-studio-data/autofill/sites.json`), now `kind: platform`.

**Statuses**, one fixed list (career-ops' `states.yml` idea), shown in the user's language, mapped to
career-ops' ids for export:

`saved` 想投 → `applied` 已投递 → `assessment` 测评/笔试 → `interview` 面试 → `offer` Offer;
ending in `rejected` 未通过, `withdrawn` 放弃 or `hired` 已入职.
Rounds (一面, 二面, HR 面) are interview events, not states, so the table stays readable.

### Claude does every operation: `scripts/hunt.py`

Like `scripts/browser.py`: standard library only, talks to the open window (one writer, so the tables
refresh live and nothing races). Every command prints what changed.

```
hunt.py list [--status interview] [--company Xinghe]       # the applications table, as text
hunt.py show Xinghe                                        # a company: about, roles, site, events
hunt.py add-company "星河科技" --site https://careers.xinghe.example/campus
hunt.py add-role Xinghe "服务端研发工程师" --url ... [--order 2]
hunt.py status Xinghe/服务端研发工程师 interview --note "一面 周三 14:00"
hunt.py event  Xinghe/服务端研发工程师 "笔试已交"
hunt.py book   Xinghe/服务端研发工程师 二面 --at "2026-10-25 14:00"
hunt.py about  Xinghe --stdin   # Claude's research, as JSON with a source and date for each claim
hunt.py sent   Xinghe           # mark the sign-up sent: keeps the subset version, pins it on every role
```

The chat on the left of this workspace gets these in its prompt, so "Xinghe 一面过了，下周二二面" becomes a
status and an event, and "星河科技的发展前景怎么样" reads `show Xinghe`, researches with web search, and saves
what it found (with sources) to the company's About. Claude asks before anything it can't undo.

### The page: one workspace, three tabs

The Autofill workspace (Ctrl+3) becomes **求职 / Job hunt**. A tab bar switches tables; each table
sorts, filters and searches; a row opens its page on the right.

1. **投递 Applications**: company, role, channel, status, subset·vN sent, last event, the next thing booked
   date. Grouped by company with the 志愿 order shown, or flat. Filters by status. A row's page: the
   timeline of events, the version that went out (preview it as it was), what is booked.
2. **公司 Companies**: name, industry, roles and best status, deadline, sign-in state, the profile copy's
   state ("in step" / "3 changes to push"). A company's page:
   - **About**: Claude's summary with sources and when it was read; "Refresh" asks Claude again.
   - **Roles**: its applications in 志愿 order; add, reorder, open.
   - **The site**: "Sign in", "Open", "Check for updates", and **"填简历"**, which opens the field-by-field
     git diff (today's Autofill copy view): what the subset version says vs. what the site says, ticked
     changes pushed by Claude one at a time.
3. **平台 Platforms**: LinkedIn, BOSS直聘 and any added: sign-in state, profile copy state, how many
   applications went through it. A row's page is today's Autofill copy view.

The browser bar at the top names **the site the browser is on** (matched by address against companies
and platforms), and its buttons act on that site. On a page no table knows, it offers "Add this
company".

### Signing in is a button

- Every company and platform row shows its sign-in state, learned from its last read (signed in /
  signed out / not checked), and a **Sign in** button.
- Sign in opens the site in Resume Studio's browser. A site that refused a driven browser once is
  remembered (`plain_signin: true`), and its Sign in opens **sign-in mode** right away (the same profile
  with no remote control; built 2026-10-16). Switching back is the bar's button.
- Claude never signs in. When a read finds the site signed out, the row says so and the button is there;
  the chat only points at it.

### career-ops stays

- **Settings → Applying → Applications tracker: Resume Studio | career-ops.** Resume Studio's is the default for new
  data files; existing ones keep career-ops until the user switches.
- The Job search workspace (career-ops' own web UI) is unchanged and still there either way.
- With Resume Studio's tracker chosen, sign-ups and applications stay in `resume-studio-data/hunt/`, and "Copy to
  career-ops" writes rows through its own `merge-tracker.mjs` when the user wants its analytics.
- One-time **import** from career-ops' `data/applications.md` (statuses mapped through `states.yml`).
- The connector contract (`jobs/base.py`) gets a second implementation, so a posting's page in Resume
  works with either. (The Resume workspace's Applications tab was removed on 2026-10-17, see
  `docs/LAYOUT.md`.)

## Building it, in order

Each step ends usable and tested, and is committed on its own.

1. **Tables and data** (built 2026-10-16): `resume-studio-data/hunt/`, `scripts/hunt.py`, the workspace with its three
   tabs, statuses, the events timeline, the tracker choice in Settings. Today's sign-ups
   (`resume-studio-data/applications.json`) moved into companies + applications on first start. Built as designed,
   with these choices made on the way:
   - The workspace is called **Applying / 网申** (求职 is already career-ops' Job search, 投递 the Applications tab).
   - A company's page already has an About card (empty until Claude researches it) and "Ask Claude about it";
     step 2 polishes it. Its roles, site, subset and "Mark as sent" replace the old sign-up page.
   - "Sign in to it in Resume Studio's browser" sits in a company's ⋯ menu until step 3 makes it a row button.
2. **Companies' pages**: About with Claude's research and sources; roles in 志愿 order; the browser bar
   naming the site it is on.
3. **Sign in as a button**: sign-in state per site, the `plain_signin` memory, sign-in mode from the row.
4. **填简历 for a company site** (built 2026-11-12): company sites become Autofill sites of kind `company`, filled from the
   sign-up's subset version with the git-style field diff. Xinghe first: its 简历 page has 基本信息, 个人证书,
   教育经历, 语言能力, 自我评价, 社交账号, 上传简历 (the subset version's PDF) and 作品集; no internship or
   project section, so the PDF carries those. ID numbers, home address and the like stay the user's to type.
   Built as designed, with these choices:
   - The company's page, "Its careers site" card, has **Your profile there**: "Keep a copy of it" (once it has a
     sign-up address) makes the site; after that the row shows its state (not read / changes to push / conflicts /
     in step / sign in) and "Open the copy". The copy's page is the platforms' page, under the Companies tab, going
     back to its company; the ⋯ menu stops keeping it (what was read stays, for when it comes back).
   - `autofill/sites.json` keeps `{id: "co-<company>", kind: "company", company}` plus what the AI learned; the name,
     address and recruiting system are read from the company each time, so a change on its page is the copy's.
   - The subset is the company's "Filled from" (the one "Mark as sent" keeps): picking one on the copy's page changes it.
   - A careers site on a recruiting system (北森, Moka, 飞书…, the `system` the AI writes on its sites) starts with
     the sections, fields and limits learned on another company's site on that system (`learned_from`), and the AI
     is told to check them; a site that reads itself passes what it found on to the unlearned ones.
   - The AI's guide for a company site (autofill/sites.py `COMPANY_GUIDE`): where the online resume usually is,
     how its sections map, that 身份证号 and the like stay the user's, and never to press 投递 / 提交 / 撤回.
   - The Platforms table, its count and the "via a platform" pickers list platforms only.
5. **career-ops bridge**: import, "Copy to career-ops".

## What stays the user's

- Passwords, verification codes, captchas, ID numbers: always typed by the user.
- Submitting an application: the user presses the site's submit button. Resume Studio fills, the user sends.
- Nothing on a site changes without a ticked change; nothing in the tracker is deleted without asking.
