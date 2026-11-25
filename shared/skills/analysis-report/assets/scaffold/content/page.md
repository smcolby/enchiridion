# Report title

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

Preconditions the main test depends on, each checked with a figure or a short statement of the check.

::: stats
- Entities: {{ ex.entities | length }}
- Compounds: {{ ex.n_total | thousands }}
:::

---

## 03 Main result {#s03}

How the main test works, then the figure, then one paragraph of results grouped by outcome.

::: figure entity-scatter fig-main "Metric against its reference range, per entity"
Shaded: the reference range. Filled: outside the range. Hollow: inside.

Hover a point for its values.
:::

[Alpha]{.e-alpha} falls inside the reference range and [Beta]{.e-beta} falls below it.

---

## 04 Testing explanations {#s04}

One or two sentences that state what the subsections test.

### Explanation A {#explanation-a}

Setup: the candidate explanation, why it could produce the result, what was computed, and how the figure tests it.

::: figure entity-scatter fig-test-a "Candidate quantity against the z-score, per entity"
Shaded: the reference range.
:::

::: verdict rejected
One verdict paragraph that reports what the figure shows, grouped by outcome.
:::

---

## 05 Implications {#s05}

**A bold lead that states one recommendation.** The evidence for it from this page, in two or three sentences.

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
