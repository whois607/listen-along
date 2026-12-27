# App design language

Applies to every app I build (Vatu Convert, VPA, Listen Along and whatever comes next), on phone and PC.
Build new things in this style from the start. If a project has its own CLAUDE.md, this file still applies unless that one says otherwise.

## Feel

- Quiet, dark, GitHub-ish. Flat panels on a near-black background, thin borders, one green accent.
- Show the answer first. The main number, song or status sits at the top in big type; settings and extras go lower down, folded away.
- Plain words. Labels say what something does ("Start Listen Along"), not what it is ("Submit"). No jargon in the UI.
- No decoration for its own sake: no gradients on buttons, no drop shadows, no stock emoji in headings.

## Colour (dark is the default)

```css
:root{
  --bg:#0d1117;      /* page */
  --panel:#161b22;   /* cards, sheets */
  --line:#2a313c;    /* borders, dividers, chart grid */
  --text:#e6edf3;    /* main text */
  --dim:#8b949e;     /* secondary text, labels, axis text */
  --accent:#3fb950;  /* the one brand colour: primary buttons, "on", "ok" */
  --warn:#d29922;    /* stale, needs attention */
  --bad:#f85149;     /* error, stopped, offline */
}
```

- The accent is for things that are on, primary or good. Never use it as decoration.
- Warn and bad are only for status. Pair them with a word or icon, never colour alone.
- Soft tints for banners: the status colour at about 12% over `--panel`, with a 1px border in the full colour.
- Light theme (optional, like VPA): `--bg:#f4f5f8`, `--panel:#fff`, `--line:#d0d6df`, `--text:#1b1f27`, `--dim:#667083`, and keep the same accent hues. Follow `prefers-color-scheme` by default, with a manual toggle if the app is used a lot.
- Chart series, in this order: `#338ced` (blue), `#e76624` (orange), `#00a888` (teal), `#d28e05` (amber). These are checked for colour-blind readers on the dark panel. Same entity, same colour, everywhere.

## Type

- Font stack: `"Segoe UI Variable Text","Segoe UI",system-ui,-apple-system,Roboto,Arial,sans-serif`. Use the Display variant for big headings and numbers. Never load web fonts.
- Sizes: body 15px (phone 16px so inputs don't zoom), secondary 13px, section labels 12px.
- Section labels: UPPERCASE, 12px, `--dim`, letter-spacing .08em, sitting just above a card.
- Headings: 600 weight. Big hero numbers 32 to 40px with `font-variant-numeric: tabular-nums`.
- Version number sits after the app title, small and `--dim` (for example "Listen Along v2.1.0").

## Layout

- Single column, `max-width:520px`, centred, 16px side padding. Wider PC tools (like VPA desktop) can go to 1120 to 1240px with a sidebar, but phone views stay single column.
- Spacing on an 8px grid: 8 / 12 / 16 / 24.
- Header row: title on the left, status pill on the right.
- Order of a screen: header, status or banner, the main thing, a list, then a "More" label with folded cards, then a footer action (Restart and so on).

## Components

- **Card**: `--panel` background, 1px `--line` border, radius 16px (14px on dense phone lists), padding 16px. An active or selected card gets a 2px `--accent` border.
- **Folding card**: `<details class="card">` with a bold summary and a chevron on the right. Use for stats, settings, debug and anything not needed every visit.
- **Buttons**: pill shape (radius 999px), 1px `--line` border, transparent fill, `--text` label. Primary = filled `--accent` with dark text (`#0d1117`). A full-width primary button for the one main action on a screen. Minimum touch height 44px (48px on phone forms). Buttons in a row sit in a wrapping flex row with an 8px gap.
- **Status pill**: rounded, 1px border, a coloured dot then short text: green "checked 4s ago", amber "Stale", red "Not running". Always top right.
- **Badge**: small filled pill next to a heading, for example "In sync with amarlie".
- **Banner**: a card tinted by its status colour, bold one-line title, one or two lines of `--dim` explanation, then the action button. Use it for updates, errors, "what's new" and "not running".
- **Inputs and selects**: `--panel` fill (or a shade darker), 1px `--line` border, radius 10px, 44px high. Checkboxes as labelled rows, the whole row tappable.
- **Bottom sheet** (phone): for install guides and longer choices. Slides up, radius 16px on the top corners, dim the page behind.
- **Empty and loading states**: one plain `--dim` sentence ("No friend activity yet."), never a blank area.

## Charts

- Draw on `--panel` with `--line` grid lines and `--dim` axis text. No chart titles inside the canvas; the card heading is the title.
- Thin lines (2px), rounded bar ends, a legend when there are 2 or more series, a tooltip on hover or tap.
- One y-axis per chart. Two different measures means two charts.

## Behaviour

- Installable PWA: manifest, service worker with an offline page, icons at 192 and 512 plus a separate full-bleed maskable 512. Host the page on GitHub Pages (HTTPS) so Firefox and Chrome install it as its own window. Local Python servers talk to it with CORS and a private key.
- Always show liveness: when data was last refreshed, and a clear "not running" state with a button that fixes it.
- Reconnect by itself after a drop. Never make me reload.
- Remember UI choices (folded or open, filters, hidden banners) in localStorage, wrapped in try/catch.
- Writes are safe: save to a temp file and rename, keep a `.bak`.
- Each release gets a version bump and a short "What's new" banner shown once.
- Text: Australian spelling, no em dashes, sentence case for buttons and headings.

## Phone vs PC

- Same colours, type and components on both. Phone gets bigger touch targets and single column. PC can use hover states, keyboard shortcuts and side-by-side panels.
- Design phone-first, then let it widen. Never ship a PC-only layout of something I'd use on the phone.
