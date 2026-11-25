# Page structure

A report is a single reading column of numbered sections. The reader reads
from top to bottom, and each section depends only on what came before it.

The markup below is what the build emits. `references/repository.md` gives the
Markdown source for each element.

## Header

- `<h1>`: the page title, two to four words. Entries in one series can share a
  title stem ("Uncertain assays", "Uncertain uncertainties").
- `<p class="subtitle">`: one or two sentences that state the system studied,
  the quantity examined, and the question the page answers.

## Sections

Each section is an `<h2>` with an id and a step number:
`<h2 id="s03"><span class="step-num">03</span> Title</h2>`. Sections are
separated by `<hr>`. Main sections use ids `s00`, `s01`, and so on; the closing
sections use the ids `reproducibility`, `reference`, and `appendix`. Section
titles are written by the author; the titles below describe each section's
job.

| Step | Job | Required |
|---|---|---|
| 00 | Background: what prompted the analysis, links to earlier work when there is any, and the question | Yes |
| 01 | Setup: data, model, split, the entity table, a one-sentence roadmap, and the hover sentence | Yes |
| 02 | Preconditions: checks that the main test can work on this data, each with a figure or a short statement of the check | When the test has preconditions |
| 03 | Main result: how the test works, its figure, and one results paragraph | Yes |
| 04 | Tested explanations: one subsection per candidate explanation | When results need explaining |
| 05 | Implications: bold-lead paragraphs, one recommendation each | Yes |
| 06 | Reproducibility: the page's repository, the upstream commit, the environment, and a table of scripts | Yes |
| 07 | Equations and symbols: the equation table, the symbol table, and the source legend | When the page uses symbols |
| A | Appendix: supporting tables too long for the main text | Optional |

Renumber the steps when a section is dropped, so they run without gaps, and
update every section link and the hover sentence to match. Section ids
should match the step numbers (`s02` for step 02).
Subsections are `<h3>`, with an id when anything links to them.

## Setup section

- The entity table (`.entity-table`) lists each entity the page compares (an
  assay, endpoint, model, or dataset) with a chip, a one-line description, and
  its counts. Each row has `data-sym` so the entity's chip shows its
  description on hover.
- The roadmap is one sentence that links each later section by number and
  says nothing about what the sections find.
- The hover sentence follows the roadmap: "Every equation and symbol on this
  page shows its definition on hover and has an entry in the equations and
  symbols reference (section NN). Clicking a symbol jumps to its entry." Use
  the reference section's number, linked to `#reference`.

## A tested explanation

Each subsection of the tested-explanations section has three parts in order:

1. A setup paragraph: the candidate explanation, why it could produce the
   result, what was computed, and how the figure tests it. Construction details
   of the figure belong here.
2. The figure.
3. A verdict paragraph that opens with a verdict span
   (`<span class="verdict rejected">Rejected.</span>`, `partial`, or
   `accepted`) and reports what the figure shows.

A second results paragraph is allowed only when the author approves it for that
subsection. The section opens with one or two sentences that state what the
subsections test.

## Implications

Each paragraph opens with a bold sentence that states one recommendation,
followed by the evidence for it from this page in two or three sentences.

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
