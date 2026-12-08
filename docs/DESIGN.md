# Soleur Bench design: what we chose and where we are going

Read this **before touching the interface**. It is the shared reference so nobody gets lost:
when a decision changes, change it **here first**, then in the code.

Decided on 30/11/2026. No deadline: we move forward one pull request at a time.

---

## 0. Rules for every new feature (read this first)

These rules keep the app consistent when several people (or AIs) add features. Rules marked **[test]** are checked
by `tests/test_design_rules.py`: the CI fails if they are broken.

**Where the code goes**
- A new tab = `pages/<name>.html` (included in `index.html` with `<!-- include pages/<name>.html -->`) +
  `js/pages/<name>.js` (an ES module imported from `main.js`, see §10) + `css/pages/<name>.css` if needed. Its CSS
  file must be linked in `index.html` **[test]**. Add the tab to the sidebar, to
  `show()` in `js/core.js` and to `ROUTES` in `js/ui/router.js` (it then gets its `#/address` and appears in ⌘K).
- Styles go in a CSS file, **never in `style="…"`** **[test: the count may only go down]**. A style used by two
  pages goes to `css/components.css`.

**Look**
- Colors only through the variables of `css/tokens.css` **[test: no raw hex color]**. Check dark **and** light mode.
- **One gold button per screen**: the main action (`class="pri"`, placed in `index.html`) **[test]**. Every other
  button is `sec`, `link-btn` or `icon-btn` **[test: JavaScript never creates a gold button]**.
- No gold outline or gold background to show a selection: use the neutral selection of §3.
- A state is a word + a color, never a color alone: `<span class="pill s-success">done</span>`, `.badge.ok`.
- Fonts, icons and scripts are served by the app: **no Google Fonts, no CDN** **[test]**.

**Layout of a page**
- Start with the page header: `<div class="page-head"><div><p class="eyebrow">Workspace</p><h1 class="page-title">…</h1><p class="page-sub">…</p></div></div>`.
- Put content in `.panel` (title row: `.panel-head`) or, for a form, one card cut into sections (New campaign).
- **One width per page** and **one vertical line for texts** (24 px from the card edge). Rows of a list or table span
  the card from edge to edge; nothing sticks out on one side.
- A list of items to pick = the **selection table** of `css/components.css` (`.tbl`, `.tr`, `.cb`), not loose
  checkboxes. A list of data = `table.data` with a header row; numbers right-aligned in `.num` (mono).
- Never an empty table: `.empty` (icon + one sentence + one button). Loading: `.skeleton`.

**Behaviour**
- No `alert()` / `confirm()` / `prompt()` of the browser **[test]**: `toast("Saved")`, `note()` or `ask()`.
- Buttons that only open a tab: `data-go="<tab>"`, no extra JavaScript.
- Everything that comes from a model, a shared file or the server is escaped with `esc()` before going into HTML.
- Texts shown in the app are in **English** (team rule).
- Animations: 150–250 ms, no bounce; they are turned off automatically with `prefers-reduced-motion`.

**Before opening the pull request**
- `./test.sh` passes (design rules included).
- Check the page in dark mode, light mode and at 390 px wide (no horizontal scroll).
- Put a before / after screenshot in the pull request.
- For a big new screen: make a **mockup first** and get it validated, then code it (§12, "method that works").

---

## 1. The goal in one sentence

Make Soleur Bench look like a **SaaS that makes millions** (in the style of RoTrack, TrendTrack, Linear) instead of an
admin form, **without changing what the app does** (the FastAPI backend does not move).

## 2. Decisions

| Topic | Decision | Why |
|---|---|---|
| Overall style | **"RoTrack × Linear"**: near-black background, a single accent color, thin borders, well-aligned numbers | What every SaaS we studied does (see §9) |
| Theme | **Dark by default**, light as an option (button in the sidebar) | The reference sites are dark; light stays for people who prefer it |
| Accent color | **Soleur gold `#C9A962`** | It is the Soleur brand color; it cannot be confused with the "passed" green |
| Font | **Geist** (text) and **Geist Mono** (numbers, ids), **hosted by the app** | Used by Vercel and TrendTrack; no request to an outside site (GDPR, offline PCs) |
| Logo | **Gold rising sun** in a rounded square (see §13) | Simple and recognizable, like RoTrack |
| Navigation | **Left sidebar** + top bar + **⌘K / Ctrl+K** palette | Like the RoTrack and Linear apps; 7 tabs at the top no longer fit |
| Tech | **The simplest: HTML + CSS + JavaScript, no build step** (no npm, no React) | Works as is on every PC (Linux, Windows, Docker) and on a server |
| Language | Interface **in English**, EN/FR button kept | Team rule (PR #6) |
| Mobile | Must stay usable (no horizontal scroll), but desktop comes first | |

---

## 3. Colors (tokens)

Every color is a **CSS variable** in `css/tokens.css`. **Never write a raw color** in a page: use the variable
(`color: var(--text-2)`).

### Dark mode (default)

| Variable | Value | Use |
|---|---|---|
| `--bg` | `#0a0b0d` | Page background |
| `--surface-1` | `#0f1012` | Cards, sidebar |
| `--surface-2` | `#16171a` | Things on top of a card (menus, hover, selected row) |
| `--surface-3` | `#1d1e22` | Floating windows (⌘K, drawer) |
| `--border` | `rgba(255,255,255,.08)` | Every border (1 px) |
| `--border-strong` | `rgba(255,255,255,.14)` | Border on hover, important separators |
| `--text-strong` | `#ffffff` | Titles, active items |
| `--text-1` | `#e3e5ea` | Main text |
| `--text-2` | `#a0a4ad` | Secondary text |
| `--text-3` | `#818790` | Captions, disabled text (≥ 4.5:1 on every surface, WCAG AA) |
| `--accent` | `#C9A962` | **Only** for the main button of the screen and the active link |
| `--accent-hover` | `#D4B36A` | Hover of the main button |
| `--on-accent` | `#1A1612` | Text on gold (**never white on gold**, unreadable) |
| `--accent-soft` | `rgba(201,169,98,.12)` | Light gold background (counters, badges) |
| `--success` | `#3ad389` | Passed, online, installed |
| `--danger` | `#ff6b6b` | Error, failure, delete |
| `--warning` | `#f2994a` | Warning (orange, so it does not look like gold) |
| `--info` | `#70b8ff` | Information, running |

### Light mode

| Variable | Value |
|---|---|
| `--bg` | `#fafafa` |
| `--surface-1` | `#ffffff` |
| `--surface-2` | `#f4f4f5` |
| `--surface-3` | `#ffffff` (+ shadow) |
| `--border` | `#ebebeb` |
| `--border-strong` | `#d4d4d8` |
| `--text-strong` / `--text-1` | `#0a0a0a` / `#171717` |
| `--text-2` | `#4d4d4d` |
| `--text-3` | `#6e6e6e` |
| `--accent` | `#C9A962` (button background); **`#886a28` for gold text or icons** (light gold is unreadable on white) |
| `--success` / `--danger` / `--warning` / `--info` | `#1c7e45` / `#ce3333` / `#ac5709` / `#1e6dcd` (≥ 4.5:1 on white) |

### Color rules

**Selection (decided on 30/11)**: a checked item has **no gold outline**. Linear style: the box fills in (white in
dark mode, black in light mode), the text turns white, very light grey background (`--surface-2`). Field focus is
neutral (grey) too. A chosen preset is "inverted" (white background, black text).

1. **Only one gold thing per screen**: the main button (e.g. "Launch campaign"). Everything else is grey.
2. State colors (green, red, orange, blue) are used **only** to tell a state, never to decorate.
3. A state is **never told by color alone**: always with an icon or a word (✔ Passed, ✘ Failed).

---

## 4. Text (typography)

| Role | Size / weight / line height | Letter spacing |
|---|---|---|
| Page title | 28–32 px / 600 / 1.15 | -0.025em |
| Section title | 15–16 px / 600 / 1.3 | -0.01em |
| Text | 14 px / 400 / 1.5 | 0 |
| Small text, tables | 13 px / 400 / 1.4 | 0 |
| Caption, label | 12–12.5 px / 500 / 1.4 | 0 |
| Section label (UPPERCASE) | 11 px / 500 | +0.06em |
| Big number (key figure card) | 32 px / 600 / 1, Geist Mono | -0.02em |

- **Never bolder than 600.**
- In tables, numbers use `font-variant-numeric: tabular-nums` (they line up in a column).
- Ids, versions, tokens, durations: **Geist Mono**.

## 5. Spacing, corners, shadows

- **4 px grid**: only 4, 8, 12, 16, 24, 32, 48, 64 px (variables `--space-1` to `--space-8`).
- **Rounded corners**: 6 px (buttons, fields, badges), 12 px (cards), 16 px (windows), 999 px (pills).
- **Depth**: in dark mode, things are separated by the **thin border** and the surface color, almost no shadow.
  Only floating windows (⌘K, menus, toasts, drawer) have a shadow (`--shadow-float`).

---

## 6. Screen structure

```
┌──────────────┬──────────────────────────────────────────────────────┐
│ ◆ Soleur     │  Soleur Bench / Campaigns              [Search ⌘K]   │  ← top bar
│   Bench      ├──────────────────────────────────────────────────────┤
│              │                                                      │
│ WORKSPACE    │                                                      │
│ ▸ Overview   │                    page content                      │
│ ▸ New camp.  │                                                      │
│ ▸ Campaigns 1│                                                      │
│ ▸ Compare    │                                                      │
│ ▸ History    │                                                      │
│ SETUP        │                                                      │
│ ▸ Models     │                                                      │
│ ▸ Harnesses  │                                                      │
│ ▸ Benchmark  │                                                      │
│              │                                                      │
│ ● Ollama     │                                                      │
│ ● GitHub     │                                                      │
│ FR  ☀        │                                                      │
└──────────────┴──────────────────────────────────────────────────────┘
```

- **Sidebar** (240 px): logo, WORKSPACE and SETUP sections with counters on the right (e.g. running campaigns),
  Ollama and GitHub status at the bottom (green / red / grey dot), language and theme. On mobile it slides in behind
  a ☰ button.
- **Top bar**: breadcrumb (where am I), "campaign running" pill, search button (⌘K).
- **One address per page**: `#/overview`, `#/new-run`, `#/campaigns`… Reloading keeps the page open and the
  browser Back button works.
- **⌘K / Ctrl+K**: small search window to jump to a page or run an action (new campaign, theme, language).

## 7. Pages

| Page | Before | After |
|---|---|---|
| **Overview** *(new, home page)* | — | 4 key figure cards (runs, best model, pass rate, last campaign), the campaign running on this PC, the leaderboard, recent team activity. You see "where we stand" in 3 seconds without clicking. |
| **New campaign** | Stacked white cards, checkboxes | One centered column, one card cut into sections, selection tables, launch bar as the card footer (see §12) |
| **Campaigns** | Simple list | Dense table: status pill, progress bar; the detail opens in a **drawer on the right** |
| **Compare** | 4 underlined tabs | Answers (removable model chips, equal-height columns with checks), Leaderboard (key figures + prompt × configuration matrix), Analysis and Criteria (sub-tabs, one filter bar) |
| **Comments** *(new)* | — | Every team comment left on an answer in Compare › Answers, plus the team notes on a model or an AI judge, with filters by type, author and prompt |
| **History** | Table | Same table style as Campaigns, chip filters *(to do)* |
| **Models / Harnesses** | Lists | Grid of cards: logo, size, installed or not, install button with progress *(to do)* |
| **Benchmark** | Text | Readable layout (prompts as cards, version as a mono badge) |

On **every** page:
- **Proper empty state** (icon + one sentence + one button) instead of an empty table.
- **Loading skeletons** (animated grey shapes) instead of "Loading…".
- **Toasts** at the bottom right instead of browser `alert()` *(to do, step 4)*.

## 8. Animations

Short and quiet: **150 to 250 ms**, curve `cubic-bezier(.2,.8,.2,1)`, **never a bounce**.
**All turned off** when the computer asks for less motion (`prefers-reduced-motion`).

| Where | Animation |
|---|---|
| Page change | Fade + slight slide up (8 px) |
| Table rows, cards | Appear in cascade (20 ms apart), only on tables drawn once (class `.data.anim`) |
| Key figures | The number counts up to its value (600 ms) |
| Running campaign | Pulsing "live" dot; light sweeping over the progress bar |
| Card hover | The border lights up (`--border` → `--border-strong`) |
| ⌘K, menus | Appear with a slight zoom (0.96 → 1) |
| Toasts | Slide in from the bottom |
| Background | Very light gold halo and thin grid at the top of the Overview (like RoTrack) |

**No animation library**: CSS plus a few lines of JavaScript.

---

## 9. Where this style comes from (references studied on 30/11/2026)

| Site | What we take |
|---|---|
| **RoTrack** (rotrack.io) | App with sidebar + counters, dense table with change badges (+3,092%), "● live" pill, background halo |
| **TrendTrack** | Near-black background, one bright color, Geist font, number pills ("+10M stores") |
| **Linear** | Sidebar with sections, very thin borders, precise greys, no heavy bold |
| **Vercel** | Light mode (off-white, `#ebebeb` borders, plain black buttons); "New Project" single-column form |
| **Stripe** | Restrained text, one single action color |
| **Raycast** | ⌘K palette, blurred "glass" navigation bar |
| **Resend** | Thin borders only, no shadow, 150 ms animations |
| **GitHub** | "New repository" / "Run workflow": form in one column, action at the end |
| **Slack, Clerk, Attio** | Pill tabs, clean product cards |
| **styles.refero.design** | DESIGN.md sheets (Linear, Raycast, Resend, Vercel, Stripe): exact color, size and corner values |

---

## 10. File layout

Before 30/11/2026, **the whole interface was in one file** (`app/static/index.html`: 2,072 lines, 94 functions,
194 inline styles).

**Now**:

```
app/static/
  index.html              ← the frame: head, sidebar, top bar, <!-- include … --> lines, one <script type=module>
  pages/*.html            ← HTML of one tab each (assembled by app/page.py on every request)
  dialogs/*.html          ← the windows (confirm, run, review, criterion, ⌘K)
  favicon.svg, img/logo-mark.svg
  fonts/                  ← Geist and Geist Mono (.woff2, SIL Open Font License)
  css/
    tokens.css            ← EVERY color, size, spacing, duration (§3 to §5); the only file with raw colors
    base.css              ← fonts, element defaults (headings, fields, tables, code), small utilities
    layout.css            ← sidebar, top bar, content area
    components.css        ← buttons, fields, badges, panels, tables, ⌘K, toasts, notice banner…
    pages/*.css           ← what is specific to one page
  js/
    state.js              ← shared state changed by several modules (state.cat, state.curTab…)
    core.js               ← shared helpers ($, esc, api, formatting), confirm dialog, show(tab)
    ui/                   ← router.js (#/… addresses), cmdk.js, toast.js, status.js (Ollama / GitHub dots)
    pages/*.js            ← one file per tab (overview, new-run, campaigns, history, models, harnesses, bench);
                            Compare is split in compare-simple (tabs, Answers), compare (filters, leaderboard,
                            analysis), compare-runs (duel, details, answers per prompt) and criteria
    render.js             ← rendering of model answers (JSON, Markdown, HTML preview, files)
    main.js               ← entry point (the only <script>): wires every tab, then router, status dots, refresh loop
    theme.js              ← light / dark button
    i18n/                 ← i18n.js, i18n-en.js (French → English) and i18n-fr.js (English → French)
```

Rules:
- The JS files are **ES modules** (since 02/12): each one `import`s what it uses and `export`s what others need;
  `main.js` is the entry point, so the order of files no longer matters. A module cannot reassign a variable
  imported from another one: values changed by several modules live in `js/state.js`. No `onclick="…"` in HTML.
  The translation files (`i18n/`) stay classic scripts: they must run before the modules to translate the page.
- **One page = one JS file** (`js/pages/…`) and, when needed, one CSS file (`css/pages/…`).
- **Long HTML built in JS**: cut it between two tags and join the pieces with `+` (Prettier then puts one piece per
  line). **Never cut a `T`…`` or `T("…")` text**: the exact text is the key of its translation.
- **No `style="…"`** in new HTML: use a CSS class. **No raw color**: use a `tokens.css` variable.
- Buttons with `data-go="<tab>"` open that tab without extra JavaScript.
- Before inventing a component, check whether it already exists in `components.css` / `js/ui/`.
- Clean-up done on 01/12: no `style="…"` left in `index.html`; in the JS only the 5 data-driven widths (progress
  bars, scores) — `tests/test_design_rules.py` keeps these limits; small utilities at the end of `components.css`
  (`.m0`, `.mb-12`, `.fs13`, `.row-between`…) replace the old inline styles; JS comments in English; 200 unused
  translations removed (`js` and `html` sections). Left as is: very long lines of the old JS, French texts of the
  Python server (translated through the `srv` section).

## 11. Putting it on a server

The split changes nothing for deployment: FastAPI serves the `app/static/` folder as before.
To plan for production:
- **Compression** (FastAPI `GZipMiddleware`, or the web server in front of the app): JS and CSS go from ~350 KB to
  ~80 KB.
- **Cache**: today `no-cache` + ETag (the browser asks again, the server answers "not modified"). That is enough;
  later the code version can be added to file addresses (`?v=2e27c91`).
- Fonts hosted by the app: **no request to Google Fonts** or a CDN.
- If minifying is ever needed, a tool (esbuild) can be added **without rewriting** the code.

---

## 12. Work plan (one branch + one pull request per step)

Tick as we go. Each pull request shows a **before / after screenshot**.

- [x] **0. This document** (`docs/design-system`).
- [x] **1. Code split, no visual change** (`feat/frontend-split`): CSS and JS moved out of `index.html` into
      `css/app.css` and `js/` (code checked byte for byte), translations in `js/i18n/`, `tests/test_i18n.py`
      updated. Plus: logo (`img/logo-mark.svg`) and tab icon (`favicon.svg`).
- [x] **2. Foundations** (`feat/ui-foundations`): `css/tokens.css` (colors §3, dark by default), self-hosted Geist
      (`fonts/`), sidebar + top bar (`css/layout.css`), `#/…` addresses (`js/ui/router.js`), ⌘K / Ctrl+K palette
      (`js/ui/cmdk.js`), Ollama / GitHub status dots (`js/ui/status.js`), toasts (`js/ui/toast.js`), buttons /
      fields / windows (`css/components.css`). The old colors of `app.css` (`--carbon`, `--acid`…) point to the new
      ones (end of `tokens.css`): every page got the new look without being rewritten.
- [~] **3. Pages, one by one** (`feat/ui-pages`):
  - [x] **Overview** (new home page, `#/overview`): 4 key figures that count up, live running campaign,
        leaderboard, team activity (`js/pages/overview.js`, `css/pages/overview.css`).
  - [x] **New campaign** (redone twice on 30/11; final version validated on a mockup): **one centered
        760 px column** (like Vercel "New Project"), **one card** cut into sections by thin lines (Details, Models,
        Harnesses, Prompts). Lists are **tables with a header row** (Model · Maker · Size · Params; Harness · What it
        does · Status; Task · Domain · Checks) and a select-all box ("–" when partly selected). The launch bar is the
        **footer of the card**, at a fixed place at the end of the form (it does not follow the scroll, on
        purpose). Uninstalled harnesses are folded under a "Show n" row.
        **Alignment rule**: every text starts 24 px from the card edge; table rows span the card from edge to edge
        (their hover background never sticks out on one side only).
  - [x] **Campaigns**: status pills, progress bar, detail in a **drawer on the right** (close: ×, Esc, click
        outside), empty state.
  - [x] **Compare**: 4 tabs (Answers · Leaderboard · Analysis · Criteria), LMArena-style answer columns, pass/fail matrix, one filter bar of pills, segmented sub-tabs.
  - [x] **Models and Harnesses** (validated on a mockup on 01/12): "installed" panel on top (Models: disk bar +
        selection-style table with logo, readable name, Delete), then the **catalog as a grid of cards**
        (`.icards` / `.icard` in `components.css`): logo, name, maker, tags (origin, license, gold "Team list"),
        note, then one row per size (Models) or a status footer + Install (Harnesses). Filters: segmented
        All / Europe / USA / China (`.seg-f`), toggles, search. Small row buttons = `.btn-s` (label centered).
        **Logos**: monochrome SVGs from Lobe Icons (MIT) in `js/ui/logos.js` (tile class `.mlogo`); a maker without
        a logo gets its initials in the same tile. Add a logo there, never from a CDN. Do not reuse the class name
        `.brand`: it is the Soleur Bench logo of the sidebar.
  - [x] **History and sharing** (01/12): **one list** of campaigns (this PC + the team's shared ones; a campaign of
        this PC already shared is listed once), filter bar `.fbar` (search, All / Team / This PC, Who, Machine, Model,
        Harness, "Reset filters"), answers in the **right drawer** (same `.drawer` as Campaigns, now in
        `components.css`). Share / Delete stay for the campaigns of this PC; Fetch team results + CSV / JSON in the header.
        **Archive**: Active / Archived / All in the list header. A campaign made with older prompts is archived
        automatically ("Old prompts" tag); Archive / Unarchive in the drawer is shared with the team (one file per
        person and PC in `archives/` on the `resultats` branch, the most recent choice wins). Nothing is deleted.
  - [~] **Benchmark**: page header + cards in the new style (being redone).
  - Shared components in `css/components.css`: page header, key figure cards, `.panel`, `.data` table
    (`.data.anim` = rows in cascade, only for a table that does not refresh), `.empty` state, `.skeleton`,
    `.progress` bar, `.pill` status badges, `.notice` banner.
  - **Method that works** (from user feedback): research comparable products → propose layouts → **mockup in
    the real colors to validate** → code. Details matter: one width per page, shared columns, no outline that
    sticks out.
- [x] **4. Finishing touches** (01/12): text colors raised to **≥ 4.5:1 contrast** on every surface in both themes
      (`--text-3`, light-mode gold and state colors); visible keyboard focus on fields and borderless selects; History
      rows reachable with Tab (`tr.click`); drawers move the focus to their × button and back to the row on close
      (`drawerFocus()` / `drawerRestore()` in `core.js`); skeletons in every container that starts empty; tables of
      Overview, Campaigns and History drop secondary columns on a phone (no horizontal scroll at 390 px); empty states
      wrap inside tables; 17 dead classes removed from `app.css`; no stray scrollbar on tab bars.
      Then (01/12) **`app.css` removed**: element defaults moved to `base.css`, shared pieces to the top of
      `components.css`, page-only pieces to the top of their page file (cascade order kept); the old color names
      (`--paper`, `--fog`, `--acid`…) replaced by the real tokens everywhere; raw colors replaced by tokens or
      `color-mix()` on tokens, so the light-mode overrides are gone. Only `tokens.css` may contain a raw color (test).

## 13. Logo and key figures (validated on 30/11/2026)

- **Logo**: gold rounded square (gradient `#D4B36A` → `#B8923E`, like the Soleur brand) with a dark **rising sun**
  (`#1A1612`); file `app/static/img/logo-mark.svg`, same drawing for `favicon.svg`. Next to it, the name
  "Soleur Bench" is written as text (not in the image).
- **Overview**: the 4 key figures are **runs, best model, pass rate, last campaign**.
