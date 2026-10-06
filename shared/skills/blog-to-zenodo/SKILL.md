---
name: blog-to-zenodo
description: >
  Extract a Quarto/GitHub-Pages blog post into one folder of Markdown plus
  images, then deposit it on Zenodo to mint a DOI. Use when asked to archive a
  blog post, give a blog post a DOI, extract a post for archiving, or repeat a
  prior blog-to-Zenodo extraction.
---

# Blog post to Markdown and images to Zenodo

Turn a Quarto blog post hosted on GitHub Pages into a self-contained folder of
Markdown and images, then optionally deposit it on Zenodo. The two halves are
independent: build and review the folder fully before touching the Zenodo API.

## Extract the post

1. Clone the source shallowly: `git clone --depth 1 <repo-url>`. The post is
   usually `index.qmd` or `<name>.qmd` at the repo root.
2. Check what is actually rendered, in this order. If `_quarto.yml` renders to
   a tracked `docs/` or `_site/` directory, that is the ground truth for
   rendered content. If figures come from executed code cells
   (`{{< include post/figures/figure_N.qmd >}}` or R/Python chunks), do not
   re-render, restoring `renv` or `uv` environments and specific runtime
   versions is high effort and easy to get subtly wrong. Clone the build
   output directly instead:
   `git clone --depth 1 --branch gh-pages <repo-url>` after confirming the
   branch with `git ls-remote --heads <repo-url>`. Otherwise the qmd's static
   `![](path.png)` references are the final assets.
3. Check for an existing DOI badge (`img.shields.io/badge/DOI-10.5281...`)
   before anything else:
   `curl -s -L "https://zenodo.org/api/records/<id>"`. In practice it is the
   auto-generated GitHub-release software archive (`resource_type: software`,
   one zip), a code snapshot, not a content extraction. It is complementary,
   proceed with the content archive and keep the badge link verbatim in the
   extracted Markdown.
4. Read the whole post in one pass. Record: title, authors and ORCID iDs
   (usually in a `.doc-authors` div), date, `og:description` as the one-line
   summary, every figure reference and caption in order, hand-rolled citation
   markup (`<a class="cite-tip" data-tooltip="...">N</a>`), embedded
   interactive content (iframes, bokeh, plotly, ggiraph, D3 divs, `.html`
   files under `figures/interactive/`), videos, and the closing sections to
   preserve verbatim: acknowledgements, funding, code and data availability,
   license footer.
5. Build the destination folder as `BLOG_Zenodo/<slug>/`, a flat directory
   following the naming pattern of prior extractions there. It contains
   `<slug>.md` and every figure as
   `NN-fig<M>-<short-description>.<ext>`, zero-padded, in reading order, in
   the original format (webp, png, gif, jpg, svg, mp4). A content-relevant
   hero image can be `00-...`. Skip site chrome (nav logos, favicons)
   referenced only from `_quarto.yml` templating.
6. Convert the qmd to Markdown: prose ports over nearly unchanged;
   `cite-tip` anchors become plain `[N]` with the References list kept or
   built from the `data-tooltip` text; Quarto div wrappers
   (`:::{.figure-caption}`, `:::{.callout-note}`) become plain paragraphs or
   blockquotes; inline HTML (`<sub>`, `<sup>`) stays as-is; LaTeX `$$...$$`
   stays if the viewer renders it, otherwise write the equation in plain
   notation rather than leaving broken LaTeX.
7. Interactive figures get a static snapshot, not a drop. Serve the figure
   files locally (`python3 -m http.server <port>` from their directory, the
   full live page with several embeds can time out a screenshot), open
   `http://127.0.0.1:<port>/<file>.html` in a browser tool where the harness
   has one, wait a few seconds for the JS to render, screenshot to disk, one
   figure per page load, retry a timed-out screenshot after waiting. Kill the
   server when done (`pkill -f "http.server <port>"`). Save as
   `NN-...-screenshot.jpg`, caption normally, add one note near the first
   interactive figure that it is a static snapshot with a link to the live
   version and the source path. A YouTube link gets a one-line note, no
   download. A small committed video (a few MB mp4) is copied as a normal
   asset.
8. Sanity-check before any deposit: every figure referenced in the Markdown
   has a file, every file is referenced, `ls` and `du -sh` the folder.

## Deposit on Zenodo

Use `scripts/zenodo_api.sh` in this skill directory instead of re-deriving
curl calls. The token is a credential, pass it as `ZENODO_TOKEN` in the
environment, never as a literal in a command, and never print it.

1. `scripts/zenodo_api.sh verify` first. It reports whether the token is for
   production (`zenodo.org`, a real public DOI) or sandbox
   (`ZENODO_API_BASE=https://sandbox.zenodo.org/api`, nothing published there
   is a real record). Tell the user which instance it is before proceeding.
2. Copy `scripts/metadata.example.json` and fill it in. `upload_type
   "publication"` with `publication_type "other"` is the right bucket, Zenodo
   has no blogpost type. The license must match the post's own footer (these
   posts use CC BY 4.0, check, do not assume). Include an ORCID for every
   author who has one; omit the field entirely for those who do not. Link
   `related_identifiers`: `isSupplementTo` the GitHub repo, `isIdenticalTo`
   the live post URL. Omit `publication_date` when no real one exists (a qmd
   using `date: today` does not give one), Zenodo defaults to the deposit
   date, an honest fallback for when the archival copy was made.
3. `scripts/zenodo_api.sh full <folder> metadata.json` creates the draft,
   uploads every file, sets metadata, and stops short of publishing. A
   stalled-looking upload is usually streaming a large file, check the curl
   process's read counter before assuming a hang.
4. Publishing is permanent and public, the DOI is minted and the record can
   never be deleted, only superseded by a version. Stop and get explicit
   user confirmation before `scripts/zenodo_api.sh publish <id>`, even when
   the user approved a previous publish in the same session, one approval
   does not carry to the next record. Report the DOI and record URL.
5. Several posts in one session are independent deposits. Stage them all,
   then batch the publish confirmation into one question covering every
   draft.
