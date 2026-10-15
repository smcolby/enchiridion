---
name: wiki-ops
description: >
  Operate an LLM-maintained wiki repo (wiki/, index.md, AGENTS.md,
  tools/check-wiki.py): ingest a source, answer from the wiki, or audit it.
  Use when working in such a repo or when asked to ingest, add a source,
  query the wiki, lint it, or find missing ingests.
---

# Wiki ops

The repo's `AGENTS.md` and `tools/` are authoritative for page format, tags,
index layout, and checks. This skill holds the procedure and the evidence
rules only. If they disagree, the repo wins; do not restate repo conventions
here.

## Boot

1. Find the wiki root: the working directory if it holds `AGENTS.md`,
   `index.md`, and `wiki/`; otherwise a path the user gives. Installed wikis
   may also be symlinked beside this skill, in the skills directory it was
   loaded from (the parent of `wiki-ops/`); accept a symlink target only if
   it passes the same test. Never guess a path.
2. Read `AGENTS.md`, `index.md`, and `git log -5`.
3. Run `python3 tools/check-wiki.py` and note the baseline, so you can tell
   your failures and advisories from existing ones.

## Evidence rules

1. **Provenance.** Every claim on an entity or concept page links the source
   page it came from. A URL or repository cited in a page body needs a source
   page, or an Open Question saying it has none.
2. **Quote bytes.** Fetch to disk (`curl`, raw files, API JSON) and quote from
   that. Summarizing fetchers paraphrase; never put their output in quotation
   marks.
3. **Say what was read.** The source page names what was and was not read
   (login walls, 403s, linked posts left out). Unread material is listed, not
   implied.
4. **Contradictions need a full read.** Flag with `> ⚠️ Contradiction:` and
   cite both pages. Before flagging, confirm the other source says what you
   think; a flag from a partial read is often wrong. Never resolve one
   silently, and fix flags you find wrong.
5. **Numbers.** When a page states a count, date, or amount, grep the wiki for
   the same quantity and flag any mismatch.
6. **Links must be supported.** Link a page only if the linking page's own
   text discusses the target. No "related" see-also entries. Links are
   two-way: when a source cites an entity or concept, add the source to that
   page.
7. **Classify by subject.** Pick tags with the repo's vocabulary glosses,
   applied to what the page's claims are about, never to the kind of document
   that supplied them. A new facet changes the vocabulary, its gloss, and any
   display config in the same commit as the page that needs it.

## Ingest (one source unit at a time)

A unit is one page, post, or repository. The checker reads the working tree,
so finish and commit a unit before starting the next; never write several
units' pages and then split the commit.

1. Fetch the source to disk and read it.
2. Write the source page per `AGENTS.md`.
3. For each entity or concept it touches, read the page, integrate the new
   claims with a link back to the source, and bump `updated:`. Create an
   entity only when the source names it as a subject; a hub entity links every
   source about it.
4. Update `overview.md` (open questions, navigation) and `index.md` (entry and
   page count).
5. Run the checker; fix failures. Commit with a subject naming the source and
   a body listing the pages touched and any contradiction flagged.

When the user has authorized a queue, do not stop for takeaways between
sources; report them at the end. Ask about emphasis only for a single source.

## Query

Search `index.md` and `grep -r wiki/`, read the top pages, answer with
`[[page]]` citations, and say what the wiki does not cover. Save an answer as
a page only if asked.

## Audit

1. Run the checker. Gate failures first.
2. Coverage: list URLs, domains, repositories, and `raw/` files that pages cite
   or hold and that no source page covers. Report as missing ingests.
3. Links: unlinked mentions and one-way links. When using per-page agents to
   suggest links, keep only suggestions where the target is named in the
   page's text; discard topical ones.
4. Contradictions: `grep -r "⚠️ Contradiction" wiki/`, then recheck each
   against its sources.
5. Report grouped by kind and ask which to fix. One commit per kind.

## Wrap-up

Checker passes, every edited page has a current `updated:`, and the working
tree is clean. Push only when asked.
