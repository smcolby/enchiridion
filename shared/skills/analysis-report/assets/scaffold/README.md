# Report title

Source, analysis, and build for the report page "Report title". One or two
sentences on the question the page answers.

The page is generated. Its text is in `content/page.md`, every number in that
text is filled in from the analysis results, and every figure draws from the
same results, so the page cannot drift from the analysis.

## Layout

| Path | Contents |
|---|---|
| `content/page.md` | The prose, as Markdown with block directives and Jinja expressions for numbers |
| `content/reference.yaml` | The entities, equations, and symbols, which also feed the page's hover definitions |
| `data/` | The table step 00 exports from the upstream repository, with its provenance record |
| `run/` | Numbered steps, in the order they run |
| `results/` | One JSON record per analysis step, tracked |
| `src/` | The renderer, the reference tables, and the results helpers |
| `site/` | The stylesheet, one HTML partial per figure, and the chart scripts |
| `dist/` | The built page (ignored) |
| `tests/` | pytest suite |

## Reproducing

```shell
uv sync

# Only when the upstream changes, under the upstream's interpreter
~/repos/upstream/.venv/bin/python run/00_import.py --source ~/repos/upstream

uv run python run/01_example.py   # the example metric per entity
uv run python run/02_build.py     # dist/page.html
```

The analysis steps are seeded, so a rerun reproduces `results/` and
`dist/page.html` byte for byte.

## Editing the page

- **Text:** edit `content/page.md`, then rebuild. Write a number that comes
  from the analysis as a Jinja expression over the results, such as
  `{{ ex.entities.alpha.m | f2 }}`. `ex` is `results/example.json`; the build
  script's `RESULTS` table lists every alias.
- **A number or a figure's data:** change the analysis step in `run/`, rerun
  it, then rebuild.
- **A figure's drawing:** edit its script in `site/js/` or its partial in
  `site/figures/`, then rebuild.
- **Entities, equations, and symbols:** edit `content/reference.yaml`.

`src/render.py` documents the Markdown additions.

## Checks

```shell
uv run pytest
uv run ruff check . && uv run ruff format --check .
```
