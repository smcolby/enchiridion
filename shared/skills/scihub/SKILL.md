---
name: scihub
description: >
  Retrieve academic papers by DOI from Sci-Hub mirrors: resolve a citation to
  a DOI, pay the proof-of-work gate, download the PDF, and convert it to
  LLM-readable text. Use when asked to fetch, pull, download, or get a paper,
  article, citation, or PDF by DOI, title, or citation string, during
  literature review, when a cited paper's full text is needed, or for a batch
  of papers.
---

# Sci-Hub paper retrieval

The engine lives beside this file as `scihub_fetch.py`, reached through the
skill directory symlinked into this harness. Run it with the active Python
environment. It validates the DOI, rotates the five mirrors
(`sci-hub.ru, sci-hub.box, sci-hub.red, sci-hub.st, sci-hub.su`), pays the
ALTCHA proof-of-work gate, extracts the PDF path from the page, downloads the
PDF, converts it with `pdftotext`, and runs OCR on scanned PDFs. Artifacts
land in a private scratch directory under the machine temp dir, one per DOI,
with a `result.json` manifest.

## Resolve the DOI

1. Run the engine's resolver with the citation text:
   `python <skill-dir>/scihub_fetch.py --resolve "<title, authors, year>"`.
   It queries Crossref for journal articles, scores each candidate on title
   token overlap plus author-surname and year matches, drops supplemental-data
   DOIs, and prints ranked lines with a verdict.
2. `VERDICT CONFIDENT <doi>` (exit 0): fetch it, either as
   `scihub_fetch.py <doi>` or `scihub_fetch.py --resolve "<citation>" --fetch`.
3. `VERDICT AMBIGUOUS` (exit 2): present the candidate lines (score, DOI,
   title, authors, year) to the user and ask which one before fetching.
4. `VERDICT NOT_FOUND` (exit 3): no journal article in Crossref matches the
   citation; ask the user for the DOI.

A known DOI is verified against Crossref (`api.crossref.org/works/<doi>`) and
its title confirmed before fetching.

## Fetch one paper

```bash
python <skill-dir>/scihub_fetch.py 10.1021/jm901137j
```

Relay the printed report. On success, read `paper.txt` from the manifest for
the full text.

## Fetch a batch

Write one DOI per line, then:

```bash
python <skill-dir>/scihub_fetch.py --batch dois.txt --delay 5
```

Successive papers start on successive mirrors, the engine sleeps between page
requests, and each mirror's proof-of-work pass is reused through its cookie
jar. The engine exits nonzero if any paper failed.

## Report failures

| Status | Meaning | Action |
|---|---|---|
| `NOT_IN_INDEX` | paper absent from Sci-Hub's collection | tell the user; mirrors share one index, retries will not help |
| `JS_CHALLENGE` | mirror needs a real browser | run the handoff below |
| `CAPTCHA_WALL` | proof-of-work gate did not pass | the engine advances to the next mirror |
| `DOMAIN_DOWN` | mirror unreachable | the engine advances to the next mirror |
| `RATE_LIMIT` | mirror rate-limited | the engine backs off 30s and advances |
| `PDF_FAIL` | page served no PDF | the engine advances to the next mirror |
| `TEXT_FAIL` | scanned PDF, no OCR tool installed | give the user the PDF path for manual reading |
| `EXHAUSTED` | all five mirrors failed | show the attempt log |

## Browser handoff for JS-challenge mirrors

`sci-hub.box` and `sci-hub.st` run a JavaScript challenge that curl cannot
pass; a headless browser tends to be flagged there. Never solve captchas
beyond the proof-of-work the engine pays. Open the page for the user:

```bash
open "https://sci-hub.box/<doi>"    # xdg-open on Linux
```

The browser auto-passes the JS challenge, the user solves the widget, and the
paper opens in the viewer. The user saves with Cmd-S (Ctrl-S on Linux), the
file lands in `~/Downloads`. Copy the newest PDF, confirm it is the right
paper by matching the first-page text against the citation title, then convert
through the engine:

```bash
python <skill-dir>/scihub_fetch.py <doi> --convert ~/Downloads/<file>.pdf
```

## Guardrails

Single-paper retrieval for personal research, consistent with local law and
institutional access. No bulk scraping, no automated captcha solving beyond
the proof-of-work toll.
