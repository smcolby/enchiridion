# Report title

<#--
Narrative mode: the starter below demonstrates diagnostic mode (precondition
check, measurement, and tested explanations with verdicts) using the default
1-indexed section numbering (zero-padded 00..0N numbering remains supported).

For expositional mode (pipeline walkthroughs, methodology reviews, benchmark
tours, and deck-to-post write-ups), omit verdict directives and structure the
middle sections around the design or empirical tour instead:
  1 Background: stakes, scientific problem, and scope (leave departures for later)
  2 Setup: data, pipeline overview, optional overview figure, optional entity
    table, roadmap, and hover sentence (when a reference section exists)
  3 Architecture or method walkthrough (prose-only subsections allowed)
  4 Benchmark or empirical results (multi-paragraph explanations allowed)
  5 Methodological departures or governance (prose-only subsections allowed)
  6 Implications: bold-lead takeaways
  7 Reproducibility
  8 Equations and symbols (omit when the page uses no symbols)
--#>

::: subtitle
One or two sentences: the system studied, the quantity examined, and the question the page answers.
:::

## 1 Background {#s1}

What prompted this analysis, with links to earlier work. End on the question the page answers.

---

## 2 Setup {#s2}

Data, model, and split, in enough detail to read the figures. Introduce each symbol where it is first used, such as the metric `m = f(x_i)`{eq=eq-metric} over observations `i`.

::: entities
| Entity | `n` |
|---|--:|
| alpha | {{ ex.entities.alpha.n }} |
| beta | {{ ex.entities.beta.n }} |
:::

One sentence that links each later section by number, such as [section 3](#s3), [section 4](#s4), and [section 5](#s5), and states nothing about what they find.

Every equation and symbol on this page shows its definition on hover and has an entry in the equations and symbols reference ([section 8](#reference)). Clicking a symbol jumps to its entry.

---

## 3 Is the test possible here? {#s3}

An optional precondition check: whether the data supports the tests that follow, each check shown with a figure, a stat row, or a one-sentence statement. The sections from here to the implications follow the analysis, one question per section.

::: stats
- Entities: {{ ex.entities | length }}
- Observations: {{ ex.n_total | thousands }}
:::

---

## 4 Where does each entity fall? {#s4}

A result section. Setup: the question, what was computed, and how the figure answers it.

::: figure entity-scatter fig-main "Metric against its reference range, per entity"
Shaded band marks the reference range. Filled points fall outside the range; hollow points fall inside.

Hover a point for its values.
:::

A result paragraph with no verdict, because the question asks for a position: [Alpha]{.e-alpha} falls inside the reference range and [Beta]{.e-beta} falls below it.

---

## 5 Why is beta below the range? {#s5}

A tested-explanations section, used only when an earlier result needs a cause. One or two sentences state what the subsections test.

### Explanation A {#explanation-a}

Setup: the candidate cause, why it could produce the result, what was computed, and how the figure tests it.

::: figure entity-scatter fig-test-a "Candidate quantity against the z-score, per entity"
Shaded band marks the reference range.
:::

::: verdict rejected
One verdict paragraph that reports what the figure shows, grouped by outcome. A section that asks how large an effect is ends in a result paragraph instead.
:::

---

## 6 Implications {#s6}

**A bold lead that states one recommendation or consequence.** The evidence for it from this page, in two or three sentences.

---

## 7 Reproducibility {#reproducibility}

::: repro
The text, analysis, and chart code for this page are in the `report-title` repository. The per-entity table comes from the `upstream` repository, exported by step 00 at the commit it records beside the table. Install the environment with `uv sync`, then run the scripts from the repository root, in order. Every number on the page comes from these scripts.

| Script | What it does |
|---|---|
| `run/00_import.py` | Exports the per-entity table from an `upstream` checkout to `data/entities.csv`, with the source commit beside it. It runs under the upstream's interpreter, and its output is committed, so the later steps need no checkout |
| `run/01_example.py` | Computes the metric of each of the {{ ex.entities | length }} entities over {{ ex.n_total }} observations ([sections 2](#s2), [4](#s4), and [5](#s5)) |
| `run/02_build.py` | Builds this page from the text, the results in `results/`, and the chart code, and fills every number in the text from the results |
:::

---

## 8 Equations and symbols {#reference}

This section defines every equation and symbol on the page and where each value comes from. The entities are defined in the table of [section 2](#s2).

::: reference equations
:::

::: reference symbols
:::
