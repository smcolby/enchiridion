# Editorial rules

The prose follows the `blog-voice` and `writing-conventions` rules in the
coding-rules catalog. This file adds the rules specific to report pages. Where
a harness has no access to those rules, the points below that repeat them are
the minimum.

## Narrative

- Write for a linear reader. Do not refer forward to later analysis ("section
  04 checks", "below", "the next subsection"). Links back to earlier sections
  are fine, and the setup roadmap may link forward to whole sections.
- Introduce each quantity where it is first used, with its symbol and hover
  code.
- Report what the analysis shows. Do not offer a mechanism the analysis did not
  test. When the cause is unknown, write that it is "not identified".
- Do not pose open questions or list future work.
- Write short sections. A reader with an undergraduate science background should
  follow each subsection.
- Do not point at a figure in the same section with "(figure)"; it is
  adjacent. Refer to a figure only when it lies in another section, with a link.

## Numbers

- Every number comes from the analysis repository's scripts. Write Jinja
  numbers in plain prose (not wrapped in backticks); reserve inline code spans
  for defined symbols, equations, file paths, and identifiers. When results
  are averaged over replicates (seeds, folds, runs), say so once in the setup
  and report the averages.
- The figures show the values. In text, group results by outcome ("A and B are
  inside the range, C is below it") and give a number only when a sentence
  needs it, one or two per paragraph at most.
- Do not write back-to-back lists of numbers.
- Report counts plainly ("4 of 9 endpoints"); when a case is borderline, say so
  ("four, plus one borderline").
- Use identical symbol spelling across prose, figure titles, legends, and
  tooltips, formatting subscripts and superscripts with HTML `<sub>`/`<sup>`
  in legends and tooltips rather than ASCII `n_test` or `log10`.

## Figures

- Captions and legends tell the reader how to read the figure: what the marks,
  lines, and shading mean, and what each axis shows. They contain no
  interpretation, no values, and nothing self-evident.
- How the figure was built belongs in the setup paragraph before it.
- Give every figure a title that states what is plotted against what.

## Results and verdicts

- In diagnostic mode, a result paragraph states what the figure shows, grouped
  by outcome, and stops without restating the setup. In expositional mode,
  prose after a figure may span multiple paragraphs when explaining a
  multi-part design or empirical pattern.
- The verdict rules apply strictly to diagnostic mode (and diagnostic
  subsections in a mixed page). Expositional posts use plain empirical
  summaries and do not invent verdicts.
- A verdict answers a yes or no question: does a candidate cause account for
  an earlier result? Only a tested explanation ends in one, and each ends in
  exactly one: Rejected, Partial, or Accepted.
- Rejected: the figure shows the explanation does not account for the result.
  Partial: it accounts for some cases or part of the effect. Accepted: it
  accounts for the result.
- A question about size (how large, how much of, how it changes with a
  setting) ends in a result paragraph that gives the size, with no verdict.
  An estimate that could only be marked Partial is a size question.

## Mechanics

- Chips (`.tag`) mark an entity at its first mention in each paragraph only.
- Links to sections are clickable: `[section 3](#s3)`.
- No em dashes, en dashes, or double hyphens in prose. Write ranges as `5-10`
  or "5 to 10".
- Avoid the filler words the `writing-conventions` rule lists, including
  own, never, get, keep, hold, take, set (except as a noun such as "test set"),
  either, neither, and both.
- Do not use the "not X but Y" pivot. State the subject directly.
