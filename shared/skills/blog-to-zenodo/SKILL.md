---
name: blog-to-zenodo
description: >
  Extract a hosted blog post (Ghost page plus its source repo) into one folder
  of Markdown plus images, then deposit it on Zenodo to mint a DOI. Use when
  asked to archive a blog post, give a blog post a DOI, extract a post for
  archiving, or repeat a prior blog-to-Zenodo extraction.
---

# Blog post to Markdown and images to Zenodo

Turn a Ghost-hosted blog post, whose markdown source and figure code live in a
GitHub repo, into a self-contained folder of Markdown and images, then
optionally deposit it on Zenodo. The two halves are independent: build and
review the folder fully before touching the Zenodo API. The engine needs
`plotly`, `kaleido`, `curl`, and `pandoc`.

## Extract the post

1. Get the live post URL and the repo carrying the post source: the post
   markdown, e.g. `blogpost.md`, and the figure scripts (e.g. `run/`). Clone
   the repo shallowly, `git clone --depth 1 <repo-url>`.
2. Run the engine:
   `python scripts/ghost_extract.py <post-url> --out BLOG_Zenodo/<slug> --source-md <repo>/blogpost.md --repo-url <repo-url>`.
   It reads the live page, takes the title, authors, the post's DOI line,
   publish date, and the `og:description` summary, downloads the featured
   image at original size as `00-hero-...`, pulls each embedded Plotly
   figure's JSON out of the page, renders static PNGs with kaleido as
   `NN-figM-<slug>.png` in reading order, drops the
   `*(paste ... as an HTML card)*` placeholders, inserts an image line before
   each `**Figure N.**` caption, names the markdown `<slug>.md` to match the
   team's convention, and writes `<slug>.manifest.json` beside the folder, the
   working record of the extraction, not part of the release folder.
3. Read `<slug>.manifest.json` beside the folder: figure count, hero, publish
   date, title, authors. A count mismatch between plot embeds and captions
   raises, fix the source before depositing.
4. Ghost figures are interactive, the markdown carries one note that these are
   static snapshots, hover, pan, and zoom live on the posted page, and the
   plots are built by the repo's figure scripts. An embedded external video,
   app, or iframe gets a link and a one-line note, no download. A small
   committed self-hosted video (a few MB) is copied as a normal asset.
5. The post's own DOI line, often `DOI: pending`, is kept verbatim in the
   extracted markdown. A Zenodo DOI badge on the repo is the
   auto-generated GitHub-release software archive, a code snapshot, a
   complementary artifact, keep its link unchanged. The answer to the
   publish form's "Do you already have a DOI" question is the external DOI
   case, for these posts it is No, Zenodo mints the version DOI, the concept
   DOI stays, the Ghost post carries the concept DOI.
6. Sanity-check before any deposit: every figure referenced in the markdown
   has a file in the folder, every file in the folder is referenced, the
   folder is the markdown, the hero, and the figure images, published team
   records carry no manifest, `ls -la` and `du -sh` the folder.
7. After the deposit publishes, replace the DOI placeholder, `pending` or
   any draft value, with the minted concept DOI in two places, the Ghost
   post's DOI line and the archive markdown's `**DOI:**` header. The concept
   DOI resolves to the latest version, so citations and the post follow later
   versions. Within 30 days of publication, Zenodo allows editing published
   files, the Files section of the record's edit page, replace the markdown,
   remove any extra file, tick the Preview checkbox, publishing the edit does
   not change the DOI.

## Deposit on Zenodo

Use `scripts/zenodo_api.sh` in this skill directory instead of re-deriving
curl calls. The token is a credential, pass it as `ZENODO_TOKEN` in the
environment, never as a literal in a command, and never print it.

1. `scripts/zenodo_api.sh verify` first. It reports whether the token is for
   production (`zenodo.org`, a real public DOI) or sandbox
   (`ZENODO_API_BASE=https://sandbox.zenodo.org/api`, nothing published there
   is a real record). Tell the user which instance it is before proceeding.
2. Copy `scripts/metadata.example.json` and fill it in. `upload_type
   "publication"` with `publication_type "report"` matches how prior OpenADMET
   post deposits are bucketed. Community hosting: `"communities":
   [{"identifier": "openadmet"}]` puts the record in
   `https://zenodo.org/communities/openadmet/records`; the publishing account
   must be a member of the community, check before staging. The license must
   match the post's own footer (these posts use CC BY 4.0, check, do not
   assume). Include an affiliation and an ORCID for every author who has one;
   omit fields entirely for authors without them, do not guess. Link
   `related_identifiers` with `scheme: "url"`: `isSupplementTo` the GitHub
   repo, `isIdenticalTo` the live post URL. Use the publish date from
   `manifest.json` when the post carries a real one. Omit `publication_date`
   when no real one exists, Zenodo defaults to the deposit date, an honest
   fallback for when the archival copy was made.
3. `scripts/zenodo_api.sh full <folder> metadata.json` creates the draft,
   uploads every file, sets metadata, and stops short of publishing. The
   record page previews the first previewable file in alphanumeric order, tick
   the Preview checkbox on the row that should lead the landing page, the
   post markdown. A stalled-looking upload is usually streaming a large file,
   check the curl process's read counter before assuming a hang. If files are
   wrong after publishing, a new version fixes them: `newversion`, `files`,
   `delete` the offenders, `upload` the folder, `metadata` (re-PUT it, the
   new-version flow drops `communities`), publish. A new version gets a new
   version DOI, the concept DOI stays.
4. Publishing is permanent and public, the DOI is minted and the record can
   never be deleted, only superseded by a version. Stop and get explicit
   user confirmation before `scripts/zenodo_api.sh publish <id>`, even when
   the user approved a previous publish in the same session, one approval
   does not carry to the next record. With the confirmation, select the
   default preview deliberately, on the draft's Files section tick the Preview
   checkbox on the row that should lead the landing page, for a blog post the
   `<slug>.md`, for an image-led record the hero. The default is the first
   previewable file in alphanumeric order, `00-hero` wins it without the
   tick. Report the DOI and record URL.
5. Several posts in one session are independent deposits. Stage them all,
   then batch the publish confirmation into one question covering every
   draft.
