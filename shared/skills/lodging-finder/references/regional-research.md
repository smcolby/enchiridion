# Regional research

Regional research runs right after the interview and before discovery. It can
run as a subagent using `briefs/regional.md`. Its findings can raise new
questions, which go back into the interview.

## Checklist

Work through every item. Record "not found" with the places checked when a
search comes up empty.

1. Short-term rental rules, minimum stays, and any registration or license
   number listings must show.
2. Lodging taxes and fees: how each is charged (percentage, per person per
   night, per stay), what it applies to (rent alone or rent plus cleaning),
   age exemptions, and whether booking sites include it in the headline price.
3. Arrival-day customs, for example Saturday-only changeover.
4. Public holidays and big events during the stay.
5. Local bed-type names and how they map to the bed planner.
6. Guest cards and passes, with purchase prices for deductions.
7. Platform quirks such as mirror sites and feed aggregators.
8. The main local agencies and booking engines.
9. Local traps for each of the user's key criteria and for the party's needs,
   for example steep stairs with a toddler.

## Recording findings

Findings go in the trip's `regional-notes.md`. Give each finding its own
heading, a source URL, and the date it was read.

```
## Tourist tax

Charged per person per night, children under 15 exempt. Applies to rent alone.

Source: https://example.org/tax-page (read 2027-01-12)
```

The heading is the anchor the spec's `source` fields point at, for example
`regional-notes.md#tourist-tax`.

## Feeding the spec

The engine reads only `trip.yaml`. At read-back, copy each value the engine
uses into the spec with a `source` back to its note:

| Finding | Spec field |
|---|---|
| Tax and fee rules | `budget.taxes[]` |
| Pass purchase prices | `budget.passes[]` |
| Bed-type equivalents | `party.bed_equivalents[]` |
| District boundaries | `areas[]` |
| Booking-site quirks | the briefs, as traps |

Mark any figure that could not be confirmed with `placeholder: true`. The
`check-spec` command lists placeholders so they are settled before the report.

## Reuse

When an earlier trip covered the same area, offer its notes as a starting
point. Recheck each finding and update its date rather than trusting it.

Nothing regional is stored in the skill itself. At the end of a trip, offer to
save the notes for reuse.
