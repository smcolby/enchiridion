# Report design

The report is one self-contained `site/index.html`. The engine writes it with
`lodging.py build <folder>` from the spec, the records, and the measurements,
and `lodging.py check-site <folder>` tests it. Per-trip wording lives in
`copy.yaml` (see `scripts/templates/copy.example.yaml`); everything else is
generated, so a spec change followed by a rebuild re-scores every card.

## Decisions and their reasons

| Decision | Reason |
|---|---|
| Clicking anywhere on a card opens the listing, linked to the cheapest channel | The decision after reading a card is to book, and a separate button per channel splits the traveler's attention |
| A fixed grid of stoplight tags, the same order and size on every card, up to eight | Cards compare by scanning one position down the page, so a tag never moves |
| The second line of a tag starts with the time or number | The first thing the eye wants from "Ride to Dam" is the minutes |
| Card details hold factors that did not make the tags, plus transit stops and lines, floor and lift, and registration number | The tags stay a fixed size while nothing is hidden from the card |
| Price is colored by band with a label above, and a second line shows the real price with the deductions | Both numbers matter when meals or passes are included, and only the deducted one is compared to the budget |
| An accent pill marks a stay longer than the trip | A month booking changes what the price buys |
| Prices show the report currency; the original currency is in the price details | The traveler compares in one currency and can still check the quote |
| Pink boxes hold notes and cyan boxes hold questions for the manager | Neither is a good or bad judgment, so neither takes a stoplight color |
| Each party group has its own color in the header and the room plans | Room plans read at a glance as long as the colors match the header |
| An optional photo strip on each card | Taste, such as "cozy", is judged from photos, not scored |
| Filters and sorts come from the spec | A report for a car-free city trip should not offer a drive-time filter |
| Top picks follow the score, flag price ranges, and the "see the full card" link clears filters and scrolls past the sticky bar | The link must always land on the card |
| A color legend, the ruled-out table, a weather table when weather is on, and a methods section | The traveler can check what was skipped and how |
| No reading-width limit, no statistics strip, no duplicate channel buttons | Cards use the whole width; counts add nothing to a decision |
| "Also listed on" appears only for a different site | A second link to the same host is noise |
| Dark mode, no sideways scrolling on phones, a declared character set | The report is opened on phones, late, in bed |
| System fonts and no remote resources | The file works offline and renders the same everywhere |

## Attribution

The footer carries "© OpenStreetMap contributors" linked to the OpenStreetMap
copyright page, the Open-Meteo credit under CC BY 4.0 when weather or
elevation was read, and the Copernicus elevation credit when elevation was read.

## Checks

`check-site` runs static checks (document structure, one tag order, no remote
resources, size under 16 MB) and, when Playwright and Chrome are available, a
layout pass at a phone width (390 px) and a desktop width (1280 px) that fails
on script errors, sideways scrolling, tag boxes of unequal height, and text that
an element clips. Without Playwright it runs the static checks and says layout
was not tested.

A clipped tag usually means a criterion label or a level name is too long for a
tag. Shorten the label in the spec; the full text stays in the card details.
