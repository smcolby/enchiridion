# Page repository

A report page is built from a self-contained source tree, hosted as a
standalone repository or as an embedded subfolder (such as `blog/`) inside an
analysis repository. The page is a build output: nobody edits the HTML, and
every change goes into a source and through a rebuild. `assets/scaffold/` is
the starting point; copy it, then replace its example content. This file
describes the hosting modes, the layout, the steps, the source formats, and
how to edit. The checks a page passes before delivery are in
`references/workflow.md`.

## Hosting modes

- **Standalone repository:** Copy `assets/scaffold/` to a new directory, run
  `git init`, `uv lock`, and `uv sync`, track `results/` in git, and ignore
  `dist/`. The repository contains the page and nothing else, so cleaning up
  one page cannot break another project.
- **Embedded subfolder:** Inspect the parent repository's `tests/`, lint
  configs, and pre-commit hooks before copying scaffold files, so keyword or
  hygiene rules do not surprise you later. Copy `assets/scaffold/` into a
  subfolder (for example `blog/`) without running a nested `git init`. Retain
  a self-contained `pyproject.toml` and `uv.lock` inside the subfolder, run
  `uv lock`, `uv sync`, and `uv run` from that subfolder, and check whether
  the parent defines `[tool.uv.workspace]`. Update the scaffold's `AGENTS.md`
  so it scopes instructions to the subfolder. Check the parent `.gitignore`:
  an unanchored `results/` rule silently ignores `<folder>/results/*.json`, so
  add and commit a negation rule (such as `!<folder>/results/`) on the parent
  repository before running `00_import.py --source ..` so the initial
  provenance record captures `"source_dirty": false`. Before committing report
  changes, run any parent repository hygiene checks alongside the page checks.

## Layout

| Path | Contents |
|---|---|
| `content/<page>.md` | The prose: Markdown in the dialect below, with Jinja expressions for numbers |
| `content/reference.yaml` | The entities, equations, symbols, and source legend |
| `data/` | The upstream table step 00 exports, with its provenance record (only with an upstream) |
| `run/NN_<name>.py` | The steps, in run order |
| `results/<name>.json` | One record per analysis step, tracked in git |
| `src/` | `render.py` (the dialect), `reference.py` (the reference tables), `page_data.py` (results and provenance) |
| `site/style.css` | The theme tokens and components from `references/style.md` |
| `site/figures/<name>.html` | One partial per figure: the panel, its canvas, and any chips or controls |
| `site/js/NN-<name>.js` | The chart kit, one script per figure group, and the hover-definition script, loaded in file order |
| `dist/<page>.html` | The built page, ignored by git |

The page's directory contains the page and nothing else, so cleaning up one
page cannot break another project. The generated `AGENTS.md` states that
`dist/` is a build output.

## Steps

Steps are numbered in run order: `00` imports from the upstream, `01` to
`N-1` are the analysis, and `N` builds the page. A page with no upstream
repository has no step 00 and starts at `01`. Each step:

- has a docstring that states the file it writes and the page sections that
  read it;
- has a `main()` behind `if __name__ == "__main__":`, so importing it runs
  nothing;
- imports at module level only packages that `pyproject.toml` declares, so a
  clean environment imports every step.

### Upstream boundary

When the expensive work (training, sweeps) lives in another repository, step
00 exports the small per-entity table the page needs into `data/` and writes a
provenance record beside it (`data/<table>.provenance.json`) with:

- the source repository, its commit, and whether the checkout had uncommitted
  changes;
- a SHA-256 of each input file;
- the row count.

The table and the record are committed, so the later steps need no upstream
checkout. Step 00 can run under the upstream's interpreter when reading the
table needs upstream code; its docstring says so, and it imports upstream
modules inside `main()`. The build puts the records in scope as
`provenance.<table>`, so the reproducibility section can quote the commit.

In an embedded subfolder, run `00_import.py --source ..` from a clean parent
analysis commit (after committing any parent `.gitignore` updates) before
committing edits inside the subfolder. Tracked edits inside the subfolder flip
`source_dirty` to `true`, and later commits advance `HEAD` past the snapshot
commit recorded in `provenance.<table>`.

When an upstream repository contains restricted or proprietary subsets, export
strictly aggregate summaries in `00_import.py` and pair it with a regression
test in `tests/` asserting that zero restricted identifiers or raw records
appear in `data/`, `results/`, or `dist/`.

## Numbers

The prose and text fields of `reference.yaml` pass through Jinja with the
results in scope, and every analysis-derived number is written as a plain
Jinja expression (not wrapped in backticks):

```markdown
The rank correlation is {{ cal.rho | f2 }} across {{ cal.n | thousands }} samples.
```

- **Context aliases.** The build script's `RESULTS` table maps each results
  file to a short alias (`calibration` to `cal`). Partials also receive `id`,
  `title`, `guide`, and `entities`, and the provenance records arrive as
  `provenance`, so no alias reuses those names.
- **Filters.** `f0` to `f3` give fixed decimals, `pct` a percentage (`pct(1)`
  for one decimal), `ordinal` an English ordinal, and `thousands` an integer
  with commas. Rounding is half away from zero on the shortest decimal form.
- **Undefined names.** A misspelled result is a build error, not an empty
  string.
- **Literals.** A literal number stays only for an illustrative constant or a
  quotation. The checker's `--source content/<page>.md` mode warns on each decimal
  literal in the prose.
- **One format per quantity.** When two quoted values describe one quantity,
  format them identically, with the same filter and precision, so rounding
  does not imply a change.
- **Comments.** Jinja comments are `<#-- ... --#>`, so heading anchors such as
  `{#s3}` pass through.

Templated results replace a typed fact sheet: the results JSON is the fact
sheet.

## Figures

The build injects every results file as one constant, `BUNDLE` (keyed by file
stem, such as `BUNDLE.calibration`), and the entities as `ENTITIES`. Chart
scripts derive everything from these, including the values in canvas labels,
legends, and axis ranges. Format a canvas value with `fixed(v, d)` or
`pct(v, d)` from the chart kit; they round exactly as the prose filters do, so
the canvas and the prose show the same digits.

A figure that simulates live in the browser draws a fresh sample, so the prose
quotes the seeded offline result from an analysis step, and the page says the
two can differ slightly.

## Markdown dialect

`src/render.py` documents the dialect in its docstring. Each component in
`references/style.md` maps to one source form:

| Component | Source |
|---|---|
| Page title | `# Title` (also the `<title>`) |
| Subtitle | `::: subtitle` |
| Numbered section | `## 3 Title {#s3}` (or zero-padded `## 03 Title {#s03}`); end sections use `{#reproducibility}`, `{#reference}`, `{#appendix}` |
| Subsection | `### Title {#id}` |
| Section rule | `---` |
| Figure panel | `::: figure NAME [ID] "Title"`, with the body paragraphs as the reading guide |
| Entity chip | `[Alpha]{.e-alpha}` |
| Entity table | `::: entities` around a Markdown table whose first column lists entity keys |
| Verdict paragraph | `::: verdict rejected` (or `partial`, `accepted`) around one paragraph |
| Inline verdict span | `[Rejected.]{.verdict .rejected}` |
| Callout | `::: callout "Label"` |
| Finding callout | `::: finding "Label"` |
| Stat row | `::: stats` around `- Label: value` items |
| Table | A Markdown table; a right-aligned column (`--:`) renders with `class="num"` |
| Source badge | `[Measured]{.src .src-measured}` |
| Reproducibility notes | `::: repro`, which must list every `run/` script in run order |
| Equation and symbol tables | `::: reference equations` and `::: reference symbols` |
| Symbol with a subscript | `` `σ_i` `` in code; only an underscore after a single letter starts a subscript, so `model_sigma` and `run/01_fit.py` render unchanged |
| Formula linked to its equation | `` `m = f(x_i)`{eq=eq-metric} `` |
| Literal code without hover lookup | `[`M`]{.no-def}` or `<code class="no-def">` in partials |

Directives nest when the outer fence has more colons (`::::`). Raw HTML in the
prose is a build error. Interactive controls and swatch legends belong in the
figure's partial. A figure partial sets its canvas `aria-label`; the scaffold's
partial uses the title, and a figure that needs a fuller description writes it
in a dedicated partial.

## Reference

`content/reference.yaml` has four lists:

- `entities`: `key`, `label`, `color` (a theme token from
  `references/style.md`), and `description`. The build colors each chip and
  fills `ENTITIES` from it.
- `sources`: one legend sentence per source badge the symbols use.
- `equations`: `group` rows, and rows with `id`, `label`, `lhs`, `op`, and
  `rhs`.
- `symbols`: `group` rows, and rows with `symbol`, `keys`, `meaning`,
  `source`, and an optional `default`.

Equation sides use a small notation: `{y_i}` is a symbol linked to its
definition, `_{...}` and `^{...}` are a subscript and a superscript, and
`frac{A}{B}` is a stacked fraction. The build parses YAML first and runs Jinja
only on prose fields (`label`, `description`, `meaning`, `default`, and
`sources` text), leaving equation `lhs` and `rhs` strings untouched so nested
braces such as `frac{{a}}{{b}}` do not collide with Jinja. The same file
renders the tables, the legend, and the hover definitions, and the build fails
when an equation links a symbol with no row, a symbol uses a badge outside the
legend, or the legend explains a badge nothing uses. Write each value
single-quoted on one line, so people can edit the file by hand.

## Determinism

- Seed every random draw with a constant in the step.
- Write JSON with sorted keys (`page_data.write_result` does).
- Write full precision in `results/` and round where data enters the page: the
  build rounds every float to `PAGE_DIGITS` significant digits, and the
  filters and chart formatters round for display.
- Track `results/` in git and ignore `dist/`.

Rerunning every step reproduces `dist/` byte for byte;
`references/workflow.md` gives the check.

## Editing

| Change | Where | Then |
|---|---|---|
| Prose, captions, verdicts | `content/<page>.md` | Rebuild |
| A definition, entity, or equation | `content/reference.yaml` | Rebuild |
| A number or a figure's data | The analysis step that computes it | Rerun the step, then rebuild |
| A figure's drawing | `site/js/` or `site/figures/` | Rebuild |
| Color palette or theme | `site/style.css` (`:root` and theme tokens) | Rebuild |
| The upstream table | Step 00, under the upstream's interpreter | Rerun the later steps, then rebuild |

## Migrating a hand-written page

To move an existing HTML page into a repository:

1. Convert it once: the prose into Markdown, the tables into
   `reference.yaml`, the figure markup into partials, the inline scripts into
   `site/js/`, and the `DATA` constant into the analysis steps' results.
2. Build, then compare the old and new pages element by element: tags, ids,
   classes, `data-*` attributes, and whitespace-normalized text, in document
   order.
3. Account for every difference before the new page replaces the old one.
   Each is a deliberate change or a conversion bug to fix.

Templating often exposes numbers that were stale or rounded wrongly in the
hand-written page. Report each one to the author with the old and new values,
and do not change it silently.
