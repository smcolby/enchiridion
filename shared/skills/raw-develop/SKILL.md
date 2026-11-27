---
name: raw-develop
description: >
  Develop a shoot of camera RAW files into high-quality JPEGs with darktable:
  measure and group repeat shots, flag likely deletions, pick a provisional
  best per group, heal sensor dust, review the photos visually, write
  darktable sidecars, and render. Use when asked to edit, develop, process,
  cull, or export RAW photos (ARW, NEF, CR3, DNG) from a trip or shoot folder.
---

# RAW develop

The engine does the measuring and rendering. You do the looking: grouping
fixes, picks, delete candidates, looks, and exposure corrections all come from
viewing the sheets it draws. Read `references/workflow.md` for why the edit
stack is built the way it is and for the darktable behaviors the engine works
around.

## Setup

Run the engine with the Python environment that has this repository's package
installed, the same one that runs `python -m enchiridion`:

```
python <skill-dir>/scripts/develop.py doctor
```

`<skill-dir>` is the folder holding this file, reached through your harness's
skills folder. It needs darktable 5.6 or later (`darktable-cli`) and the
`raw-develop` extra (`python -m pip install -e ".[raw-develop]"`).

A shoot is a folder holding `raw/`. The engine writes darktable sidecars next
to the RAW files (`_DSC4176.ARW.xmp`), JPEGs to `jpeg/`, and its decisions to
`develop.yaml` in the shoot folder. Probes, previews, and sheets live in
`~/.cache/raw-develop/`.

JPEG names carry the triage so a file browser shows it without darktable:
`{group}_{letter}_{flags}_{frame}.jpg`. Groups are numbered in capture order,
series members get letters in capture order, the pick adds `best`, and flags
name defects. Examples: `08_A_best_DSC4188.jpg`, `12_DSC4194.jpg`,
`24_C_blink_DSC4216.jpg`. The sidecars keep the same triage as darktable
ratings and tags. When names change, unchanged JPEGs are renamed, not rendered.

## The loop

1. **Analyze.** `python <skill-dir>/scripts/develop.py analyze <shoot>`. It
   measures every RAW (about 1.5 s each), groups repeat shots by capture time
   and thumbnail similarity, flags delete candidates, picks the sharpest frame
   per group, seeds `develop.yaml`, and prints the cull sheet paths. Re-running
   it only adds new photos and keeps reviewed entries.
2. **Review the cull sheets.** Read every page. The pick has a green border and
   delete candidates a red one. Then edit `develop.yaml`:
   - Set `look: people` on groups whose subject is a person, including people
     posed in front of scenery. It mutes chroma so saturated clothing does not
     turn neon, and leaves local contrast off for faces. Leave scenery with
     people only as small figures, animals, and objects on `landscape`.
   - Split or merge groups where the automatic grouping is wrong. Split a series
     into sub-groups when frames differ in a way a person would choose between,
     such as glasses on and off.
   - For every group of people, draw eye crops and check them:
     `develop.py sheet <shoot> --focus <group> --center X Y`, with X and Y the
     eyes' position as fractions of the frame read off the cull sheet (about
     `0.5 0.36` for a centered headshot). Mark blinks and missed focus as
     `delete: true` with a reason and a flag, and move `pick` to the best
     open-eyed, sharp frame.
   - Once the looks are right, run `develop.py sheet <shoot> --motion` and read
     every page. It shows whole frames of people shot slower than 1/125 s, two
     to a page. Check every hand and face, not only the eyes: a moving hand
     smears while the face stays sharp, and no sharpness measure catches that.
     Crop anything doubtful with `sheet <shoot> --focus <stem> --center X Y`, and
     mark a smeared subject `delete: true` with the `motion` flag.
   - Flags are short lowercase tags that land in the JPEG name. Analyze sets
     `blurry` and `blown`. Add `blink`, `motion`, `missed-focus`, `dark`, or
     another plain word for what the crop shows. `dust` is added automatically
     where visible dust remains unhealed.
   - Before clearing a `blurry` flag, crop every part of the subject that
     moves, not only the eyes.
   - For each warning, look before deciding. Analyze already flags slow
     handheld frames among the shoot's softest 10% as `blurry`. A remaining
     slow-shutter warning becomes a delete candidate only if the crop shows blur. A unique moment stays with
     its warning noted. A "check focus" warning marks a lone frame among the
     shoot's least sharp: draw `sheet <shoot> --focus <stem>` on its subject
     and mark it `delete: true` with the `blurry` flag only if the subject
     itself is soft. Smooth subjects and f/16 and smaller score low while sharp.
   - Never mark a frame for deletion only because a sibling is better. Delete
     candidates are photos with a defect, and alternates keep their default rating.
3. **Dust.** When the shoot has frames at f/11 or smaller, run
   `develop.py dust <shoot>`, even without an f/16 warning: dust shows in
   smooth sky from about f/11. It maps spots that sit at the same sensor
   position in frames from at least two scenes at f/11 or smaller, plans a
   heal per frame where the spot shows on smooth sky, and sets `dust_min_f` in
   `develop.yaml`. Read the dust sheets: each red circle is a planned heal on a
   contrast-stretched view. Circles should sit on dark dots, not on clouds or
   the horizon. Spots in clouds, water, and along edges are left alone on
   purpose. If most circles sit on clouds or texture instead, the map is
   unreliable for this shoot: set `dust_min_f: null` so no heals render, and
   tell the user which frames show dust. A large blob in only one frame is an
   object in the scene (an insect or bird near the lens), not dust, and needs
   a manual retouch. Tell the user the dust is on the sensor and needs a sensor
   cleaning, which a lens cleaning does not cover.
4. **Preview.** `develop.py render <shoot> --preview`, then read every review
   sheet. Fix exposure with `ev` on the group or image in 0.3-stop steps, and
   change a group's look if it reads wrong. For frames warned as pushed, crop
   the shaded areas at full size. A blue-teal cast there takes
   `warm_shadows: 0.06` on the group. Where distant terrain looks veiled and
   blue-grey, or a whole frame sits under a flat grey cast on an overcast day,
   set `haze: 0.2` on the group. Leave clear-air frames alone: haze removal
   darkens and saturates every frame it touches by about the same amount, so
   it cannot be applied everywhere. Where bright sky behind people renders flat
   white, add `sky: -2.0` to the group. It darkens only the brightest tones, so
   faces stay as they were (within 0.3 L* in testing), and it brings back cloud
   and horizon detail the sensor recorded without restoring clipped color.
   Re-running renders only the images that changed.
5. **Render.** `develop.py render <shoot>` writes full-resolution JPEGs to
   `jpeg/` under their triage names (about 4 s each).
6. **Report.** Tell the user the group count, the picks, each delete candidate
   with its reason, each warning worth acting on (dust at f/16 and above, slow
   shutters), the number of dust heals, and anything a global edit cannot fix:
   crops, horizon leveling, local adjustments. Point the user at the names in
   `jpeg/`: `best` marks picks and flags mark likely deletions. In darktable,
   delete candidates show as rejected and picks as three stars, with
   `raw-develop|...` tags.

## Guardrails

- Never delete a photo. Delete candidates are a suggestion for the user.
- The engine refuses to replace a sidecar edited in darktable or a JPEG it did
  not render. Pass `--force` only after the user agrees to lose that work.
- If a render shows a color cast that its group siblings do not, compare its
  sidecar with theirs before changing any look. The white balance notes in
  `references/workflow.md` describe the known cause.
