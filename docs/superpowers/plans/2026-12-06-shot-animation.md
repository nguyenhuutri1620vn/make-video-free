# Animated Shots (M14) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Schema `"2.6"` scripts render as animated shots. A shot spans several narration
lines, and actors, the camera and transitions are eased and composited frame by frame in
Python/Cairo.

**Architecture:** A new package `history_shorts/shots/` parses shots, turns voice-fitted durations
into an absolute timeline, evaluates pure motion tracks, bakes every still surface once to `.npy`
files, and composites frames in worker processes that pipe raw RGB to FFmpeg segments. Audio, cues
and mux reuse `video.py`/`audio.py`/`cues.py`. Scripts at 2.0–2.5 keep their current pipeline.

**Tech Stack:** Python ≥ 3.10, pycairo, numpy, scipy, Pillow, system FFmpeg; pytest, ruff, mypy.

**Spec:** `docs/superpowers/specs/2026-12-06-shot-animation-design.md` (read it first; it holds the
owner decisions). Project rules: `CLAUDE.md`, `docs/raw_requirement.md`.

## Global Constraints

- No AI, no network imports, no new dependencies; FFmpeg commands are `list[str]`, never `shell=True`.
- Deterministic: same script + theme → identical frames. RNGs via `rng_for(seed, slide_index, layer_index)`; no time seeds.
- No hardcoded style values: every amount (easing overshoot, blur samples, bob amplitude, fade lengths) comes from the theme `animation` block or a named constant.
- Scripts at `schema_version` 2.0–2.5 render byte-identically; existing snapshots must not change. Never run `--update-snapshots` in this milestone.
- Chrome (frame, seal, tag, waves, footer, progress bar) never changes pixels during a transition; text is drawn last, after `finish`.
- No crackle or black streaks; darkest stroke is `palette.black`.
- Arrows and weapons never travel towards a person.
- Connecting action may not add a historical event, date, name or claim (owner decision 2026-12-06).
- Quality gates after every task: `ruff check . && ruff format --check . && mypy --strict history_shorts && pytest -q`.

## Review Focus

1. **A shot whose slides are fitted shorter than its moves:** moves clamp to the shot end with one render warning naming the actor; there is no crash and no frozen tail. Test: Task 3 `test_move_past_shot_end_is_clamped_with_warning`.
2. **An actor that leaves the visual region (camera follow, long arc):** validation or render warns with the actor and time; the actor is never drawn over the chrome. Test: Task 6 `test_actor_is_clipped_to_visual_region`.
3. **A 2.6 script that mixes plain slides (no `shot`) with shots:** each plain slide becomes a one-line shot and renders. Test: Task 2 `test_plain_slide_is_its_own_shot`.
4. **`--jobs 1` vs `--jobs N`:** the output is identical. Test: Task 8 `test_jobs_do_not_change_frames`.
5. **Single-frame and zero-length moves (`for` = 0, move at the shot's last frame):** they jump to the target and never divide by zero. Test: Task 4 `test_zero_length_move_jumps`.

---

## File Structure

```
history_shorts/shots/__init__.py    package doc only
history_shorts/shots/easing.py      ease functions, pure
history_shorts/shots/model.py       frozen dataclasses: Shot, ActorSpec, Move, Transform, CameraView, ShotTransition
history_shorts/shots/parse.py       "shots" + slide "shot"/"moves" parsing and validation (schema 2.6)
history_shorts/shots/timeline.py    durations → ShotSpan/AbsMove timeline, transition overlaps, clamping
history_shorts/shots/tracks.py      actor/camera transform at time t; arc paths; follow; match camera
history_shorts/shots/bake.py        bake backgrounds, actor sprites, param caches, loops, chrome/text to .npy
history_shorts/shots/composite.py   one frame: Cairo composite, parallax, motion blur, finish, chrome/text
history_shorts/shots/transitions.py picture-area transitions: cut, dissolve, match, follow
history_shorts/shots/encode.py      frame ranges → worker processes → FFmpeg segments → join
history_shorts/shots/preview.py     contact sheet per shot
history_shorts/characters/walk.py   walk_to glide + bob, turn squash (pure pose/transform helpers)
modified: config.py (Theme.animation), script_config.py (2.6 level, Slide.shot/moves, Script.shots),
          cli.py (route 2.6 to shots), report.py (shots block), docs/raw_requirement.md (A.9),
          README.md, CHANGELOG.md, examples/co_loa/script.json, themes/son_mai/artwork/*.json
```

---

### Task 1: Theme `animation` block and easing

**Files:**
- Modify: `history_shorts/config.py` (add `AnimationSpec`, `Theme.animation`, parse optional `animation` section)
- Create: `history_shorts/shots/__init__.py`, `history_shorts/shots/easing.py`
- Test: `tests/test_shots_easing.py`, `tests/test_config_theme.py`

**Interfaces:**
- Produces: `AnimationSpec` (frozen, slots) with fields and defaults
  `back_overshoot=0.12, anticipation=0.08, settle_bounce=0.04, blur_speed_px=18.0, blur_samples=5, walk_bob=0.015, walk_step_s=0.45, text_fade_s=0.25, dissolve_s=0.5, match_s=0.8, follow_s=0.45, camera_ease="in_out"`.
- Produces: `Ease = Literal["linear","in","out","in_out","back","anticipate","settle"]`; `ease(name: Ease, u: float, spec: AnimationSpec) -> float`.

- [ ] **Step 1: Write failing tests:** `test_ease_endpoints_exact` (every name: `ease(n,0)==0.0`, `ease(n,1)==1.0`); `test_back_overshoot_bounded` (max over u of `ease("back")` is in `(1, 1+spec.back_overshoot+1e-6]`); `test_anticipate_dips_below_zero_first` (min < 0, ≥ `-spec.anticipation-1e-6`); `test_in_out_symmetric` (`ease(in_out,u)+ease(in_out,1-u)==1` within 1e-9); `test_ease_clamps_u_outside_0_1`; `test_theme_animation_defaults` (theme without block → defaults above); `test_theme_animation_rejects_negative_blur_samples`.
- [ ] **Step 2: Run** `pytest tests/test_shots_easing.py tests/test_config_theme.py -q`. Expect: FAIL (import error).
- [ ] **Step 3: Implement.** Use the cubic family for in/out/in_out. `back` is the standard back-out, with its constant solved so the peak equals `1+back_overshoot`. `anticipate` is a back-in scaled to `anticipation`. `settle` is out-cubic plus a damped cosine of amplitude `settle_bounce` that is 0 at u=1. Theme parsing uses `ctx.section(data, "animation", ...)` and `num(..., lo=...)` like `transition`.
- [ ] **Step 4: Run** the same tests. Expect: PASS. Then run the quality gates.
- [ ] **Step 5: Commit** `feat(shots): theme animation block and easing`.

### Task 2: Shot model and 2.6 parsing

**Files:**
- Create: `history_shorts/shots/model.py`, `history_shorts/shots/parse.py`
- Modify: `history_shorts/script_config.py` (add `SHOT_SCHEMA_VERSION = "2.6"`, `SHOT_LEVEL = 6`, `Slide.shot: str = ""`, `Slide.moves: tuple[Move, ...] = ()`, `Script.shots: Mapping[str, Shot]` default empty)
- Test: `tests/test_shots_parse.py`, `tests/test_v26_contract.py`

**Interfaces:**
- Produces (model.py, all frozen/slots):
  - `Transform(x: float, y: float, rotate: float = 0.0, scale: float = 1.0, opacity: float = 1.0, mirror: int = 1)`
  - `Move(actor: str, at: float, dur: float, ease: Ease, to: Mapping[str, float] = {}, param: Mapping[str, float] = {}, path: Literal["line","arc"] = "line", bend: float = 0.0, action: str | None = None, walk_to: tuple[float, float] | None = None, follow: str | None = None)`. `actor == "camera"` is the camera.
  - `ActorSpec(id: str, kind: Literal["layer","part","character"], layer_index: int, part: str | None, rest: Transform, depth: Depth)`
  - `CameraView(zoom: float = 1.0, center: tuple[float, float] = (540.0, 720.0))`
  - `ShotTransition(kind: Literal["cut","dissolve","match","follow"], from_actor: str | None = None, to_actor: str | None = None, direction: Literal["left","right","up","down"] | None = None)`
  - `Shot(id: str, scene: LayerScene | TemplateScene, actors: tuple[ActorSpec, ...], camera: CameraView, transition: ShotTransition, living: bool, particles: tuple[str, ...], auto_sfx: bool)`
- Produces (parse.py): `parse_shots(ctx: Ctx, data: Mapping[str, Any], palette: Palette) -> dict[str, Shot]`; `parse_moves(ctx: Ctx, obj: Mapping[str, Any]) -> tuple[Move, ...]`; `check_shot_slides(script: Script) -> list[Issue]`.
- Layer ids: a scene layer may carry `"id"`. The parser pops it before the existing layer parser runs and records an `ActorSpec(kind="layer")`. A part actor is written `"<layer id>.<part id>"` and must name a part of that artwork. Character actors use the existing `CharacterSpec.id`.

- [ ] **Step 1: Write failing tests:**
  - `test_shot_groups_consecutive_slides`
  - `test_shot_id_reused_after_other_shot_is_error`
  - `test_slide_in_shot_rejects_scene_living_motion_transition` (one error per field, each naming it)
  - `test_plain_slide_is_its_own_shot` (2.6 slide without `shot` → shot id `"_<slide id>"`, built from its `scene`)
  - `test_unknown_actor_in_move_is_error`
  - `test_part_actor_must_exist_in_artwork`
  - `test_overlapping_moves_same_actor_property_is_error` (same actor, both set `x`, times overlap → error naming the actor and both `at` values; different properties → ok)
  - `test_moves_require_schema_2_6`
  - `test_match_needs_from_and_to`
  - `test_v25_scripts_parse_unchanged` (every `examples/*/script.json` below 2.6 parses to the same `Slide` values as before: compare against `dataclasses.replace(slide, shot="", moves=())`)
- [ ] **Step 2: Run** `pytest tests/test_shots_parse.py tests/test_v26_contract.py -q`. Expect: FAIL.
- [ ] **Step 3: Implement** the model and parser. Hook `parse_shots` and `check_shot_slides` into `script_config` and `validation.py` only when level ≥ `SHOT_LEVEL`. Error paths use the existing `Ctx.at(...)` style, e.g. `shots.dig.scene.layers[2].id`.
- [ ] **Step 4: Run** the tests, then the quality gates. Expect: PASS, snapshots unchanged.
- [ ] **Step 5: Commit** `feat(shots): schema 2.6 shots, actor ids and moves`.

### Task 3: Shot timeline

**Files:**
- Create: `history_shorts/shots/timeline.py`
- Test: `tests/test_shots_timeline.py`

**Interfaces:**
- Consumes: `Script.shots`, `Slide.shot/moves`, durations from `cli._durations` (seconds per slide, whole frames), and `video.overlaps`.
- Produces:
  - `ShotSpan(shot: Shot, start: float, end: float, slides: tuple[int, ...], slide_starts: tuple[float, ...], moves: tuple[AbsMove, ...], overlap_in: float)`
  - `AbsMove(move: Move, start: float, end: float)` (absolute seconds)
  - `build_timeline(script: Script, durations: Sequence[float], spec: AnimationSpec, fps: int) -> tuple[list[ShotSpan], list[Issue]]`

- [ ] **Step 1: Write failing tests:**
  - `test_shot_span_is_sum_of_slide_durations`
  - `test_move_times_are_relative_to_their_slide_start`
  - `test_move_may_run_into_next_slide_of_same_shot`
  - `test_move_past_shot_end_is_clamped_with_warning` (the warning names the actor; `end == span.end`)
  - `test_transition_overlap_does_not_change_total` (`spans[-1].end == sum(durations)`; `overlap_in` equals `spec.dissolve_s`/`match_s`/`follow_s` capped like `video.overlaps`)
  - `test_cut_has_zero_overlap`
- [ ] **Step 2: Run** `pytest tests/test_shots_timeline.py -q`. Expect: FAIL.
- [ ] **Step 3: Implement** `build_timeline`. Pure function, no I/O. Overlap follows A.2.3: shot A runs on past B's start by `overlap_in`, and B's start stays at its fitted time.
- [ ] **Step 4: Run.** Expect: PASS.
- [ ] **Step 5: Commit** `feat(shots): absolute timeline from fitted durations`.

### Task 4: Motion tracks

**Files:**
- Create: `history_shorts/shots/tracks.py`
- Test: `tests/test_shots_tracks.py`

**Interfaces:**
- Consumes: `ShotSpan`, `AbsMove`, `Transform`, `ease`.
- Produces:
  - `actor_at(span: ShotSpan, actor: ActorSpec, t: float, spec: AnimationSpec) -> Transform`
  - `param_at(span: ShotSpan, actor_id: str, t: float, spec: AnimationSpec) -> Mapping[str, float]`
  - `camera_at(span: ShotSpan, t: float, spec: AnimationSpec, actors: Mapping[str, ActorSpec]) -> CameraView`
  - `screen_speed(span, actor, t, spec, fps) -> float` (px/frame, used for blur)
  - `arc_point(p0, p1, bend: float, u: float) -> tuple[float, float]` (quadratic Bézier; the control point sits at the midpoint, offset perpendicular by `bend × |p1-p0|`)

- [ ] **Step 1: Write failing tests:**
  - `test_actor_holds_rest_before_first_move`
  - `test_actor_holds_target_after_move`
  - `test_moves_chain_from_previous_target`
  - `test_arc_passes_through_endpoints`
  - `test_arc_bend_zero_is_line`
  - `test_zero_length_move_jumps`
  - `test_param_interpolates_with_ease`
  - `test_camera_follow_keeps_actor_in_visual_region` (sample 30 t values; the actor centre is inside `layout` visual 290–1150 after the camera transform)
  - `test_camera_defaults_to_shot_view`
  - `test_tracks_are_pure` (same input twice → equal output)
- [ ] **Step 2: Run** `pytest tests/test_shots_tracks.py -q`. Expect: FAIL.
- [ ] **Step 3: Implement.** Properties not named in a move's `to` keep their value. `walk_to` and `action` moves are skipped here (Task 10 handles them). For `follow`, the camera eases its `center` towards the actor using `spec.camera_ease` over the move's span.
- [ ] **Step 4: Run.** Expect: PASS.
- [ ] **Step 5: Commit** `feat(shots): pure actor, param and camera tracks`.

### Task 5: Baking surfaces

**Files:**
- Create: `history_shorts/shots/bake.py`
- Test: `tests/test_shots_bake.py`

**Interfaces:**
- Consumes: `living.planes.matte`, `living.planes.draw_indexed`, `living.planes.TopPlanes` (chrome/waves/sheen), `scene.artwork.draw_parts`, the existing phase drawers and `particle_sprite`, `compose.render_layers` (text per slide), `ShotSpan`, `param_at`.
- Produces:
  - `BakedShot(background: tuple[DepthImage, ...], sprites: Mapping[str, Sprite], params: Mapping[str, ParamCache], loops: tuple[LoopSprite, ...], chrome: Path, sheen: Path, grain: Path, texts: tuple[Path, ...])`, where every image is an `.npy` path (premultiplied float32 RGBA, or uint8 for chrome and text).
  - `Sprite(path: Path, anchor: tuple[float, float], size: tuple[int, int])`. The anchor is the actor's rest position in sprite pixels; the sprite gets a margin of `ceil(diag × 0.15)` for rotation.
  - `ParamCache(values: tuple[float, ...], paths: tuple[Path, ...])`, with values quantised to `PARAM_STEPS = 64` levels across each move's range.
  - `bake_shot(span: ShotSpan, script: Script, theme: Theme, root: Path, fps: int) -> BakedShot`
- Parametric actors: `param` names numeric fields of the layer dataclass. Each quantised value is drawn with `dataclasses.replace(layer, **values)`. A field that does not exist or is not numeric is a validation error (add it to `check_shot_slides`).

- [ ] **Step 1: Write failing tests:**
  - `test_background_excludes_actor_layers` (an actor layer's pixels are absent from the background and present in its sprite)
  - `test_actor_sprite_matches_still` (background + sprite at rest, composited, equals the still `render_slide` scene within 1/255)
  - `test_part_sprite_cut_from_artwork`
  - `test_param_cache_quantised` (≤ `PARAM_STEPS` files; endpoints included)
  - `test_unknown_param_field_is_error`
  - `test_bake_is_deterministic` (bytes of every `.npy` equal across two runs)
- [ ] **Step 2: Run** `pytest tests/test_shots_bake.py -q`. Expect: FAIL.
- [ ] **Step 3: Implement.** The RNG `slide_index` of a shot is its first slide's index. Layer indices keep their position in the full scene list (as in `draw_indexed`), so textures match the still.
- [ ] **Step 4: Run.** Expect: PASS.
- [ ] **Step 5: Commit** `feat(shots): bake backgrounds, sprites and parameter caches`.

### Task 6: Frame compositor

**Files:**
- Create: `history_shorts/shots/composite.py`
- Test: `tests/test_shots_composite.py`

**Interfaces:**
- Consumes: `BakedShot`, `actor_at`, `param_at`, `camera_at`, `screen_speed`, `AnimationSpec`.
- Produces: `ShotFrames(baked: BakedShot, span: ShotSpan, theme: Theme)` with `picture(t: float) -> cairo.ImageSurface` (the visual region only, before chrome) and `frame(t: float) -> bytes` (RGB24, 1080×1920).
- Order per frame:
  1. Background depth images. Each is placed with the camera transform, scaled by its depth parallax factor (reuse `living.depth` factors).
  2. Loops at phase `(t / loop_s) % 1`.
  3. Actors back to front, by `depth` and then scene order, each with `set_matrix` (translate, rotate, scale, mirror via `scale(-1,1)`) and `paint_with_alpha(opacity)`. Clip to the visual region with `cairo.clip()`.
  4. Motion blur: if `screen_speed > spec.blur_speed_px`, average `spec.blur_samples` sub-frame transforms spread over one frame interval.
  5. Sheen (additive) and grain (multiplicative), fixed to the screen, then the tone of the current slide (`textures.tone_grade`, as on the still).
  6. Chrome.
  7. Text of the current slide, cross-faded over `spec.text_fade_s` at slide starts.

- [ ] **Step 1: Write failing tests:**
  - `test_rest_frame_matches_still_scene` (shot with no moves, t=0: the picture region equals the still render within ΔE ≤ 2 mean, max ≤ 4/255 per channel; documents the bilinear tolerance)
  - `test_actor_moves_between_frames`
  - `test_actor_is_clipped_to_visual_region` (an actor moved to y=1700: pixels below 1150 equal the chrome-only frame)
  - `test_fast_actor_gets_blur` (speed above threshold → alpha spread wider than the static sprite)
  - `test_text_changes_only_at_slide_start`
  - `test_frame_is_deterministic`
- [ ] **Step 2: Run** `pytest tests/test_shots_composite.py -q`. Expect: FAIL.
- [ ] **Step 3: Implement.** Load the `.npy` files once per `ShotFrames` into Cairo `ImageSurface`s (convert to premultiplied BGRA uint8). Use `cairo.FILTER_BILINEAR`.
- [ ] **Step 4: Run.** Expect: PASS.
- [ ] **Step 5: Commit** `feat(shots): per-frame Cairo compositor`.

### Task 7: Shot transitions

**Files:**
- Create: `history_shorts/shots/transitions.py`
- Modify: `history_shorts/shots/tracks.py` (`camera_at` adds the automatic `match` push-in/pull-back)
- Test: `tests/test_shots_transitions.py`

**Interfaces:**
- Consumes: `ShotFrames.picture`, `ShotSpan.overlap_in`, `ShotTransition`.
- Produces: `join_picture(a: ShotFrames, b: ShotFrames, t: float, kind: ShotTransition, spec: AnimationSpec) -> cairo.ImageSurface`.
- Behaviour:
  - `dissolve`: picture-only cross-fade.
  - `match`: A pushes in on `from_actor` until it fills the visual region and B pulls back from `to_actor`. The picture cross-fades over the middle 40 % of the overlap. The camera moves come from `camera_at`, and authors never write them.
  - `follow`: both pictures translate in `direction` (A out, B in) with `in_out` easing and motion blur.
  - `cut`: B only.

- [ ] **Step 1: Write failing tests:**
  - `test_chrome_pixels_constant_through_every_transition` (each kind: the chrome mask region is byte-equal across all overlap frames)
  - `test_dissolve_midpoint_mixes_both`
  - `test_match_requires_actors_on_screen_at_join` (off-screen → validation error naming the actor)
  - `test_follow_moves_in_direction`
  - `test_total_frames_unchanged_by_transitions`
- [ ] **Step 2: Run** `pytest tests/test_shots_transitions.py -q`. Expect: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run.** Expect: PASS.
- [ ] **Step 5: Commit** `feat(shots): picture-only transitions incl. match and follow`.

### Task 8: Encoding with workers

**Files:**
- Create: `history_shorts/shots/encode.py`
- Modify: `history_shorts/ffmpeg.py` (add `rawvideo_segment_cmd(info, out: Path, fps: int, crf: int) -> list[str]`, which takes `-f rawvideo -pix_fmt rgb24 -s 1080x1920 -r fps -i -`, and `concat_copy_cmd(info, list_file: Path, out: Path) -> list[str]`)
- Modify: `history_shorts/video.py` (extract the mux part of `_run_steps` into `mux_video(info, joined: Path, durations, theme, opts, work) -> None` so both pipelines share it; no behaviour change)
- Test: `tests/test_shots_encode.py`, `tests/test_ffmpeg_commands.py`

**Interfaces:**
- Produces: `render_shots(info: FfmpegInfo, script: Script, theme: Theme, durations: list[float], opts: RenderOptions, timings: dict[str, float]) -> Path`.
- Process: bake every shot in the main process, under `tempfile.mkdtemp(prefix=TEMP_PREFIX + "shots-")`. Split `[0, total_frames)` into `opts.jobs` contiguous ranges. Each worker (`ProcessPoolExecutor`, `spawn` context) gets only paths, spans and the theme path, rebuilds `ShotFrames`, and pipes frames into one segment. Segments are joined with stream copy, then `mux_video` runs. Cleanup and the atomic output follow `assemble`.

- [ ] **Step 1: Write failing tests:**
  - `test_rawvideo_segment_cmd_is_list_without_shell`
  - `test_frame_ranges_cover_all_frames_once`
  - `test_jobs_do_not_change_frames` (`@pytest.mark.ffmpeg`, 2-shot fixture ~2 s: decoded frame hashes equal for jobs=1 and jobs=3)
  - `test_render_twice_identical` (`@pytest.mark.ffmpeg`, determinism)
  - `test_old_pipeline_unchanged` (existing `test_video.py` passes; `mux_video` extraction is pure refactor)
- [ ] **Step 2: Run** `pytest tests/test_shots_encode.py tests/test_ffmpeg_commands.py -q`. Expect: FAIL.
- [ ] **Step 3: Implement.** Range boundaries are at whole frames. Each segment's first frame is a keyframe (`-g` = range length, `-force_key_frames 0`) so stream-copy concat is exact.
- [ ] **Step 4: Run** the tests and the full suite. Expect: PASS, snapshots unchanged.
- [ ] **Step 5: Commit** `feat(shots): parallel frame encoding and shared mux`.

### Task 9: CLI, preview and report

**Files:**
- Modify: `history_shorts/cli.py` (in `_encode_video`, a script at level ≥ `SHOT_LEVEL` calls `render_shots` instead of `_render_pngs` + `assemble`; `--preview` calls `preview.contact_sheets`)
- Create: `history_shorts/shots/preview.py`
- Modify: `history_shorts/report.py` (add `"shots": [{"id", "start", "end", "slides", "transition"}]` and the `"render_shots"` timing)
- Test: `tests/test_cli_render.py`, `tests/test_render_preview.py`, `tests/test_report.py`, `tests/test_e2e_shots.py`

**Interfaces:**
- Produces: `contact_sheets(spans: list[ShotSpan], baked: list[BakedShot], theme: Theme, out_dir: Path) -> list[Path]`. It writes `<out>/shots/<shot id>.png`, a grid of frames at each slide start and each move end, labelled with t in seconds (Pillow, theme font).

- [ ] **Step 1: Write failing tests:**
  - `test_render_26_uses_shots_pipeline` (monkeypatch `render_shots`; called once, `assemble` not called)
  - `test_preview_26_writes_contact_sheets`
  - `test_report_lists_shots`
  - `test_shot_transition_auto_whoosh` (in `tests/test_cues.py`: a `follow` or `match` shot transition gets the automatic whoosh at the shot start, panned by direction, unless the shot has `auto_sfx: false`. Implement in `cues.py` by mapping the shot transition onto the first slide of the shot)
  - `test_e2e_shots_fixture` (`@pytest.mark.ffmpeg`; fixture script in `tests/data/shots_min/` with 2 shots, 3 slides, one `match`; ffprobe 1080×1920, 30 fps, duration = sum of durations ± 1 frame)
- [ ] **Step 2: Run** these tests. Expect: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** them and the full suite. Expect: PASS.
- [ ] **Step 5: Commit** `feat(shots): CLI routing, contact-sheet preview, report`.

### Task 10: Character walk, turn and actions in shots

**Files:**
- Create: `history_shorts/characters/walk.py`
- Modify: `history_shorts/shots/tracks.py` (handle `walk_to`, `action`), `history_shorts/shots/bake.py` (character actors become per-pose sprite caches keyed by quantised pose time, reusing `living.characters` drawing and `characters.timeline`)
- Test: `tests/test_walk.py`, `tests/test_shots_characters.py`

**Interfaces:**
- Produces:
  - `walk_offset(u: float, distance_px: float, spec: AnimationSpec) -> tuple[float, float]` (x progress with `in_out` easing; y bob = `-spec.walk_bob × height × |sin(π × steps × u)|`, where steps = round(duration / `walk_step_s`))
  - `turn_scale_x(u: float) -> float` (goes 1 → 0 → -1 through a cosine; the mirror flips at u = 0.5)
- Rules: `walk_to` changes `x` and `baseline` only. Idle breathing continues when the shot is `living`. Existing actions run from the M10 `timeline`. AC-07 (hand on shaft) holds in every frame. FR-48 is checked on the union box over the shot.

- [ ] **Step 1: Write failing tests:**
  - `test_walk_ends_at_target`
  - `test_walk_bob_zero_at_ends`
  - `test_turn_flips_mirror_once`
  - `test_action_in_shot_matches_m10_pose` (same pose as the M10 timeline at the same local time)
  - `test_hand_on_shaft_every_walk_frame` (≤ 0.5 unit)
  - `test_walk_union_box_overlap_with_text_is_error`
- [ ] **Step 2: Run** them. Expect: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run.** Expect: PASS.
- [ ] **Step 5: Commit** `feat(shots): character walk, turn and actions`.

### Task 11: Spec, README, CHANGELOG, contract

**Files:**
- Modify: `docs/raw_requirement.md` (new Appendix **A.9 Animated shots (M14, schema 2.6)**: A.9.1 script fields as built, A.9.2 theme `animation` block with final defaults, A.9.3 rendering order, A.9.4 transitions, A.9.5 validation rules, A.9.6 acceptance; add M14 to §14)
- Modify: `README.md` (shots section with a minimal example; Decisions entries for the five designer calls in the design doc), `CHANGELOG.md`
- Test: `tests/test_v26_contract.py` (extend: the README example validates)

- [ ] **Step 1: Write failing test** `test_readme_shot_example_validates` (extract the fenced JSON under "Animated shots" in README and run `validate`; expect no errors).
- [ ] **Step 2: Run** it. Expect: FAIL.
- [ ] **Step 3: Write** A.9, README and CHANGELOG.
- [ ] **Step 4: Run** the full quality gates. Expect: PASS.
- [ ] **Step 5: Commit** `docs: A.9 animated shots, README and changelog`.

### Task 12: Cổ Loa pilot

**Files:**
- Modify: `examples/co_loa/script.json` (schema 2.6, shots; the narration text is unchanged byte for byte)
- Create: new small artwork files under `themes/son_mai/artwork/` only where needed (e.g. a single `arrow`, `turtle_claw`), with ids on parts the shots move
- Modify: Python layers that gain numeric params for the pilot (at least: `dig_site` pit depth, `arrowheads` visible count, `crossbow` draw), keeping each default equal to today's look
- Test: `tests/test_snapshot_db.py` unchanged; add `tests/test_pilot_co_loa.py`

**Shots** (storyboard; the exact moves are tuned with the owner):
1. **hook**: the arrowhead lit in the earth; camera push-in.
2. **legend** (`rua-vang`): the turtle rises from the lake, the king bows, the claw travels to the king's hand. This is legend content and keeps "theo truyền thuyết".
3. **volley**: the claw becomes the trigger (match), the crossbow draws, and arrows streak upward into the sky. Arrows never point at a person.
4. **pit** (the four 1959 lines): one arrow falls and the camera follows it into the earth (follow, down). The pit opens, the camera lowers, the arrowheads appear, and "93 kg" lands.
5. **types**: arrowhead close-ups, parametric count.
6. **foundry** (the 2004–2007 lines): temple, then dig layers, then moulds; the furnace flickers.
7. **ending**: treasure and crossbow, with a slow push-in.

- [ ] **Step 1: Write failing tests:**
  - `test_pilot_validates`
  - `test_pilot_narration_unchanged` (every slide's `narration` equals the 2.3 version stored in `tests/data/co_loa_v23_narration.json`, copied before editing)
  - `test_pilot_no_arrow_towards_person` (for each arrow actor, its velocity vector never points within 30° of a character's bounding-box centre)
  - `test_new_layer_params_default_to_still_look` (snapshot hashes unchanged)
- [ ] **Step 2: Run** them. Expect: FAIL.
- [ ] **Step 3: Write** the artwork pieces, layer params and script.
- [ ] **Step 4: Run** `python -m history_shorts render --script examples/co_loa/script.json --preview`. Open `output/co_loa/shots/*.png` next to `docs/reference/approved/*.png` and list the visible differences.
- [ ] **Step 5: Run** the full render with the existing voice files and record the wall time (target ≤ 10 min) in the report. Run ffprobe as in CLAUDE.md.
- [ ] **Step 6: Run** the quality gates. Expect: PASS.
- [ ] **Step 7: Commit** `feat(examples): Cổ Loa as animated shots (pilot)`.
- [ ] **Step 8: Show the owner** the preview sheets and the video. Do not publish to `final/` until the owner approves. Tune the theme `animation` defaults from their feedback and record the final values in A.9.
