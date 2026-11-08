# Workflow notes

## Edit stack

Every image starts from darktable's own defaults for the scene-referred sigmoid
workflow, rendered once as a small probe so darktable resolves that file's
as-shot white balance into the color calibration module. The engine then
replaces exposure and appends a fixed set of modules:

| Module | Setting | Why |
|---|---|---|
| exposure | per image, manual mode | +1.0 EV with the camera's exposure compensation undone (below) |
| sigmoid | darktable default (contrast 1.5) | rolls highlights off instead of clipping them |
| lens correction | darktable's module, names blank | darktable reads camera, lens, and focal length from EXIF |
| denoise (profiled) | "wavelets: chroma only" preset | removes color noise without smearing detail |
| tone equalizer | "compress shadows/highlights (EIGF): soft" preset, mask centered per image (below) | lifts subjects in shade and keeps cloud detail |
| diffuse or sharpen | "sharpen demosaicing: AA filter" | capture sharpening for sensors with an anti-aliasing filter |
| color balance rgb | per look, below | colorfulness |
| local contrast | per look, below | texture |

Haze removal (darktable's default strength 0.2) is a per-group choice made
while reviewing previews. It deepened veiled distant mesas and lifted overcast
lake frames, but it also darkened and saturated clear-air frames by about the
same amount (2-3 L* on average), and neither its own effect nor dark-channel or
pale-sky measures separated hazy frames from clear ones on two shoots.

Looks:

| Look | Color balance rgb | Extra chroma | Local contrast |
|---|---|---|---|
| `landscape` | "basic colorfulness: standard" | +2% vibrance | 115% detail |
| `people` | "basic colorfulness: natural skin" | -25% chroma | off |

The looks came from side-by-side reviews of four shoots: alpine, lakeside,
red-rock desert, and coastal portraits. Adding +19% chroma to `landscape`, the
value from the user's earlier hand edits, rendered clear sky deep blue on some
frames and pale on others, so frames of one series stopped matching; without it
the skies read as one series and the rock kept its color. The `people` look's
preset pushed a bright red shirt to neon; -25% chroma took its 90th percentile
chroma from 61 to 49 with faces unchanged. darktable's default local contrast
(125%) read as overdone on faces. Preset parameter blobs are vendored from
darktable 5.6.2's built-in presets in `scripts/raw_develop/data/modules.json`.

## Tone equalizer

The tone equalizer's bands act on mask luminance from -8 to 0 EV, and its mask
exposure compensation shifts each image's mask onto them. darktable's GUI sets
that compensation with an auto-adjust button that `darktable-cli` never runs,
so a preset applied as-is keeps the value it was saved with (-1.57 EV for the
soft preset). On 82 frames sampled from the four shoots, the value the button
would set ranged from -2.9 EV on bright cloud to -0.3 EV on dark forest, so one
fixed value lifted the highlights of dark frames and compressed the shadows of
bright ones. During analyze the engine measures the 10th and 90th percentiles
of each image's mask and applies the button's formula at the image's rendered
exposure. The mask is the RGB norm of the lens-corrected scene-linear render; a
Gaussian blur of its logarithm at the preset's 5% diameter stands in for
darktable's edge-aware smoothing. The preset's bands stay as darktable ships
them. The contrast compensation stays at 0: the auto value would expand the
mask on 81 of the 82 frames, which strengthens the compression on frames with a
narrow tonal range.

## Backlit sky

Portraits shot into a sunset are exposed for faces, which blows out the sky
behind them. On a 2026 coastal shoot, the sky's green and blue channels reached
the sensor's white point while red was still recorded. The group option `sky`
replaces the soft preset's whites and speculars bands (-1 and 0 EV of mask
luminance, gains of -0.42 and -0.25 EV) with one stronger gain. At -2.0 on four
sunset portraits, face L* moved by at most 0.3 and sky L* fell by 6 to 9, which
brought back cloud and the horizon line. Full-size crops of hair against sky
showed no halos. Other edits tested on the same frames did worse:

- darktable's "people with backlight" mask (blending 1, feathering 10, 3
  iterations) brightened faces by 0.5 to 0.7 L* and darkened the sky less.
- Darkening the highlights band and adding a shadows pull in color balance rgb
  made faces read as too shadowed to the person photographed.
- Segmentation highlight reconstruction changed nothing: it rebuilds only areas
  clipped in all three channels, and these frames had none.
- Reconstruct color, a stronger pull on the top bands with the backlight mask,
  and sigmoid skew -0.2 each moved the sky by 1 to 3 L*.

Clipped color does not come back. The recovered sky renders as a soft warm tone,
not blue.

## Exposure

The camera's meter already chose each frame's brightness, so the engine trusts
it: +1.0 EV over darktable's unadjusted render, with any exposure compensation
undone. darktable's own default undoes it too, since compensation is usually
dialed in to protect highlights, which the sigmoid already rolls off. On Sony
cameras, DRO (dynamic range optimizer) brightens the camera's preview and JPEG
after an underexposure but leaves no trace in the RAW, so a frame that looked
right on the camera at -2 EV renders two stops dark unless the compensation is
undone.

At +0.8 EV, every frame the user flagged on the four shoots read darker than
wanted, while +1.15 EV and above read as overexposed. +1.0 brightened subjects
in shade and kept cloud detail behind portraits. Solving each frame to put its
log-average luminance on middle grey instead rendered frames with deep shadows
washed out and frames with bright cloud dark. Correcting the meter toward that
log-average where they disagreed by more than about 1 EV traded shoots against
each other (darker forest portraits on one, a dark subject left under on
another), so the meter stands alone and the `ev` field corrects a group by eye.

The tone equalizer's mask is measured after lens correction, whose vignetting
correction on the 18-135 mm kit lens brightens the frame edges by about 0.9 EV
and the corners by about 1.9 EV at 18 mm f/3.5, and much less from 34 mm or
f/5.6 on.

## Exposure and white balance across a group

With `sync: true`, a group renders as one scene. Each frame's exposure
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

A frame pushed +3 EV or more (f/22 frames shot at -2 EV compensation on a
bright coastal day) lifts shade lit by open sky into a visible blue-teal cast,
and the colorfulness presets' +25% shadow saturation strengthens it. White balance
cannot fix it without turning the sunlit areas yellow: warming the whole frame
from 4400 K to 5000 K neutralized the average but made the rock yellow-green.
`warm_shadows` instead lifts the shadows toward orange (hue 45 degrees) and
removes the shadow saturation boost. A value of 0.06 matched a frame shot a minute
earlier at f/9: in the darkest quarter of the rock, green exceeded red by 0.056
(on a 0-1 scale) without it, by 0.003 with it, and by 0.009 on the f/9 frame.

## Sensor dust

Dust on the sensor's cover glass casts a shadow at a fixed sensor position:
sharp and dark at f/22 (about 17% darker on the 2026 test shoot), large and
faint at f/9 (about 2%). The `dust` command works in sensor coordinates
(half-size decodes without rotation), divides each frame by a wide blur, and
matches round soft templates at three sizes. A spot is mapped when frames
from two scene groups that are smooth at that position confirm it, when its average match over the frames that are
smooth there is high, or when a single frame shows a strong round spot on
smooth background. Near-duplicate frames never confirm each other, and a
frame with rock or foliage at a position never confirms a spot there: on a
red-rock shoot of 25 frames, texture confirmations had mapped 1,569 spots and
planted heals along the skyline.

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
| focus check | the same sharpness against the whole shoot | a frame with no group siblings in the shoot's bottom 5% (shoots of 20 or more) warns to check focus |
| clipped | photosites at 97% of the sensor white level | over 5% flags "blown highlights" |
| needed EV | exposure before clamping to -1..+3.5 | +3 or more warns that shade may turn blue |
| slow shutter | shutter longer than 4 / full-frame focal length | warns, assuming 2 stops of stabilization |
| shake | slow shutter and sharpness in the shoot's bottom 10% (shoots of 20 or more) | flags "blurry" |
| motion check | people groups shot slower than 1/125 s | listed on the motion sheet for a look at hands and faces |
| aperture | f/16 and smaller | warns about diffraction softening and visible sensor dust |
| grouping | capture gap under 180 s, thumbnail distance under 0.3, color distance under 0.25 | chains consecutive frames |

Sharpness varies about 100-fold with subject matter (smooth walls against rock
texture), so it never compares across groups. In a headshot series it followed
hair and wall texture, not the eyes, which is why picks for people come from eye
crops. A lone frame has nothing to compare with, so the bottom
5% of the shoot only warns: on a red-rock shoot of 121 frames that caught one
missed-focus frame along with six sharp f/22 and sky-heavy frames, and two
reference-free measures (fine-to-coarse detail ratios) did no better. The grouping thresholds were set on 50 frames where repeat shots measured
at most 0.27 thumbnail distance and 0.22 color distance and different scenes at
least 0.27 color distance. The margin is narrow, so check groups on the sheet.

A slow shutter does not by itself mean blur. A stabilized 1/20 s frame at
105 mm scored in its shoot's top 15% for sharpness. Combined with low
sharpness, a slow shutter does mean shake. Across five shoots (281 frames),
slow frames in the shoot's bottom 10% were three 1/4 s frames of a toddler that
were soft throughout, one 1/15 s frame at 138 mm that was soft at 100%, and one
1/6 s portrait that read as sharp. A 20% cutoff added a 1/2 s frame the photographer
kept and a 1/30 s landscape that read as sharp. The cutoff rests on four confirmed blurry frames.

Subject motion is not measured. On the same shoot, four frames had hands smeared
by movement at 1/25 to 1/60 s while faces stayed sharp. Whole-frame sharpness
ranked one of them above 21 sharp frames. Edge width by edge orientation (the
idea behind Liu, Li, and Jia's partial blur classification, CVPR 2008) read
sharp striped and knit clothing as motion. Tile sharpness against near-duplicate
frames, raw or normalized for brightness, followed framing shifts and subject
movement between frames instead of blur. Photography guides give 1/125 s as
the floor for slow-moving portrait subjects and 1/250 s for children, so the
engine lists people frames slower than 1/125 s for a visual check instead. At
the embedded preview's 1616 pixels, all four smeared hands were visible.

## darktable behaviors the engine works around

- Concurrent `darktable-cli` processes sharing a configuration directory produce
  stray color casts. Each worker gets its own directory under the shoot cache.
- `darktable-cli` with an in-memory library never touches the user's library.
- Each `darktable-cli` process runs one thread per core unless given `-t`.
  Eight workers on a 14-core laptop made it unresponsive. Workers together get
  half the cores (`-t` per process) and run under `nice -n 10`, and the default
  is 2 workers.
- Given no sidecar, `darktable-cli` loads `<raw>.xmp` when one exists. The
  default-history probe passes a blank sidecar with `auto_presets_applied="0"`
  so an earlier edit never leaks into it.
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
