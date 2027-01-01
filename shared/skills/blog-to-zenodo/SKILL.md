---
name: blog-to-zenodo
description: >
  Extract a hosted blog post (Quarto/GitHub Pages, Ghost, or standalone HTML,
  plus any companion source repo) into one flat folder of Markdown and images,
  then optionally deposit it on Zenodo to mint a DOI. Use when asked to archive
  a blog post, assign a blog post a DOI, extract a post for archival, or repeat
  a prior blog-to-Zenodo extraction.
---

# Blog post to Markdown and images to Zenodo

Convert a hosted blog post (Quarto/GitHub Pages, Ghost, or standalone HTML)
into a self-contained flat folder of Markdown and image assets, then optionally
deposit it on Zenodo to mint a DOI. Complete and review Part 1 in full before
touching the Zenodo API in Part 2.

## Part 1: Extract the post to Markdown and images

### 1. Check any existing Zenodo DOI badge first

When a companion repository already displays a Zenodo DOI badge
(`img.shields.io/badge/DOI-10.5281...`), inspect the record before starting:

```bash
curl -s -L "https://zenodo.org/api/records/<id>" | python3 -c '
import json, sys
d = json.load(sys.stdin)
print(d.get("metadata", {}).get("title"))
print(d.get("metadata", {}).get("resource_type"))
'
```

An auto-generated GitHub-to-Zenodo software release (`resource_type: software`,
containing `<org>/<repo>-vX.Y.Z.zip`) archives the code snapshot rather than
the post prose and figures. Leave that badge unchanged in the extracted
Markdown and proceed with the content archive.

### 2. Choose the extraction path

Pick the path matching how the post is hosted. Output goes into a flat release
folder `<out-dir>/<slug>/` (for example `BLOG_Zenodo/<slug>/` when following an
existing org convention): `<slug>.md`, an optional `00-hero-<slug>.<ext>`, and
`NN-figM-<slug>.<ext>` assets in reading order. Preserve original file formats
(`png`, `jpg`, `webp`, `gif`, `svg`, `mp4`) for static assets and skip site
chrome such as navigation logos or favicons.

#### Path A: Quarto or GitHub Pages site

1. Shallow-clone the source repository (`git clone --depth 1 <repo-url>`) and
   locate the ground-truth rendered output in this order:
   - If `_quarto.yml` renders into a tracked `docs/` or `_site/` directory, use
     that built output as ground truth.
   - If figures come from executed R or Python chunks (`{{< include ... >}}` or
     code cells) rather than committed static images, do not try to re-execute
     the notebooks. Check `git ls-remote --heads <repo-url>` for a `gh-pages`
     branch and clone it directly:
     `git clone --depth 1 --branch gh-pages <repo-url> <repo>_ghpages`.
   - Otherwise read the `.qmd` or `.md` source and its committed static image
     paths directly.
2. Read the entire `.qmd` or `.md` source in one pass. Record the title,
   authors (with ORCID iDs, often inside `.doc-authors`), publish date,
   `og:description` summary, every figure and caption in order, citation markup
   (`<a class="cite-tip" data-tooltip="...">N</a>`), interactive embeds
   (`<iframe>`, Bokeh/Plotly/ggiraph/D3 divs, `figures/interactive/*.html`),
   videos, and closing sections to preserve verbatim (Acknowledgements,
   Funding, Code and Data Availability, license footer).
3. Convert prose to flat Markdown in `<out-dir>/<slug>/<slug>.md`:
   - Convert `<a class="cite-tip" ...>N</a>` into plain `[N]` and retain the
     References list (or build one from `data-tooltip` values if none exists).
   - Drop Quarto div wrappers (`:::{.figure-caption}`, `:::{.callout-note}`)
     into plain paragraphs or `>` blockquotes.
   - Retain inline `<sub>` and `<sup>` HTML tags; preserve working `$$...$$`
     LaTeX or rewrite unrenderable formulas in plain Unicode notation.
4. Capture interactive figures (Bokeh, Plotly, D3, ggiraph, or WASM embeds):
   - Serve local self-contained HTML figure files rather than loading a heavy
     live page (`cd path/to/figures/interactive && python3 -m http.server <port>`).
   - Open one figure at a time in a browser automation tool or headless Chrome
     (`http://127.0.0.1:<port>/<file>.html`), wait 3-4 seconds for JavaScript
     rendering, and save a screenshot as `NN-figM-<slug>-screenshot.png` (or
     `.jpg`). Stop the local server when finished
     (`pkill -f "http.server <port>"`).
   - Add one static-snapshot note near the first interactive figure linking to
     the live interactive page and the source path in the repository.

#### Path B: Ghost-hosted post

Run the bundled extraction script (requires `curl`; `plotly` and `kaleido` are
required only when rendering embedded Plotly cards, and `pandoc` only when
omitting `--source-md`):

```bash
python scripts/ghost_extract.py <post-url> \
  --out <out-dir>/<slug> \
  [--source-md <repo>/blogpost.md] \
  [--repo-url <repo-url>]
```

The script fetches the live page, reads metadata (`og:title`,
`article:published_time`, `og:description`, `og:image`, and optional `Authors:`
/ `DOI:` lines), downloads the original-size featured image with its true
extension, extracts Plotly embeds (rendered via `kaleido`) and Ghost image
cards (downloaded directly) in document order, removes
`*(paste ... as an HTML card)*` placeholders from `--source-md`, inserts image
references before each figure caption, adds the Plotly static-snapshot note
only when Plotly embeds are present, and writes `<slug>.manifest.json` beside
the release folder (outside it, so the upload folder contains only Markdown and
images). Review `<slug>.manifest.json`; any mismatch between extracted figures
and captions raises an error to resolve before depositing.

#### Path C: Standalone HTML page

For a single-file HTML report (such as a page built by `analysis-report`):
start from its Markdown source (`content/<page>.md`) if available or convert
the HTML body with `pandoc`, capture `<canvas>` or interactive figures via
headless Chrome or browser screenshots into `NN-figM-<slug>.png`, and assemble
the same flat folder structure.

### 3. Media, DOI placeholders, and pre-deposit checks

- **Videos and external apps:** Link external videos (such as YouTube iframes)
  or hosted apps with a one-line note rather than downloading them. Copy small
  committed self-hosted videos (under a few MB, such as an `.mp4` banner
  animation) into the folder as regular assets.
- **Draft DOI lines:** Leave any `DOI: pending` placeholder verbatim during
  extraction; update it with the minted concept DOI after publication.
- **Sanity check:** Run `ls -la <out-dir>/<slug>/` and `du -sh <out-dir>/<slug>/`.
  Confirm that every figure referenced in `<slug>.md` exists in the folder,
  every asset in the folder is referenced in `<slug>.md`, and no working
  manifest or scratch file is inside the release folder.

## Part 2: Deposit on Zenodo

Use `scripts/zenodo_api.sh` in this skill directory instead of hand-crafting
`curl` commands. Pass the Zenodo personal access token (`deposit:write` scope)
via the `ZENODO_TOKEN` environment variable. Do not pass it as a literal CLI
argument or print it; the wrapper feeds it to `curl` through a config on stdin
and writes API responses into a private `0700` temp directory removed on exit.

### 1. Verify the token and instance

```bash
scripts/zenodo_api.sh verify
```

Confirm whether the token targets **production** (`zenodo.org`, permanent
public DOI) or **sandbox** (`ZENODO_API_BASE=https://sandbox.zenodo.org/api`,
test-only) and inform the user before staging anything.

### 2. Write `metadata.json`

Copy `scripts/metadata.example.json` and populate it:

- `upload_type`: `"publication"`.
- `publication_type`: `"report"` when matching communities that bucket blog
  posts as reports (such as OpenADMET), or `"other"` for general blog posts.
  Check existing community records or ask the user when unsure.
- `communities`: optional array such as `[{"identifier": "openadmet"}]`. The
  publishing account must belong to the target community; omit the key when
  depositing outside a community.
- `license`: match the post footer (commonly `"cc-by-4.0"`); verify rather than
  assuming.
- `creators`: include `affiliation` and `orcid` only for authors with verified
  values; omit unverified fields rather than guessing.
- `related_identifiers`: link with `"scheme": "url"`, using `"isSupplementTo"`
  for the source repository (when one exists) and `"isIdenticalTo"` for the
  live post URL.
- `publication_date`: use the real publish date (`YYYY-MM-DD`) when known; omit
  the key otherwise so Zenodo defaults to the deposit date.

### 3. Stage the draft without publishing

```bash
scripts/zenodo_api.sh full <out-dir>/<slug> metadata.json
```

This creates the draft, uploads every file in the folder (Markdown first,
URL-encoded), applies metadata, and prints the draft review URL without
publishing. If a large asset upload appears slow, inspect the `curl` process
(`ps aux | grep curl`, or `/proc/<pid>/io` on Linux) before assuming a hang.

To correct files on an already-published record, create a new version:
`newversion <id>`, `files <new_id>`, `delete <new_id> <file_id>`,
`upload <bucket> <dir>`, then re-run `metadata <new_id> metadata.json` (Zenodo
drops `communities` on new versions), and confirm before publishing.

### 4. Confirm with the user and publish

Publishing is permanent and public: Zenodo mints a DOI and the record cannot be
deleted, only superseded by a new version. Stop and obtain explicit user
confirmation before running `publish`, even if the user approved another record
earlier in the same session. When archiving multiple posts in one session,
stage all drafts first and batch the publish confirmation into one prompt
covering every draft.

Before publishing:

- On Zenodo's draft page, the "Do you already have a DOI" field stays **No** so
  Zenodo mints a version DOI and concept DOI.
- Zenodo defaults the landing-page preview to the first previewable file in
  alphanumeric order (for example `00-hero-...` ahead of `<slug>.md`). Tick the
  **Preview** checkbox on `<slug>.md` in the draft's Files section when the
  post text should lead the landing page.

After explicit confirmation:

```bash
scripts/zenodo_api.sh publish <deposition_id>
```

Report the version DOI (`doi`), concept DOI (`concept_doi`), and record URL
(`record_url`).

### 5. Update `DOI: pending` after publication

Replace any `DOI: pending` placeholder with the minted **concept DOI** (which
always resolves to the latest version) in two places: the live blog post and
the archive Markdown `<slug>.md`. Within 30 days of publication, Zenodo allows
editing files on a published record via its edit page (replace `<slug>.md`,
ensure the Preview checkbox stays selected, and save) without changing the DOI.
