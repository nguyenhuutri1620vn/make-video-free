"""Contact sheets of animated shots for ``render --preview`` (M14, schema 2.6).

One PNG per shot: a grid of small frames taken at each slide start and each move end, each
labelled with its time in seconds. Frames come from ``frame_at``, so they are the pictures
the video shows (joins and tones included). Shots are opened one sheet at a time, as the
video opens them (``LazyShots``): only a sheet's shot and the one before it stay in memory.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from pathlib import Path
from typing import Final

from PIL import Image, ImageDraw

from history_shorts.config import Theme
from history_shorts.ffmpeg import VIDEO_SIZE as FRAME_SIZE
from history_shorts.render import write_png
from history_shorts.shots.bake import BakedShot
from history_shorts.shots.timeline import ShotSpan
from history_shorts.shots.transitions import LazyShots, frame_at
from history_shorts.text import font

SHEET_COLUMNS: Final = 4
THUMB_WIDTH: Final = 270  # a quarter of the 1080 px frame
LABEL_SIZE: Final = 20  # px, the theme's subtitle font
LABEL_HEIGHT: Final = 32
GAP: Final = 8
SHEETS_DIR: Final = "shots"


def sample_times(span: ShotSpan, fps: int) -> list[float]:
    """Slide starts and move ends of ``span``, on whole frames inside the shot, sorted."""
    last = span.end - 1 / fps
    raw = [*span.slide_starts, *(m.end for m in span.moves)]
    frames = {round(min(max(t, span.start), last) * fps) for t in raw}
    return [frame / fps for frame in sorted(frames)]


def _thumb(rgb: bytes) -> Image.Image:
    image = Image.frombytes("RGB", FRAME_SIZE, rgb)
    height = round(FRAME_SIZE[1] * THUMB_WIDTH / FRAME_SIZE[0])
    return image.resize((THUMB_WIDTH, height), Image.Resampling.LANCZOS)


def _sheet(thumbs: Sequence[tuple[float, Image.Image]], theme: Theme) -> Image.Image:
    cols = min(SHEET_COLUMNS, len(thumbs))
    rows = math.ceil(len(thumbs) / cols)
    cell_w = THUMB_WIDTH + GAP
    cell_h = thumbs[0][1].height + LABEL_HEIGHT + GAP
    sheet = Image.new("RGB", (cols * cell_w + GAP, rows * cell_h + GAP), theme.palette["black"])
    draw = ImageDraw.Draw(sheet)
    label_font = font(theme.fonts.subtitle, LABEL_SIZE)
    for n, (t, thumb) in enumerate(thumbs):
        x, y = GAP + (n % cols) * cell_w, GAP + (n // cols) * cell_h
        sheet.paste(thumb, (x, y))
        draw.text(
            (x + 4, y + thumb.height + 4),
            f"t={t:.1f}s",
            font=label_font,
            fill=theme.palette["gold_lt"],
        )
    return sheet


def contact_sheets(
    spans: list[ShotSpan], baked: list[BakedShot], theme: Theme, out_dir: Path
) -> list[Path]:
    """Write ``<out_dir>/shots/<shot id>.png`` for every span and return the paths."""
    target = out_dir / SHEETS_DIR
    target.mkdir(parents=True, exist_ok=True)
    shots = LazyShots(baked, spans, theme)
    paths: list[Path] = []
    for span in spans:
        times = sample_times(span, theme.video.fps)
        thumbs = [(t, _thumb(frame_at(shots, spans, t))) for t in times]
        path = target / f"{span.shot.id}.png"
        write_png(_sheet(thumbs, theme), path)
        paths.append(path)
    return paths
