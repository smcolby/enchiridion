# Evidence and record rules

Everything an agent learns about a listing goes into a record. The engine reads
records, never prose, so a fact that is not in a record does not exist for the
report. Check records with `python <skill-dir>/scripts/lodging.py check-records <folder>`;
it lists every problem with the file and the field.

## Record kinds

| Kind | Folder | One file per | Written by |
|---|---|---|---|
| Listing | `records/` | listing on one channel, named `<slug>.json` | discovery agents |
| Patch | `patches/` | listing, a JSON list named `<slug>.json` | `lodging.py patch` only |
| Verdict | `verifications/` | verification of a judged or graded criterion | verification agents |
| Measurement | `measurements/` | listing, from the measuring commands | the engine |
| Screened | `screened/` | JSON lines per site, one rejected listing per line | discovery agents |
| Search | `searches/` | search run | discovery agents |

Never edit a record to correct it. Use `lodging.py patch <folder> <slug> --set
field=value --reason "..."`. A patch that would break the record is refused,
and the original record stays untouched so the correction stays visible.

## Listing fields

Required: `slug` (lowercase letters, digits, hyphens), `name`, `url`, `source`
(`airbnb`, `vrbo`, `booking`, `agency`, `hotel`, `direct`, `other`). Give
`fetched_at` and `currency` for every listing. Timestamps carry a time zone
offset, such as `2027-01-12T09:30:00+01:00`.

| Group | Fields |
|---|---|
| Identity | `other_urls`, `platform_ids` (site to property id), `agent_id` |
| Place | `area`, `region`, `address`, `complex`, `unit`, `location` (`lat`, `lng`, `precision`, `source`), `weather_station` (same shape, to read weather from a nearby station instead of the listing's own point) |
| Type | `property_type`, `room_type` (hotels and B&Bs), `max_occupancy` |
| Sleeping | `bedrooms` and `extra_sleeping` (each `room`, `beds`, `quote`, optional `building`), `cot` (`status`, `quote`) |
| Meals and passes | `breakfast_included`, `meals_included`, `passes_included` |
| Building | `floor`, `lift`, `registration_number` |
| Graded fields | `graded`: criterion id to `{level, quote}` |
| Dates | `availability` (`status`, `method`, `evidence`, `checked_at`), `min_stay_nights`, `max_stay_nights`, `arrival_days`, `departure_days` |
| Prices | `quotes`, a list of quotes (below) |
| Other | `photos`, `notes`, `raw_paths` |

Use `complex` for a resort or building that holds several units, and `unit` for
the unit within it. Complex and unit verdicts then apply to every listing that
names them.

A **quote** has `kind` (`booking_quote`, `rate_table`, `price_range`,
`inquiry_only`), `currency`, `quoted_at`, and the amounts the page showed:
`rent`, `cleaning`, `other_fees`, `taxes`, `total`. Set `taxes_in_total` to
true when the total includes taxes. A `price_range` gives `rent` as the low end
and `rent_high`. Never write an estimated number into a quote; leave the field
out and the engine applies the spec's tax rules.

## Quotes for graded fields

Every graded field carries a quote from the page it came from: each bedroom's
beds, the cot policy, floor and lift, and every entry under `graded`. The quote
is a short exact excerpt, not a paraphrase. A level of `unknown` needs no quote
and is always allowed. Write `unknown` rather than a guess.

## Judged criteria

A judged criterion ("is this really on the sand?", "is this street quiet?")
becomes a verdict in `verifications/`. A verdict names the criterion, the
level, and its evidence. Unless the level is `unknown`:

- Give at least one quote, each with the source URL or document it came from.
- At least one item must be independent: a source other than the listing's own
  description, such as a review, a map or satellite view, a municipal record,
  or the property manager's page.

A listing's own claim ("beachfront", "quiet street") is never enough. Record
the claim as a quote with `independent: false` and look for a second source.
Say `unknown` when none exists.

Complex-level verdicts may carry `by_building` levels when buildings differ.
A unit verdict overrides its complex.

## Availability evidence

Record what you saw, never what you inferred.

| `method` | Meaning | Counts as confirmed |
|---|---|---|
| `booking_quote` | The site produced a price for exactly the trip dates | yes |
| `calendar` | The calendar shows every night open | yes |
| `date_filtered_search` | The site's search returned it for the exact dates | yes |
| `rate_table_only` | Only a rate table was found | no |
| `inquiry_only` | The manager must be asked | no |

Check the minimum stay and the arrival and departure days, and record them in
`min_stay_nights`, `arrival_days` and `departure_days`. A dated booking quote
settles minimum stay.

## Screened listings

Every rejection records the listing, the criterion id it failed, a reason, and
the evidence. A rejection without a criterion id cannot be re-queued when the
spec changes.

## Searches

A search record lists the site, the URL, the filters used, and the criterion ids
those filters stand for. When the spec changes, the searches whose criteria
changed are the ones to rerun.

## Traps

- A site's self-reported amenity is a claim, not evidence.
- "Steps to" and "close to" do not name what lies between.
- Photos can show a different unit from the one listed.
- A price with no dates is a rate table, not a quote.
- A total in a different currency needs its own `currency`, never a converted
  number.
- Listings repackaged by mirror sites keep the original platform id in
  `platform_ids`, so the duplicate check can merge them.
