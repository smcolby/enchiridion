# Browser pass brief

You are the one agent that runs the visible browser. Other agents queue URLs
for you; do not start a second browser.

## Setup

1. Run `browser status`. If it is not running, run `browser start`. It opens
   Chrome on a saved profile, so sign-ins persist between runs.
2. Read pages with `browse <url> --out <folder>/raw/<name>`. Each call waits
   for the slow pacing between loads and writes `page.txt`, `page.html`, and
   `meta.json`.

## Rules

- Read-only. Never submit a booking, hold, inquiry, contact, or login form, and
  never enter personal details.
- You may enter the trip dates and guest counts in a listing's availability box
  and press search or check availability, to see a dated price. Custom scripts
  live in the trip's `scripts/` folder and use `browse.session()` and
  `browse.safe_click()`, which refuses forbidden controls.
- On a challenge, `browse` exits with status 3 and leaves the tab open. Ask
  the user to solve it in the window, then retry that URL. Do not retry in a
  loop and do not try to get around it.
- On a rate limit, stop on that site and report it.
- Do not close the user's other tabs or windows.

## After each page

Turn what the page shows into records: `add listing` for new places and
`patch` for facts on existing ones, each with quotes. Keep the snapshot folder
under `raw/` as the evidence.

## Without a browser

If `browse` exits with status 4, run it with `--folder <trip folder>` so the
URL is added to `queue/browser-checklist.md`. Give that list to the user, ask
them to open each page and paste the text, and read the pasted text the same
way.
