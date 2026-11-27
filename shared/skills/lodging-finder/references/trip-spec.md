# Trip spec reference

`trip.yaml` is the only trip input the engine reads. Regional notes are never
read by the engine. A value the engine needs from a note (a tax rule, a pass
price, a bed-type name) is copied into the spec with a `source` that points
back at the note.

Check a spec with `python <skill-dir>/scripts/lodging.py check-spec <folder>`.
The command lists every problem it finds, each with a dotted path, so one pass
fixes them all. Unknown keys are errors.

YAML 1.1 reads a bare `off` as false. The loader accepts both `weather: off`
and `weather: false`.

## Dates and arrival

| Key | Meaning |
|---|---|
| `trip.name` | Name used in the report title |
| `trip.arrival`, `trip.departure` | ISO dates. The departure date is the last day, so nights are the difference |
| `trip.check_arrival_day` | Check each listing's arrival-day rule against the arrival weekday. Default true |
| `trip.month_booking_ok` | Accept a month booking when the minimum stay exceeds the trip. Default false |
| `trip.country` | Two-letter country code that limits geocoding. Leave out for no limit |

## Party

Each group is one sleeping unit, such as a couple with a baby.

| Key | Meaning |
|---|---|
| `groups[].id`, `label` | Lowercase id and display name |
| `groups[].adults`, `children`, `infants` | Adults, a list of children's ages, and an infant count |
| `groups[].sleeping.beds` | How many people each required bed must take, so a couple is `[2]` |
| `groups[].sleeping.cot` | A crib or cot is needed. It takes one child, so it adds one sleeping place to `beds` |
| `groups[].sleeping.note` | Free text the bed planner shows, such as "children may use bunks" |
| `mobility` | Any of `stairs`, `steps`, `distance`. A non-empty list shows and checks floor and lift |
| `count_infants` | Count infants toward occupancy. Default false |
| `deduction_people` | `adults` (default) or `all`, who counts for meal and pass deductions |
| `bed_equivalents` | Local bed-type names with `sleeps` and a `source` note |

## Travel

| Key | Meaning |
|---|---|
| `modes` | Any of `foot`, `bike`, `car`, `transit` |
| `transit_use` | `main` or `occasional`. Required with the transit mode, rejected without it |
| `drive_up_required` | Listings must be reachable by car |
| `walk_kmh`, `bike_kmh` | Paces for routing. Defaults 4.8 and 15 |
| `minutes` | Default minutes per mode (`foot`, `bike`, `car`), only for modes in use |

Defaults follow the modes. Without `car`, no drive limits exist and the walking
and cycling limits stand in. The default minutes are 15 on foot, 15 by bike and
30 by car. Restaurants and groceries default to 10 on foot, 10 by bike, and 5
and 15 by car.

Transit weight follows the interview answer:

| Answer | Setting | Weight |
|---|---|---|
| Main way around | `transit_use: main` | 3, on par with food |
| Now and then | `transit_use: occasional` | 1 |
| No | leave `transit` out of `modes` | off, not mapped and not shown |

## Budget

| Key | Meaning |
|---|---|
| `currency` | Report currency, a three-letter code |
| `limit` | `amount` and `unit` (`per_stay`, `per_night`, `per_person_night`, `per_couple_night`), converted to a stay total |
| `green_cutoff` | Top of the green band. Default five sixths of the limit |
| `taxes` | Tax and fee rules, below |
| `deductions` | Meal rates `breakfast`, `lunch`, `dinner` per person per day, and `passes` as `purchase_price` or `none` |
| `passes` | Guest cards with `price`, `per` (`person`, `person_day`, `stay`) and `source` |
| `exchange_rates` | Rates into the report currency with the date. The engine reads rates only from here |

Yellow, orange and red split the span from the green cutoff to the limit into
thirds. Quotes in another currency convert at the European Central Bank
reference rate for the quote date, recorded under `exchange_rates`.

A tax rule has an `id`, a `kind`, an `amount` and a `source`.

| `kind` | Charged as | Extra keys |
|---|---|---|
| `percent` | `amount` percent of a base | `base`: `rent` or `rent_cleaning` |
| `per_person_night` | `amount` per guest per night | `exempt_under_age` |
| `per_stay` | `amount` once | none |

Set `included_in_headline: true` for a tax that booking sites already include
in the headline price. Set `placeholder: true` for a rate that has not been
confirmed; `check-spec` lists placeholders so they are replaced before the
report.

## Built-in factors

`price`, `availability`, `beds`, `type`, `restaurants`, `groceries`, `transit`
and `weather` each take `on`, `off`, or `{enabled, weight}`. Default weights:
price 5, restaurants 3, groceries 3, weather 2, beds 2, availability 2, type 1.
Transit takes its weight from `transit_use`. A switched-off factor drops out of
scoring, tags and the report.

## Features and areas

A feature is a thing a distance is measured to or away from. Give OpenStreetMap
`key=value` tags in `osm`, or a named landmark as `point: [lat, lon]`, and
optional `minutes` per mode. Restaurants and groceries always exist and accept
overrides under their own ids.

A feature whose tags include `route=` (hiking and cycling routes) takes a
`grade` of `easy` (the default), `moderate` or `any`. Counts use each route's
start point and keep routes with no `sac_scale` tag, so they are approximate.

Checks that depend on exact position return unknown unless the listing's
location has house or building precision: an edge distance, a distance-away
check with a radius under 100 m, and an area check close to the boundary. Wider
checks accept street precision, and area-level precision never decides.

An area is for inside-or-outside rules. It needs a `source` and either an
OpenStreetMap `relation` id or an explicit `polygon` of `[lat, lon]` points.

## Criteria

Each criterion has an `id` (what rejection reasons and search records point
to), a `kind`, a `label`, and kind-specific `rule`, plus optional `weight`
(default 3), `required`, `levels`, `scoring`, and one condition.

| `kind` | `rule` keys | Notes |
|---|---|---|
| `check` | `check`: `availability`, `party_fit`, `drive_up` | A built-in gate; always required |
| `distance_to` | `feature`, `mode`, `max_minutes`, `measure` (`nearest`, `count` or `edge`), `within_minutes` | Needs `scoring` or `max_minutes`. A count measure needs `within_minutes`. An edge measure is the time to the nearest edge of a mapped line or area, such as a beach, and also counts the roads crossed on the way |
| `distance_away` | `checks`: list of `{feature, radius_m, max_count}` | Every check must hold. Fronting a road is a small radius |
| `area` | `area`, `inside` | Inside or outside a mapped boundary |
| `graded` | `field` (optional) | At least two `levels` |
| `judged` | `claim` | Needs evidence; `levels` optional |
| `display` | `field` (optional) | Shown, never scored; `levels` optional |
| `deduction` | `meal`: `breakfast`, `lunch`, `dinner`, `pass` | Value deducted from the price |
| `off` | none | Kept in the file, ignored |

**Levels** are `{label, class, points, reject}`. `class` is `good`, `okay`,
`poor` or `bad` and follows how much the level hurts, not its rank. Keep `bad`
for a level the traveler would regret. `reject: true` rules the listing out.
Unknown is always available and is never listed.

**Scoring** on `distance_to` is `steps` or `linear`. Steps carry
`{limit, class, points}`. For a nearest measure the value must be at most the
limit and limits ascend. For a count it must be at least the limit and limits
descend. `linear: {best, worst}` scores full points at `best` and none at
`worst`, with a straight line between.

**Conditions** are `when` or `unless`, each `{criterion, levels}`. A condition
waives or applies a criterion's rejections depending on another criterion's
level. "A pool is required unless the place is directly on the sand" is the
pool criterion with `unless: {criterion: beach, levels: [direct]}`.

## Display, sources, output

| Key | Meaning |
|---|---|
| `display.tags` | Up to eight ids chosen at read-back. When absent, the eight highest-weighted qualifying factors are proposed |
| `display.photo_strip` | Photos per card, default 0 |
| `display.show` | Extra fields: `elevation`, `floor_lift`, `registration_number` |
| `sources.include`, `sources.avoid` | Sites to use or skip |
| `output.language`, `output.audience` | Report language and who reads it |

A factor qualifies for a tag when it has levels: the enabled built-in factors
except price, graded criteria, distance and area criteria, and judged or display
criteria that list levels. Elevation qualifies only if given levels as a display
criterion.

## Worked examples

All three examples load as written. They are the fixtures for the spec tests.

### Hawaii

A beach week for four families. The tax rate and the beach and pool levels come
from the original search; the tax rate is marked as a placeholder until a note
confirms it.

<!-- example: hawaii -->
```yaml
trip:
  name: Hawaii beach week
  arrival: 2027-03-27
  departure: 2027-04-04
  month_booking_ok: true
party:
  groups:
    - id: family_1
      label: Family 1
      adults: 2
      sleeping: {beds: [2]}
    - id: family_2
      label: Family 2
      adults: 2
      infants: 1
      sleeping: {beds: [2]}
    - id: family_3
      label: Family 3
      adults: 2
      children: [3, 4]
      sleeping:
        beds: [2, 2]
        note: Children may share a bed, use twins, or use bunks
    - id: family_4
      label: Family 4
      adults: 1
      children: [4, 5]
      sleeping:
        beds: [1, 2]
        note: All three may share one bed, or use the twin or bunk split
travel:
  modes: [foot, car]
budget:
  currency: USD
  limit: {amount: 30000, unit: per_stay}
  green_cutoff: 20000
  taxes:
    - id: lodging_tax
      kind: percent
      base: rent_cleaning
      amount: 18.7
      placeholder: true
      source: regional-notes.md#lodging-taxes
features:
  - {id: sand, label: Sandy beach, osm: ["natural=beach"]}
criteria:
  - id: beach
    kind: judged
    label: Beach access
    rule: {claim: The door opens onto sand with no road or public path between}
    weight: 5
    levels:
      - {label: direct, class: good, points: 10}
      - {label: beachfront_complex, class: okay, points: 8}
      - {label: unclear, class: poor, points: 3}
      - {label: oceanfront_no_sand, class: bad, points: 0, reject: true}
      - {label: near, class: bad, points: 0, reject: true}
  - id: pool
    kind: graded
    label: Pool
    unless: {criterion: beach, levels: [direct]}
    weight: 4
    levels:
      - {label: private, class: good, points: 10}
      - {label: shared_onsite, class: good, points: 8}
      - {label: offsite_club, class: poor, points: 2, reject: true}
      - {label: none, class: bad, points: 0, reject: true}
  - id: walk_to_sand
    kind: distance_to
    label: Walk to sand
    rule: {feature: sand, mode: foot}
    scoring: {linear: {best: 1, worst: 10}}
    weight: 2
  - id: crib
    kind: graded
    label: Crib or pack-and-play
    weight: 1
    levels:
      - {label: listed, class: good, points: 2}
      - {label: on_request, class: okay, points: 1}
      - {label: none, class: poor, points: 0}
display:
  tags: [type, beach, beds, pool, restaurants, groceries, weather, availability]
```

### Hohe Tauern

A mountain trip by car with an infant. Weather is off because every place
faces the same conditions. The tax rate is a placeholder.

<!-- example: hohe_tauern -->
```yaml
trip:
  name: Hohe Tauern, August 2027
  arrival: 2027-08-16
  departure: 2027-08-22
party:
  groups:
    - id: couple_a
      label: Couple A with baby
      adults: 2
      infants: 1
      sleeping: {beds: [2], cot: true}
    - id: couple_b
      label: Couple B
      adults: 2
      sleeping: {beds: [2]}
  bed_equivalents:
    - {name: Ehebett, sleeps: 2, source: regional-notes.md#bed-types}
travel:
  modes: [foot, car]
  drive_up_required: true
  minutes: {foot: 20, car: 30}
budget:
  currency: EUR
  limit: {amount: 450, unit: per_couple_night}
  green_cutoff: 4500
  taxes:
    - id: tourist_tax
      kind: per_person_night
      amount: 2.5
      exempt_under_age: 15
      placeholder: true
      source: regional-notes.md#tourist-tax
  deductions: {breakfast: 15, lunch: 20, dinner: 35, passes: purchase_price}
factors:
  weather: off
features:
  - {id: trailheads, label: Trailheads, osm: ["highway=trailhead"]}
  - {id: easy_hikes, label: Hiking routes, osm: ["route=hiking"]}
criteria:
  - id: trails_from_door
    kind: distance_to
    label: Trails from the door
    rule: {feature: trailheads, mode: foot, measure: count, within_minutes: 10}
    scoring:
      steps:
        - {limit: 3, class: good, points: 10}
        - {limit: 1, class: okay, points: 6}
        - {limit: 0, class: poor, points: 0}
    weight: 5
  - id: hikes_within_drive
    kind: distance_to
    label: Easy hikes within 30 minutes
    rule: {feature: easy_hikes, mode: car, measure: count, within_minutes: 30}
    scoring:
      steps:
        - {limit: 5, class: good, points: 10}
        - {limit: 2, class: okay, points: 6}
        - {limit: 0, class: poor, points: 0}
    weight: 4
display:
  photo_strip: 6
  show: [elevation]
```

### Amsterdam

A car-free city trip with a toddler. The boundary polygon and the tax rate are
placeholders that regional research replaces with a mapped relation and a
sourced rate.

<!-- example: amsterdam -->
```yaml
trip:
  name: Amsterdam, May 2027
  arrival: 2027-05-15
  departure: 2027-05-22
party:
  groups:
    - id: family
      label: Family of three
      adults: 2
      children: [2]
      sleeping: {beds: [2], cot: true}
travel:
  modes: [foot, bike, transit]
  transit_use: occasional
  bike_kmh: 13
  minutes: {foot: 10, bike: 20}
budget:
  currency: EUR
  limit: {amount: 300, unit: per_night}
  taxes:
    - id: tourist_tax
      kind: percent
      base: rent
      amount: 12.5
      placeholder: true
      source: regional-notes.md#tourist-tax
  deductions: {breakfast: 15}
factors:
  weather: off
features:
  - {id: dam_square, label: Dam Square, point: [52.3731, 4.8926]}
  - {id: bakeries_cafes, label: Bakeries and cafes, osm: ["shop=bakery", "amenity=cafe"]}
  - {id: parks, label: Parks, osm: ["leisure=park"]}
  - {id: nightclubs, label: Nightclubs, osm: ["amenity=nightclub"]}
  - {id: bars, label: Bars, osm: ["amenity=bar", "amenity=pub"]}
  - {id: tram_lines, label: Tram lines, osm: ["railway=tram"]}
  - {id: main_roads, label: Main roads, osm: ["highway=primary", "highway=secondary"]}
areas:
  - id: singelgracht
    label: Inside the Singelgracht
    polygon: [[52.3865, 4.8800], [52.3865, 4.9100], [52.3600, 4.9165], [52.3555, 4.8800]]
    source: Illustrative placeholder, replace with the mapped boundary
criteria:
  - id: outside_singelgracht
    kind: area
    label: Outside the Singelgracht
    rule: {area: singelgracht, inside: false}
    required: true
  - id: ride_to_dam
    kind: distance_to
    label: Ride to Dam Square
    rule: {feature: dam_square, mode: bike, max_minutes: 20}
    scoring:
      steps:
        - {limit: 15, class: good, points: 10}
        - {limit: 20, class: okay, points: 6}
    required: true
    weight: 4
  - id: quiet
    kind: distance_away
    label: Quiet nights
    rule:
      checks:
        - {feature: nightclubs, radius_m: 300, max_count: 0}
        - {feature: bars, radius_m: 150, max_count: 3}
        - {feature: tram_lines, radius_m: 20, max_count: 0}
        - {feature: main_roads, radius_m: 20, max_count: 0}
    weight: 4
  - id: cafes_bakeries
    kind: distance_to
    label: Cafes and bakeries
    rule: {feature: bakeries_cafes, mode: foot}
    scoring:
      steps:
        - {limit: 5, class: good, points: 10}
        - {limit: 10, class: okay, points: 6}
    weight: 2
  - id: park
    kind: distance_to
    label: Park of at least a hectare
    rule: {feature: parks, mode: foot}
    scoring:
      steps:
        - {limit: 5, class: good, points: 10}
        - {limit: 10, class: okay, points: 6}
    weight: 2
  - id: bike_parking
    kind: graded
    label: Bike parking for two bikes
    weight: 2
    levels:
      - {label: indoor_or_private, class: good, points: 10}
      - {label: shared_locked, class: okay, points: 6}
      - {label: street_only, class: poor, points: 2}
  - id: cot
    kind: graded
    label: Cot listed or on request
    weight: 1
    levels:
      - {label: available, class: good, points: 2}
      - {label: unavailable, class: bad, points: 0, reject: true}
  - id: view
    kind: judged
    label: View of a canal, park or water
    rule: {claim: "A photo or the listing text shows a canal, park or water view"}
    weight: 1
    levels:
      - {label: view, class: good, points: 3}
      - {label: none, class: okay, points: 0}
  - id: playground
    kind: display
    label: Nearest playground
    rule: {field: nearest_playground}
  - id: breakfast
    kind: deduction
    label: Included breakfast
    rule: {meal: breakfast}
display:
  tags:
    - type
    - ride_to_dam
    - quiet
    - cafes_bakeries
    - restaurants
    - groceries
    - park
    - bike_parking
  show: [floor_lift, registration_number]
sources:
  avoid: []
```
