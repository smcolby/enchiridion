# Workflow notes

## Edit stack

Every image starts from darktable's own defaults for the scene-referred sigmoid
workflow, rendered once as a small probe so darktable resolves that file's
as-shot white balance into the color calibration module. The engine then
replaces exposure and appends a fixed set of modules:

| Module | Setting | Why |
|---|---|---|
| exposure | solved per image, manual mode | puts the trimmed log-average luminance on middle grey (0.1845) |
| sigmoid | darktable default (contrast 1.5) | rolls highlights off instead of clipping them |
| lens correction | darktable's module, names blank | darktable reads camera, lens, and focal length from EXIF |
| denoise (profiled) | "wavelets: chroma only" preset | removes color noise without smearing detail |
| tone equalizer | "compress shadows/highlights (EIGF): soft" | gentle dynamic range compression |
| diffuse or sharpen | "sharpen demosaicing: AA filter" | capture sharpening for sensors with an anti-aliasing filter |
| color balance rgb | per look, below | colorfulness |
| local contrast | per look, below | texture |

Looks:

| Look | Color balance rgb | Extra chroma | Local contrast |
|---|---|---|---|
| `landscape` | "basic colorfulness: standard" | +19% chroma, +2% vibrance | 115% detail |
| `people` | "basic colorfulness: natural skin" | none | off |

The looks came from side-by-side comparisons on a 50-frame coastal and portrait
shoot. The +19% chroma is the value the user had set by hand in earlier edits.
Without it the sigmoid renders measured 10-35% less chroma than the user's
earlier look. darktable's default local contrast (125%) read as overdone on
faces. Preset parameter blobs are vendored from darktable 5.0.1 in
`scripts/raw_develop/data/modules.json`, and darktable upgrades older module
versions on load.

## Exposure and white balance across a group

With `sync: true`, a group renders as one scene. Each frame's automatic exposure
is converted to scene terms by adding its capture gain (shutter, aperture, ISO),
the group median is taken, and each frame gets that median back in its own
terms. Frames shot at different settings therefore render equally bright.

White balance is held by giving every frame the color calibration step of the
frame with the median illuminant. The white balance (`temperature`) step must
stay each file's own: darktable 5.0 renders a strong blue-purple cast when that
module carries another file's as-shot coefficients, even when the numbers differ
by under 1%. Copying a whole edit from one photo to others in darktable carries
the same risk.

## Pushed shadows

A frame that needs more than about +3 EV (the f/22 frames on a bright day
needed +3.5) lifts shade lit by open sky into a visible blue-teal cast, and the
colorfulness presets' +25% shadow saturation strengthens it. White balance
cannot fix it without turning the sunlit areas yellow: warming the whole frame
from 4400 K to 5000 K neutralized the average but made the rock yellow-green.
`warm_shadows` instead lifts the shadows toward orange (hue 45 degrees) and
removes the shadow saturation boost. A value of 0.06 matched a frame shot a minute
earlier at f/9.

## Sensor dust

Dust on the sensor's cover glass casts a shadow at a fixed sensor position:
sharp and dark at f/22 (about 17% darker on the 2026 test shoot), large and
faint at f/9 (about 2%). The `dust` command works in sensor coordinates
(half-size decodes without rotation), divides each frame by a wide blur, and
matches round soft templates at three sizes. A spot is mapped when it is
confirmed in two scene groups, when its average match over the frames that are
smooth there is high, or when a single frame shows a strong round spot on
smooth background. Near-duplicate frames never confirm each other.

Heals use darktable's retouch module: one circle per spot in raw coordinates,
which darktable carries through lens correction itself. The heal source is the
patch, in 16 directions at three distances, whose surrounding ring best matches
the spot's ring pixel for pixel and whose interior is flat. A spot is skipped
when its own ring varies by more than 5% (cloud edges, the horizon) or no
source matches within 6%, since a transplanted cloud edge is worse than a faint
spot. On the test shoot this healed 0-9 spots per f/22 frame with no visible
artifacts, and left fainter spots inside cumulus clouds.

## Culling measures

| Measure | Source | Use |
|---|---|---|
| sharpness | Laplacian variance of the 3 sharpest tiles on an 8x6 grid, half-size decode | compared only within a group, and under half the group median flags "soft" |
| clipped | photosites at 97% of the sensor white level | over 5% flags "blown highlights" |
| needed EV | exposure before clamping to -1..+3.5 | over +3 warns that shade may turn blue |
| slow shutter | shutter longer than 4 / full-frame focal length | warns, assuming 2 stops of stabilization |
| aperture | f/16 and smaller | warns about diffraction softening and visible sensor dust |
| grouping | capture gap under 180 s, thumbnail distance under 0.3, color distance under 0.25 | chains consecutive frames |

Sharpness varies about 100-fold with subject matter (smooth walls against rock
texture), so it never compares across groups. In a headshot series it followed
hair and wall texture, not the eyes, which is why picks for people come from eye
crops. The grouping thresholds were set on 50 frames where repeat shots measured
at most 0.27 thumbnail distance and 0.22 color distance and different scenes at
least 0.27 color distance. The margin is narrow, so check groups on the sheet.

## darktable behaviors the engine works around

- Concurrent `darktable-cli` processes sharing a configuration directory produce
  stray color casts. Each worker gets its own directory under the shoot cache.
- `darktable-cli` with an in-memory library never touches the user's library.
- Local contrast stores detail as the fraction over 100%: 0.25 is the 125% shown
  in the GUI.
- Retouch stores 300 fixed form slots. Its circles live in `masks_history`
  attached to the retouch history item, grouped by a form whose id is written
  into the module's blend parameters at byte 24.
- Sidecars written here carry `xmp:CreatorTool="raw-develop"`. darktable drops
  it when it rewrites a sidecar, which is how the engine knows a person edited it.

## Shooting notes worth passing on

- Beyond about f/8 to f/11 on APS-C, diffraction softens the whole frame, and
  f/16 and smaller makes sensor dust visible in skies.
- Handheld with stabilization, keep the shutter at or faster than about
  4 / (focal length x 1.5) seconds on APS-C, faster for moving subjects.
