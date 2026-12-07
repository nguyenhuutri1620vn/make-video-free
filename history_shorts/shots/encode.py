"""Encode a script of animated shots (M14): bake, render frames in workers, join, mux.

Every shot is baked in the calling process under a temp directory. The frames
``[0, round(sum(durations) * fps))`` (the timeline's ``frame_count``; durations are whole
frames) are cut into segments of ``SEGMENT_SECONDS`` (whole frames); frame ``i`` shows time
``i / fps``. Each segment is piped as RGB24 into its own FFmpeg, whose first frame is a
keyframe (x264 may add scene-cut keyframes inside), so the segments join exactly by stream
copy. ``mux_video`` then adds the audio as for slide videos, and ``opts.out`` is written
atomically, as ``video.assemble`` does.

Segment boundaries and libx264's thread count never depend on ``opts.jobs``: the encoded
pictures (and so the decoded frames) are the same for any number of workers. ``opts.jobs``
only sets how many ``spawn`` worker processes encode segments at once. A worker gets only
picklable inputs (paths, durations, the baked shots), reloads the script and theme from
their files, checks they still match what the render started from (the in-process path runs
the same check), rebuilds the timeline and opens only the shots it shows (``ShotFrames`` is
not thread-safe, so one set per process). On Ctrl-C the workers are terminated; a terminated
worker kills its FFmpeg before it exits, so nothing writes into the temp directory once it
is being removed.
"""

from __future__ import annotations

import dataclasses
import hashlib
import logging
import multiprocessing
import os
import signal
import tempfile
import time
from collections.abc import Iterator, Sequence
from concurrent.futures import FIRST_EXCEPTION, Future, ProcessPoolExecutor, wait
from dataclasses import dataclass
from pathlib import Path
from types import FrameType
from typing import Final, NoReturn, overload

from history_shorts import ffmpeg
from history_shorts.config import Script, Theme, load_script, load_theme
from history_shorts.errors import Issue, Issues, ValidationFailed
from history_shorts.ffmpeg import FfmpegInfo
from history_shorts.shots.bake import BakedShot, bake_shot
from history_shorts.shots.characters import character_issues
from history_shorts.shots.composite import ShotFrames
from history_shorts.shots.timeline import ShotSpan, build_timeline
from history_shorts.shots.transitions import frame_at, frame_count, match_issues, open_shot
from history_shorts.video import TEMP_PREFIX, RenderOptions, drop_temp, mux_video, partial_path

log = logging.getLogger(__name__)

SEGMENT_SECONDS: Final = 4.0  # frames per segment, in seconds (whole frames, at least one)
SEGMENT_THREADS: Final = 2  # libx264 threads per segment: fixed, its output depends on it


def frame_ranges(total: int, size: int) -> list[tuple[int, int]]:
    """``[first, stop)`` ranges of at most ``size`` frames covering ``[0, total)`` once."""
    if size < 1:
        raise ValueError(f"segment size must be at least 1 frame, got {size}")
    return [(first, min(first + size, total)) for first in range(0, total, size)]


def segment_frames(fps: int) -> int:
    """Frames per segment at ``fps``."""
    return max(round(SEGMENT_SECONDS * fps), 1)


@dataclass(frozen=True, slots=True)
class _Segment:
    first: int
    stop: int
    out: Path


@dataclass(frozen=True, slots=True)
class _Job:
    """What a worker process needs: picklable, small (the baked shots are paths)."""

    info: FfmpegInfo
    script_path: Path
    theme_path: Path
    fingerprint: str
    durations: tuple[float, ...]
    baked: tuple[BakedShot, ...]
    verbose: bool


def _fingerprint(script: Script, theme: Theme) -> str:
    """A digest of the parsed script and theme (their ``repr`` is stable across processes)."""
    return hashlib.sha256(repr((script, theme)).encode("utf-8")).hexdigest()


def _picklable(shot: BakedShot) -> BakedShot:
    """``shot`` with plain dicts for its read-only mappings (``mappingproxy`` won't pickle)."""
    return dataclasses.replace(
        shot, sprites=dict(shot.sprites), params=dict(shot.params), poses=dict(shot.poses)
    )


class _Shots(Sequence[ShotFrames]):
    """Every shot of the script, opened when first shown; frames go forward in time, so only
    the shot asked for and the one before it (a join reads both) stay open."""

    def __init__(self, baked: Sequence[BakedShot], spans: Sequence[ShotSpan], theme: Theme):
        if len(baked) != len(spans):
            raise ValueError(f"{len(baked)} baked shots for {len(spans)} spans")
        self.baked, self.spans, self.theme = baked, spans, theme
        self.open: dict[int, ShotFrames] = {}

    def __len__(self) -> int:
        return len(self.spans)

    @overload
    def __getitem__(self, index: int) -> ShotFrames: ...

    @overload
    def __getitem__(self, index: slice) -> Sequence[ShotFrames]: ...

    def __getitem__(self, index: int | slice) -> ShotFrames | Sequence[ShotFrames]:
        if isinstance(index, slice):
            return [self[i] for i in range(len(self))[index]]
        index = range(len(self))[index]  # negative indices and bounds as a list
        if index not in self.open:
            for stale in [k for k in self.open if k not in (index, index - 1)]:
                del self.open[stale]
            self.open[index] = open_shot(self.baked, self.spans, self.theme, index)
        return self.open[index]


def _frames(shots: _Shots, segment: _Segment, fps: int) -> Iterator[bytes]:
    for i in range(segment.first, segment.stop):
        yield frame_at(shots, shots.spans, i / fps)


def _encode_segment(
    info: FfmpegInfo, shots: _Shots, segment: _Segment, theme: Theme, verbose: bool
) -> None:
    fps = theme.video.fps
    cmd = ffmpeg.rawvideo_segment_cmd(
        info,
        segment.out,
        fps,
        theme.video.crf,
        gop=segment.stop - segment.first,
        threads=SEGMENT_THREADS,
    )
    stderr = segment.out.with_suffix(".log")
    ffmpeg.run_piped(cmd, _frames(shots, segment, fps), stderr, verbose=verbose)


def reloaded(script_path: Path, theme_path: Path, fingerprint: str) -> tuple[Script, Theme]:
    """The script and theme read again from their files; ``ValidationFailed`` (exit code 3)
    when they no longer match ``fingerprint``, the render's own parsed script and theme."""
    script, _ = load_script(script_path)
    theme, _ = load_theme(theme_path)
    if _fingerprint(script, theme) != fingerprint:
        issues = Issues()
        issues.error(
            script_path.name,
            "(file)",
            f"{script_path} or {theme_path} changed since the render started; render again",
        )
        raise ValidationFailed(issues)
    return script, theme


# One worker's opened shots, keyed by the job's fingerprint (a worker serves one render).
_WORKER_STATE: dict[str, tuple[_Shots, Theme]] = {}
_EXIT_TERMINATED: Final = 128 + signal.SIGTERM
_in_segment = False  # whether this worker is encoding (SIGTERM must kill FFmpeg first)


class _Terminated(BaseException):
    """Raised in a worker by SIGTERM so ``run_piped`` kills and reaps its FFmpeg."""


def _on_sigterm(signum: int, frame: FrameType | None) -> None:
    if _in_segment:
        raise _Terminated
    os._exit(_EXIT_TERMINATED)


def _init_worker() -> None:
    signal.signal(signal.SIGTERM, _on_sigterm)


def _worker_state(job: _Job) -> tuple[_Shots, Theme]:
    state = _WORKER_STATE.get(job.fingerprint)
    if state is None:
        script, theme = reloaded(job.script_path, job.theme_path, job.fingerprint)
        spans, _ = build_timeline(script, job.durations, theme.animation, theme.video.fps)
        _WORKER_STATE.clear()
        state = _WORKER_STATE[job.fingerprint] = (_Shots(job.baked, spans, theme), theme)
    return state


def _worker(job: _Job, segment: _Segment) -> None:
    """Encode one segment in a worker process (a top-level function: ``spawn`` pickles it).
    Terminated mid-segment, the worker exits right after ``run_piped`` reaped its FFmpeg."""
    global _in_segment
    shots, theme = _worker_state(job)
    _in_segment = True
    try:
        _encode_segment(job.info, shots, segment, theme, job.verbose)
    except _Terminated:
        _exit_now()
    finally:
        _in_segment = False


def _exit_now() -> NoReturn:
    os._exit(_EXIT_TERMINATED)


def _raise_first_failure(futures: list[Future[None]]) -> None:
    for future in futures:
        if not future.cancelled() and (error := future.exception()) is not None:
            raise error


def _stop_workers(pool: ProcessPoolExecutor, futures: list[Future[None]]) -> None:
    """Cancel what has not started, terminate every worker and wait for each to exit. A
    worker kills and reaps its FFmpeg before exiting, so once this returns nothing writes
    into the temp directory. Repeated Ctrl-C cannot cut the wait short."""
    for future in futures:
        future.cancel()
    processes = list(pool._processes.values())  # noqa: SLF001 (no public way to terminate)
    for process in processes:
        if process.is_alive():
            process.terminate()
    for process in processes:
        while True:
            try:
                process.join()
                break
            except KeyboardInterrupt:
                continue


def _shutdown(pool: ProcessPoolExecutor, futures: list[Future[None]]) -> None:
    """``pool.shutdown`` (running segments finish); a Ctrl-C during it stops the workers."""
    try:
        pool.shutdown(wait=True, cancel_futures=True)
    except BaseException:
        _stop_workers(pool, futures)
        pool.shutdown(wait=True, cancel_futures=True)
        raise


def _encode_parallel(job: _Job, segments: list[_Segment], workers: int) -> None:
    """Segments in ``workers`` spawned processes. On the first failure pending segments are
    cancelled and running ones finish; on Ctrl-C (or any exception here) the workers are
    terminated and waited for. Either way no FFmpeg is left writing into the temp directory
    when this returns. The first failure in segment order is raised."""
    futures: list[Future[None]] = []
    context = multiprocessing.get_context("spawn")
    pool = ProcessPoolExecutor(max_workers=workers, mp_context=context, initializer=_init_worker)
    try:
        futures = [pool.submit(_worker, job, segment) for segment in segments]
        wait(futures, return_when=FIRST_EXCEPTION)
    except BaseException:  # Ctrl-C, even during submission
        _stop_workers(pool, futures)
        pool.shutdown(wait=True, cancel_futures=True)
        raise
    _shutdown(pool, futures)
    _raise_first_failure(futures)


def timeline_issues(
    script: Script, theme: Theme, durations: list[float]
) -> tuple[list[ShotSpan], list[Issue]]:
    """The timeline with every warning and error found building it, checking ``match`` and
    checking moving characters (formation or crew, FR-48 over the shot)."""
    spans, found = build_timeline(script, durations, theme.animation, theme.video.fps)
    return spans, [
        *found,
        *match_issues(spans, theme, script.path.name),
        *character_issues(spans, script, theme),
    ]


def _checked_spans(script: Script, theme: Theme, durations: list[float]) -> list[ShotSpan]:
    """The timeline; its errors and ``match`` errors abort the render (``ValidationFailed``)."""
    fps = theme.video.fps
    spans, issues = timeline_issues(script, theme, durations)
    for issue in issues:
        if issue.severity == "warning":
            log.warning("%s", issue.format())
    if any(issue.severity == "error" for issue in issues):
        raise ValidationFailed(Issues(issues))
    if sum(len(span.slides) for span in spans) != len(script.slides):
        raise ValueError("every slide of an animated render must belong to a shot")
    if spans and frame_count(spans, fps) != total_frames(durations, fps):
        raise ValueError(f"durations must be whole frames at {fps} fps: {durations}")
    return spans


def total_frames(durations: Sequence[float], fps: int) -> int:
    """Frames of the video: ``round(sum(durations) * fps)``, frame ``i`` at ``i / fps``."""
    return round(sum(durations) * fps)


def _bake(spans: list[ShotSpan], script: Script, theme: Theme, root: Path) -> tuple[BakedShot, ...]:
    """Each shot baked under ``root/shot_NN``, told the next span (ruling R15)."""
    fps = theme.video.fps
    return tuple(
        bake_shot(span, script, theme, root / f"shot_{n:02d}", fps, outgoing=after)
        for n, (span, after) in enumerate(zip(spans, [*spans[1:], None], strict=True))
    )


def bake_spans(
    spans: list[ShotSpan], script: Script, theme: Theme, root: Path
) -> tuple[BakedShot, ...]:
    """Bake every shot under ``root`` (the preview shows them without encoding)."""
    return _bake(spans, script, theme, root)


def _run_steps(
    info: FfmpegInfo,
    script: Script,
    theme: Theme,
    durations: list[float],
    spans: list[ShotSpan],
    opts: RenderOptions,
    work: Path,
    timings: dict[str, float],
) -> None:
    started = time.perf_counter()
    baked = _bake(spans, script, theme, work)
    timings["bake"] = time.perf_counter() - started

    started = time.perf_counter()
    fps = theme.video.fps
    total = total_frames(durations, fps)
    segments = [
        _Segment(first, stop, work / f"segment_{n:03d}.mp4")
        for n, (first, stop) in enumerate(frame_ranges(total, segment_frames(fps)))
    ]
    workers = min(opts.jobs, len(segments))
    fingerprint = _fingerprint(script, theme)
    if workers <= 1:
        reloaded(script.path, theme.path, fingerprint)  # the check every worker runs
        shots = _Shots(baked, spans, theme)
        for segment in segments:
            _encode_segment(info, shots, segment, theme, opts.verbose)
    else:
        job = _Job(
            info,
            script.path,
            theme.path,
            fingerprint,
            tuple(durations),
            tuple(_picklable(shot) for shot in baked),
            opts.verbose,
        )
        _encode_parallel(job, segments, workers)
    timings["frames"] = time.perf_counter() - started

    started = time.perf_counter()
    joined = work / "video.mp4"
    list_file = work / "segments.txt"
    list_file.write_text(ffmpeg.concat_list_text([s.out for s in segments]), encoding="utf-8")
    ffmpeg.run(ffmpeg.concat_copy_cmd(info, list_file, joined), verbose=opts.verbose)
    timings["concat"] = time.perf_counter() - started

    started = time.perf_counter()
    mux_video(info, joined, durations, theme, opts, work)
    timings["mux"] = time.perf_counter() - started


def render_shots(
    info: FfmpegInfo,
    script: Script,
    theme: Theme,
    durations: list[float],
    opts: RenderOptions,
    timings: dict[str, float],
) -> Path:
    """Render an animated-shot script to ``opts.out`` and return it.

    ``durations`` are seconds per slide (whole frames, after voice fitting). ``timings``
    receives the seconds spent in ``bake``, ``frames``, ``concat`` and ``mux``. Timeline and
    ``match`` errors raise ``ValidationFailed`` before anything is written. On any exception,
    ``KeyboardInterrupt`` included, the partial file is removed, the temp directory too unless
    ``opts.keep_temp``, and the exception propagates; ``opts.out`` is replaced only on success.
    """
    if len(durations) != len(script.slides):
        raise ValueError(f"{len(script.slides)} slides but {len(durations)} durations")
    spans = _checked_spans(script, theme, durations)
    out = opts.out
    out.parent.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix=TEMP_PREFIX + "shots-"))
    partial = partial_path(out)
    try:
        _run_steps(info, script, theme, durations, spans, opts, work, timings)
        os.replace(partial, out)
    except BaseException:
        partial.unlink(missing_ok=True)
        drop_temp(work, opts.keep_temp)
        raise
    drop_temp(work, opts.keep_temp)
    return out


__all__ = [
    "SEGMENT_SECONDS",
    "SEGMENT_THREADS",
    "bake_spans",
    "frame_ranges",
    "render_shots",
    "segment_frames",
    "timeline_issues",
]
