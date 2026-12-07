"""Render report JSON and the sources block (FR-91, FR-92)."""

from __future__ import annotations

import hashlib
import json
import os
import platform
from collections.abc import Mapping, Sequence
from pathlib import Path

from history_shorts.audio import AudioPlan
from history_shorts.config import Script, Source, Theme
from history_shorts.errors import Issue
from history_shorts.ffmpeg import FfmpegInfo
from history_shorts.shots.timeline import ShotSpan
from history_shorts.video import RenderOptions

REPORT_SUFFIX = ".report.json"
DEV_VERSION = "dev"


def _source_line(number: int, source: Source) -> str:
    kind = f"({source.type}) " if source.type else ""
    return f"[{number}] {kind}{source.text}"


def sources_block(script: Script) -> str:
    """``Sources:`` then ``[n] (type) text`` lines, ready to paste into a caption; ``""`` if
    none. The ``(type)`` part appears only for sources that give a type."""
    if not script.sources:
        return ""
    lines = ["Sources:", *(_source_line(n, s) for n, s in enumerate(script.sources, start=1))]
    return "\n".join(lines)


def report_path(out: Path) -> Path:
    """``<out stem>.report.json`` next to the video."""
    return out.with_name(out.stem + REPORT_SUFFIX)


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _relative(path: Path, base: Path) -> str:
    try:
        return Path(os.path.relpath(path, base)).as_posix()
    except ValueError:  # different drive on Windows
        return path.as_posix()


def _versions(info: FfmpegInfo) -> dict[str, str]:
    import cairo
    import numpy
    import PIL
    import scipy

    ffmpeg_version = ".".join(map(str, info.version)) if info.version else DEV_VERSION
    return {
        "python": platform.python_version(),
        "pycairo": str(cairo.version),
        "cairo": str(cairo.cairo_version_string()),
        "numpy": str(numpy.__version__),
        "scipy": str(scipy.__version__),
        "Pillow": str(PIL.__version__),
        "ffmpeg": ffmpeg_version,
    }


def _slide_rows(slides: Sequence[Path], durations: Sequence[float], base: Path) -> list[object]:
    return [
        {"index": number, "duration": round(seconds, 3), "png": _relative(png, base)}
        for number, (png, seconds) in enumerate(zip(slides, durations, strict=True), start=1)
    ]


def _plain_slide_rows(durations: Sequence[float]) -> list[object]:
    """Slide rows of an animated-shot render: there are no slide PNGs."""
    return [
        {"index": number, "duration": round(seconds, 3)}
        for number, seconds in enumerate(durations, start=1)
    ]


def _shot_rows(spans: Sequence[ShotSpan]) -> list[object]:
    """One row per shot: its id, absolute span, 1-based slide numbers and entry transition."""
    return [
        {
            "id": span.shot.id,
            "start": round(span.start, 3),
            "end": round(span.end, 3),
            "slides": [index + 1 for index in span.slides],
            "transition": span.shot.transition.kind,
        }
        for span in spans
    ]


def _audio_section(plan: AudioPlan, durations: Sequence[float], base: Path) -> dict[str, object]:
    """The ``audio`` block (A.1.8): the manifest and, per voiced slide, its voice and length."""
    return {
        "manifest": _relative(plan.manifest.path, base),
        "manifest_sha256": plan.manifest.sha256,
        "slides": [
            {
                "id": voice.slide_id,
                "voice_file": _relative(voice.path, base),
                "voice_seconds": round(voice.seconds, 3),
                "duration": round(durations[voice.slide_index], 3),
            }
            for voice in plan.voices
        ],
    }


def build_report(
    script: Script,
    theme: Theme,
    opts: RenderOptions,
    durations: Sequence[float],
    slides: Sequence[Path],
    timings: Mapping[str, float],
    warnings: Sequence[Issue | str],
    info: FfmpegInfo,
    audio: AudioPlan | None = None,
    spans: Sequence[ShotSpan] | None = None,
) -> dict[str, object]:
    """Everything needed to reproduce and audit a render. PNG paths are relative to the
    report's directory; ``timings`` are seconds per phase. ``audio`` adds the narration block;
    ``spans`` (an animated-shot render, which writes no slide PNGs) adds the ``shots`` list."""
    base = opts.out.parent
    data: dict[str, object] = {
        "script_sha256": _sha256(script.path),
        "theme_sha256": _sha256(theme.path),
        "music_sha256": _sha256(opts.music) if opts.music is not None else None,
        "slides": _plain_slide_rows(durations)
        if spans is not None
        else _slide_rows(slides, durations, base),
        "total_duration": round(sum(durations), 3),
        "warnings": [w.format() if isinstance(w, Issue) else w for w in warnings],
        "versions": _versions(info),
        "timings": {name: round(seconds, 3) for name, seconds in timings.items()},
        "sources": [{"text": s.text, "type": s.type} for s in script.sources],
    }
    if spans is not None:
        data["shots"] = _shot_rows(spans)
    if audio is not None:
        data["audio"] = _audio_section(audio, durations, base)
    if opts.sfx_volume != 1:
        data["sfx_volume"] = opts.sfx_volume  # applied on top of every effect's gain_db
    if opts.synth:
        data["synth_sfx"] = [
            {
                "slide": script.slides[job.slide_index].id,
                "sound": job.name,
                "at_ms": job.delay_ms,
                "gain_db": job.gain_db,
                "auto": job.auto,
            }
            for job in opts.synth
        ]
    return data


def write_report(out: Path, data: Mapping[str, object]) -> Path:
    """Write ``<out stem>.report.json`` atomically (UTF-8, sorted keys) and return its path."""
    target = report_path(out)
    tmp = target.with_name(target.name + ".tmp")
    text = json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, target)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    return target
