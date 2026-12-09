# Workflow

Each step below says what to do in terms any agent can follow. Where a harness
offers a dedicated tool or persona, the step says how it fits. Commands run
from the page repository's root; `<page>` is the build script's `SLUG`, and
`<skill>` is this skill's directory.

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
- Then review the page as a skeptical reader: for diagnostic units, does each
  verdict follow from its figure and does any size question end in a verdict;
  across the page, does any caption interpret, does any sentence refer
  forward, does any number come from somewhere other than the results. With a
  Critic persona available, run this pass through it.
- Apply the author's decisions on each finding; the review proposes and the
  author accepts or declines.

## Render check

Open the page in a browser and confirm:

- No errors in the console. With headless Chrome, check a copy of the page
  with an error collector as the first element of `<head>` and a report at the
  end of `<body>`, then read the report from the dumped DOM:

  ```html
  <script>window.__e = []; window.onerror = (m, u, l) => { window.__e.push(m + ' @' + l); };</script>
  <!-- ... page ... -->
  <script>window.addEventListener('load', () => setTimeout(() => {
    const d = document.createElement('pre'); d.id = 'ERRS';
    d.textContent = JSON.stringify(window.__e); document.body.appendChild(d);
  }, 300));</script>
  ```

  ```sh
  chrome --headless=new --virtual-time-budget=3000 --dump-dom file:///path/to/copy.html | grep -o '<pre id="ERRS">[^<]*'
  ```

- Every figure draws in the dark and light themes. Apply `data-theme="dark"` and then
  `data-theme="light"` on `<html>` in the copy; headless Chrome reports a light
  system preference, so an unpinned page renders light.
- For a full-page screenshot, use a window taller than the page, such as
  `--window-size=800,6000 --screenshot=page.png`.
- At a narrow width, the page does not scroll sideways. Headless Chrome clamps
  windows below about 500px, so measure `document.documentElement.scrollWidth`
  against `innerWidth` or use device emulation, rather than trusting a narrow
  screenshot.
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
