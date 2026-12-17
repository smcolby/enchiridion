# Visual style

All values live in the scaffold's `site/style.css` and
`site/js/00-chart-kit.js`. This file explains them and gives the markup the
build emits for each component; `references/repository.md` gives the Markdown
source of each. Use the tokens, not raw colors.

## Theme

Do not lock pages to one palette. Prompt the user at setup for their preferred
color palette and default mode (for example a dark/light pair such as Dracula /
Alucard, Nord, Catppuccin, Solarized, Gruvbox, Tokyo Night, GitHub Dark /
Light, a custom brand palette, or a light-first default). The scaffold ships
with Dracula (dark) and Alucard (light) as starter values when the user has no
preference.

Update the CSS custom properties in `site/style.css` to apply the chosen
palette while preserving the token identifiers below, because `site/style.css`,
`site/js/00-chart-kit.js`, and `src/reference.py` read these exact CSS custom
property identifiers. Every palette provides a dark variant and a light variant
that respond to `prefers-color-scheme` and explicit `data-theme="dark"` /
`data-theme="light"` attributes on `<html>` (for a light-first default, put
light tokens in `:root` and dark tokens in `@media (prefers-color-scheme:
dark)` and `:root[data-theme="dark"]`), with readable contrast between
background tokens (`--bg`, `--bg-deep`, `--bg-card`, `--bg-current`) and
foreground tokens (`--fg`, `--comment`, `--muted`).

### Token contract (scaffold starter values: Dracula / Alucard)

| Token | Starter dark | Starter light | Role |
|---|---|---|---|
| `--bg` | `#282a36` | `#fffbeb` | Page background |
| `--bg-deep` | `#21222c` | `#f6f1dc` | Figure panels, callouts, equation table |
| `--bg-card` | `#313345` | `#efe9d1` | Stat boxes, control strips |
| `--bg-current` | `#44475a` | `#e4dfcb` | Code and chip background, rules, grid lines |
| `--fg` | `#f8f8f2` | `#1f1f1f` | Body text |
| `--comment` | `#6272a4` | `#635d97` | Subtitle, captions, legends, axis labels |
| `--muted` | `#9aa5ce` | `#6c664b` | Tooltip hints, the Notation badge |
| `--purple` | `#bd93f9` | `#644ac9` | Primary accent: title, links, emphasis, default callout |
| `--cyan` | `#8be9fd` | `#036a96` | Secondary accent: section headings |
| `--green` | `#50fa7b` | `#14710a` | Positive accent: code text, equations, finding callouts, accepted verdicts |
| `--yellow` | `#f1fa8c` | `#846e15` | Caution accent: partial verdicts, slider values |
| `--red` | `#ff5555` | `#cb3a2a` | Negative accent: rejected verdicts |
| `--orange`, `--pink` | `#ffb86c`, `#ff79c6` | `#a34d14`, `#a3144d` | Additional entity and data-series accents |

Entity colors come from the accent tokens. Assign each entity one token and use
it for its chip and its marks in every figure. Every accent token is available,
plus `fg` and `muted`, so up to nine entities fit; the chip background
separates an entity using `--green` or `--red` from a verdict using the same
token. Use `orange`, `pink`, `cyan`, `purple`, `muted`, and `fg` first, and
the verdict tokens (`green`, `yellow`, `red`) after those.

## Type and layout

- System fonts only: `--sans` for text, `--mono` for code, labels, and tables.
  No web fonts.
- Body 17px with line height 1.65, in a 740px column with a 16px minimum side
  gutter. The page must not scroll sideways at phone width; wrap wide tables in
  `.table-wrap`.
- Headings: `h1` 2rem in `--purple` (primary accent), `h2` 1.35rem in `--cyan`
  (secondary accent) with a mono step number, `h3` 1.05rem in `--fg`. Headings
  use sentence case.

## Components

**Figure panel.** Title, figure, then optional chips, legend, and caption. The
canvas height attribute gives its drawn height; `aria-label` describes the
figure for screen readers. The figure directive's body becomes the
`.chart-caption` blocks; chips, a swatch legend, and controls belong in the
figure's partial.

```html
<div class="chart-panel">
  <div class="chart-title">What is plotted against what</div>
  <canvas id="fig-x" height="280" role="img" aria-label="Plain description of the figure"></canvas>
  <div class="chart-tags"><span class="tag dot e-alpha">Alpha</span></div>
  <div class="chart-legend">Shaded band marks the reference range. Filled points fall outside it.</div>
  <div class="chart-caption">x: the quantity on the horizontal axis.</div>
</div>
```

**Entity chip.** `<span class="tag dot e-KEY">Label</span>`. The `entities`
list in `content/reference.yaml` gives each key, label, and color token; the
build writes the chip colors and the `ENTITIES` array the figures read.

**Verdict.** `<span class="verdict rejected">Rejected.</span>`, with
`partial` (`--yellow`) and `accepted` (`--green`) as the other values.

**Callout.** For a derivation or aside a reader may skip:

```html
<div class="callout">
  <div class="callout-label">Short label</div>
  <p>Body.</p>
</div>
```

Add `finding` to the class for a `--green` callout that states a result.

**Stat boxes.** A row of labeled values, for a few headline numbers or values a
control updates. A value that a script fills in starts as a lone `&mdash;`,
which the checker allows:

```html
<div class="stats-row">
  <div class="stat-box"><div class="stat-label">Label</div><div class="stat-value">0.42</div></div>
</div>
```

**Controls.** For interactive figures: a `.controls` grid of `.ctl` blocks,
each a `<label>` with an `<output>` and a range input, and `.seg` button
groups with `aria-pressed`.

**Tables.** Wrap in `<div class="table-wrap">`. Right-align numeric columns
with `class="num"`.

**Source badges.** In the symbol table and its legend:
`<span class="src src-measured">Measured</span>`, with `predicted`,
`computed`, `literature`, `simulated`, `toy`, and `notation`. Fitted
parameters use `computed`.

**Subscripts.** Write `x_i` in prose code spans, which the build renders as
`x<sub>i</sub>`, and in canvas text, which `subText` draws as a subscript.
Write `x<sub>i</sub>` in partials and tooltip HTML. Symbol-table keys use the
`x_i` form.

## Figures

Draw figures on `<canvas>` with the chart kit in `site/js/00-chart-kit.js`,
from the results in `BUNDLE`:

- `figure(id, draw)` registers a figure; `draw(ctx, W, pts)` paints it at
  width `W` and pushes `{x, y, html}` hover points or `{x, y, w, h, html}`
  hover rectangles (for bars, stacked segments, and grid cells) into `pts`.
  The hover tooltip shows the text before the first `&emsp;` as a heading and
  each later field on a separate row.
- `frame(ctx, box, xRange, yRange, xTitle, yTitle, opts)` draws the grid,
  ticks, and axis titles and returns the scales `xS` and `yS`. Axis titles
  accept `_x` subscripts.
- `niceRange(values, padFrac = 0.08, step = null)` computes rounded `[lo, hi]`
  axis bounds covering all finite values in `values` (such as plotted points
  and confidence interval endpoints) with padding, auto-selecting a
  magnitude-appropriate step when `step` is omitted. Prefer `niceRange` over
  hardcoded axis bounds so plotted points and bootstrap intervals are not
  silently clipped.
- `shadeRange`, `marker` (filled, hollow, or half), `alpha`, `contrastText`
  (WCAG contrast-aware label color on any hex fill), and `colorOf` cover the
  common marks.
- Read colors from `C` (filled from the tokens), not from literal colors, so
  figures redraw correctly when the theme changes.
- Format a value drawn on the canvas with `fixed(v, d)` or `pct(v, d)`, which
  round as the prose filters do.

Use consistent marks across a page: one color per entity, filled markers for
the flagged state, hollow for the unflagged state, half-filled when replicates
disagree, and a neutral shaded band for a reference range.

### Responsive and multi-panel chart checklist

- Assign distinct accent colors across subpanels of one figure; do not reuse
  one accent color for two different series inside the same figure.
- Document every visual encoding (each panel's series, error bars, filled
  versus hollow marks, and dashed reference lines) in the legend or reading
  guide.
- Compute continuous axis bounds with `niceRange` (no manual clamping) and
  grid ticks with `ticks()`. Gate text drawn inside bars with
  `ctx.measureText` rather than fixed pixel cutoffs, enforce a minimum visible
  width for small non-zero bars, and place negative-bar value labels on the
  negative side of the bar.
- When interactive controls toggle metrics on a sorted chart, re-sort rows
  dynamically in JavaScript so the rendered order matches the caption.
- Verify layouts at desktop (~670px) and phone (~360px) widths. For
  horizontal-bar or row-label charts, switch below `W < 460` to
  label-above-bar or compact labels and center x-axis titles on `W / 2`.
