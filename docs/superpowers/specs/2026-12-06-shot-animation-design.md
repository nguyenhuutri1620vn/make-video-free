# Animated shots — design

Date: 2026-12-06. Owner: Tri Nguyen. Milestone: M14 (builds on M9–M13, schema `"2.6"`).
Base: `develop` at 8f451b0 (M13 image layer merged).

## Intent

The owner finds the videos read as a slideshow, not a story. Reviewing `final/co_loa`
(15 slides, 75 s): every slide has `motion: none`, only 3 are living, and every slide change is
a full-frame `fade`/`dissolve`/`fadeblack`. The frame, seal, waves and title area are identical
on every slide, yet they flicker through each cross-fade. Recurring subjects (the Cầu Vực pit on
four consecutive slides, the arrowheads) are redrawn per slide and dissolved instead of
continuing.

The owner wants the videos to feel like **animation** ("giống như hoạt hình"): slides clearly
connected, smooth movement, things that move like real things. Chosen level (owner, 2026-12-06):
**level 2: each shot is a short animated sequence** driven by the narration, built on the
existing lacquer look. Not chosen: level 1 (motion comic, still plates with camera moves) and
level 3 (one continuous world, no cuts).

The example that defined the target (Cổ Loa): the golden turtle rises from the lake and hands
the claw to the king; the claw becomes the crossbow trigger; the crossbow draws and arrows streak
into the sky; the camera follows one arrow down into the earth, where "6/1959" appears at the
Cầu Vực pit.

## Goals

1. **Shots.** A shot is one continuous piece of animation spanning one or more narration lines
   (slides). Subtitles/titles change per line; the picture never cuts inside a shot.
   (Owner decision 2026-12-06: "gộp thành shot".)
2. **Actors that travel.** Any scene element can be an actor with a transform track: position
   along a path (straight or curved), rotation, scale, opacity, mirror. Objects fly, rise, drop,
   are handed over.
3. **Parametric actors.** Some layers animate a parameter by redraw: the pit opens (dig depth),
   arrowheads appear one by one (count), the furnace flares. Existing phase drawers keep working.
4. **Character motion.** Existing rig actions (`rally`, `bow`, `kneel`, `sit`, `stand_up`,
   `raise_flag`, `look`) on the timeline, plus **short walks**: a figure glides along a path with
   a body bob (robes hide the legs; no leg cycle), and **turn** (facing flip through a squash).
5. **Camera.** A camera track per shot (pan, zoom, push towards an actor, follow an actor), always
   eased; the camera never stops dead mid-shot unless asked.
6. **Animation feel.** Easing presets with anticipation, ease-in/out, overshoot-and-settle
   (`back`), and a small settle bounce for landings. Linear motion only when asked. Fast actors
   get motion blur so arrows do not strobe.
7. **Linked shot transitions.** Shots join through the picture, not through a full-frame fade:
   - `match`: shot A ends pushing into an actor, shot B opens on its counterpart and pulls back;
     the picture area cross-fades only while the actor fills the view.
   - `follow`: the camera keeps moving in the same direction across the join (whip pan with blur).
   - `dissolve`: picture-area-only dissolve (the fallback).
   - `cut`.
   The chrome (frame, seal, tag, waves) stays still through every transition; text changes with
   a short fade on the text only.
8. **Same voice/sound model.** Slides keep their narration, voice fitting, sfx cues and music
   cuts; a shot's length is the sum of its slides' durations.

## Non-goals

- Running, fighting, crowds choreography, horse/elephant gaits, leg walk cycles.
- Facial animation (no lip-sync, blinking, expressions).
- Changing the still pipeline, `--preview` of pre-2.6 scripts, or how 2.0–2.5 scripts render.
- A visual editor or keyframe UI.

## Anti-goals (a failure even if it works)

- Cheap-animation feel: linear slides, robotic snaps, jitter, objects that pop without easing,
  visible loop seams, strobing fast objects.
- The chrome or text flickering during a transition.
- Loss of the approved look: palette, textures, proportions, faces (CLAUDE.md, C-07, C-08).
- Violence: arrows fly into the sky or into the ground, never at a person; weapons at rest
  otherwise (CLAUDE.md).
- Render so slow the owner cannot iterate (target below).

## Constraints

- No AI, no network, no new dependencies (pycairo, numpy, scipy, Pillow, FFmpeg only).
- Deterministic: same script and theme → identical frames (RNG rules in CLAUDE.md).
- No hardcoded style values: easing amounts, blur samples, transition lengths, bob amplitudes
  live in a theme `animation` block or named constants.
- 2.0–2.5 scripts render byte-identically to today; existing snapshots do not change.
- FR-48 overlap checks apply to an actor's union bounding box over the shot (like M10).
- Data contract change → spec (new Appendix A.9), README, examples and tests in the same change
  (CLAUDE.md workflow 6).

## Approaches considered

1. **Extend the living pipeline** (Python renders moving planes, FFmpeg `overlay`/`zoompan`
   expressions place them and move the camera). Most reuse and fast, but paths, easing, rotation
   and scale become FFmpeg expressions; the living graph is already hard to maintain, and the
   animation feel the owner wants would be fragile to tune.
2. **New shot compositor in Python (chosen, owner 2026-12-06).** Static layers are rendered once
   (textures included) to cached premultiplied surfaces; per frame, Python evaluates every
   track (camera, actors, text) and composites with Cairo (`set_matrix` + bilinear filter), then
   pipes raw frames to FFmpeg for encoding. One place owns time and motion, all in tested
   Python; reuses kits, rig, phase drawers and particle sprites. Cost: slower render.
3. **Redraw everything every frame.** Simplest model, but textures (eggshell, gold leaf) per
   frame would take hours per video.

## Design

### Script (schema `"2.6"`)

- New top-level `shots` object: `{ "<shot_id>": Shot }`.
- A slide may name its shot: `"shot": "<shot_id>"`. Consecutive slides with the same shot id form
  that shot; a shot id must not reappear after another shot. A slide with no `shot` in a 2.6
  script is its own one-line shot built from its `scene` (static camera unless `motion` is set),
  so every 2.6 slide goes through the new compositor.
- Slides inside a shot do not carry `scene`, `living`, `motion` or `transition`; validation
  errors if they do. Narration, title, subtitle, tag, claim/source, sfx, music cuts stay per
  slide.
- `Shot` fields:
  - `scene`: a layer scene or template, as today. Each layer may take an `id`, making it an
    actor addressable by the timeline.
  - `actors` (optional): extra actors not in the scene (characters, artwork files, images) with
    an `id`, start transform and depth.
  - `camera` (optional): start view `{ "zoom", "center" }`.
  - `transition`: how this shot enters from the previous one: `cut`, `dissolve`, `match`
    (with `from` actor id in the previous shot and `to` actor id in this one), `follow`
    (with a direction).
- Timeline: each slide in a shot may list `moves`, timed **relative to that slide's start**
  (so moves follow the voice when durations are fitted):
  `{ "actor": "<id>|camera", "at": 0.3, "for": 1.2, "ease": "back",
     "to": { "x", "y", "rotate", "scale", "opacity", "mirror", "param": {...} },
     "path": "line|arc", "bend": 0.2 }`
  plus `{ "actor": "<character id>", "action": "rally", "at": ... }` (existing actions) and
  `{ "actor": "<character id>", "walk_to": [x, y], "at": ..., "for": ... }`.
  `camera` moves accept `follow: "<actor id>"`.
- Exact field names and limits are the builder's to finalise in Appendix A.9; the shape above is
  the agreed model.

### Rendering

- **Shot setup.** Expand the scene; render each layer that no move touches into one cached
  background surface per depth group (as living planes do). Each actor renders to its own
  sprite surface at its rest state (with margin for rotation). Parametric actors and phase
  drawers render per frame, cached by quantised parameter value.
- **Per frame.** Evaluate camera and actor tracks at time t (pure functions, unit-tested);
  composite back to front with Cairo transforms; apply motion blur to actors whose screen speed
  exceeds a theme threshold (average N sub-frame transforms of the sprite; N from the theme);
  apply `finish` (sheen fixed to the screen, grain fixed to the screen); overlay chrome and text
  last (text never gets sheen/grain).
- **Text.** Title/subtitle/tag change at slide boundaries with a short text-only fade (theme
  value); `text_in` keeps working.
- **Transitions.** Rendered in the compositor on the picture area only (clip to the visual
  region); the chrome layer is drawn once over both shots.
- **Encoding.** Raw RGB frames piped to `ffmpeg` (`list[str]`, no shell) as segments; frames
  are split across worker processes by contiguous ranges; segments joined by stream copy.
  Audio mux, voice, sfx and music reuse the existing `video`/`audio` code.
- **Preview.** `render --preview` on a 2.6 script writes a contact sheet per shot (frames at
  each slide start and at every move end) instead of one PNG per slide.

### Theme

New optional `animation` block: easing strengths (`back` overshoot, anticipation depth), settle
bounce, motion-blur threshold and samples, walk bob amplitude and step period, text fade length,
transition lengths per kind, camera default ease. Defaults chosen during the pilot and recorded
in the spec.

### Pilot

Rewrite `examples/co_loa/script.json` as a 2.6 script with shots (the turtle → claw → crossbow →
arrows → pit sequence, the pit shot covering the four 1959 lines, the furnace shot covering the
foundry lines). The narration text stays the same so the existing voice files fit. Owner
reviews the pilot before the milestone closes; it is published to `final/` only on approval.

## Acceptance (draft for A.9)

- 2.0–2.5 example scripts render byte-identically (snapshots unchanged).
- Track evaluation is pure and tested: easing endpoints exact, `back` overshoot within the theme
  bound, arc paths pass through their endpoints, camera `follow` keeps the actor inside the
  visual region.
- Determinism: rendering the pilot twice yields identical frame hashes.
- No chrome pixel changes during any transition (test: chrome region of frames across a join).
- Actor union bounding boxes pass FR-48 checks; validation errors name the actor and time.
- Pilot (≈75 s, 1080×1920, 30 fps) renders in ≤ 10 min on the owner's Mac with default jobs.
  The measured figure is reported.
- Owner sign-off on the pilot.

## Narration and picture (owner decision, 2026-12-06)

Connecting action between lines is allowed (e.g. the claw becoming the crossbow trigger, the
camera following an arrow into the earth). Rules: every slide still clearly shows what its line
names while that line plays; connecting action is short motion between those beats; it uses
only things already present in the story and never adds a historical event, date, name or
claim. Legend content keeps its "theo truyền thuyết" wording in the text as today.

## Calls made after the builder check (designer's calls, owner may override)

1. **Living motion stays.** A shot may carry `living`, `particles` and `auto_sfx` at shot level
   (same meaning as on a 2.5 slide). The compositor reuses the frame-functional pieces that
   exist today (`SpritePlane.frame(p)`, phase drawers, `particle_sprite`, carrier bob, character
   idle). Parallax comes from depth groups: each depth group moves with the camera scaled by its
   depth factor. Shake is a camera move.
2. **Artwork parts are actors.** A part inside a JSON artwork with an `id` is addressable as
   `<layer id>.<part id>`; it is cut out of the artwork's cached surface into its own sprite.
   Where the pilot needs a piece no artwork has (e.g. a single arrow, the claw), a new small
   artwork file is drawn in the approved style; new pieces are shown to the owner in the pilot
   review.
3. **Transitions overlap, never add time.** As in A.2.3: a transition eats the tail of shot A
   and the head of shot B; total length and every slide start time stay as voice fitting set
   them, so audio placement is unchanged.
4. **`match` makes its own camera.** The compositor adds the push-in on the `from` actor at the
   end of A and the pull-back from the `to` actor at the start of B (lengths from the theme).
   Validation checks both actors exist and are on screen at the join.
5. **Move timing.** Times are relative to the slide start, and a move may run on past its slide
   into later slides of the same shot. A move that would end after its shot ends is clamped to
   the shot end with a render warning (durations are only final after fitting). Two moves on
   the same actor and property that overlap in time are a validation error.

## Left to the builder

- Final field names, limits and error messages (recorded in A.9).
- Cache keys and quantisation of parametric actors; segment size for workers.
- Which existing layers gain animatable parameters in the pilot (at least: pit depth,
  arrowhead count, turtle swim pose, crossbow draw).
- Theme default values, tuned against the pilot with the owner.
