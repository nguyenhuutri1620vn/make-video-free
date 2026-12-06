"""M14: animated shots encoded in worker processes, joined by stream copy, muxed (Task 8)."""

from __future__ import annotations

import json
import pickle
import subprocess
import tempfile
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from conftest import requires_ffmpeg

from history_shorts.config import load_script
from history_shorts.errors import FfmpegFailed, Issues, ValidationFailed
from history_shorts.ffmpeg import FfmpegInfo, find_ffmpeg, probe
from history_shorts.shots import encode
from history_shorts.shots.encode import frame_ranges, render_shots
from history_shorts.video import RenderOptions, partial_path

STUB_INFO = FfmpegInfo(Path("ffmpeg"), Path("ffprobe"), (8, 1))  # never run
DURATIONS = [1.0, 1.0]  # 60 frames at the theme's 30 fps
SEGMENT_SECONDS = 0.5  # several segments in 2 s, so jobs=3 really splits the work
TURTLE = {"type": "artwork", "name": "turtle", "x": 600, "y": 1000, "scale": 0.5, "id": "turtle"}
KAME = {**TURTLE, "x": 400, "y": 800, "id": "kame"}
RIVER = {"type": "river", "y": 900, "height": 120}


def _write_script(root: Path, slides: list[dict[str, Any]]) -> Any:
    data = {
        "schema_version": "2.6",
        "title": "Thử mã hoá",
        "sources": ["Nguồn thử nghiệm"],
        "shots": {
            "a": {"scene": {"layers": [dict(TURTLE)]}},
            "b": {"scene": {"layers": [RIVER, dict(KAME)]}, "transition": "dissolve"},
        },
        "slides": slides,
    }
    root.mkdir(parents=True, exist_ok=True)
    path = root / "script.json"
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    script, _ = load_script(path)
    return script


def _two_shots(root: Path) -> Any:
    return _write_script(
        root,
        [
            {
                "title": "Mở đầu",
                "shot": "a",
                "moves": [{"actor": "turtle", "at": 0.1, "for": 0.6, "to": {"x": 500}}],
            },
            {"title": "Tiếp theo", "shot": "b"},
        ],
    )


def framemd5(video: Path) -> list[str]:
    """One hash per decoded video frame (comment lines dropped)."""
    info = find_ffmpeg()
    cmd = [str(info.ffmpeg), "-v", "error", "-i", str(video), "-map", "0:v", "-f", "framemd5", "-"]
    result = subprocess.run(cmd, capture_output=True, text=True, check=True)
    return [line for line in result.stdout.splitlines() if line and not line.startswith("#")]


# ---------------------------------------------------------------- pure helpers


@pytest.mark.parametrize(("total", "size"), [(0, 5), (1, 5), (60, 15), (61, 15), (7, 1), (9, 100)])
def test_frame_ranges_cover_all_frames_once(total: int, size: int) -> None:
    ranges = frame_ranges(total, size)
    covered = [i for first, stop in ranges for i in range(first, stop)]
    assert covered == list(range(total))
    assert all(0 < stop - first <= size for first, stop in ranges)


def test_frame_ranges_rejects_bad_size() -> None:
    with pytest.raises(ValueError, match="size"):
        frame_ranges(10, 0)


def test_segment_frames_whole_and_independent_of_jobs() -> None:
    assert encode.segment_frames(30) == round(encode.SEGMENT_SECONDS * 30)
    assert encode.segment_frames(1) >= 1


def test_ffmpeg_failed_survives_the_process_boundary() -> None:
    error = pickle.loads(pickle.dumps(FfmpegFailed(["ffmpeg", "-i", "x"], "boom")))
    assert isinstance(error, FfmpegFailed)
    assert error.command == ["ffmpeg", "-i", "x"] and error.stderr_tail == "boom"


def test_validation_failed_survives_the_process_boundary() -> None:
    issues = Issues()
    issues.error("s.json", "slides[0]", "bad")
    error = pickle.loads(pickle.dumps(ValidationFailed(issues)))
    assert isinstance(error, ValidationFailed) and error.issues.items == issues.items


def test_timeline_errors_abort_before_baking(
    tmp_path: Path, theme: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    script = _write_script(
        tmp_path / "s",
        [
            {
                "title": "Một",
                "shot": "a",
                "moves": [{"actor": "turtle", "for": 1.5, "to": {"x": 500}}],
            },
            {
                "title": "Hai",
                "shot": "a",
                "moves": [{"actor": "turtle", "for": 0.5, "to": {"x": 700}}],
            },
        ],
    )
    root = tmp_path / "tmproot"
    root.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(root))
    baked: list[Any] = []
    monkeypatch.setattr(encode, "bake_shot", lambda *a, **k: baked.append(a))
    out = tmp_path / "v.mp4"
    with pytest.raises(ValidationFailed) as caught:
        render_shots(STUB_INFO, script, theme, DURATIONS, RenderOptions(out, None), {})
    assert any("overlap" in issue.message for issue in caught.value.issues.errors)
    assert baked == [] and not out.exists() and list(root.iterdir()) == []


# ---------------------------------------------------------------- end to end


@pytest.fixture(scope="module")
def renders(tmp_path_factory: pytest.TempPathFactory, theme: Any) -> Iterator[Callable[..., Any]]:
    """Render the 2-shot fixture once per (jobs, take); returns (video, timings, seconds)."""
    root = tmp_path_factory.mktemp("encode")
    script = _two_shots(root / "script")
    cache: dict[tuple[int, int], tuple[Path, dict[str, float], float]] = {}

    def render(jobs: int, take: int = 0) -> tuple[Path, dict[str, float], float]:
        if (jobs, take) not in cache:
            out = root / f"jobs{jobs}_{take}" / "video.mp4"
            timings: dict[str, float] = {}
            started = time.perf_counter()
            with pytest.MonkeyPatch.context() as patch:
                patch.setattr(encode, "SEGMENT_SECONDS", SEGMENT_SECONDS)
                opts = RenderOptions(out=out, music=None, jobs=jobs)
                result = render_shots(find_ffmpeg(), script, theme, DURATIONS, opts, timings)
            assert result == out
            cache[jobs, take] = (out, timings, time.perf_counter() - started)
        return cache[jobs, take]

    yield render


@pytest.mark.ffmpeg
@requires_ffmpeg
def test_render_shots_writes_video_and_timings(renders: Callable[..., Any]) -> None:
    out, timings, seconds = renders(1)
    result = probe(find_ffmpeg(), out)
    assert (result.width, result.height) == (1080, 1920)
    assert result.duration == pytest.approx(sum(DURATIONS), abs=0.05)
    assert set(timings) >= {"bake", "frames", "concat", "mux"}
    assert len(framemd5(out)) == round(sum(DURATIONS) * 30)
    assert not partial_path(out).exists()
    print(f"jobs=1 wall {seconds:.2f}s timings {timings}")


@pytest.mark.ffmpeg
@requires_ffmpeg
def test_each_segment_starts_on_a_keyframe(renders: Callable[..., Any]) -> None:
    out, _, _ = renders(1)
    info = find_ffmpeg()
    cmd = [
        str(info.ffprobe), "-v", "error", "-select_streams", "v",
        "-show_entries", "frame=key_frame", "-of", "csv=p=0", str(out),
    ]  # fmt: skip
    flags = subprocess.run(cmd, capture_output=True, text=True, check=True).stdout.split()
    keys = [i for i, flag in enumerate(flags) if flag.startswith("1")]
    assert keys == [0, 15, 30, 45]  # SEGMENT_SECONDS 0.5 at 30 fps


@pytest.mark.ffmpeg
@requires_ffmpeg
def test_jobs_do_not_change_frames(renders: Callable[..., Any]) -> None:
    one, _, seconds_1 = renders(1)
    three, timings, seconds_3 = renders(3)
    assert framemd5(one) == framemd5(three)
    print(f"jobs=1 wall {seconds_1:.2f}s, jobs=3 wall {seconds_3:.2f}s timings {timings}")


@pytest.mark.ffmpeg
@requires_ffmpeg
def test_render_twice_identical(renders: Callable[..., Any]) -> None:
    first, _, _ = renders(3)
    second, _, _ = renders(3, take=1)
    assert framemd5(first) == framemd5(second)
    assert first.read_bytes() == second.read_bytes()


@pytest.mark.ffmpeg
@requires_ffmpeg
def test_failure_leaves_no_partial_and_no_temp(
    tmp_path: Path, theme: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    script = _write_script(tmp_path / "s", [{"title": "Một", "shot": "a"}])
    root = tmp_path / "tmproot"
    root.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(root))

    def broken_mux(*args: Any, **kwargs: Any) -> None:
        partial_path(out).write_bytes(b"half")
        raise FfmpegFailed(["ffmpeg"], "mux broke")

    monkeypatch.setattr(encode, "mux_video", broken_mux)
    out = tmp_path / "v.mp4"
    out.write_bytes(b"previous")
    with pytest.raises(FfmpegFailed, match="mux broke"):
        render_shots(find_ffmpeg(), script, theme, [0.2], RenderOptions(out, None, jobs=2), {})
    assert out.read_bytes() == b"previous"
    assert not partial_path(out).exists()
    assert list(root.iterdir()) == []
