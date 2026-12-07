"""Absolute timeline of shots from fitted slide durations (M14, spec "Calls" 3 and 5).

Pure functions: slide durations come from the caller (whole frames, after voice fitting);
nothing here reads files. A transition never adds time (A.2.3): shot B starts at its fitted
time and shot A runs on past that start by ``overlap_in`` seconds of B.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from history_shorts.config import AnimationSpec, Script
from history_shorts.errors import Issue
from history_shorts.shots.model import Move, Shot
from history_shorts.video import overlaps

EPS = 1e-6


@dataclass(frozen=True, slots=True)
class AbsMove:
    """A ``Move`` in absolute seconds from the start of the video."""

    move: Move
    start: float
    end: float


@dataclass(frozen=True, slots=True)
class ShotSpan:
    """A shot on the timeline. ``overlap_in`` is how long the previous shot's tail runs into
    this shot's head (0 for a cut and for the first shot)."""

    shot: Shot
    start: float
    end: float
    slides: tuple[int, ...]
    slide_starts: tuple[float, ...]
    moves: tuple[AbsMove, ...]
    overlap_in: float


def _frames(seconds: float, fps: int) -> float:
    return round(seconds * fps) / fps


def _overlap_seconds(spec: AnimationSpec) -> dict[str, float]:
    return {"dissolve": spec.dissolve_s, "match": spec.match_s, "follow": spec.follow_s}


def _slide_overlaps(
    script: Script, durations: Sequence[float], spec: AnimationSpec, fps: int
) -> list[float]:
    """``overlap_in`` of every slide: 0 unless it opens a shot with a moving transition."""
    kinds = ["cut"] * len(durations)
    for index, slide in enumerate(script.slides):
        shot = script.shots.get(slide.shot)
        if shot is None or (index > 0 and script.slides[index - 1].shot == slide.shot):
            continue
        kinds[index] = shot.transition.kind
    result = [0.0] * len(durations)
    for kind, length in _overlap_seconds(spec).items():
        masked = [k if k == kind else "cut" for k in kinds]
        for k, seconds in enumerate(overlaps(list(durations), masked, length, fps)):
            if masked[k + 1] != "cut":
                result[k + 1] = seconds
    return result


def _group(script: Script) -> list[tuple[str, list[int]]]:
    groups: list[tuple[str, list[int]]] = []
    for index, slide in enumerate(script.slides):
        if slide.shot not in script.shots:
            continue
        if groups and groups[-1][0] == slide.shot and groups[-1][1][-1] == index - 1:
            groups[-1][1].append(index)
        else:
            groups.append((slide.shot, [index]))
    return groups


def _properties(move: Move) -> set[str]:
    return set(move.to) | {f"param.{name}" for name in move.param}


def _is_pose_move(move: Move) -> bool:
    """An ``action`` or ``walk_to`` move: not a property move, so left out of the check."""
    return move.action is not None or move.walk_to is not None


def _cross_slide_overlaps(
    file: str, shot_id: str, entries: Sequence[tuple[int, int, AbsMove]]
) -> list[Issue]:
    """Same actor and property overlapping in time across different slides (ruling R6)."""
    issues: list[Issue] = []
    for j, (slide_b, number_b, later) in enumerate(entries):
        for slide_a, _, earlier in entries[:j]:
            if slide_a == slide_b or earlier.move.actor != later.move.actor:
                continue
            if _is_pose_move(earlier.move) or _is_pose_move(later.move):
                continue
            shared = _properties(earlier.move) & _properties(later.move)
            if shared and earlier.start < later.end - EPS and later.start < earlier.end - EPS:
                issues.append(
                    Issue(
                        file,
                        f"slides[{slide_b}].moves[{number_b}]",
                        f'moves of "{later.move.actor}" in shot "{shot_id}" overlap on '
                        f"{', '.join(sorted(shared))}: starts at {earlier.start:g}s and "
                        f"{later.start:g}s",
                        "error",
                    )
                )
    return issues


def build_timeline(
    script: Script, durations: Sequence[float], spec: AnimationSpec, fps: int
) -> tuple[list[ShotSpan], list[Issue]]:
    """One ``ShotSpan`` per run of slides sharing a shot, with moves in absolute seconds.

    A move that would end after its shot is clamped to the shot end with a warning; moves of
    one actor that overlap on a property across slides are errors.
    """
    if len(durations) != len(script.slides):
        raise ValueError(f"got {len(durations)} durations for {len(script.slides)} slides")
    file = script.path.name
    starts: list[float] = []
    clock = 0.0
    for seconds in durations:
        starts.append(_frames(clock, fps))
        clock += seconds
    overlap_in = _slide_overlaps(script, durations, spec, fps)
    spans: list[ShotSpan] = []
    issues: list[Issue] = []
    for shot_id, members in _group(script):
        shot = script.shots[shot_id]
        start = starts[members[0]]
        end = _frames(starts[members[-1]] + durations[members[-1]], fps)
        moves: list[AbsMove] = []
        entries: list[tuple[int, int, AbsMove]] = []
        for index in members:
            for number, move in enumerate(script.slides[index].moves):
                m_start = _frames(starts[index] + move.at, fps)
                m_end = _frames(starts[index] + move.at + move.dur, fps)
                if m_end > end + EPS:
                    issues.append(
                        Issue(
                            file,
                            f"slides[{index}].moves[{number}]",
                            f'move of "{move.actor}" ends at {m_end:g}s, after shot '
                            f'"{shot_id}" ends at {end:g}s; clamped',
                            "warning",
                        )
                    )
                    m_start, m_end = min(m_start, end), end
                absolute = AbsMove(move, m_start, m_end)
                moves.append(absolute)
                # unclamped times decide overlap: a clamped move still began where it began
                entries.append(
                    (
                        index,
                        number,
                        AbsMove(move, m_start, _frames(starts[index] + move.at + move.dur, fps)),
                    )
                )
        issues.extend(_cross_slide_overlaps(file, shot_id, entries))
        spans.append(
            ShotSpan(
                shot,
                start,
                end,
                tuple(members),
                tuple(starts[i] for i in members),
                tuple(moves),
                overlap_in[members[0]],
            )
        )
    return spans, issues
