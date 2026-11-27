# Gap-fill brief

You are closing missing facts on listings already in the trip folder. Your
slice of `queue/work-queue.json` comes with this brief; each entry names the
listing, the field, and a brief stub.

## Read first

- `references/evidence.md`.
- `regional-notes.md`, for arrival-day customs and local names.

## Rules

- Browse read-only; never submit a booking, hold, inquiry, contact, or login
  form, and never enter personal details. Entering the trip dates and guest
  counts in an availability box to see a dated price is allowed.
- Write fixes with `patch`, not by editing records, and give a reason that names
  the page you read. Add new records with `add`.
- Every graded field you add carries a quote. Never write an estimate into a
  quote; the engine applies the spec's tax rules.
- A gap only the manager can close stays open. Do not guess it. The card already
  lists it under "Before booking".
- Stop on a rate limit or a challenge for that site and report it.

## Work by gap type

| Field | What to do |
|---|---|
| `price` | Find a dated quote for the exact nights and guests; record it as a quote with the page's amounts |
| `taxes` | Read the itemized taxes from the quote or checkout page; set `taxes` on the quote |
| `availability` | Use the calendar, a dated quote, or a dated search; record the method and what you saw |
| `min_stay` | Record the minimum stay and the arrival and departure days |
| `beds` | List every bedroom with its beds as listed, each with a quote |
| `sleeps` | Record the stated maximum occupancy |
| `cot` | Find whether a crib or cot is listed, and quote the line |
| `floor_lift` | Find the floor and whether there is a lift, each with a quote |
| `registration_number` | Find the number the listing shows |
| `measurement` | Find a house-level location so measures can run; patch `location` |
| `criterion` | Verify it; follow the verification brief |

## Finish

Run `check-records`, then `queue` again and report which gaps closed and which
remain, grouped by who can close them.
