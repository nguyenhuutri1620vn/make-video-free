"""M13: image depth planes on living slides (grouping, still match, parallax, coverage)."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import numpy as np
import numpy.typing as npt
import pytest
from conftest import requires_ffmpeg
from helpers.visual import region_delta_e
from PIL import Image

from history_shorts.cli import main
from history_shorts.compose import SlideContext, render_slide
from history_shorts.config import Script, Theme, load_script
from history_shorts.ffmpeg import find_ffmpeg
from history_shorts.layout import REGIONS
from history_shorts.living.depth import scene_layers
from history_shorts.living.planes import build_stack, recompose
from history_shorts.living.types import ScenePlane
from history_shorts.render import scene_expander
from history_shorts.scene_config import ImagePlaneLayer

VISUAL = REGIONS["visual"]
W, H = int(VISUAL.width), int(VISUAL.height)
FAR_ROWS, MID_ROWS, NEAR_ROWS = slice(0, 300), slice(300, 560), slice(560, H)
Gray = npt.NDArray[np.float64]


def _texture(seed: int) -> npt.NDArray[np.uint8]:
    """Smooth random colour blobs: rich in structure at every scale, so shifts are measurable."""
    rng = np.random.default_rng(seed)
    small = (rng.random((23, 20, 3)) * 255).astype(np.uint8)
    big = Image.fromarray(small).resize((W, H), Image.Resampling.BICUBIC)
    return np.asarray(big, dtype=np.uint8)


def _write_planes(folder: Path) -> dict[str, str]:
    """Three RGBA planes of one picture: far is everything, mid and near are bands."""
    out = {}
    for name, rows, seed in (("far", FAR_ROWS, 1), ("mid", MID_ROWS, 2), ("near", NEAR_ROWS, 3)):
        rgba = np.zeros((H, W, 4), dtype=np.uint8)
        rgba[..., :3] = _texture(seed)
        rgba[..., 3] = 255 if name == "far" else 0
        rgba[rows, :, 3] = 255
        Image.fromarray(rgba, "RGBA").save(folder / f"{name}.png")
        out[name] = f"{name}.png"
    return out


def _script(folder: Path, **slide: Any) -> Path:
    planes = _write_planes(folder)
    layer = {"type": "image", "file": "far.png", "kind": "illustration", "planes": planes}
    body = {"title": "Ảnh", "duration": 2, "living": True, "scene": {"layers": [layer]}, **slide}
    data = {"schema_version": "2.5", "title": "T", "sources": ["Nguồn"], "slides": [body]}
    path = folder / "script.json"
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return path


def _ctx(script: Script, theme: Theme) -> SlideContext:
    style, draw = scene_expander(script.slides[0], theme)
    return SlideContext(script, theme, 0, style, draw, False, None)


def test_image_planes_one_scene_plane_per_depth(tmp_path: Path, theme: Theme) -> None:
    script, _ = load_script(_script(tmp_path))
    ctx = _ctx(script, theme)
    layers, depths = scene_layers(script.slides[0], theme)
    # the image layer is expanded into one ImagePlaneLayer per plane, in far-mid-near order
    assert [type(layer) for layer in layers] == [ImagePlaneLayer] * 3
    assert depths == ("far", "mid", "near")
    stack = build_stack(ctx, layers, depths, animated=False)
    planes = [p for p in stack.scene if isinstance(p, ScenePlane)]
    assert [p.depth for p in planes] == ["far", "mid", "near"]
    assert [p.layer_indices for p in planes] == [(0,), (1,), (2,)]
    assert planes[0].opaque and not planes[1].opaque and not planes[2].opaque
    # the far plane carries the ground: opaque everywhere, even outside the picture
    assert planes[0].rgba[..., 3].min() == 1.0
    assert planes[1].rgba[int(VISUAL.y0) + 10, 540, 3] == 0.0  # mid is empty above its band


def test_first_frame_matches_preview(tmp_path: Path, theme: Theme) -> None:
    script, _ = load_script(_script(tmp_path, particles="none"))
    ctx = _ctx(script, theme)
    layers, depths = scene_layers(script.slides[0], theme)
    stack = build_stack(ctx, layers, depths)
    first = np.asarray(np.rint(recompose(stack) * 255), dtype=np.uint8)
    still = np.asarray(render_slide(ctx), dtype=np.uint8)
    assert region_delta_e(first, still, {"visual": VISUAL})["visual"] <= 2


def _frame(video: Path, t: float) -> npt.NDArray[np.uint8]:
    target = video.with_name(f"f_{t:.3f}.png")
    info = find_ffmpeg()
    subprocess.run(
        [str(info.ffmpeg), "-hide_banner", "-loglevel", "error", "-y", "-ss", f"{t:.3f}",
         "-i", str(video), "-frames:v", "1", str(target)],
        check=True,
    )  # fmt: skip
    return np.asarray(Image.open(target).convert("RGB"))


def _render(folder: Path, name: str, **slide: Any) -> Path:
    out = folder / f"{name}.mp4"
    assert main(["render", "--script", str(_script(folder, **slide)), "--out", str(out)]) == 0
    return out


def _luma(frame: npt.NDArray[np.uint8], rows: slice) -> Gray:
    return np.asarray(frame[rows].mean(axis=-1), dtype=np.float64)


def _horizontal_shift(a: Gray, b: Gray) -> float:
    """Optical shift (px, signed) of ``b`` against ``a`` by phase correlation over x."""
    win = np.hanning(a.shape[0])[:, None] * np.hanning(a.shape[1])[None, :]
    fa, fb = np.fft.fft2((a - a.mean()) * win), np.fft.fft2((b - b.mean()) * win)
    cross = fb * np.conj(fa)
    corr = np.fft.ifft2(cross / np.maximum(np.abs(cross), 1e-9)).real
    _, dx = np.unravel_index(int(np.argmax(corr)), corr.shape)
    return float(dx if dx <= a.shape[1] // 2 else dx - a.shape[1])


@pytest.mark.ffmpeg
@requires_ffmpeg
def test_near_moves_more_than_far(tmp_path: Path) -> None:
    video = _render(tmp_path, "pan", motion="pan_right", particles="none")
    a, b = _frame(video, 0.35), _frame(video, 1.8)
    top = int(VISUAL.y0)
    far = slice(top + 40, top + 240)  # picture rows 40-240: only the far plane is opaque here
    near = slice(top + 600, top + 820)  # picture rows 600-820: the near plane covers it
    shift_far = abs(_horizontal_shift(_luma(a, far), _luma(b, far)))
    shift_near = abs(_horizontal_shift(_luma(a, near), _luma(b, near)))
    assert shift_far > 0
    assert shift_near > shift_far + 5


@pytest.mark.ffmpeg
@requires_ffmpeg
def test_image_planes_cover_region_under_motion(tmp_path: Path, theme: Theme) -> None:
    sfx = [{"sound": "gong", "at": 0.3, "shake": True}]
    video = _render(tmp_path, "zoom", motion="zoom_out", particles="none", sfx=sfx)
    script, _ = load_script(tmp_path / "script.json")
    ctx = _ctx(script, theme)
    layers, depths = scene_layers(script.slides[0], theme)
    stack = build_stack(ctx, layers, depths)
    # composited alpha of the scene planes inside the picture region (less the feathered
    # top and bottom edges, where the ground shows through by design)
    f = theme.image.feather_px
    rows = slice(int(VISUAL.y0) + f, int(VISUAL.y1) - f)
    uncovered = np.ones((rows.stop - rows.start, W), dtype=np.float32)
    for plane in stack.scene:
        assert isinstance(plane, ScenePlane)
        uncovered *= 1 - plane.rgba[rows, int(VISUAL.x0) : int(VISUAL.x1), 3]
    assert float(uncovered.max()) == 0.0
    # and no frame shows the empty (black) padding inside the region
    inner = (slice(int(VISUAL.y0) + f, int(VISUAL.y1) - f), slice(int(VISUAL.x0), int(VISUAL.x1)))
    for t in (0.2, 0.4, 0.7, 1.2, 1.8):
        frame = _frame(video, t)[inner]
        assert int(((frame <= 2).all(axis=-1)).sum()) == 0, t


# --- a framed photo stays inside the chrome's inner frame under motion (final review) -------

PHOTO_RGB = (40, 200, 60)


def _photo_script(folder: Path, slides: list[dict[str, Any]]) -> Path:
    Image.new("RGB", (1200, 900), PHOTO_RGB).save(folder / "photo.png")
    layer = {"type": "image", "file": "photo.png", "kind": "photo", "credit": "Ảnh: Bảo tàng"}
    body = [
        {"title": "Ảnh", "duration": 2, "living": True, "particles": "none",
         "scene": {"layers": [layer]}, **slide}
        for slide in slides
    ]  # fmt: skip
    data = {"schema_version": "2.5", "title": "T", "sources": ["Nguồn"], "slides": body}
    path = folder / "script.json"
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return path


def _green_box(frame: npt.NDArray[np.uint8]) -> tuple[int, int, int, int]:
    px = frame.astype(np.int16)
    r, g, b = px[..., 0], px[..., 1], px[..., 2]
    green = (g > 40) & (g > 2 * r) & (g > 2 * b)  # also while a slide fades in or out
    ys, xs = np.nonzero(green)
    assert len(xs) > 10_000, "the photo is not on screen"
    return int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1


@pytest.mark.ffmpeg
@requires_ffmpeg
def test_framed_photo_stays_inside_chrome_frame(tmp_path: Path, theme: Theme) -> None:
    from history_shorts import chrome

    shake = [{"sound": "gong", "at": 0.4, "shake": True}]
    slides = [
        {"motion": "push_in", "sfx": shake},
        {"motion": "pan_left"},
        {"motion": "continue", "sfx": shake},
        {"motion": "pan_down"},
    ]
    out = tmp_path / "framed.mp4"
    assert (
        main(["render", "--script", str(_photo_script(tmp_path, slides)), "--out", str(out)]) == 0
    )
    # the photo's outer frame line spans this far past the photo itself
    spec = theme.image
    lines = spec.frame_width / 3 + spec.frame_gap + spec.frame_width
    inner = chrome.FRAME_INNER_INSET + chrome.FRAME_INNER_WIDTH / 2
    for t in [2 * k + dt for k in range(len(slides)) for dt in (0.35, 0.8, 1.25, 1.65)]:
        x0, y0, x1, y1 = _green_box(_frame(out, t))
        assert x0 - lines > inner and x1 + lines < 1080 - inner, (t, x0, x1)
        assert y0 - lines >= VISUAL.y0 and y1 + lines <= VISUAL.y1, (t, y0, y1)


@pytest.mark.ffmpeg
@requires_ffmpeg
def test_moving_photo_leaves_no_dark_ghost(tmp_path: Path, theme: Theme) -> None:
    """The ground a moving photo uncovers keeps its sheen (no darker trail of its box)."""
    from history_shorts.image_config import slide_images
    from history_shorts.scene.image import frame_layout

    slides = [{"motion": "pan_left"}, {"motion": "continue"}]
    script_path = _photo_script(tmp_path, slides)
    out = tmp_path / "ghost.mp4"
    assert main(["render", "--script", str(script_path), "--out", str(out)]) == 0
    script, _ = load_script(script_path)
    box = frame_layout(slide_images(script.slides[1])[0], theme).box
    spec = theme.image
    lines = spec.frame_width / 3 + spec.frame_gap + spec.frame_width
    frame = _frame(out, 2 + 1.65)  # late in the continued pan: the photo has moved right
    x0 = _green_box(frame)[0]
    rows = slice(int(box.y0) + 40, int(box.y1) - 40)
    uncovered = slice(int(box.x0) + 2, int(x0 - lines) - 4)  # inside the first-frame box
    assert uncovered.stop - uncovered.start >= 8, (box.x0, x0)
    beside = slice(int(box.x0) - 50, int(box.x0) - 20)  # ground left of it, never photo
    trail = frame[rows, uncovered].astype(np.float64).mean(axis=(0, 1))
    ground = frame[rows, beside].astype(np.float64).mean(axis=(0, 1))
    assert float(np.abs(trail - ground).max()) <= 3, (trail, ground)
