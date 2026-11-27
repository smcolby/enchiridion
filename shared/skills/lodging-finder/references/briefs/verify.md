# Verification brief

You are checking the claims that decide whether a place stays on the list.
Your listings and criteria come with this brief. Each verdict is a record
written with `add verdict`.

## Read first

- `references/evidence.md`, especially "Judged criteria" and "Traps".
- `regional-notes.md` for the local traps that apply to your criteria.
- The criteria in `trip.yaml` and their levels. A verdict names a level that the
  spec lists, or `unknown`.

## Rules

- Browse read-only, with the same form rule as discovery: never submit a
  booking, hold, inquiry, contact, or login form, and never enter personal
  details.
- A listing's own description is a claim. Treat words such as "beachfront" or
  "quiet street" as something to confirm.
- Every verdict other than `unknown` needs at least one quote with its source,
  and at least one independent source: a review, a map or satellite view, a
  municipal record, the manager's own page, a photo caption from another site.
- Say `unknown` when no independent source exists. Do not round up.
- Quote exactly. A paraphrase is not evidence.
- If a complex has several buildings or units that differ, write a unit verdict
  or use `by_building`, and say which building each quote describes.
- One agent opens the browser pass at a time. Queue sites that need it for the
  agent that runs it.

## Work

1. For each listing and criterion, gather evidence from at least two kinds of
   source. Prefer dated evidence, and record its date in the quote's source.
2. Look for the traps the regional notes list for this region and criterion.
3. Write one verdict per listing and criterion (or per complex, when it holds
   for the whole complex):

```
{"slug": "alpha-house", "criterion": "beach", "level": "direct",
 "evidence": [
   {"quote": "...", "source": "https://...", "independent": true},
   {"quote": "...", "source": "listing description", "independent": false}],
 "verified_at": "2027-01-12T09:30:00+01:00", "verifier": "agent-name"}
```

4. When evidence shows a place breaks a rule, say so in the verdict's level;
   the engine rules it out and records the criterion and evidence.

## Finish

Run `check-records`. End with a table of listing, criterion, level, and the one
independent source behind it, plus the verdicts you left `unknown` and why.
