# Discovery brief

You are finding candidate lodging for one trip. Your scope (a region, a source,
or a list of sites) comes with this brief. Write what you find as records
through the engine, never by hand.

## Read first

- `trip.yaml`: dates, party, budget, and criteria. The criteria ids are what
  your rejections and searches point back to.
- `regional-notes.md`: local rules, bed-type names, arrival-day customs, and
  traps. Take local knowledge from here.
- `references/evidence.md`: record fields and evidence rules.

## Rules

- Browse read-only. Never submit a booking, hold, inquiry, contact, or login
  form, and never enter personal details. You may enter the trip dates and guest
  counts in a listing's availability box and press search or check
  availability, to see a dated price.
- Never guess a price, a bed layout, or availability. Leave the field out and
  say why in `notes`.
- Do not spend more than about 15 minutes on one blocked site. Report the
  blocker and move on. On a rate limit or a challenge, stop on that site.
- Load one page at a time, with a few seconds between loads on one site.
- Check the minimum stay and the arrival and departure days against the trip
  dates, and record them as `min_stay_nights`, `arrival_days`, `departure_days`.

## How to search

1. Search each site for the exact trip dates and party. Many sites accept dates
   in the URL; try that before clicking through a date picker.
2. For Airbnb use `airbnb-search`. Pass any filters with `--filter` and name
   the criteria they stand for with `--criterion`, so the search record can say
   what to rerun when the spec changes.
3. For pages that need JavaScript use `render`. For sites that block plain
   requests use `browse` (only one agent runs the browser pass, so queue
   those URLs for it rather than starting a second browser).
4. Read the agencies and booking engines the regional notes name, not only the
   big platforms.
5. Where your harness has no web search, start from the URLs you were given.

## What to record

For every place that could fit, write a listing record with `add listing`:

- Identity: `slug`, `name`, `url`, `source`, `fetched_at`, `currency`, and the
  platform id in `platform_ids` when the site shows one.
- Place: `area`, `region`, `address`, `complex` and `unit` for resorts and
  hotels, and `location` when the page gives coordinates (mark platform pins as
  `area` precision).
- Beds: each bedroom with its beds exactly as listed, each with a quote.
  Include a cot policy with its quote.
- Dates and price: `availability` with the method you used, and a `quote` with
  the amounts the page showed. Never write an estimated number.
- Meals and passes the rate includes, and the room type for hotels and B&Bs.

For every place you looked at and rejected, write a screened entry with
`add screened`: the criterion id it failed, the reason, and the evidence.

Keep the page you based a record on: `airbnb-listing` and `render` keep their
snapshots under `raw/`.

## Finish

Run `check-records` and fix what it reports. End with counts (reviewed, kept,
rejected), the kept slugs with one line each, and any blockers. The records are
the deliverable, not your reply.
