---
name: analysis-report
description: >
  Write an evidence-driven analysis report as one self-contained HTML page in
  the house series style: Dracula palette, numbered sections, figures with
  reading guides, verdicts on tested explanations, and hover definitions from
  an equations-and-symbols reference. Use for a new entry in the report series
  or any analysis write-up as a web page.
---

# Analysis report page

This skill produces one standalone HTML page that reports an analysis: a
question, the evidence, the tests of candidate explanations, and what follows.
The page matches three earlier reports in look and structure ("Uncertain
assays", "Uncertain uncertainties", and "Uncertain uncertainties,
continued"). The topic is open; the structure and conventions are fixed.

Any agent can follow this skill. The page has no build step and no external
requests, so it opens from disk in a browser. A harness with a publishing tool
(such as Claude's Artifact tool) can publish the same file.

## Files

| Path | Contents |
|---|---|
| `assets/template.html` | The page skeleton: theme tokens, components, chart kit, and the hover-definition script, with placeholder content |
| `references/structure.md` | The section skeleton and what each section contains |
| `references/style.md` | Colors, type, and every component with its markup |
| `references/editorial.md` | Rules for prose, captions, verdicts, and numbers |
| `references/workflow.md` | Drafting, review, render checks, and delivery |
| `scripts/check_page.py` | A standard-library checker for the mechanical rules |

## Procedure

1. Confirm the inputs before writing: the question the page answers, the
   scripts that compute every number (an analysis repository, or a script
   beside the page for simulated or standalone work), and any earlier work the
   background links to. Ask for whichever is missing. Do not invent numbers.
2. Read `references/structure.md` and outline the sections: which are
   required, which apply to this analysis, and the one question each answers.
3. Copy `assets/template.html` to the output path. Replace the placeholder
   content section by section, using the components in `references/style.md`.
   Change the CSS tokens and the chart kit only to add something new, and add
   it in the same style.
4. Write the figure data with a script that replaces the `const DATA = ...;`
   line, so the figures and the numbers stay in step. Numbers in prose and
   tables come from the fact sheet those scripts produce (see
   `references/workflow.md`); recheck them after every rerun. List the scripts
   in the reproducibility section.
5. Draft the prose against `references/editorial.md`. Fill the equations and
   symbols reference as each symbol enters the text.
6. Run `python scripts/check_page.py PAGE.html` and fix every error. Review
   each warning; a warning can stand only when the rule allows the case.
7. Render the page and review it as described in `references/workflow.md`,
   then deliver it as described there.

## Harness notes

- **Personas.** When the harness provides a Writer persona, draft prose
  through it; when it provides a Critic, run a review pass before delivery.
  Otherwise apply the `blog-voice` and `writing-conventions` rules directly.
- **Publishing.** With a publishing tool, follow that tool's page contract and
  publish the file. Without one, deliver the HTML file at the path the user
  gave.
