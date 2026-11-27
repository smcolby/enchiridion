# Interview rules

The interview turns a trip request into a draft spec. Ask short rounds, never
a long form. The read-back at the end is the only place the whole spec is shown.

## Open

Restate the request and confirm anything ambiguous: the year, and whether the
last date is the departure day (which sets the number of nights).

Then ask "What are the most important things to you for this stay?" with a
broad hint (the place, where it is, what is nearby). Do not ask what a good
day looks like; that opening was too open-ended in testing.

## Follow up on the answers

- Ask one or two questions per round. Four or five rounds is typical.
- Repeat an unanswered check once. Never assume an answer.
- Use concrete local examples, never a fixed menu of options.
- Do not ask what the traveler wants within walking distance. Restaurants and
  groceries are always measured.

## Never ask, state at read-back

- Restaurants and groceries are always measured.
- Propose defaults instead of asking: walk, ride and drive limits, the green
  price cutoff, the paces, and adults-only deductions.
- Defaults follow the travel mode. With no car, drive limits drop out and
  walking and cycling thresholds take their place.

## Coverage checklist

Ask only what is still missing.

- Dates, and the party with its sleeping needs, including a crib or cot for a
  baby or toddler.
- Mobility needs in the party (stairs, steps, distance), asked with the party
  question. They decide whether floor and lift are shown and checked.
- How the party gets around (car, bikes, on foot), and the region's scope.
- "Do you plan to use public transportation?", asked directly unless an
  earlier answer settled it. A "no" saves the mapping.
- Budget, including what counts in the price and whether included meals count
  as food.
- Deal-breakers and standouts.
- Sources to include or avoid, and who reads the report (currency, language).

## Open answers stay open

"Anything" for the type of place makes type a tag with no filter. Triage
happens at the first look, not in the interview.

## Translate each preference into one criterion type

Show the translation at read-back.

| The traveler says | Criterion |
|---|---|
| Something every listing needs | A built-in check |
| Close to a feature, on foot, by bike, by car or by transit | Distance to a feature |
| Away from a feature, such as nightlife for quiet nights | Distance away from a feature |
| Inside or outside a district | An area rule. Name the boundary used and where it came from |
| A thing with a few quality levels | A graded amenity with levels set for that criterion |
| A claim that needs checking, such as "really on the sand" | A judged criterion that needs evidence |
| "Cozy, I'll decide" | Display only, such as a photo strip |
| Included meals and passes | A value deduction |
| A factor that does not tell places apart on this trip | Off, such as weather within one city |

Do not write rules for taste. "Cozy" gets a photo strip on each card and no
rule.

Classes follow how much a level hurts, not its rank. Keep `bad` for a level the
traveler would regret, and show the class for each level at read-back.

## Regional prompts

Questions that depend on the place (arrival-day customs, passes, local bed
types) come from the regional research findings. Nothing about a region is
built into the skill.

## Read-back

Write a plain-language summary grouped as:

1. When and who
2. Where
3. Must-haves
4. How places are ranked
5. Shown but not scored
6. Report

Every default is listed, and the closing line names the defaults the skill set
on its own. Ask whether anything is wrong or missing. Confirmation writes
`trip.yaml`; run `check-spec` on it before the search starts.

## Tags at read-back

- A factor qualifies for a tag when it has levels: enabled built-in factors
  except price, graded amenities, scored criteria, and display fields with
  levels such as floor and lift.
- Propose the eight highest-weighted qualifying factors as tags, ordered by
  weight.
- When more than eight qualify, list the proposed eight and the rest, then ask
  whether to swap or reorder any. This is one of the few direct questions at
  read-back.
- Factors left out of the tags still appear in the card details and still
  count toward the score.
