# Workflow

Each step below says what to do in terms any agent can follow. Where a harness
offers a dedicated tool or persona, the step says how it fits.

## Draft

- Work from a fact sheet: the numbers the page will cite, each traced to the
  script and output file that produced it. Draft from the fact sheet, not from
  memory. Figures read their values from `DATA`; prose and table numbers are
  typed from the fact sheet, so rerunning a script means regenerating the fact
  sheet and rechecking every number in the text.
- Draft one section at a time in page order, so each section reads correctly
  with only the earlier sections in view.
- With a Writer persona available, send it the fact sheet, the section outline,
  and `references/editorial.md`, and have it draft or line-edit the prose.

## Review

- Run `python scripts/check_page.py PAGE.html`. Fix every error. Review every
  warning and change the text unless the rule allows the case.
- Then review the page as a skeptical reader: does each verdict follow from its
  figure, does any caption interpret, does any sentence refer forward, does any
  number have no source in the fact sheet. With a Critic persona available, run
  this pass through it.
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

## Deliver

- **Standalone.** Deliver the HTML file. It needs no server and loads nothing
  from the network.
- **Claude's Artifact tool.** Load the artifact design guidance the tool asks
  for and follow its page contract. The template meets the contract's theme
  and gutter requirements. When the host supplies the document wrapper, publish
  from `<title>` down, as the earlier entries in the series do.
- **Other publishing tools.** Follow the tool's page contract and publish the
  file unchanged where the contract allows.

## Revisions

- Make changes in the HTML file and republish the same file, so the page
  address stays stable.
- After each change, rerun the checker and the render check.
- Commit the page with the analysis repository when the repository contains it,
  with one logical change per commit.
