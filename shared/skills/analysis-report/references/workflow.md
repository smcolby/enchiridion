# Workflow

Each step below says what to do in terms any agent can follow. Where a harness
offers a dedicated tool or persona, the step says how it fits. Commands run
from the page repository's root; `<page>` is the build script's `SLUG`, and
`<skill>` is this skill's directory.

## Verify before drafting

Before drafting prose or `content/reference.yaml`, verify four invariants
directly against the upstream source code rather than slide notes or README
summaries:

- **Formulas and signs:** exact algebraic definition and sign convention of
  every derived metric.
- **Splits and filters:** exact split boundaries, filter predicates, and
  cutoff semantics (for example, distance versus similarity).
- **Row-count reconciliation:** exact counts across total, filtered, and
  per-subset tables.
- **Protocol shifts:** any change in evaluation protocol across sections (such
  as early stopping versus refit, or differing feature scopes).

## Draft

- Work from the results: the JSON files in `results/` are the fact sheet.
  Each number the page cites is a template expression over them (see
  `references/repository.md`), so rerunning a step and rebuilding updates
  every number in the text and every figure together.
- Draft one section at a time in page order, so each section reads correctly
  with only the earlier sections in view.
- With a Writer persona available, send it the results, the section outline,
  and `references/editorial.md`, and have it draft or line-edit the prose in
  `content/<page>.md`.

## Review

- Build, then run
  `python <skill>/scripts/check_page.py dist/<page>.html --source content/<page>.md`.
  Fix every error. Review every warning and change
  the text unless the rule allows the case; a decimal literal stands only as
  an illustrative constant or inside a quotation.
- Then review the page as a skeptical reader (through a Critic persona when
  available) against five checks:
  1. **Code-vs-prose fidelity:** every formula, sign convention, count, and
     filter matches upstream code and `results/`.
  2. **Cross-section protocol consistency:** no undisclosed split, refit, or
     scope shift across sections, and no forward references outside the setup
     roadmap.
  3. **Notation parity:** identical symbol spelling and `<sub>`/`<sup>`
     formatting across prose, titles, legends, and tooltips; no backtick-wrapped
     Jinja numbers; no interpretive captions.
  4. **Responsive visual geometry:** distinct subpanel accent colors, complete
     legends, dynamic axis bounds, and clean desktop and narrow-width layouts.
  5. **Conditional gates:** in diagnostic units, each verdict follows from its
     figure and no size question ends in a verdict; when an upstream contains
     restricted records, zero restricted identifiers or raw rows appear in
     `data/`, `results/`, or `dist/`.
- Apply the author's decisions on each finding; the review proposes and the
  author accepts or declines.

## Render check

Run the bundled headless-Chrome checker from the page repository:

```sh
python <skill>/scripts/check_render.py dist/<page>.html --screenshots /tmp/render-shots
```

The script tests three instrumented scratch copies without modifying `dist/`:
dark theme at desktop width, light theme at desktop width, and a narrow 360px
`.page` constraint (avoiding headless Chrome's minimum window width floor and
`file://` iframe limits). Confirm:

- Zero JavaScript console errors or unhandled rejections across all three views.
- Zero horizontal overflow (`scrollWidth <= clientWidth`), including at phone
  width.
- Every `<canvas>` renders with non-zero dimensions in dark and light themes;
  inspect the saved screenshots in `/tmp/render-shots` for clipped labels,
  contrast issues, or overlapping marks.
- Hovering a symbol shows its definition, and clicking it jumps to its row.

## Determinism check

Rerun every step and confirm the outputs come back byte for byte:

```sh
shasum -a 256 dist/<page>.html results/*.json > /tmp/before.sha
for step in $(ls run/*.py | grep -v '^run/00_'); do uv run python "$step"; done
shasum -a 256 -c /tmp/before.sha
git status --porcelain results/   # prints nothing
```

When the upstream checkout is at the commit step 00 recorded, rerun step 00
under the upstream's interpreter first and confirm `git status --porcelain
data/` prints nothing too. In an embedded subfolder that ran `00_import.py --source ..`,
committing report edits advances `HEAD` past the snapshot commit, so skip
rerunning step 00 during report-only determinism checks and rerun it only when
re-snapshotting parent analysis outputs from a clean commit. A difference
means an unseeded draw, unsorted output, or a timestamp; fix the step, then
rerun the check.

## Fresh-environment check

A clean environment must import every step, which the scaffold's
`tests/test_steps.py` checks:

```sh
rm -rf .venv && uv sync --frozen && uv run pytest
```

An import that works locally and fails here usually comes from a package the
upstream installs without declaring it. Declare it in `pyproject.toml` with an
exact pin and run `uv lock`.

## Deliver

- **Standalone.** Deliver `dist/<page>.html`. It needs no server and loads
  nothing from the network.
- **Claude's Artifact tool.** Load the artifact design guidance the tool asks
  for and follow its page contract. The stylesheet meets the contract's theme
  and gutter requirements. When the host supplies the document wrapper,
  publish from `<title>` down, as the earlier entries in the series do.
- **Other publishing tools.** Follow the tool's page contract and publish the
  file unchanged where the contract allows.

## Revisions

- Edit the sources, not `dist/`: prose in `content/`, data in an analysis
  step, drawing in `site/` (see the editing table in
  `references/repository.md`). Rebuild, then republish the same `dist/` file
  to the same address, so the page address stays stable.
- After each change, rerun the checker and the render check.
- Commit the sources and `results/` with one logical change per commit.
  `dist/` stays ignored.
