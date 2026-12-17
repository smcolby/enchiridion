# Page structure

A report is a single reading column of numbered sections. The reader reads
from top to bottom, and each section depends only on what came before it.

The markup below is what the build emits. `references/repository.md` gives the
Markdown source for each element.

## Header

- `<h1>`: the page title, concise and specific (typically two to five words).
  Related reports can share a common title stem when published as a series.
- `<p class="subtitle">`: one or two sentences that state the system studied,
  the quantity examined, and the question the page answers (or, in
  expositional mode, what the walkthrough establishes).

## Sections

Each section is an `<h2>` with an id and a step number:
`<h2 id="s3"><span class="step-num">3</span> Title</h2>`. Sections are
separated by `<hr>`. New pages default to 1-indexed numbering (`1` through `N`
with ids `s1`, `s2`, and so on); zero-padded 0-indexed numbering (`00` through
`0N` with ids `s00`, `s01`) remains supported for continuity with existing
zero-indexed pages. The closing sections use the ids `reproducibility`,
`reference`, and `appendix`. Section titles are written by the author; the
titles below describe each section's job.

| Step | Job | Required |
|---|---|---|
| 1 | Background: what prompted the analysis, links to earlier work when there is any, and the question or scope | Yes |
| 2 | Setup: data, model, or pipeline overview, the entity table (when comparing distinct entities), a one-sentence roadmap, and the hover sentence (when a reference section is present) | Yes |
| 3 onward | Analysis sections: one question or topic each, chosen and ordered by the analysis | At least one |
| Next | Implications: bold-lead paragraphs, one recommendation or consequence each | Yes |
| Next | Reproducibility: the page's repository or subfolder, the upstream commit, the environment, and a table of scripts | Yes |
| Next | Equations and symbols: the equation table, the symbol table, and the source legend | When the page uses symbols |
| A | Appendix: supporting tables too long for the main text | Optional |

Steps run without gaps. When a section is added or removed, renumber the
steps and update every section link and the hover sentence to match. Section
ids match the step numbers (`s3` for step 3, or `s03` when zero-padded).
Subsections are `<h3>`, with an id when anything links to them.

Background sections stay focused on the scientific problem and goal. For
standalone expositional posts aimed at broader readers, establish real-world
stakes, what standard approaches miss, and the scope of the walkthrough before
introducing data or architecture tables. Leave methodological departures or
design comparisons for dedicated later sections when the narrative calls for
them.

## Invariants versus narrative modes

Across diagnostic, expositional, and mixed pages, five structural elements stay
invariant: a single reading column, sequential numbered sections, data-bound
Jinja numbers, the `Reproducibility` section, and `Equations and symbols` when
the page uses symbols.

The middle sections follow one of two modes (or mix expositional sections with
a diagnostic section when a walkthrough includes a causal investigation):

- **Diagnostic mode** (anomaly hunts and causal investigations): uses
  three-part units (setup, figure, result or verdict), verdict spans
  (`Rejected`, `Partial`, `Accepted`) on tested explanations, separate sections
  for size questions versus verdict questions, and a one-paragraph result cap.
- **Expositional mode** (pipeline walkthroughs, methodology reviews, benchmark
  tours, and deck-to-post write-ups): uses plain narrative prose with no
  verdict scaffolding, permits figures inside setup or architecture sections
  (such as an overview funnel in section 2), allows prose-only subsections (such
  as methodological departures or governance) without forcing a synthetic
  figure or stat row, and permits multi-paragraph explanation when walking
  through a multi-part design.

When outlining an expositional post (especially from a slide deck or multi-part
project), apply three scoping rules before writing:

- **Throughline filter:** separate the core throughline (the single problem
  the post solves), motivational framing (two to three paragraphs in
  Background, prose only), and internal-reporting trivia (excluded unless
  load-bearing for an engineering claim, then compressed to one or two
  sentences).
- **Causal tooling placement:** weave software and tooling into the pipeline
  stage where each tool executes rather than adding a standalone tooling
  section that interrupts causal order.
- **Figure-leverage check:** prefer continuous tradeoffs, distributions, or
  spatial grids over bar charts of a few scalar products (which belong in
  prose or a compact Markdown table), and verify upfront that every planned
  figure split has exact denominators in the source data.

## Setup section

- The entity table (`.entity-table`) lists each entity the page compares (a
  model, method, cohort, condition, or dataset) with a chip, a one-line
  description, and its counts. Each row has `data-sym` so the entity's chip
  shows its description on hover. Omit the entity table when an expositional
  page walks through a single pipeline without comparing distinct entities.
- In expositional mode, the Setup section may include an overview or
  filtering-funnel figure alongside the setup prose.
- The roadmap is one sentence that links each later section by number and
  says nothing about what the sections find.
- When the page includes an `Equations and symbols` section, the hover
  sentence follows the roadmap: "Every equation and symbol on this page shows
  its definition on hover and has an entry in the equations and symbols
  reference (section NN). Clicking a symbol jumps to its entry." Use the
  reference section's number, linked to `#reference`.

## Analysis sections

The sections between the setup and the implications cover the questions or
stages the analysis presents, one per section, and each depends only on the
sections before it. Common kinds:

- A precondition check: whether the data supports a later test. It comes
  before that test.
- A result: a measurement, comparison, decomposition, sensitivity check, or
  sweep.
- Tested explanations (diagnostic mode): one subsection per candidate cause of
  an earlier result.
- Design or methodology walkthroughs (expositional mode): pipeline stages,
  data filtering, methodological departures, or governance subsections, with
  figures where they aid reading and plain prose where no figure is needed.

A section with several parts uses `<h3>` subsections and opens with one or
two sentences that state what the subsections cover. In diagnostic mode, put
subsections that end in verdicts and subsections that report a size in
separate sections, so no subsection reads as missing its verdict.

## Analysis units

In **diagnostic mode** (and diagnostic sections of a mixed page), the evidence
in every analysis section or subsection comes in units of three parts, in
order:

1. A setup paragraph: the question, what was computed, and how the figure
   answers it. Construction details of the figure belong here. For a tested
   explanation, the setup states the candidate and why it could produce the
   result.
2. The figure. A precondition check with no figure uses a stat row or a
   one-sentence statement of the check instead.
3. A result paragraph that reports what the figure shows. For a tested
   explanation, it is a verdict paragraph that opens with a verdict span
   (`<span class="verdict rejected">Rejected.</span>`, `partial`, or
   `accepted`).

In diagnostic mode, a second result paragraph is allowed only when the author
approves it for that unit.

In **expositional mode**, units follow the explanation rather than a fixed
three-part slot: introduce figures where the reader needs them, follow a
figure with as many paragraphs as a multi-part design requires, omit verdict
spans, and write prose-only subsections directly without adding a synthetic
figure or stat row.

## Implications

Each paragraph opens with a bold sentence that states one recommendation or
consequence, followed by the evidence for it from this page in two or three
sentences.

## Reproducibility

Write the section as a `::: repro` block. It contains:

- The page's repository by name in code (`report-title`), left unlinked until
  a remote exists.
- With an upstream, the upstream repository and the commit step 00 recorded,
  quoted from its provenance record, such as
  `{{ provenance.entities.source_commit[:7] }}`.
- The install command.
- A table of every script in `run/` in run order, each with one line on what
  it writes and links to the sections it feeds, ending with the build script.
  The build fails when the table misses a script or lists them out of order.
- Counts as template expressions, as everywhere in the prose.
- When a figure simulates live in the browser, one sentence that says its
  values can differ slightly from the text, which quotes the seeded step.

## Equations and symbols

- The equation table (`.eqtable`) groups equations under `.grp` rows. Each
  equation row has `data-eq="eq-..."`, a label, a left side, an operator, and a
  right side. Wrap each symbol in `<span class="sym" data-key="...">` so it
  shows its definition.
- The symbol table (`.symtable`) has the columns Symbol, Meaning, Source, and
  Default. Each row has `data-sym` with its keys, comma-separated, written with
  `_` for subscripts (`σ_i`). The Default column gives a fixed parameter value
  or the range the quantity spans on this page, and is blank otherwise. The
  Source column contains one source badge.
- A source legend follows the tables and explains each badge used.
- Add a row for each symbol and defined term the text uses, and no others.
  Only symbols inside `<code>` and chips show a hover definition; a defined
  term in plain text appears in the table without one.
