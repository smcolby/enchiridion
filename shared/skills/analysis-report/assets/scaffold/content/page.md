# Report title

<#--
Narrative mode: the starter below demonstrates diagnostic mode (precondition
check, measurement, and tested explanations with verdicts).

For expositional mode (pipeline walkthroughs, methodology reviews, benchmark
tours, and deck-to-post write-ups), omit verdict directives and structure the
middle sections around the design or empirical tour instead:
  00 Background: scientific problem and goal (leave departures for later)
  01 Setup: data, pipeline overview, optional corpus-funnel figure, optional
     entity table, roadmap, and hover sentence (when a reference section exists)
  02 Architecture or method walkthrough (prose-only subsections allowed)
  03 Benchmark or empirical results (multi-paragraph explanations allowed)
  04 Methodological departures or governance (prose-only subsections allowed)
  05 Implications: bold-lead takeaways
  06 Reproducibility
  07 Equations and symbols (omit when the page uses no symbols)
--#>

::: subtitle
One or two sentences: the system studied, the quantity examined, and the question the page answers.
:::

## 00 Background {#s00}

What prompted this analysis, with links to earlier work. End on the question the page answers.

---

## 01 Setup {#s01}

Data, model, and split, in enough detail to read the figures. Introduce each symbol where it is first used, such as the metric `m = f(x_i)`{eq=eq-metric} over compounds `i`.

::: entities
| Entity | `n` |
|---|--:|
| alpha | {{ ex.entities.alpha.n }} |
| beta | {{ ex.entities.beta.n }} |
:::

One sentence that links each later section by number, such as [section 02](#s02), [section 03](#s03), and [section 04](#s04), and states nothing about what they find.

Every equation and symbol on this page shows its definition on hover and has an entry in the equations and symbols reference ([section 07](#reference)). Clicking a symbol jumps to its entry.

---

## 02 Is the test possible here? {#s02}

An optional precondition check: whether the data supports the tests that follow, each check shown with a figure, a stat row, or a one-sentence statement. The sections from here to the implications follow the analysis, one question per section.

::: stats
- Entities: {{ ex.entities | length }}
- Compounds: {{ ex.n_total | thousands }}
:::

---

## 03 Where does each entity fall? {#s03}

A result section. Setup: the question, what was computed, and how the figure answers it.

::: figure entity-scatter fig-main "Metric against its reference range, per entity"
Shaded: the reference range. Filled: outside the range. Hollow: inside.

Hover a point for its values.
:::

A result paragraph with no verdict, because the question asks for a position: [Alpha]{.e-alpha} falls inside the reference range and [Beta]{.e-beta} falls below it.

---

## 04 Why is beta below the range? {#s04}

A tested-explanations section, used only when an earlier result needs a cause. One or two sentences state what the subsections test.

### Explanation A {#explanation-a}

Setup: the candidate cause, why it could produce the result, what was computed, and how the figure tests it.

::: figure entity-scatter fig-test-a "Candidate quantity against the z-score, per entity"
Shaded: the reference range.
:::

::: verdict rejected
One verdict paragraph that reports what the figure shows, grouped by outcome. A section that asks how large an effect is ends in a result paragraph instead.
:::

---

## 05 Implications {#s05}

**A bold lead that states one recommendation or consequence.** The evidence for it from this page, in two or three sentences.

---

## 06 Reproducibility {#reproducibility}

::: repro
The text, analysis, and chart code for this page are in the `report-title` repository. The per-entity table comes from the `upstream` repository, exported by step 00 at the commit it records beside the table. Install the environment with `uv sync`, then run the scripts from the repository root, in order. Every number on the page comes from these scripts.

| Script | What it does |
|---|---|
| `run/00_import.py` | Exports the per-entity table from an `upstream` checkout to `data/entities.csv`, with the source commit beside it. It runs under the upstream's interpreter, and its output is committed, so the later steps need no checkout |
| `run/01_example.py` | Computes the metric of each of the {{ ex.entities | length }} entities over {{ ex.n_total }} compounds ([sections 01](#s01), [03](#s03), and [04](#s04)) |
| `run/02_build.py` | Builds this page from the text, the results in `results/`, and the chart code, and fills every number in the text from the results |
:::

---

## 07 Equations and symbols {#reference}

This section defines every equation and symbol on the page and where each value comes from. The entities are defined in the table of [section 01](#s01).

::: reference equations
:::

::: reference symbols
:::
