"""Tests for the raw-develop engine shipped with the raw-develop skill."""

import base64
import importlib
import importlib.util
import struct
import sys
import zlib
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("numpy")
pytest.importorskip("rawpy")
pytest.importorskip("PIL")
pytest.importorskip("scipy")

REPO = Path(__file__).parents[1]


def _load_package() -> None:
    # Register the skill's package by location so sys.path stays untouched
    init = REPO / "shared/skills/raw-develop/scripts/raw_develop/__init__.py"
    spec = importlib.util.spec_from_file_location(
        "raw_develop", init, submodule_search_locations=[str(init.parent)]
    )
    if spec is None or spec.loader is None:
        raise ImportError("raw-develop engine package not found")
    package = importlib.util.module_from_spec(spec)
    sys.modules["raw_develop"] = package
    spec.loader.exec_module(package)


_load_package()
cull = importlib.import_module("raw_develop.cull")
darktable = importlib.import_module("raw_develop.darktable")
looks = importlib.import_module("raw_develop.looks")
modules = importlib.import_module("raw_develop.modules")
plan = importlib.import_module("raw_develop.plan")
xmp = importlib.import_module("raw_develop.xmp")
dust = importlib.import_module("raw_develop.dust")
naming = importlib.import_module("raw_develop.naming")
render = importlib.import_module("raw_develop.render")
analysis = importlib.import_module("raw_develop.analysis")
Measurement = analysis.Measurement
Shoot = importlib.import_module("raw_develop.shoot").Shoot

PROBE = Path(__file__).parent / "fixtures/raw_develop/probe.xmp"
START = datetime(2026, 9, 24, 9, 0, 0)

# Exposure v7 from darktable 5.6.2's scene-referred default: +0.7 EV, both compensations on
DARKTABLE_EXPOSURE = "00000000000080b93333333f00004842000080c00100000001000000"

# darktable 5.6.2's default local contrast: local laplacian, 50%, 50%, 125%, 0.5
DARKTABLE_LOCAL_CONTRAST = "010000000000003f0000003f0000803e0000003f"

# Tone equalizer mask deciles at 0 EV, in stops
MASK = (-4.0, -1.0)


def _measurement(name: str, **overrides: Any) -> Any:
    fields: dict[str, Any] = {
        "name": f"{name}.ARW",
        "size": 1,
        "mtime": 0.0,
        "captured": START.isoformat(),
        "exposure_time": 1 / 125,
        "f_number": 8.0,
        "iso": 100.0,
        "focal_length": 35.0,
        "focal_length_35mm": 52.0,
        "lens": "",
        "exposure_bias": 0.0,
        "mask_dark": MASK[0],
        "mask_bright": MASK[1],
        "sharpness": 100.0,
        "clipped": 0.0,
        "thumb": [1.0, 1.0, 1.0] * 4,
        "order_version": 4,
        "method": analysis.METHOD,
    }
    fields.update(overrides)
    return Measurement(**fields)


def _at(seconds: float) -> str:
    return (START + timedelta(seconds=seconds)).isoformat()


def test_decodes_plain_hex_params() -> None:
    assert xmp.decode_params("0000803f") == struct.pack("<f", 1.0)


def test_decodes_gzip_params() -> None:
    blob = struct.pack("<3f", 1.0, 2.0, 3.0)
    text = "gz12" + base64.b64encode(zlib.compress(blob)).decode()

    assert xmp.decode_params(text) == blob


def test_reads_only_history_below_history_end() -> None:
    steps = xmp.read_history(PROBE)

    assert [s.operation for s in steps][-1] == "sigmoid"
    assert len(steps) == 11


def test_reads_history_written_one_attribute_per_line(tmp_path: Path) -> None:
    steps = xmp.read_history(PROBE)
    text = xmp.render_sidecar("a.ARW", steps, 1, [])

    # darktable's own sidecars break each history item across lines
    spread = text.replace('" darktable:', '"\n      darktable:').replace(
        "<rdf:li darktable:", "<rdf:li\n      darktable:"
    )

    assert xmp.read_history(_write(tmp_path / "s.xmp", spread)) == steps


def test_later_history_entries_replace_earlier_ones(tmp_path: Path) -> None:
    first = xmp.Step("exposure", True, 7, modules.exposure_params(1.0), 14, "")
    second = replace(first, params=modules.exposure_params(2.0))
    text = xmp.render_sidecar("a.ARW", [first, second], 1, [])

    steps = xmp.read_history(_write(tmp_path / "s.xmp", text))

    assert [modules.exposure_ev(s.params) for s in steps] == [2.0]


def test_sidecar_round_trips_its_history(tmp_path: Path) -> None:
    steps = xmp.read_history(PROBE)

    text = xmp.render_sidecar("_DSC4211.ARW", steps, 3, ["raw-develop|pick"])
    back = xmp.read_history(_write(tmp_path / "s.xmp", text))

    assert back == steps


class _StopRender(Exception):
    pass


class _RecordingDarktable:
    def __init__(self) -> None:
        self.sidecars: list[Path | None] = []

    def render(self, raw: Path, out: Path, sidecar: Path | None = None, **_: Any) -> None:
        self.sidecars.append(sidecar)
        raise _StopRender


def test_probe_ignores_an_edit_already_next_to_the_raw(tmp_path: Path) -> None:
    raw = _write(tmp_path / "a.ARW", "")
    _write(tmp_path / "a.ARW.xmp", "<x:xmpmeta/>")
    dt = _RecordingDarktable()

    with pytest.raises(_StopRender):
        analysis.measure(raw, dt, tmp_path / "cache")

    blank = dt.sidecars[0]
    assert blank is not None
    assert xmp.read_history(blank) == []
    assert 'auto_presets_applied="0"' in blank.read_text(encoding="utf-8")


@pytest.mark.parametrize(
    ("cores", "workers", "threads"), [(14, 2, 3), (8, 1, 4), (2, 3, 1), (None, 1, 1)]
)
def test_workers_share_half_the_cores(
    monkeypatch: pytest.MonkeyPatch, cores: int | None, workers: int, threads: int
) -> None:
    monkeypatch.setattr(darktable.os, "cpu_count", lambda: cores)

    assert darktable.thread_budget(workers) == threads


def test_renders_run_with_capped_threads_at_low_priority(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    calls: list[list[str]] = []

    def run(cmd: list[str], **_: Any) -> Any:
        calls.append(cmd)
        Path(cmd[cmd.index("--width") - 1]).write_bytes(b"")
        return type("Done", (), {"returncode": 0})()

    monkeypatch.setattr(darktable.os, "cpu_count", lambda: 8)
    monkeypatch.setattr(darktable.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(darktable.subprocess, "run", run)
    dt = darktable.Darktable(Path("darktable-cli"), tmp_path / "config", workers=2)

    dt.render(tmp_path / "a.ARW", tmp_path / "a.jpg")

    cmd = calls[0]
    assert cmd[:3] == ["/usr/bin/nice", "-n", str(darktable.NICENESS)]
    assert cmd[cmd.index("-t") + 1] == "2"


def test_measured_render_is_lens_corrected_and_scene_linear() -> None:
    history = xmp.read_history(PROBE)

    steps = analysis.scene_history(history)

    operations = [s.operation for s in steps]
    exposure = next(s for s in steps if s.operation == "exposure")
    assert operations.count("lens") == 1
    assert "sigmoid" not in operations
    assert modules.exposure_ev(exposure.params) == 0.0


def test_a_cached_measurement_round_trips() -> None:
    m = _measurement("a")

    assert analysis.from_json(analysis.to_json(m)) == m


@pytest.mark.parametrize(
    "change",
    [{"method": analysis.METHOD + 1}, {"key": 0.18}],
    ids=["other-method", "other-fields"],
)
def test_a_cached_measurement_from_another_method_is_dropped(change: dict[str, Any]) -> None:
    fields = analysis.to_json(_measurement("a")) | change

    assert analysis.from_json(fields) is None


def test_a_measurement_of_a_changed_file_is_stale(tmp_path: Path) -> None:
    raw = _write(tmp_path / "a.ARW", "x")
    stat = raw.stat()
    m = _measurement("a", size=stat.st_size, mtime=stat.st_mtime)

    _write(raw, "xy")

    assert analysis.is_current(m, raw) is False


def test_mask_deciles_of_a_flat_frame_sit_at_its_norm() -> None:
    import numpy as np

    # Each channel at 2^-2 / sqrt(3) gives an RGB norm of 2^-2
    rgb = np.full((40, 60, 3), 0.25 / np.sqrt(3), dtype=np.float32)

    assert analysis.mask_deciles(rgb, 5.0) == pytest.approx((-2.0, -2.0), abs=1e-4)


def test_refuses_to_overwrite_a_sidecar_edited_elsewhere(tmp_path: Path) -> None:
    path = _write(tmp_path / "a.ARW.xmp", "<x:xmpmeta/>")

    with pytest.raises(xmp.SidecarConflictError):
        xmp.write_sidecar(path, "new")


def test_replaces_its_own_sidecar_and_reports_no_change_when_equal(tmp_path: Path) -> None:
    text = xmp.render_sidecar("a.ARW", [], 1, [])
    path = tmp_path / "a.ARW.xmp"

    first = xmp.write_sidecar(path, text)
    second = xmp.write_sidecar(path, text)

    assert (first, second) == (True, False)


def test_reads_exposure_from_a_darktable_blob() -> None:
    ev = modules.exposure_ev(bytes.fromhex(DARKTABLE_EXPOSURE))

    assert ev == pytest.approx(0.7)


def test_exposure_params_match_darktable_struct_size() -> None:
    assert len(modules.exposure_params(1.0)) == len(bytes.fromhex(DARKTABLE_EXPOSURE))


def _boost(step: Any) -> float:
    return struct.unpack_from("<f", step.params, 56)[0]


def test_tone_equalizer_centers_a_brighter_image_lower() -> None:
    dim = modules.tone_equalizer(-6.0, -3.0)
    bright = modules.tone_equalizer(-3.0, 0.0)

    assert _boost(bright) < _boost(dim)


def test_tone_equalizer_keeps_the_preset_otherwise() -> None:
    preset = modules.library()["tone_equalizer"].params

    step = modules.tone_equalizer(-3.0, 0.0)

    assert step.params[:56] == preset[:56]
    assert step.params[60:] == preset[60:]


def test_tone_equalizer_sky_replaces_only_the_whites_and_speculars_bands() -> None:
    preset = modules.library()["tone_equalizer"].params

    step = modules.tone_equalizer(-3.0, 0.0, sky=-2.0)

    assert struct.unpack_from("<2f", step.params, 28) == (-2.0, -2.0)
    assert step.params[:28] == preset[:28]
    assert step.params[36:56] == preset[36:56]


def test_build_history_passes_sky_to_the_tone_equalizer() -> None:
    steps = looks.build_history(xmp.read_history(PROBE), looks.LOOKS["people"], 0.0, MASK, sky=-1.5)

    toneequal = next(s for s in steps if s.operation == "toneequal")
    assert struct.unpack_from("<2f", toneequal.params, 28) == (-1.5, -1.5)


def test_tone_equalizer_follows_the_rendered_exposure() -> None:
    probe = xmp.read_history(PROBE)

    def boost(ev: float) -> float:
        steps = looks.build_history(probe, looks.LOOKS["landscape"], ev, MASK)
        return _boost(next(s for s in steps if s.operation == "toneequal"))

    # One stop more exposure needs one stop less mask compensation
    assert boost(1.0) == pytest.approx(boost(0.0) - 1.0, abs=1e-5)


def test_local_contrast_default_matches_darktable() -> None:
    step = modules.local_contrast(0.25)

    assert step.params.hex() == DARKTABLE_LOCAL_CONTRAST


def test_reads_illuminant_temperature_from_color_calibration() -> None:
    calibration = next(s for s in xmp.read_history(PROBE) if s.operation == "channelmixerrgb")

    assert modules.illuminant_temperature(calibration) == pytest.approx(4518.3, abs=0.1)


def test_with_chroma_sets_global_chroma_and_vibrance() -> None:
    step = modules.with_chroma(modules.library()["colorfulness_standard"], 0.19, 0.02)

    floats = struct.unpack(f"<{len(step.params) // 4}f", step.params)
    assert (floats[17], floats[29]) == pytest.approx((0.19, 0.02))


def test_warm_shadows_lifts_shadows_toward_orange_without_saturation_boost() -> None:
    step = modules.with_warm_shadows(modules.library()["colorfulness_standard"], 0.06)

    floats = struct.unpack(f"<{len(step.params) // 4}f", step.params)
    assert (floats[1], floats[2], floats[22]) == pytest.approx((0.06, 45.0, 0.0))


def test_build_history_applies_warm_shadows_only_when_set() -> None:
    probe = xmp.read_history(PROBE)

    plain = looks.build_history(probe, looks.LOOKS["landscape"], 0.0, MASK)
    warmed = looks.build_history(probe, looks.LOOKS["landscape"], 0.0, MASK, warm_shadows=0.06)

    def color(steps: list) -> bytes:
        return next(s for s in steps if s.operation == "colorbalancergb").params

    assert struct.unpack_from("<f", color(plain), 4)[0] == 0.0
    assert struct.unpack_from("<f", color(warmed), 4)[0] == pytest.approx(0.06)


def test_build_history_replaces_exposure_and_appends_the_look() -> None:
    probe = xmp.read_history(PROBE)

    steps = looks.build_history(probe, looks.LOOKS["landscape"], 1.25, MASK)

    ops = [s.operation for s in steps]
    exposure = next(s for s in steps if s.operation == "exposure")
    assert (exposure.modversion, modules.exposure_ev(exposure.params)) == (7, 1.25)
    assert ops[-6:] == [
        "lens",
        "denoiseprofile",
        "toneequal",
        "diffuse",
        "colorbalancergb",
        "bilat",
    ]


@pytest.mark.parametrize(("haze", "expected"), [(0.0, None), (0.3, 0.3)], ids=["off", "on"])
def test_haze_removal_is_added_only_when_set(haze: float, expected: float | None) -> None:
    steps = looks.build_history(
        xmp.read_history(PROBE), looks.LOOKS["landscape"], 0.0, MASK, haze=haze
    )

    found = [s for s in steps if s.operation == "hazeremoval"]
    strengths = [struct.unpack_from("<f", s.params)[0] for s in found]
    assert strengths == ([] if expected is None else [pytest.approx(expected)])


def test_haze_removal_scales_its_windows_with_the_output_size() -> None:
    step = modules.haze_removal(0.2)

    assert struct.unpack("<ffii", step.params)[3] == 1


def test_people_look_mutes_chroma() -> None:
    steps = looks.build_history(xmp.read_history(PROBE), looks.LOOKS["people"], 0.0, MASK)

    color = next(s for s in steps if s.operation == "colorbalancergb")
    assert struct.unpack_from("<f", color.params, 17 * 4)[0] == pytest.approx(-0.25)


def test_people_look_leaves_local_contrast_off() -> None:
    steps = looks.build_history(xmp.read_history(PROBE), looks.LOOKS["people"], 0.0, MASK)

    assert "bilat" not in [s.operation for s in steps]


def test_group_calibration_replaces_color_calibration_but_not_white_balance() -> None:
    probe = xmp.read_history(PROBE)
    own_temperature = next(s for s in probe if s.operation == "temperature")
    other = xmp.Step("channelmixerrgb", True, 3, b"\x00" * 168, 14, "")

    steps = looks.build_history(probe, looks.LOOKS["people"], 0.0, MASK, calibration=other)

    assert other in steps
    assert own_temperature in steps


def test_groups_consecutive_similar_frames() -> None:
    frames = [
        _measurement("a", captured=_at(0)),
        _measurement("b", captured=_at(5)),
        _measurement("c", captured=_at(10)),
    ]

    groups = cull.group_images(frames)

    assert [[m.stem for m in g] for g in groups] == [["a", "b", "c"]]


def test_splits_groups_on_a_long_time_gap() -> None:
    frames = [_measurement("a", captured=_at(0)), _measurement("b", captured=_at(600))]

    groups = cull.group_images(frames)

    assert len(groups) == 2


def test_splits_groups_when_colors_differ_at_equal_brightness() -> None:
    blue = [0.5, 1.0, 1.5] * 4
    yellow = [1.5, 1.2, 0.3] * 4
    frames = [
        _measurement("a", captured=_at(0), thumb=blue),
        _measurement("b", captured=_at(5), thumb=yellow),
    ]

    groups = cull.group_images(frames)

    assert len(groups) == 2


def test_frames_without_capture_time_stay_single() -> None:
    frames = [_measurement("a", captured=""), _measurement("b", captured="")]

    groups = cull.group_images(frames)

    assert [[m.stem for m in g] for g in groups] == [["a"], ["b"]]


def test_flags_a_frame_much_softer_than_its_group() -> None:
    group = [
        _measurement("a", sharpness=100.0),
        _measurement("b", sharpness=90.0),
        _measurement("c", sharpness=30.0),
    ]

    verdict = cull.judge(group[2], group)

    assert verdict.delete
    assert verdict.reasons == ["soft compared with similar shots"]


def test_does_not_judge_sharpness_for_a_single_frame() -> None:
    m = _measurement("a", sharpness=1.0)

    assert not cull.judge(m, [m]).delete


@pytest.mark.parametrize(
    ("group_size", "sharpness", "warned"),
    [(1, 5.0, True), (1, 50.0, False), (2, 5.0, False)],
    ids=["lone-soft", "lone-sharp", "grouped"],
)
def test_warns_to_check_focus_on_a_lone_frame_among_the_least_sharp(
    group_size: int, sharpness: float, warned: bool
) -> None:
    shoot = [_measurement(f"s{i}", sharpness=10.0 + i) for i in range(20)]
    m = _measurement("a", sharpness=sharpness)
    group = [m, _measurement("b", sharpness=sharpness)][:group_size]

    warnings = cull.judge(m, group, cull.focus_floor(shoot)).warnings

    assert any("check focus" in w for w in warnings) is warned


def test_skips_the_focus_check_on_a_small_shoot() -> None:
    shoot = [_measurement(f"s{i}", sharpness=10.0 + i) for i in range(19)]

    assert cull.focus_floor(shoot) is None


def test_flags_large_blown_highlights() -> None:
    m = _measurement("a", clipped=0.08)

    assert cull.judge(m, [m]).delete


@pytest.mark.parametrize(
    ("exposure_time", "warned"), [(1 / 6, True), (1 / 30, False)], ids=["slow", "fast"]
)
def test_warns_on_slow_handheld_shutter(exposure_time: float, warned: bool) -> None:
    # 52 mm equivalent with 2 stops of stabilization allows up to 4/52 s
    m = _measurement("a", exposure_time=exposure_time)

    warnings = cull.judge(m, [m]).warnings

    assert any("slow handheld" in w for w in warnings) is warned


def test_shake_floor_is_the_shoots_tenth_percentile() -> None:
    shoot = [_measurement(f"s{i}", sharpness=float(i)) for i in range(1, 21)]

    # 1 + 0.1 * (20 - 1) by linear interpolation
    assert cull.shake_floor(shoot) == pytest.approx(2.9)


@pytest.mark.parametrize(
    ("exposure_time", "sharpness", "deleted"),
    [(1 / 6, 2.0, True), (1 / 6, 50.0, False), (1 / 30, 2.0, False)],
    ids=["slow-soft", "slow-sharp", "fast-soft"],
)
def test_flags_a_slow_handheld_frame_among_the_least_sharp_as_shaken(
    exposure_time: float, sharpness: float, deleted: bool
) -> None:
    m = _measurement("a", exposure_time=exposure_time, sharpness=sharpness)

    verdict = cull.judge(m, [m], shake=2.9)

    assert verdict.delete is deleted
    assert ("blurry" in verdict.flags) is deleted


def test_shaken_frame_reports_the_reason_instead_of_the_slow_warning() -> None:
    m = _measurement("a", exposure_time=1 / 6, sharpness=2.0)

    verdict = cull.judge(m, [m], shake=2.9)

    assert verdict.reasons == ["soft at a slow handheld shutter (1/6 s)"]
    assert not any("slow handheld" in w for w in verdict.warnings)


def test_shaken_frame_soft_against_siblings_is_flagged_blurry_once() -> None:
    m = _measurement("a", exposure_time=1 / 6, sharpness=2.0)
    group = [m, _measurement("b", sharpness=100.0)]

    verdict = cull.judge(m, group, shake=2.9)

    assert verdict.flags == ["blurry"]
    assert len(verdict.reasons) == 2


def test_motion_checks_list_slow_frames_of_people_that_are_not_delete_candidates() -> None:
    measurements = {
        "slow": _measurement("slow", exposure_time=1 / 60),
        "fast": _measurement("fast", exposure_time=1 / 250),
        "flagged": _measurement("flagged", exposure_time=1 / 60),
        "scenery": _measurement("scenery", exposure_time=1 / 60),
    }
    reviewed = plan.Plan(
        groups={
            "g01": plan.GroupPlan(images=["slow", "fast", "flagged"], pick="slow", look="people"),
            "g02": plan.GroupPlan(images=["scenery"], pick="scenery", look="landscape"),
        },
        images={"flagged": plan.ImagePlan(delete=True)},
    )

    assert plan.motion_checks(reviewed, measurements) == ["slow"]


def test_update_flags_a_shaken_frame_against_the_whole_shoot() -> None:
    shoot = [
        _measurement(f"s{i:02d}", captured=_at(1000 * i), sharpness=10.0 + i) for i in range(20)
    ]
    shoot.append(_measurement("shaken", captured=_at(30000), exposure_time=1 / 6, sharpness=9.0))

    updated, _ = plan.update(plan.Plan(), shoot)

    assert updated.images["shaken"].flags == ["blurry"]
    assert not updated.images["s19"].delete


@pytest.mark.parametrize(("bias", "warned"), [(-2.0, True), (-1.0, False)], ids=["+3", "+2"])
def test_warns_when_a_frame_needs_a_large_push(bias: float, warned: bool) -> None:
    m = _measurement("a", exposure_bias=bias)

    warnings = cull.judge(m, [m]).warnings

    assert any("check shade for blue" in w for w in warnings) is warned


def test_picks_the_sharpest_frame_that_is_not_a_delete_candidate() -> None:
    group = [_measurement("a", sharpness=50.0), _measurement("b", sharpness=80.0)]

    assert cull.pick_best(group, deleted={"b.ARW"}) == "a.ARW"


def test_synced_exposure_compensates_capture_settings() -> None:
    # b gathered one stop more light, so the same scene needs one stop less
    group = [
        _measurement("a", exposure_time=1 / 125),
        _measurement("b", exposure_time=2 / 125),
    ]

    evs = cull.synced_exposures(group)

    assert evs["a.ARW"] - evs["b.ARW"] == pytest.approx(1.0)


def test_synced_exposure_falls_back_without_exposure_exif() -> None:
    group = [_measurement("a", exposure_bias=-1.0, iso=None), _measurement("b")]

    evs = cull.synced_exposures(group)

    assert evs == {m.name: m.auto_ev for m in group}


@pytest.mark.parametrize(
    ("bias", "expected"),
    [(0.0, 1.0), (-2.0, 3.0), (0.7, 0.3)],
    ids=["no-compensation", "underexposed", "overexposed"],
)
def test_exposure_trusts_the_meter_and_undoes_compensation(bias: float, expected: float) -> None:
    m = _measurement("a", exposure_bias=bias)

    assert m.needed_ev == pytest.approx(expected)


def test_update_keeps_reviewed_entries_and_adds_new_photos() -> None:
    reviewed = plan.Plan(
        groups={"g01": plan.GroupPlan(images=["a"], pick="a", look="people", note="kept")},
        images={"a": plan.ImagePlan(delete=True, reasons=["blink"])},
    )
    frames = [_measurement("a", captured=_at(0)), _measurement("b", captured=_at(900))]

    updated, added = plan.update(reviewed, frames)

    assert added == ["b"]
    assert updated.groups["g01"].note == "kept"
    assert updated.images["a"].reasons == ["blink"]
    assert updated.group_of("b")[0] == "g02"


def test_update_drops_photos_that_no_longer_exist() -> None:
    reviewed = plan.Plan(
        groups={"g01": plan.GroupPlan(images=["a", "b"], pick="b", look="landscape")},
        images={"a": plan.ImagePlan(), "b": plan.ImagePlan()},
    )

    updated, _ = plan.update(reviewed, [_measurement("a")])

    assert updated.groups["g01"].images == ["a"]
    assert updated.groups["g01"].pick == "a"


@pytest.mark.parametrize(
    "groups",
    [
        {"g01": {"images": ["a"], "pick": "a", "look": "moody"}},
        {"g01": {"images": ["a"], "pick": "b", "look": "people"}},
        {
            "g01": {"images": ["a"], "pick": "a", "look": "people"},
            "g02": {"images": ["a"], "pick": "a", "look": "people"},
        },
        {"g01": {"images": ["a"], "pick": "a", "look": "people", "sky": 1.0}},
    ],
    ids=["unknown-look", "pick-outside-group", "image-in-two-groups", "brightening-sky"],
)
def test_rejects_inconsistent_plans(tmp_path: Path, groups: dict) -> None:
    import yaml

    path = _write(tmp_path / "develop.yaml", yaml.safe_dump({"groups": groups}))

    with pytest.raises(plan.PlanError):
        plan.load(path)


def test_plan_round_trips_through_yaml(tmp_path: Path) -> None:
    original = plan.Plan(
        groups={
            "g01": plan.GroupPlan(images=["a", "b"], pick="b", look="people", ev=0.3, haze=0.2)
        },
        images={"a": plan.ImagePlan(delete=True, reasons=["blink"]), "b": plan.ImagePlan()},
    )
    path = tmp_path / "develop.yaml"

    plan.dump(original, path)

    assert plan.load(path) == original


def test_shoot_resolves_from_its_raw_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("RAW_DEVELOP_CACHE", str(tmp_path / "cache"))
    (tmp_path / "trip/raw").mkdir(parents=True)

    shoot = Shoot.at(tmp_path / "trip/raw")

    assert shoot.root == (tmp_path / "trip").resolve()
    assert shoot.cache.parent == tmp_path / "cache"


def test_shoot_without_raw_folder_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        Shoot.at(tmp_path)


def _write(path: Path, text: str) -> Path:
    path.write_text(text, encoding="utf-8")
    return path


def _sky(
    spots: list[tuple[int, int, float]], seed: int, edge_at: int | None = None, grain: float = 0.0
) -> Any:
    import numpy as np

    rng = np.random.default_rng(seed)
    yy, xx = np.mgrid[0:300, 0:400].astype(np.float32)
    sky = 1000.0 + 0.2 * yy + rng.normal(0, 2.0, (300, 400)).astype(np.float32)
    sky *= 1 + grain * rng.standard_normal((300, 400)).astype(np.float32)
    for x, y, depth in spots:
        sky *= 1 - depth * np.exp(-((xx - x) ** 2 + (yy - y) ** 2) / (2 * 5.0**2))
    if edge_at is not None:
        sky[:, edge_at:] *= 0.7
    return sky


def test_finds_a_spot_fixed_across_two_scene_groups() -> None:
    frames = [dust.frame_maps(_sky([(150, 120, 0.15)], seed)) for seed in (1, 2, 3)]

    spots = dust.fixed_spots(frames, groups=[0, 0, 1])

    assert len(spots) == 1
    assert (spots[0].x, spots[0].y) == pytest.approx((150, 120), abs=3)


def test_ignores_a_spot_seen_in_only_one_scene_group() -> None:
    frames = [dust.frame_maps(_sky([(150, 120, 0.15)], 1)), dust.frame_maps(_sky([], 2))]

    spots = dust.fixed_spots(frames, groups=[0, 1])

    assert spots == []


def test_textured_frames_do_not_confirm_a_spot() -> None:
    smooth = dust.frame_maps(_sky([(150, 120, 0.15)], 1))
    rock = dust.frame_maps(_sky([(150, 120, 0.15)], 2, grain=0.04))

    spots = dust.fixed_spots([smooth, rock], groups=[0, 1])

    assert spots == []


def test_finds_a_strong_local_spot_on_smooth_sky() -> None:
    frame = dust.frame_maps(_sky([(200, 150, 0.2)], 4))

    spots = dust.local_spots(frame, known=[])

    assert [(round(s.x), round(s.y)) for s in spots] == [(200, 150)]


def test_plans_a_normalized_heal_with_a_source_clear_of_other_spots() -> None:
    spots = [dust.Spot(150.0, 120.0, 12.5), dust.Spot(200.0, 120.0, 12.5)]
    frame = dust.frame_maps(_sky([(150, 120, 0.15), (200, 120, 0.15)], 5))

    heals = dust.plan_heals(frame, spots)

    assert len(heals) == 2
    first = heals[0]
    assert (first.x, first.y) == pytest.approx((150 / 400, 120 / 300))
    assert first.radius == pytest.approx(12.5 * dust.HEAL_SCALE / 300)
    source_px = (first.source_x * 400, first.source_y * 300)
    assert abs(source_px[0] - 200) + abs(source_px[1] - 120) > 2 * 12.5 * dust.HEAL_SCALE


def test_skips_a_spot_on_an_edge_rather_than_transplanting_it() -> None:
    frame = dust.frame_maps(_sky([(150, 120, 0.15)], 6, edge_at=160))

    heals = dust.plan_heals(frame, [dust.Spot(150.0, 120.0, 12.5)])

    assert heals == []


def test_retouch_heals_each_spot_from_a_group_mask() -> None:
    heals = [dust.Heal(0.2, 0.3, 0.01, 0.25, 0.3), dust.Heal(0.6, 0.1, 0.02, 0.6, 0.15)]
    template = next(s for s in xmp.read_history(PROBE) if s.operation == "exposure")

    step, masks = modules.retouch(heals, template)

    first_slot = struct.unpack_from("<iiiifi3ffi", step.params, 0)
    blend = xmp.decode_params(step.blendop_params)
    group = masks[-1]
    assert len(step.params) == 13260
    assert (first_slot[0], first_slot[2], first_slot[-1]) == (masks[0].formid, 2, 2)
    assert struct.unpack_from("<i", blend, 24)[0] == group.formid
    assert group.count == 2
    assert struct.unpack("<4f", masks[0].points) == pytest.approx((0.2, 0.3, 0.01, 0.006))


def test_sidecar_attaches_masks_to_the_last_history_item(tmp_path: Path) -> None:
    probe = xmp.read_history(PROBE)
    step, masks = modules.retouch([dust.Heal(0.2, 0.3, 0.01, 0.25, 0.3)], probe[-1])
    steps = [*probe, step]

    text = xmp.render_sidecar("a.ARW", steps, 1, [], masks=masks)

    assert text.count(f'darktable:mask_num="{len(steps) - 1}"') == 2
    assert xmp.read_history(_write(tmp_path / "s.xmp", text)) == steps


@pytest.mark.parametrize(("index", "letter"), [(0, "A"), (25, "Z"), (26, "AA"), (27, "AB")])
def test_series_letters_continue_past_z(index: int, letter: str) -> None:
    assert naming.letters(index) == letter


def _named_plan() -> tuple[Any, dict]:
    frames = {
        "_DSC0003": _measurement("_DSC0003", captured=_at(0)),
        "_DSC0001": _measurement("_DSC0001", captured=_at(60)),
        "_DSC0002": _measurement("_DSC0002", captured=_at(30)),
        "_DSC0009": _measurement("_DSC0009", captured=_at(900), f_number=22.0),
    }
    reviewed = plan.Plan(
        dust_min_f=11.0,
        groups={
            "g07": plan.GroupPlan(images=["_DSC0009"], pick="_DSC0009", look="landscape"),
            "g01": plan.GroupPlan(
                images=["_DSC0003", "_DSC0001", "_DSC0002"], pick="_DSC0002", look="people"
            ),
        },
        images={"_DSC0001": plan.ImagePlan(delete=True, flags=["blink"])},
    )
    return reviewed, frames


def test_names_series_by_capture_order_with_best_and_flags() -> None:
    reviewed, frames = _named_plan()

    names = naming.output_names(reviewed, frames)

    assert names == {
        "_DSC0003": "01_A_DSC0003.jpg",
        "_DSC0002": "01_B_best_DSC0002.jpg",
        "_DSC0001": "01_C_blink_DSC0001.jpg",
        "_DSC0009": "02_DSC0009.jpg",
    }


def test_marks_dust_only_where_visible_spots_remain_unhealed() -> None:
    reviewed, frames = _named_plan()

    names = naming.output_names(reviewed, frames, residual_dust={"_DSC0009": 2})

    assert names["_DSC0009"] == "02_dust_DSC0009.jpg"


def test_rejects_flags_that_are_not_file_name_tags(tmp_path: Path) -> None:
    import yaml

    doc = {
        "groups": {"g01": {"images": ["a"], "pick": "a", "look": "people"}},
        "images": {"a": {"flags": ["Eyes Closed"]}},
    }
    path = _write(tmp_path / "develop.yaml", yaml.safe_dump(doc))

    with pytest.raises(plan.PlanError):
        plan.load(path)


class _NoRenders:
    """Stands in for darktable where a test expects no rendering at all."""

    def render(self, *args: Any, **kwargs: Any) -> None:
        raise AssertionError("an unchanged image was rendered again")


def _render_shoot(tmp_path: Path, stems: list[str]) -> tuple[Any, dict[str, dict[str, str]]]:
    import hashlib

    (tmp_path / "trip/raw").mkdir(parents=True)
    (tmp_path / "trip/jpeg").mkdir()
    for stem in stems:
        (tmp_path / f"trip/raw/{stem}.ARW").write_bytes(b"")
    shoot = Shoot(root=tmp_path / "trip", cache=tmp_path / "cache")
    texts = {s: xmp.render_sidecar(f"{s}.ARW", [], 1, [s]) for s in stems}
    digests = {s: hashlib.sha256(f"{texts[s]}|0".encode()).hexdigest() for s in stems}
    return shoot, {"texts": texts, "digests": digests}


def test_renames_an_unchanged_jpeg_instead_of_rendering_it(tmp_path: Path) -> None:
    import json

    shoot, made = _render_shoot(tmp_path, ["a"])
    (shoot.jpeg_dir / "a.jpg").write_bytes(b"jpeg a")
    shoot.cache.mkdir()
    (shoot.cache / "render-state.json").write_text(json.dumps({"a": made["digests"]["a"]}))

    outcomes = render.render_all(
        shoot, made["texts"], _NoRenders(), 1, False, names={"a": "01_A_best_a.jpg"}
    )

    assert (shoot.jpeg_dir / "01_A_best_a.jpg").read_bytes() == b"jpeg a"
    assert not (shoot.jpeg_dir / "a.jpg").exists()
    assert [(o.rendered, o.renamed) for o in outcomes] == [(False, True)]


def test_swaps_names_between_two_jpegs_without_losing_either(tmp_path: Path) -> None:
    import json

    shoot, made = _render_shoot(tmp_path, ["a", "b"])
    (shoot.jpeg_dir / "01_A_a.jpg").write_bytes(b"jpeg a")
    (shoot.jpeg_dir / "01_B_b.jpg").write_bytes(b"jpeg b")
    state = {
        "a": {"digest": made["digests"]["a"], "file": "01_A_a.jpg"},
        "b": {"digest": made["digests"]["b"], "file": "01_B_b.jpg"},
    }
    shoot.cache.mkdir()
    (shoot.cache / "render-state.json").write_text(json.dumps(state))

    render.render_all(
        shoot, made["texts"], _NoRenders(), 1, False, names={"a": "01_B_b.jpg", "b": "01_A_a.jpg"}
    )

    assert (shoot.jpeg_dir / "01_B_b.jpg").read_bytes() == b"jpeg a"
    assert (shoot.jpeg_dir / "01_A_a.jpg").read_bytes() == b"jpeg b"
