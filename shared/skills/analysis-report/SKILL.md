---
name: analysis-report
description: >
  Write an evidence-driven analysis report as one self-contained HTML page in
  the house series style (Dracula palette, numbered sections, figures with
  reading guides, verdicts, hover definitions), built from a page repository
  of Markdown prose, analysis results, and chart code. Use for a new entry in
  the report series or any analysis write-up as a web page.
---

# Analysis report page

This skill produces one standalone HTML page that reports an analysis: the
context, the setup, the evidence, and what follows. The page matches three
earlier reports in look ("Uncertain assays", "Uncertain uncertainties", and
"Uncertain uncertainties, continued"). The visual system, the data-bound
build, the prose conventions, and the opening and closing sections are fixed.
The middle sections follow the analysis in one of two narrative modes (or a
mix of them when a walkthrough includes a causal investigation):

- **Diagnostic mode** fits anomaly hunts and causal investigations that test
  candidate explanations. Each unit follows the three-part setup, figure, and
  result or verdict order, with size questions and verdict questions in
  separate sections and `Rejected` / `Partial` / `Accepted` badges on tested
  explanations.
- **Expositional mode** fits pipeline walkthroughs, methodology reviews,
  benchmark tours, and deck-to-post write-ups. It uses plain narrative prose
  with no verdict scaffolding, permits figures inside setup or architecture
  sections (such as a corpus funnel in section 01), allows prose-only
  subsections (such as methodological departures or governance) without
  forcing a synthetic figure or stat row, and allows multi-paragraph
  explanations when walking through a multi-part design.

Each page is built from a repository: Markdown prose, an equations and
symbols file, the analysis results as JSON, and chart code. A build script
writes the page, filling every number in the text and every figure from the
results, so the page cannot drift from the analysis. Nobody edits the built
HTML. The output needs no build step or network to open: it is one file that
opens from disk in a browser, and a harness with a publishing tool (such as
Claude's Artifact tool) can publish the same file.

## Files

| Path | Contents |
|---|---|
| `assets/scaffold/` | A page repository to copy: renderer, reference module, build script, stylesheet, chart kit, one example figure, starter prose and reference, tests, and README and AGENTS templates |
| `references/repository.md` | The repository layout, steps, Markdown dialect, numbers, provenance, determinism, editing, and migration |
| `references/structure.md` | The fixed sections, the analysis sections and their units, and what each contains |
| `references/style.md` | Colors, type, and every component with the markup the build emits |
| `references/editorial.md` | Rules for prose, captions, result paragraphs, verdicts, and numbers |
| `references/workflow.md` | Drafting, review, render and reproducibility checks, delivery, and revisions |
| `scripts/check_page.py` | A standard-library checker for the mechanical rules |

## Procedure

1. Confirm the inputs before writing: the question the page answers, the
   upstream repository and commit when the expensive work lives elsewhere,
   and any earlier work the background links to. Ask for whichever is
   missing. Do not invent numbers.
2. Read `references/structure.md`, choose the narrative mode (diagnostic,
   expositional, or mixed), and outline the page: the opening and closing
   sections, then the middle sections in the order a reader needs them. In
   diagnostic units, mark the subsections that test a candidate cause of an
   earlier result; only those end in a verdict.
3. Choose the hosting mode and scaffold the page (see `references/repository.md`):
   - **Standalone repository:** copy `assets/scaffold/` to a new directory,
     update the project in `pyproject.toml`, the title in `README.md`, and
     `SLUG` in the build script with its Markdown file, then run `git init`,
     `uv lock`, and `uv sync`.
   - **Embedded subfolder** (such as `blog/` inside an analysis repository):
     copy `assets/scaffold/` into the subfolder without running a nested
     `git init`, update `pyproject.toml`, `README.md`, `AGENTS.md`, and
     `SLUG`, run `uv lock` and `uv sync` inside the subfolder, run
     `00_import.py --source ..` when snapshotting parent tables, check the
     parent `.gitignore` so an unanchored `results/` rule does not mask
     `<folder>/results/*.json`, and run any parent repository hygiene checks.
4. Write the steps. Adapt `run/00_import.py` to the upstream table, or delete
   it when there is no upstream. Replace `run/01_example.py` with the analysis
   steps, each writing one results file, and list them in the build script's
   `RESULTS` table. Run them.
5. Draft the prose in `content/<page>.md` against `references/editorial.md`,
   writing every analysis-derived number as a template expression. Fill
   `content/reference.yaml` as each symbol enters the text. Draw each figure
   in `site/` from `BUNDLE`.
6. Build with the last step, then run this skill's checker from the page
   repository,
   `python <skill>/scripts/check_page.py dist/<page>.html --source content/<page>.md`,
   and fix every error. Review each warning; a warning can stand only when the
   rule allows the case.
7. Run the render, determinism, and fresh-environment checks in
   `references/workflow.md`, commit the sources and results, and deliver the
   page from `dist/` as described there.

## Harness notes

- **Personas.** When the harness provides a Writer persona, draft prose
  through it; when it provides a Critic, run a review pass before delivery.
  Otherwise apply the `blog-voice` and `writing-conventions` rules directly.
- **Publishing.** With a publishing tool, follow that tool's page contract and
  publish the built file. Without one, deliver the HTML file at the path the
  user gave.
