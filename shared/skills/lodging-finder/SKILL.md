---
name: lodging-finder
description: >
  Find rentals, hotels, and B&Bs for a trip anywhere: interview the traveler,
  research local rules, search listings, verify the criteria that matter, and
  build a self-contained HTML report. Use when asked to find, compare, or
  shortlist lodging, vacation rentals, hotels, or places to stay for a trip.
---

# Lodging finder

Deterministic tooling does what it can. You handle the interview, judgment
calls, and condensing. The deliverable is one self-contained `site/index.html`
built from a spec, so a spec change followed by a rebuild re-scores every card.

## Setup

Run the engine with the Python environment that has this repository's package
installed, the same one that runs `python -m enchiridion`. The first step of
every trip is the environment check:

```
python <skill-dir>/scripts/lodging.py doctor
```

`<skill-dir>` is the folder that holds this file, reached through your
harness's skills folder. A failing required check blocks the run. A missing
Playwright or Pillow only removes browser rendering or photo resizing, and the
fallbacks are below. Set `LODGING_FINDER_CONTACT` to an email address or URL so
requests carry an honest user agent.

Create the trip folder, one per trip, outside the repository:

```
python <skill-dir>/scripts/lodging.py init ~/trips/<name>
```

## The loop

1. **Interview.** Read `references/interview.md`. Ask short rounds, then write a
   draft spec in your head and notes. Never ask what the tool measures anyway.
2. **Regional research.** Give `references/briefs/regional.md` to a subagent or
   work through it yourself. It fills `regional-notes.md` with sourced, dated
   findings and raises questions for the interview.
3. **Read-back.** Show the plain-language summary with every default listed.
   On confirmation write `trip.yaml` (schema in `references/trip-spec.md`) and
   run `check-spec <folder>`. Copy the values the engine needs from the notes
   into the spec, each with its `source`.
4. **Discovery.** Fan out `references/briefs/discover.md` by region or source.
   Records go in through `add`, never by hand. Run `check-records` after.
5. **First look.** Run `geocode`, `nearby`, `elevation`, `climate`, `screen`,
   then `build --no-photos`. Show the report. The user may change the spec
   here, before the expensive verification. `spec-diff` says what a change puts
   back in the queue.
6. **Verification and gap fill.** Run `queue`. Give `briefs/verify.md` and
   `briefs/gap-fill.md` to agents for the agent and browser gaps. Manager and
   checkout gaps stay on the card as "Before booking" questions.
7. **Build and check.** `build`, then `check-site`.
8. **Review.** The user reviews the report. For each spec change run
   `spec-diff`, rerun the searches it names, and queue the listings it lists.
9. **Manager questions.** Each card's "Before booking" box is ready to send. Use
   `pick-notes` for the top picks' notes and condense them into the report copy.

When your harness can run parallel subagents, give each one a brief; otherwise
work through the briefs one at a time. The briefs are written to stand alone.

## Commands

All commands are `python <skill-dir>/scripts/lodging.py <command>`.

| Command | Purpose |
|---|---|
| `doctor` | Check Python, PyYAML, the optional extra, and the contact |
| `init <folder>` | Create an empty trip folder |
| `check-spec <folder>` | Validate `trip.yaml` and summarize it for the read-back |
| `add listing\|verdict\|screened\|search <folder> [--file F]` | Validate JSON and write a record |
| `patch <folder> <slug> --set field=JSON --reason TEXT` | Correct a record without editing it |
| `check-records <folder>` | Validate every record against the schema and spec |
| `airbnb-search <folder> --query PLACE` | Search Airbnb and write records |
| `airbnb-listing <folder> <id>` | Read one listing, keeping the page as evidence |
| `booking-search <folder> PAGE.html...` | Write records from saved Booking.com result pages |
| `booking-listing <folder> <slug> <page-dir>` | Add coordinates, photos, and crib policy from a saved property page |
| `render <url> --out DIR` | Snapshot a JavaScript page with hidden Chrome |
| `browser start`, `browse <url> --out DIR` | The visible browser pass |
| `geocode`, `nearby`, `elevation`, `climate <folder>` | Locate and measure |
| `photos <folder>` | Find photo URLs |
| `screen`, `queue <folder>` | Record rejections; list missing facts by who closes them |
| `tags <folder> [--swap OUT=IN] [--order a,b]` | Apply the traveler's tag swaps and print the `display.tags` list |
| `pick-notes <folder>` | Print each top pick's generated note, ready for a condensing pass |
| `spec-diff <folder>` | Show what a spec edit puts back in the queue |
| `build`, `check-site <folder>` | Build and test the report |

## Rules that never bend

- Browse read-only. Never submit a booking, hold, inquiry, contact, or login
  form, and never enter personal details. The one exception is entering the
  trip dates and guest counts in a listing's availability box and pressing
  search or check availability, to see a dated price.
- Write records only through `add` and `patch`.
- Every graded field carries a quote from the page it came from. Write
  `unknown` rather than guess.
- A judged claim needs independent evidence. The listing's own words do not
  count. Read `references/evidence.md` before verifying anything.
- Check arrival-day and minimum-stay rules against the trip dates for every
  place, and record them.
- Take local traps from `regional-notes.md`, never from memory.
- For each top pick, check its transit lines against a timetable, because the
  map data does not say how often a line runs.
- Do not work around a rate limit or a challenge. The tools stop and say so.
  Ask the user to solve a challenge in the open browser window, then retry.

## Fallbacks

- **No web search in your harness.** Start discovery and research from URLs the
  user supplies, or from a search page opened in the visible browser.
- **No Playwright or Chrome.** `render` and `browse` exit with status 4. Pass
  `--folder <trip>` to `browse` and it adds the URL to
  `queue/browser-checklist.md`; give the user that list to open and paste from.
  Everything else works without the extra.
- **No Pillow.** Reports are built without photos.
- **Challenge pages.** `airbnb-search`, `airbnb-listing`, and `browse` exit with
  status 3. Plain fetches name the tool honestly, so more sites go to the
  visible browser than a disguised client would need.
- **Booking.com.** Search pages and property pages load in the visible browser.
  Save each with `browse`, then run `booking-search` on the result pages and
  `booking-listing` on each property folder. Both read saved pages only.

## Finishing

Offer to save `regional-notes.md` for reuse on a later trip to the same area.
The notes are rechecked before reuse, never trusted, and nothing regional is
stored in this skill.
