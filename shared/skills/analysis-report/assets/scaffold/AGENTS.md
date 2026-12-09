# Agent instructions

- The page is `dist/page.html`, built by `run/02_build.py`. Do not edit it by hand; edit its sources and rebuild.
- Prose changes go in `content/page.md`; entity, equation, and symbol changes in `content/reference.yaml`; chart drawing in `site/js/` and `site/figures/`.
- A number that comes from the analysis is a Jinja expression over `results/*.json`, such as `{{ ex.entities.alpha.m | f2 }}`, and not a literal. To change it, change the analysis step in `run/` and rerun it.
- `data/` comes from the upstream repository through `run/00_import.py`. Do not edit it by hand.
- This directory contains this page and nothing else; when embedded inside a parent repository, edit only files under this folder when updating the page.
- After any change, run `uv run pytest`, `uv run ruff check .`, `uv run ruff format --check .`, and `uv run python run/02_build.py`. Commit the sources and `results/`; `dist/` is ignored.
