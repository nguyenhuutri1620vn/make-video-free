# history-shorts — Raw Requirements

| Field        | Value                                                                 |
|--------------|-----------------------------------------------------------------------|
| Document     | Raw Requirements Specification                                        |
| Project      | history-shorts                                                        |
| Version      | 2.0.3 (amended)                                                       |
| Status       | Approved for implementation                                           |
| Owner        | Tri Nguyen                                                            |
| Last updated | 2026-11-11 (v2.1 narration/audio implemented; see Appendix A.1) |
| Implementer  | Claude Code (working rules in `CLAUDE.md`)                            |
| Supersedes   | v1.1 (Pillow-only renderer, crackle effect, single static motif)      |

### Change summary from v1.1

| Area              | v1.1                                  | v2.0                                                                 |
|-------------------|---------------------------------------|----------------------------------------------------------------------|
| Vector engine     | Pillow polygons + 2× supersampling    | **Cairo (pycairo)** with cubic Béziers and native anti-aliasing      |
| Textures          | Random dots and crackle polylines     | **numpy/scipy**: gold leaf, Voronoi eggshell inlay, sheen, fine grain |
| Crackle           | Seeded dark polylines                 | **Removed** (read as dirt; owner feedback)                           |
| Characters        | Polygon figures                       | Bézier figures with folk-lacquer faces, hands gripping props         |
| Scenes            | Single motif per slide                | Layered scene graph + two approved templates (`group`, `landscape`)  |
| Primary style     | Bronze                                | **Lacquer (sơn mài)**; bronze kept as legacy                         |
| Typography        | DejaVu Serif                          | Liberation Serif (Bold titles, Italic subtitles)                     |

---

## 1. Overview

### 1.1 Problem

Producing short vertical videos (TikTok / Reels / Shorts) about Vietnamese history by hand is slow and visually inconsistent, and the available automation tools depend on generative AI, which the owner explicitly wants to avoid.

### 1.2 Solution

`history-shorts` is an offline, deterministic command-line pipeline. It reads a **script** (content, JSON) and a **theme** (visual identity, JSON), renders each slide as an illustration in the style of Vietnamese lacquer painting (*tranh sơn mài*), and assembles a 1080×1920 MP4 with FFmpeg.

The target look is fixed by two owner-approved reference images:

| Reference                                          | Template    | What it establishes                                                                                   |
|----------------------------------------------------|-------------|-------------------------------------------------------------------------------------------------------|
| `docs/reference/approved/scene_group.png`          | `group`     | Characters in a `centre_pair` formation before a gold-leaf sun, eggshell clouds and hills, ground band, flags and spears pointing outward. |
| `docs/reference/approved/scene_landscape.png`      | `landscape` | Layered karst peaks, gold-leaf moon, eggshell clouds and mid peaks, river with gold wave strokes, boats with small figures, birds. |

Both share the series chrome: lacquer ground with sheen, gold double frame with corner scrolls, red seal "SỬ VIỆT" top-left, tag pill, centred serif title and italic subtitle, and a gold water-wave band (*sóng nước*) below the safe zone.

The prototype code that produced them lives in `docs/reference/prototype/`. It is the visual source of truth for proportions, palette, and drawing order, but it is not production code.

### 1.3 Goals

| ID   | Goal                                                                                         |
|------|----------------------------------------------------------------------------------------------|
| G-01 | Render a publish-ready vertical video from JSON with a single command.                       |
| G-02 | Match the approved references in palette, composition, line quality, and material feel.     |
| G-03 | Operate fully offline, with no AI, no network calls, and no paid services.                   |
| G-04 | Produce identical output for identical input (determinism).                                  |
| G-05 | Let new videos be made by editing JSON only, using scene templates and reusable characters.  |
| G-06 | Keep the codebase typed, tested, and easy to extend with new elements, roles, and templates. |

### 1.4 Non-goals (v2.0)

- Text-to-speech, voice-over, speech recognition, or automatic captions synced to audio.
- Automatic script writing, content selection, or fact-checking.
- Downloading images, textures, fonts, or music at runtime.
- Uploading or scheduling posts.
- A GUI or web front-end.
- Character animation (walking, gesturing, lip-sync). Characters are static per slide.
- Realistic faces, portraits of identifiable real people, or tracing existing artworks.
- The close-up portrait composition (prototype sample 2 was not approved; see §16).

---

## 2. Hard Constraints

| ID   | Constraint                                                                                                                         |
|------|------------------------------------------------------------------------------------------------------------------------------------|
| C-01 | **No AI in the renderer.** `history_shorts/` runs no LLM, image generation, TTS, ASR, or ML model, local or remote. Image files made elsewhere (by the owner's tools) may be passed in as script files and rendered (A.8). |
| C-02 | **No network access at runtime** of the renderer (`history_shorts/`). Tools around it fetch files; the renderer only reads local ones. |
| C-03 | **Runtime dependencies are exactly:** Python ≥ 3.10, `pycairo`, `numpy`, `scipy`, `Pillow`, and the system `ffmpeg`/`ffprobe` binaries. Dev: `pytest`, `ruff`, `mypy`, `pytest-cov` (owner-approved 2026-11-08). Anything else needs owner approval. |
| C-04 | **No MoviePy, OpenCV, scikit-image, or browser-based renderers.** FFmpeg is called via `subprocess` with argument lists.          |
| C-05 | **Cross-platform:** Windows 10+, macOS 12+, Ubuntu 22.04+.                                                                         |
| C-06 | **Copyright-safe:** all built-in visuals are original procedural drawings. Bundled fonts are OFL-licensed. No bundled third-party art, photos, maps, textures, or music. Image files a script points to are the owner's, not repo assets; the repo bundles none. |
| C-07 | **No hardcoded style values in rendering code.** Colours, fonts, sizes, timings, and texture parameters come from the theme; geometry comes from named constants or the scene file. |
| C-08 | **No crackle or random dark line overlays.** Surface finish is limited to sheen and fine grain (§8.5).                            |

---

## 3. Users and Use Cases

**Primary user:** one content creator publishing a recurring Vietnamese-history series, comfortable editing JSON and running Python.

| ID    | Use case                                                                                         |
|-------|--------------------------------------------------------------------------------------------------|
| UC-01 | Write a `script.json` using the `group` or `landscape` template and render a video in one command. |
| UC-02 | Preview slides as PNG before a full render.                                                      |
| UC-03 | Change characters (role, count, facing) or swap the template without touching code.              |
| UC-04 | Compose a custom scene from layers (sun, peaks, river, boats, characters) when templates are not enough. |
| UC-05 | Add background music that is looped or trimmed to the video length.                              |
| UC-06 | Keep a list of historical sources with each script and print them for the video caption.         |

---

## 4. Glossary

| Term             | Definition                                                                                                 |
|------------------|------------------------------------------------------------------------------------------------------------|
| Script           | JSON describing the video's slides, content, and sources.                                                  |
| Theme            | JSON describing palette, fonts, texture parameters, chrome, and timing.                                    |
| Slide            | One full-screen still: chrome, an illustration (scene), and text.                                          |
| Chrome           | Elements shared by every slide: ground, frame, seal, tag pill, wave band, progress bar, footer.           |
| Scene            | An ordered list of layers drawn in the visual region.                                                      |
| Template         | A named, parameterised scene (`group`, `landscape`) that expands to layers.                               |
| Layer            | One scene element: `sun`, `moon`, `clouds`, `peaks`, `hills`, `river`, `ground`, `characters`, `boat`, `birds`, `lotus`, `drum`, `gong`, `temple`, `map`, `scroll`, `elephant`, `stilt_house`, `banners`, `regalia`, `fallen_flags`, `sail_boat`, `lone_path`, `lanterns`, `tablet`, `horse`, `citadel`, `bamboo_village`, `furnace`, `plinth`, `arrowheads`, `mould`, `dig_site`, `crossbow`, `turtle`, `excavation`. |
| Character        | A parametric stylised figure defined by a role preset plus overrides.                                     |
| Formation        | A placement rule for characters (`centre_pair`, `line`, `v_shape`).                                       |
| Gold leaf        | Texture of jittered gold squares with thin seams and rare worn spots showing red underlayer.             |
| Eggshell inlay   | Texture (*cẩn vỏ trứng*): Voronoi fragments of ivory with thin dark gaps.                                 |
| Sheen            | Soft warm radial highlight imitating polished lacquer.                                                    |
| Safe zone        | Screen area guaranteed not to be covered by TikTok UI.                                                    |

---

## 5. Functional Requirements

Priority: **M** Must (v2.0) · **S** Should (v2.0 if time allows) · **C** Could (later).

### 5.1 CLI

| ID    | Requirement                                                                                                | Pri |
|-------|------------------------------------------------------------------------------------------------------------|-----|
| FR-01 | `python -m history_shorts render` renders a video with the options in §7.                                   | M   |
| FR-02 | `--preview` writes slide PNGs only and never invokes FFmpeg.                                                | M   |
| FR-03 | `python -m history_shorts validate` checks script, theme, and assets and reports every problem.             | M   |
| FR-04 | `python -m history_shorts gallery` renders a contact sheet of every role × facing × prop, and every layer type. | S |
| FR-05 | `--version` prints the package version.                                                                     | M   |

### 5.2 Loading and validation

| ID    | Requirement                                                                                                                         | Pri |
|-------|-------------------------------------------------------------------------------------------------------------------------------------|-----|
| FR-10 | Load UTF-8 JSON and validate against the contracts in §6 into frozen dataclasses.                                                   | M   |
| FR-11 | Collect all errors before exiting; each states file, JSON path, and reason, e.g. `script.json › slides[2].scene.layers[4].x: must be 0–1080`. | M |
| FR-12 | Resolve asset paths relative to the referencing file; they must exist.                                                              | M   |
| FR-13 | Warn (not fail) on: total duration outside 15–90 s; text auto-shrunk; missing `sources`; `"claim": true` without `source`; unknown keys. | M |
| FR-14 | Verify every font covers the full Vietnamese character set (§8.4).                                                                  | M   |

### 5.3 Slide composition

| ID    | Requirement                                                                                                                                  | Pri |
|-------|----------------------------------------------------------------------------------------------------------------------------------------------|-----|
| FR-20 | Each slide is composed in a float32 RGB numpy buffer of 1080×1920 and written as an 8-bit PNG.                                               | M   |
| FR-21 | Fixed layer order: lacquer ground → scene layers (in listed order) → wave band → sheen + grain → frame → tone (A.2, no-op without `tone`) → seal → tag pill → title → subtitle → progress bar → footer. | M |
| FR-22 | Vector shapes are drawn with Cairo on transparent ARGB32 surfaces and composited into the buffer using premultiplied alpha.                 | M   |
| FR-23 | Textured regions are produced by drawing a Cairo mask and filling it with a numpy texture (§5.6).                                            | M   |
| FR-24 | Text is rendered with Pillow after all graphics, so no texture or effect touches it.                                                         | M   |
| FR-25 | Title and subtitle wrap by measured pixel width, honour explicit `\n`, and auto-shrink in 4 px steps to the theme minimum; still too long → validation error. | M |
| FR-26 | Text, seal, and tag pill stay in the safe zone (§8.2). Character head boxes stay inside the frame (inset 58); the approved `group` composition extends past the safe zone's right edge. Robes, props, and decorative layers may extend beyond the safe zone. | M   |
| FR-27 | Progress bar and footer are optional chrome (`theme.progress_bar`, `theme.footer`); both are off in the approved references.                | M   |

### 5.4 Scenes and templates

| ID    | Requirement                                                                                                                         | Pri |
|-------|-------------------------------------------------------------------------------------------------------------------------------------|-----|
| FR-30 | A slide's `scene` is either `{ "template": name, ...params }` or `{ "layers": [...] }` (§6.3).                                      | M   |
| FR-31 | Template `group` reproduces `scene_group.png`: gold-leaf sun (centre 540,650, r 300) with double ring, two eggshell clouds high left/right, far vermilion mountains with gold ridge, eggshell hills at both edges, ground band at y≈1092, characters in `centre_pair` on baseline 1100. | M |
| FR-32 | Template `landscape` reproduces `scene_landscape.png`: gold-leaf moon (770,450, r 125), birds, back karst peaks drawn individually tallest-first with gold outlines, three eggshell clouds, three eggshell mid peaks, river band (y≈940) with alternating gold wave strokes fading out at the bottom, and up to two boats with crew. | M |
| FR-33 | Template parameters: `characters` (list, for `group`); `boats` (list, for `landscape`); `sun`/`moon` on/off; `seed`. Unspecified parameters take the reference values. | M |
| FR-34 | Custom scenes list layers explicitly; every layer type in §6.3 is available.                                                       | M   |
| FR-35 | Peaks are drawn one per path, back to front, each filled before its outline, so outlines never cross.                              | M   |
| FR-36 | Mask-based layers never leak outside their shape (no texture bands outside a peak, hill, or cloud).                                 | M   |
| FR-37 | Additional templates: `procession` (characters in `line`), `council` (seated figures).                                              | C   |

### 5.5 Characters

| ID    | Requirement                                                                                                                         | Pri |
|-------|-------------------------------------------------------------------------------------------------------------------------------------|-----|
| FR-40 | A character is drawn in a local frame: feet at (0,0), height 100 units, y up negative; placed via Cairo translate/scale; `facing: -1` mirrors with `scale(-1, 1)`. | M |
| FR-41 | Drawing order: long hair (back) → prop shaft and head (back) → robe → belt and sash → sleeves → prop shaft (front, through the hand) → hand → neck → face → features → front hair → bun and hairpin → headwrap → crest. | M |
| FR-42 | Robe: crossed-collar (*giao lĩnh*) silhouette with flared hem, vertical gradient, back-fold shadow, ivory under-collar, lapel trim line, hem band with dots, thin gold outline. | M |
| FR-43 | Face: ivory oval, faint pink cheeks, thin brows, downcast closed-eye arcs, tiny nose line, small vermilion lips. No other detail.     | M   |
| FR-44 | Hands: fist shape with three finger lines and a thumb line, gripping the prop shaft, which passes in front of the sleeve. This holds for `flag`, `spear`, and `oar`. The oar shaft is the line through the hand centre (17.3, −60.5) and the blade top (25, 0), drawn from y −78 to y 6, with a front shaft segment drawn like the spear and flag. | M |
| FR-45 | Roles (presets): `leader` (vermilion robe, gold trim, gold headwrap, fan crest, flag); `general` (dark vermilion, dark-gold trim, red headwrap, spear); `general_alt` (brown robe, red trim, spear); `boat_crew` (jade robe, oar). Any field can be overridden. Each role preset names a costume kit; kits are pluggable part sets (drawing order, head parts, supported props, extents). All v2.0 roles use the `ancient_female` kit; a prop the role's kit cannot draw is a validation error. Era packs are planned (Appendix B). | M |
| FR-46 | Props: `flag` (swallow-tail banner with gold border, inner lines, roundel, finial), `spear` (leaf blade and red tassel), `oar`, `none`. | M |
| FR-47 | Formations: `centre_pair` (two front leaders 565 px, middle pair 475 px, outer pair 420 px at x ≈ 432/648, 285/795, 150/930; supports exactly 1, 2, 4 or 6 characters, as an odd extra would cover a head), `line`, `v_shape`. Back rows drawn first. Outer characters face outward so props never cross the centre. | M |
| FR-48 | No character or prop overlaps the seal, the tag pill, a text box, or another character's head.                                     | M   |
| FR-49 | Character variety: per-character `seed` that varies hair bun size, sash length, and hem dot spacing within ±10 %.                  | S   |
| FR-50 | Poses `kneeling`, `seated`, `riding_elephant`; props `sword`, `drum`. (`kneeling`/`seated` via `pose` (A.5); a sheathed sword via `sword_sheathed` (A.7).)                                                               | C   |
| FR-51 | Character parts may be authored as SVG in Inkscape and loaded instead of procedural parts (requires an SVG renderer approved under C-03). Scene objects use artwork files instead (A.6). | C |

### 5.6 Lacquer textures and finish

| ID    | Requirement                                                                                                                          | Pri |
|-------|--------------------------------------------------------------------------------------------------------------------------------------|-----|
| FR-60 | **Lacquer ground:** vertical blend black → deep red → black with `sin` profile, modulated ±10 % by low-frequency Gaussian noise.     | M   |
| FR-61 | **Gold leaf:** square tiles (`tile` px) with tone jitter −9 %…+7 %, diagonal sine sheen ±10 %, grain ±4 %, 1.2 px seams at 82 % brightness, worn spots only near seams, coverage ≤ `worn` (default 0.05), blended 65 % toward the underlayer colour. | M |
| FR-62 | **Eggshell inlay:** jittered-grid seed points with cell size `cell` px; nearest/second-nearest distance via `scipy.spatial.cKDTree`; gap where `d2 − d1 < gap` (default 1.0 px) coloured warm dark brown; fragment tones jittered −16 %…+2 % around warm ivory. Computed only inside the mask's bounding box. | M |
| FR-63 | **Sheen:** additive warm radial highlight `(1 − d/r)²` with strength ≤ 0.10. The theme's `textures.sheen` `{x, y, r, strength}` is the default; a template may override it (`group`: 360, 700, 640, 0.10; `landscape`: 700, 520, 520, 0.08). | M |
| FR-64 | **Grain:** multiplicative fine Gaussian noise ±2.5 %.                                                                                | M   |
| FR-65 | Every texture takes a `numpy.random.Generator` seeded from theme seed + slide index + layer index; no global RNG. Exception: the eggshell RNG is `default_rng([seed, layer_index, mask_crc32])`, independent of slide index, so identical cloud and hill layers look the same on every slide. | M |
| FR-66 | Eggshell regions are cached by (mask hash, parameters) during a render run. Because the eggshell RNG does not depend on the slide index (FR-65), identical masks hit the cache across slides. | S |

### 5.7 Chrome

| ID    | Requirement                                                                                                     | Pri |
|-------|-----------------------------------------------------------------------------------------------------------------|-----|
| FR-70 | Frame: gold outer rectangle (inset 40, width 5) and dark-gold inner rectangle (inset 58, width 1.5), with corner scroll ornaments. | M |
| FR-71 | Seal: 118 px vermilion square with gold border and inner ivory hairline, two lines of text (default "SỬ", "VIỆT"), at (92,160). | M |
| FR-72 | Tag pill: vermilion rounded pill with gold border and light-gold bold text, centred at x 590, y 180.            | M   |
| FR-73 | Wave band: four rows of triple concentric half-arcs, alternating gold / dark gold, starting at y 1600.          | M   |

### 5.8 Video assembly and audio

| ID    | Requirement                                                                                                                                 | Pri |
|-------|---------------------------------------------------------------------------------------------------------------------------------------------|-----|
| FR-80 | Each slide becomes an H.264 clip with fade-in/out from the theme.                                                                          | M   |
| FR-81 | Clips are joined with the concat demuxer.                                                                                                   | M   |
| FR-82 | Output: MP4, `libx264`, `yuv420p`, 30 fps, CRF 20, `+faststart`; atomic write (temp file then rename).                                      | M   |
| FR-83 | Auto-duration when `duration` is absent: `clamp(chars × 0.08 s, 2.5 s, 6.0 s)`.                                                             | M   |
| FR-84 | Optional slow zoom per slide (`"motion": "zoom_in"`, 100 % → 106 %) via FFmpeg `zoompan` on a 4× pre-scaled PNG (smooth sub-pixel zoom).                        | S   |
| FR-85 | `--music`: loop or trim to video length, fade in 0.5 s, fade out 1.5 s, volume `--music-volume` (default 0.25), AAC 192 kbps 48 kHz stereo.  | M   |
| FR-85a | `--sfx-volume` (0 to 2, default 1): amplitude factor on every sound effect (file cues, synthesized sounds, auto whoosh), on top of each cue's `gain_db`; 0 drops them; outside the range is a usage error (exit 2). Owner-requested 2026-11-14. | S   |
| FR-86 | Without music, add a silent AAC track.                                                                                                      | S   |
| FR-87 | `--jobs N` encodes clips in parallel (default CPU − 1).                                                                                     | S   |

### 5.9 Output and reporting

| ID    | Requirement                                                                                                    | Pri |
|-------|----------------------------------------------------------------------------------------------------------------|-----|
| FR-90 | Slide PNGs always go to `<out_dir>/slides/`; intermediates go to a temp dir removed unless `--keep-temp`.       | M   |
| FR-91 | A render report JSON next to the video: input hashes, durations, warnings, tool versions, timings, and the script's `sources`. | M |
| FR-92 | Console summary: slide count, total duration, output path, elapsed time, and a "Sources" block ready to paste into a caption. | M |

---

## 6. Data Contracts

All coordinates are canvas pixels on 1080×1920 unless stated otherwise.

### 6.1 `script.json`

| Field            | Type            | Req | Default | Notes                                   |
|------------------|-----------------|-----|---------|-----------------------------------------|
| `schema_version` | string          | yes | —       | `"2.0"`.                                |
| `title`          | string          | yes | —       | Used for default output name and report.|
| `sources`        | array of Source | no  | `[]`    | Citations or URLs.                      |
| `slides`         | array of Slide  | yes | —       | 1–30 items.                             |

**Slide**

| Field      | Type    | Req | Default | Notes                                                    |
|------------|---------|-----|---------|----------------------------------------------------------|
| `tag`      | string  | no  | `""`    | ≤ 28 chars, uppercase recommended.                       |
| `title`    | string  | yes | —       | ≤ 60 chars, `\n` allowed.                                |
| `subtitle` | string  | no  | `""`    | ≤ 120 chars, `\n` allowed.                               |
| `duration` | number  | no  | auto    | 0.5–15 s.                                                |
| `scene`    | Scene   | no  | none    | §6.3. Without a scene, the slide is chrome + text only. |
| `motion`   | enum    | no  | `none`  | `none` \| `zoom_in` (FR-84).                             |
| `claim`    | boolean | no  | `false` | Marks a factual statement.                               |
| `source`   | integer or array of integer | no | — | Index into `sources`, or a non-empty array of indices. |

**Source**: a non-empty string, or an object `{"text": string, "type": enum}`. `text` is required and non-empty; `type` is optional, one of `book` \| `journal` \| `news` \| `web` \| `other`. The sources block prints a typed source as `[n] (type) text`; the render report stores every source as `{"text", "type"}` (`type` is `null` when not given).

### 6.2 `theme.json`

| Field            | Type      | Req | Notes                                                                                                   |
|------------------|-----------|-----|---------------------------------------------------------------------------------------------------------|
| `schema_version` | string    | yes | `"2.0"`.                                                                                                |
| `name`           | string    | yes |                                                                                                         |
| `seed`           | integer   | yes | Base seed for all textures.                                                                             |
| `palette`        | map → RGB | yes | Required keys: `black`, `deep`, `vermilion`, `vermilion_dk`, `gold`, `gold_lt`, `gold_dk`, `egg`, `brown`, `brown_lt`, `skin_line`, `pink`, `jade`. Values `[r,g,b]` 0–255. Optional keys: see the table below; each falls back to a required key when absent. |
| `fonts`          | object    | yes | `title` (bold serif), `subtitle` (italic serif), `tag` (bold serif). Paths relative to theme file.     |
| `type_scale`     | object    | yes | `tag`, `title`, `title_min`, `subtitle`, `subtitle_min` (px).                                          |
| `textures`       | object    | no  | `gold_leaf {tile, worn}`, `eggshell {cell, gap}`, `sheen {x, y, r, strength}`, `grain {strength}`. Sheen default `{x: 330, y: 760, r: 620, strength: 0.10}` (from prototype `lac.finish`). |
| `chrome`         | object    | no  | `frame`, `seal {lines, x, y, size}`, `tag {cx, y}`, `waves {y, rows}`, `progress_bar`, `footer`.        |
| `transition`     | object    | no  | `fade_in`, `fade_out` (s).                                                                             |
| `video`          | object    | no  | `fps` (30), `crf` (20).                                                                                |

**Optional palette keys.** The 13 required keys stay required. The following 14 keys are optional; when absent, each falls back to the required key shown.

| Optional key          | `son_mai` value | Fallback       | Used by                          |
|-----------------------|-----------------|----------------|----------------------------------|
| `robe_general_dk`     | [70, 14, 10]    | `vermilion_dk` | role `general` robe shadow       |
| `robe_general_alt_dk` | [56, 28, 16]    | `brown`        | role `general_alt` robe shadow   |
| `robe_crew_dk`        | [30, 50, 42]    | `jade`         | role `boat_crew` robe shadow     |
| `egg_tone`            | [226, 212, 184] | `egg`          | eggshell fragments               |
| `egg_gap`             | [58, 30, 20]    | `brown`        | eggshell gaps                    |
| `sheen`               | [255, 210, 160] | `gold_lt`      | finish sheen                     |
| `shadow`              | [10, 4, 2]      | `black`        | title drop shadow                |
| `deep_warm`           | [70, 20, 12]    | `deep`         | landscape ground mid             |
| `mountain_base`       | [60, 14, 10]    | `deep`         | far mountains gradient end       |
| `peak_base`           | [44, 11, 8]     | `deep`         | gradient peaks bottom            |
| `river_top`           | [40, 12, 8]     | `deep`         | river band top                   |
| `hull_dk`             | [40, 20, 12]    | `black`        | boat hull bottom                 |
| `leaf_dk`             | [24, 40, 34]    | `jade`         | lotus leaf                       |
| `petal_tip`           | [240, 170, 150] | `pink`         | lotus petal tip                  |
| `gray_lt`             | [176, 172, 164] | `brown_lt`     | smoke particles (2.5)            |

**Default theme `themes/son_mai/theme.json`** (values from the approved prototype):

```json
{
  "schema_version": "2.0",
  "name": "Sơn mài — Sử Việt",
  "seed": 40,
  "palette": {
    "black": [16, 9, 7], "deep": [48, 14, 9],
    "vermilion": [176, 36, 24], "vermilion_dk": [112, 22, 14],
    "gold": [212, 166, 76], "gold_lt": [242, 210, 130], "gold_dk": [138, 96, 40],
    "egg": [236, 225, 200], "brown": [92, 50, 28], "brown_lt": [128, 74, 40],
    "skin_line": [96, 52, 32], "pink": [224, 140, 120], "jade": [52, 84, 70],
    "robe_general_dk": [70, 14, 10], "robe_general_alt_dk": [56, 28, 16], "robe_crew_dk": [30, 50, 42],
    "egg_tone": [226, 212, 184], "egg_gap": [58, 30, 20], "sheen": [255, 210, 160],
    "shadow": [10, 4, 2], "deep_warm": [70, 20, 12], "mountain_base": [60, 14, 10],
    "peak_base": [44, 11, 8], "river_top": [40, 12, 8], "hull_dk": [40, 20, 12],
    "leaf_dk": [24, 40, 34], "petal_tip": [240, 170, 150],
    "gray_lt": [176, 172, 164]
  },
  "fonts": {
    "title": "fonts/LiberationSerif-Bold.ttf",
    "subtitle": "fonts/LiberationSerif-Italic.ttf",
    "tag": "fonts/LiberationSerif-Bold.ttf"
  },
  "type_scale": { "tag": 34, "title": 92, "title_min": 64, "subtitle": 46, "subtitle_min": 34 },
  "textures": {
    "gold_leaf": { "tile": 34, "worn": 0.05 },
    "eggshell": { "cell": 16, "gap": 1.0 },
    "sheen": { "x": 330, "y": 760, "r": 620, "strength": 0.10 },
    "grain": { "strength": 0.025 }
  },
  "chrome": {
    "frame": { "enabled": true },
    "seal": { "lines": ["SỬ", "VIỆT"], "x": 92, "y": 160, "size": 118 },
    "tag": { "cx": 590, "y": 180 },
    "waves": { "y": 1600, "rows": 4 },
    "progress_bar": { "enabled": false },
    "footer": { "enabled": false, "text": "" }
  },
  "transition": { "fade_in": 0.3, "fade_out": 0.3 },
  "video": { "fps": 30, "crf": 20 }
}
```

### 6.3 Scene

**Template form**

```json
{ "template": "group", "characters": [ { "role": "leader" }, { "role": "leader" },
  { "role": "general_alt" }, { "role": "general_alt" }, { "role": "general" }, { "role": "general" } ] }
```

```json
{ "template": "landscape",
  "boats": [
    { "x": 290, "y": 1056, "scale": 1.5,  "crew": [ { "role": "leader", "facing": 1 }, { "role": "boat_crew", "facing": -1 } ] },
    { "x": 780, "y": 1104, "scale": 1.25, "crew": [ { "role": "general" }, { "role": "boat_crew" } ] }
  ] }
```

**Layer form** — `{ "layers": [ ... ] }`, drawn in order. Layer types:

| `type`       | Fields                                                                                  | Texture        |
|--------------|-----------------------------------------------------------------------------------------|----------------|
| `sun`/`moon` | `x`, `y`, `r`, `rings` (0–2); optional `tile`, `worn`                                   | gold leaf      |
| `clouds`     | `items: [{x, y, scale, flip}]`, `outline` (`gold` \| `gold_dk`); optional `cell`, `gap`   | eggshell       |
| `mountains`  | `y`, `amp` — rolling far range, gradient fill, gold ridge                              | flat gradient  |
| `peaks`      | `y`, `items: [{x, height, width}]`, `fill` (`gradient` \| `eggshell`); with `fill: eggshell`, optional `cell`, `gap` | per `fill` |
| `hills`      | `side` (`left` \| `right`), `base`, `top`; optional `cell`, `gap`                       | eggshell       |
| `river`      | `y`, `height`                                                                           | flat + strokes |
| `ground`     | `y`, `height`                                                                           | flat + strokes |
| `characters` | `formation` or explicit `items: [{role, x, baseline, height, facing, ...overrides}]`; `baseline` (default 1100) | — |
| `boat`       | `x`, `y`, `scale`, `crew: [Character]`                                                  | —              |
| `image`      | `file`, `kind` (`photo` \| `illustration`), `fit`, `focus`, `planes`, `credit` (2.5, A.8) | the file's own |
| `birds`      | `items: [{x, y, scale}]`                                                                | —              |
| `lotus`      | `x`, `y`, `scale`                                                                       | —              |
| `drum`       | `x`, `y`, `r`; optional `birds` (0–16, default 8), `tile`, `worn` — bronze-drum face: star, ring bands, flying birds (backlog #1) | gold leaf |
| `gong`       | `x`, `y`, `r` (face radius); optional `tile` — gong in a carved wooden frame with cords and a mallet (backlog #2) | gold leaf |
| `temple`     | `x`, `y` (ground line), `scale`; optional `incense` (default true) — temple gate (tam quan) with curved roofs and incense burners (backlog #3) | flat |
| `map`        | `x`, `y`, `w`, `h` (panel box, px); optional `dots` ([u, v] in 0–1), `scatter` (0–80 dots on land), `arrow` (bool, from the north) — stylised, original delta map (backlog #4) | flat |
| `scroll`     | `x`, `y`, `scale` — half-unrolled paper scroll with abstract ink columns (never readable text), a seal and a brush (backlog #5) | flat |
| `elephant`   | `x`, `y` (ground line), `scale`; optional `facing` (1 / -1), `flag` (default true) — war elephant in profile with a saddle cloth, no rider (backlog #6) | flat |
| `stilt_house` | `x`, `y` (ground line), `scale`; optional `bamboo` (default true) — stilt house with a saddle roof and a bamboo clump (backlog #7) | flat |
| `banners`    | `y` (front row baseline); optional `rows` (1–5, default 4) — hills planted with flags and spears at rest, rows shrinking into the distance (backlog #8) | flat |
| `regalia`    | `x`, `y` (floor line), `scale`; optional `screen` (default true) — crown and seal on a cushion and low table, before a four-panel screen (backlog #9) | flat |
| `fallen_flags` | `x`, `y` (ground line), `scale` — an abandoned camp: empty tent, spears lying at rest, a torn flag on a leaning pole, a cold fire (backlog #10) | flat |
| `sail_boat`  | `x`, `y` (waterline), `scale`; optional `facing` (1 / -1) — sailing boat with two ribbed sails and a bow eye, no crew (backlog #11) | flat |
| `lone_path`  | `y` (near end); optional `depth` (default 360), `mist` (default true) — a path narrowing into misty distance, grass tufts at its edges (backlog #12) | flat |
| `lanterns`   | `items: [{x, y, scale}]` (y = waterline; list far ones first) — floating lotus lanterns with flame, glow and reflection (backlog #13) | flat |
| `tablet`     | `x`, `y` (floor line), `scale` — blank memorial tablet (no text) on an altar with an incense bowl and two candles (backlog #14) | flat |
| `horse`      | `x`, `y` (floor line), `scale`; optional `facing` (1 / -1) — bronze horse statue on a stone plinth, gold leaf through a mask, no rider (backlog #15) | gold leaf |
| `citadel`    | `x`, `y` (centre), `scale` — concentric earthen ramparts with a moat, a front gate and a central hall, seen from above-front (backlog #17, Appendix B "thành quách") | flat |
| `bamboo_village` | `x`, `y` (ground line), `scale` — a bamboo hedge behind thatched houses, a banyan and a village gate (backlog #18, Appendix B "làng tre") | flat |
| `furnace`    | `x`, `y` (floor line), `scale` — a clay-brick bronze-casting furnace, fire in its arched mouth and flame tongues over its open top, a warm halo (about 300 x 400 units) | flat |
| `plinth`     | `x`, `y` (floor line), `scale` — an empty stepped stone plinth with four faint hoof marks (optional `hooves`, default true), under a light shaft that fades out upwards, with dust motes (300 x 186 units, beam from 540 units up) | flat |
| `arrowheads` | `x`, `y` (floor line), `scale`; optional `arrangement` (`single` default, `pair`, `quarter`, `heap`) — three-bladed bronze arrowheads: one tilted in a light pool, a polished/raw pair, or a mound (about 1 in 4 polished) | flat |
| `mould`      | `x`, `y` (floor line), `scale`; optional `key` (true) — a three-piece stone arrowhead mould with its cavity and funnel, and a top-view key of the pieces closing into a cylinder (420 x 330 units, key 455 units up) | flat |
| `dig_site`   | `x`, `y` (ground surface), `scale`; optional `mode` (`buried` default, `pit`, `hoard`, `covered`) — a soil section 860 x 460 units with an arrowhead buried deep, or a 1 m pit (road, hoe, basket, size marks), packed with arrowheads, or filled over | flat |
| `crossbow`   | `x`, `y` (butt), `scale`; optional `mode` (`claw` default, `volley`, `rack`, `missing`) — a crossbow from above with a golden-claw trigger, a fan of arrows (no target), three racked rows, or an empty trigger slot | flat |
| `turtle`     | `x`, `y` (water line), `scale`; optional `facing` (1 / -1), `claw` (true) — the legend's golden turtle on the water with ripples, the claw in a halo above it | flat |
| `excavation` | `x`, `y` (ground), `scale`; optional `mode` (`site` default, `trench`) — a pegged trench grid in perspective, or a find-layer section with an ash band, a furnace base and mould pieces | flat |

**Character**

| Field      | Type   | Req | Default         | Notes                                                      |
|------------|--------|-----|-----------------|------------------------------------------------------------|
| `role`     | enum   | yes | —               | `leader` \| `general` \| `general_alt` \| `boat_crew`.     |
| `facing`   | int    | no  | auto (outward)  | `1` prop on the right, `-1` prop on the left.              |
| `robe`, `robe_dk`, `trim`, `wrap` | palette key | no | preset | Overrides.                                   |
| `prop`     | enum   | no  | preset          | `flag` \| `spear` \| `oar` \| `none`.                      |
| `crest`    | bool   | no  | preset          | Fan crest on the bun.                                      |
| `x`, `baseline`, `height` | number | no | formation | Explicit placement.                                   |
| `seed`     | int ≥ 0 | no | none (reference look) | Varies bun size, sash length and hem dot spacing within ±10 % (FR-49). |

Optional texture overrides (`tile`, `worn`, `cell`, `gap`) take the same units as the corresponding `textures` entries in the theme and override them for that layer only. Boat `crew` items follow the Character contract above; their `x`, `baseline`, and `height` are canvas pixels, and when omitted they are computed from the boat's slots.

---

## 7. CLI

```
python -m history_shorts render   --script PATH [--theme PATH] [--out PATH]
                                  [--music PATH] [--music-volume FLOAT]
                                  [--sfx-volume FLOAT]
                                  [--preview] [--keep-temp] [--jobs N]
                                  [--debug-safe-zone] [--verbose]
python -m history_shorts validate --script PATH [--theme PATH]
python -m history_shorts gallery  [--theme PATH] [--out PATH]
python -m history_shorts --version
```

Default theme: `themes/son_mai/theme.json`. Default output: `output/<slug(title)>.mp4`.

| Exit | Meaning                                  |
|------|------------------------------------------|
| 0    | Success (warnings may be printed).       |
| 1    | Internal error.                          |
| 2    | Invalid CLI usage.                       |
| 3    | Validation failed.                       |
| 4    | FFmpeg missing or < 4.4.                 |
| 5    | FFmpeg failed.                           |
| 130  | Interrupted; temp files cleaned.         |

---

## 8. Rendering Specification

### 8.1 Canvas

1080×1920, sRGB. Internal buffer float32 0–1. Cairo surfaces ARGB32 premultiplied, converted with BGRA → RGB channel reorder.

### 8.2 Safe zone and regions

| Edge   | Reserved |   | Region   | Band (y px) | Content                          |
|--------|----------|---|----------|-------------|----------------------------------|
| Top    | 160      |   | Header   | 160 – 290   | Seal, tag pill                   |
| Bottom | 420      |   | Visual   | 290 – 1150  | Scene                            |
| Left   | 80       |   | Title    | 1170 – 1400 | Title (1–2 lines)                |
| Right  | 150      |   | Subtitle | 1400 – 1500 | Subtitle                         |
|        |          |   | Chrome   | 1540 – 1920 | Wave band (outside safe zone)    |

Text is centred on x = 505 (the safe zone's centre), not 540.

**Safe-zone check (FR-26).** The check applies to text, the seal, and the tag pill. Character head boxes stay inside the frame (inset 58, i.e. x 58–1022, y 58–1862); the approved `group` composition extends past the safe zone's right edge. Robes and props may extend past the safe zone.

**Title placement.** A one-line title has its top at y 1215. A two-line title has its line tops at 1190 and 1190 + step, where step = round(size × 102 / 92).

**Subtitle placement.** The first subtitle line's top = last title line top + 128. Additional subtitle lines step by round(size × 56 / 46).

**Progress bar (off by default).** y 1540, height 4, x 80–930. Track in `gold_dk` at alpha 0.4; fill in `gold` for (i + 1) / n of the track.

**Footer (off by default).** `tag` font, `gold_dk`, centred at x 540, top at y 1830.

### 8.3 Line weights (at canvas scale)

Frame 5 / 1.5 px; scene outlines 1.8–2.5 px gold; character outlines 0.5 unit (≈ 2.8 px at 565 px height); facial lines 0.3–0.45 unit. Never use pure black (#000) for strokes; darkest stroke colour is `palette.black`.

### 8.4 Typography

- Title: Liberation Serif Bold, `type_scale.title`, first line `egg`, second line `gold_lt`, 3 px drop shadow in `palette.shadow` (`#0A0402` in `son_mai`).
- Subtitle: Liberation Serif Italic, no shadow. The colour continues the title alternation: two title lines (`egg`, `gold_lt`) give an `egg` subtitle; one title line gives a `gold_lt` subtitle. Placement: §8.2.
- Tag: Liberation Serif Bold in the pill.
- Glyph check string: `ĂÂĐÊÔƠƯăâđêôơư` plus every tone mark on `aeiouy` and their circumflex/horn/breve forms, both cases.
- Emoji are not supported in rendered text; validation rejects them.

### 8.5 Surface finish

Allowed: sheen (FR-63) and grain (FR-64). Forbidden: crackle lines, scratches, random dark strokes, vignette darker than `palette.black` (C-08).

---

## 9. Non-Functional Requirements

| ID     | Category        | Requirement                                                                                     |
|--------|-----------------|-------------------------------------------------------------------------------------------------|
| NFR-01 | Performance     | One slide ≤ 6 s; `--preview` of 10 slides ≤ 60 s; full 10-slide video ≤ 120 s on a 4-core laptop. |
| NFR-02 | Determinism     | Same inputs + same dependency versions → byte-identical PNGs.                                   |
| NFR-03 | Memory          | Peak RSS ≤ 1.5 GB for a 10-slide render.                                                        |
| NFR-04 | Portability     | `pathlib` only; no shell syntax; works with paths containing spaces and Vietnamese characters.  |
| NFR-05 | Reliability     | No partial file at `--out` on failure.                                                          |
| NFR-06 | Usability       | Every error says what, where, and how to fix.                                                   |
| NFR-07 | Maintainability | Full type hints, `mypy --strict` clean, `ruff` clean.                                           |
| NFR-08 | Coverage        | ≥ 85 % lines on `config`, `text`, `layout`, `textures`, `characters`, `scene`.                 |
| NFR-09 | Security        | No `shell=True`; no network modules; input files never executed.                                |

---

## 10. Architecture

### 10.1 Pipeline

```
script.json + theme.json
   │
   ▼
config ──► scene.templates (expand) ──► layout (regions, safe zone)
   │
   ▼  per slide
compose:
  textures.lacquer_ground ─► buffer
  for layer in scene: draw.<layer>  (Cairo shapes / masks) ─► textures.* ─► composite
  chrome.waves ─► textures.finish (sheen, grain) ─► chrome.frame
  text (Pillow): seal, tag, title, subtitle
   │
   ▼
slides/NN.png ──► video (FFmpeg: clip, concat, music) ──► out.mp4 + report.json
```

### 10.2 Repository layout

```
history-shorts/
├── CLAUDE.md
├── README.md
├── pyproject.toml
├── docs/
│   ├── raw_requirement.md
│   └── reference/
│       ├── approved/            # scene_group.png, scene_landscape.png (visual source of truth)
│       ├── prototype/           # throwaway prototype code that produced them
│       └── legacy/              # v1 bronze sample
├── history_shorts/
│   ├── __init__.py
│   ├── __main__.py
│   ├── cli.py
│   ├── config.py               # load + validate → dataclasses
│   ├── errors.py
│   ├── layout.py               # safe zone, regions
│   ├── canvas.py               # pycairo wrapper: surfaces, paths, gradients, to_premul, mask
│   ├── compose.py              # buffer, compositing, slide assembly
│   ├── textures.py             # lacquer_ground, gold_leaf, eggshell, finish
│   ├── text.py                 # wrap, shrink, glyph check, Pillow drawing
│   ├── chrome.py               # frame, seal, tag pill, waves
│   ├── scene/
│   │   ├── __init__.py         # layer registry
│   │   ├── templates.py        # group, landscape
│   │   ├── sky.py              # sun, moon, birds
│   │   ├── terrain.py          # mountains, peaks, hills, river, ground
│   │   ├── clouds.py
│   │   ├── boat.py
│   │   └── lotus.py
│   ├── characters/
│   │   ├── __init__.py         # CharacterSpec, ROLES
│   │   ├── figure.py           # placement, boxes, masks; draws through the kit
│   │   ├── kits/               # costume kits (FR-45)
│   │   │   ├── __init__.py     # KITS registry, kit_for
│   │   │   ├── base.py         # Kit, KitExtents
│   │   │   └── ancient_female.py   # hair, robe, sleeves, belt, head, props; FR-41 order
│   │   ├── parts.py            # compatibility re-export of ancient_female
│   │   └── formations.py
│   ├── ffmpeg.py
│   ├── video.py
│   └── report.py
├── themes/
│   └── son_mai/
│       ├── theme.json
│       └── fonts/              # Liberation Serif + LICENSE
├── examples/
│   ├── nu_tuong/script.json    # group template
│   └── me_linh/script.json     # landscape template
└── tests/
    ├── conftest.py
    ├── test_config.py
    ├── test_text.py
    ├── test_layout.py
    ├── test_textures.py
    ├── test_characters.py
    ├── test_scene.py
    ├── test_compose_snapshot.py
    ├── test_ffmpeg_commands.py
    ├── test_no_network_imports.py
    └── test_e2e.py             # @pytest.mark.ffmpeg
```

---

## 11. Error Handling

| Situation                         | Behaviour                                                         | Exit |
|-----------------------------------|-------------------------------------------------------------------|------|
| Invalid JSON                      | File, line, column.                                               | 3    |
| Schema violation                  | All violations with JSON paths.                                   | 3    |
| Missing asset                     | Absolute resolved path.                                           | 3    |
| Font lacks Vietnamese glyphs      | List missing characters.                                          | 3    |
| Text cannot fit                   | Slide, field, suggestion.                                         | 3    |
| Character overlaps protected area | Slide, character index, bounding boxes.                           | 3    |
| pycairo / scipy import fails      | Install hint per OS.                                              | 1    |
| FFmpeg missing / old              | Install hint per OS.                                              | 4    |
| FFmpeg failure                    | Last 20 lines of stderr; full command with `--verbose`.          | 5    |
| Stale narration (A.1.5)           | Names the slide ids whose `narration` changed since export.      | 3    |
| Bad audio file (A.1.5)            | Resolved path; missing, outside the manifest folder, unreadable or 0.3–14.0 s. | 3 |
| Slide too long for its voice (A.1.6) | Voice length and the 15 s limit.                              | 3    |

---

## 12. Testing Strategy

| Level     | Scope                                                                                                                  |
|-----------|------------------------------------------------------------------------------------------------------------------------|
| Unit      | Validation, auto-duration, wrapping, shrink, safe-zone maths, texture statistics (mean tone, gap ratio), mask containment. |
| Character | Parametrised over role × facing × prop × crest: renders without error; bounding box inside expected box; hand centre within 0.5 unit of shaft. |
| Snapshot  | Render both example scripts' first slide; compare SHA-256 against baselines keyed by dependency versions.             |
| Visual    | Perceptual check against `docs/reference/approved/*.png`: mean colour per region within ΔE 8; manual owner sign-off. |
| Command   | Exact FFmpeg argument lists, without running FFmpeg.                                                                   |
| E2E       | Render both examples; `ffprobe` checks resolution, fps, codec, pix_fmt, duration ± 0.1 s.                             |
| Guard     | No network imports; no `shell=True`; no crackle function or dark random strokes in `textures.py`.                     |

---

## 13. Acceptance Criteria

| ID    | Criterion                                                                                                                  | Covers         |
|-------|----------------------------------------------------------------------------------------------------------------------------|----------------|
| AC-01 | `render --script examples/nu_tuong/script.json` exits 0 and produces an MP4.                                               | FR-01, 80–82   |
| AC-02 | `ffprobe`: 1080×1920, 30 fps, h264, yuv420p, duration = Σ slides ± 0.1 s.                                                   | FR-82–83       |
| AC-03 | First slide of `nu_tuong` matches `scene_group.png` in composition, palette, and line quality (owner sign-off; region ΔE ≤ 8). | FR-31, 40–47 |
| AC-04 | First slide of `me_linh` matches `scene_landscape.png` likewise.                                                           | FR-32, 35–36   |
| AC-05 | No crossing peak outlines and no texture outside its mask (automated).                                                     | FR-35–36       |
| AC-06 | No character overlaps seal, tag, text, or another head (automated).                                                        | FR-48          |
| AC-07 | Every role × facing × prop renders; hands sit on shafts, including the `oar` shaft through (17.3, −60.5) and (25, 0) (automated). | FR-40–46       |
| AC-08 | Vietnamese text renders with zero missing glyphs.                                                                          | §8.4           |
| AC-09 | Changing `palette.gold` changes all gold elements with no code change.                                                     | C-07           |
| AC-10 | `--preview` creates PNGs and never spawns FFmpeg.                                                                          | FR-02          |
| AC-11 | `validate` on a script with three errors reports all three, exit 3; missing sources only warns.                           | FR-11, 13      |
| AC-12 | Two renders of the same input give byte-identical PNGs.                                                                    | NFR-02         |
| AC-13 | `--music` yields audio equal to video length with fade-out.                                                                | FR-85          |
| AC-14 | Without FFmpeg on PATH: exit 4 with install guidance.                                                                      | §11            |
| AC-15 | `pytest`, `ruff check`, `mypy --strict history_shorts` pass; guard tests pass.                                             | NFR-07–09, C-08 |

---

## 14. Milestones

| Milestone                  | Deliverables                                                                                   | Exit criteria          |
|----------------------------|------------------------------------------------------------------------------------------------|------------------------|
| M1 — Foundation            | Scaffold, `config`, `errors`, `layout`, `text`, `canvas`, theme `son_mai`, unit tests.        | AC-08, AC-11           |
| M2 — Textures & chrome     | `textures`, `compose`, `chrome`; slide with chrome + text only.                                | AC-09, AC-12 (partial) |
| M3 — Characters            | `characters/*`, formations, `gallery` command.                                                | AC-06, AC-07           |
| M4 — Scenes & templates    | `scene/*`, `group` and `landscape` templates, both example scripts, `--preview`.              | AC-03, AC-04, AC-05, AC-10 |
| M5 — Video                 | `ffmpeg`, `video`, music, report, E2E tests.                                                  | AC-01, AC-02, AC-13, AC-14 |
| M6 — Polish                | `--jobs`, `zoom_in` motion, caching, README, final QA.                                        | All AC                  |
| M14 — Animated shots       | Schema 2.6: `shots`, actors, moves, camera, shot transitions, per-frame compositor, contact-sheet preview (Appendix A.9). | AC-57…AC-64             |

Every milestone ends with green tests and a CHANGELOG entry. Visual milestones (M2–M4) end with preview PNGs shown to the owner.

---

## 15. Assets, Licensing, and Historical Content

- Fonts: Liberation Serif (SIL OFL 1.1), bundled with licence. No other bundled fonts.
- All scene elements and characters are original procedural drawings; reference images inspire, they are not traced.
- Optional future textures must be CC0 (e.g. ambientCG, Poly Haven) or the owner's own photographs, listed in `assets/SOURCES.md`.
- No bundled music.
- Scripts carry `sources`. Statements from folk records or temple legends are worded as such ("theo thần tích", "theo truyền thuyết").
- Costume and props are stylised, not reconstructions; slides must not claim historical exactness for them.

---

## 16. Risks and Open Questions

| ID   | Item                                                                                       | Mitigation / default                                                              |
|------|--------------------------------------------------------------------------------------------|-----------------------------------------------------------------------------------|
| R-01 | Company machine may block installing pycairo, scipy, or FFmpeg.                            | Verify in M1; document conda / portable FFmpeg options in README.                 |
| R-02 | Cairo or numpy version changes alter pixels and break snapshots.                          | `pyproject.toml` declares ranges valid on Python 3.10 (`numpy>=1.26`, `scipy>=1.11`, `Pillow>=10.1`, `pycairo>=1.25`). `constraints.txt` pins the dev versions (pycairo 1.29.2, numpy 2.4.6, scipy 1.17.1, Pillow 13.0.0); those pins need Python ≥ 3.11, so snapshot baselines exist only for pinned sets. |
| R-03 | All characters share one face and silhouette.                                              | FR-49 variation now; SVG-authored parts later (FR-51).                            |
| R-04 | Eggshell computation is slow on large masks.                                               | Bounding-box restriction (FR-62) and caching (FR-66).                             |
| R-05 | Close-up portrait composition (prototype sample 2) was not approved.                      | Out of scope for v2.0; revisit with redesigned face and hands.                    |
| Q-01 | Should the legacy bronze theme be migrated to the v2 engine?                               | Default: no; keep in `docs/reference/legacy/` only.                               |
| Q-02 | Should text appear inside scenes (banners, scrolls)?                                       | Default: no for v2.0.                                                             |

---

## Appendix A — v2.1 storyboard (planned, not in v2.0)

Recorded so later work does not contradict it. Nothing here is implemented in v2.0, and C-01 and C-02 stay unchanged.

**A.1 Narration.** The owner runs VoiceStudio separately; history-shorts runs no TTS (C-01). Planned behaviour:

- Export one narration `.txt` per segment, using `[pause Nms]` markers and no custom emotion tags.
- Mix the owner's voice files into the video.
- Duck the music under the voice.
- Fit each slide's duration to the length of its voice file.

The contract below (A.1.1–A.1.9) fixes how history-shorts and the owner's separate sound project exchange data. It is milestone M7; drafted 2026-11-11 and implemented on branch `feat/m7-narration`. The owner's voice files and the narrated example stay outside the repo.

#### A.1.1 Boundary

```
history-shorts                         sound project (owner's, separate repo)
──────────────                         ──────────────────────────────────────
script.json ── export-narration ──►  narration/manifest.json + <id>.txt
                                                 │  VoiceStudio (TTS), run by the owner
                                                 ▼
render --audio ◄───────────────────  voice/audio_manifest.json + <id>.wav
```

- The two sides share **files only**: no imports, no subprocess calls, no network in either direction. history-shorts never starts the sound project or VoiceStudio.
- history-shorts owns the narration text, slide timing, mixing, and loudness. The sound project only turns each `.txt` into an audio file and writes the audio manifest.
- Both manifests carry `"kind"` and `"schema_version"`; each side rejects a kind or major version it does not know.

#### A.1.2 Script additions (`schema_version` `"2.1"`)

`"2.0"` scripts stay valid and render exactly as before. `"2.1"` adds two optional Slide fields:

| Field       | Type   | Req | Default        | Notes |
|-------------|--------|-----|----------------|-------|
| `id`        | string | no* | `sNN` (1-based, 2 digits) | `^[a-z0-9][a-z0-9_-]{0,31}$`, unique in the script. *Required on every slide when any slide has `narration`, so voice files stay matched when slides are inserted or reordered. |
| `narration` | string | no  | none           | Spoken text, Vietnamese, 1–600 chars after normalisation. May contain pause markers. No emoji, no other bracket tags. Separate from `subtitle` (on-screen text). |

- **Pause marker:** `[pause Nms]`, N an integer 50–3000, exactly this spelling. Any other `[...]` is a validation error.
- **Normalisation** (used for the file and the hash): Unicode NFC, CRLF/CR → LF, trailing spaces removed per line, leading/trailing blank lines removed.

#### A.1.3 `export-narration` command

```
python -m history_shorts export-narration --script PATH --out DIR
```

- Writes `DIR/<id>.txt` for each slide with `narration` (UTF-8, no BOM, LF, the normalised text plus one final LF) and `DIR/manifest.json`. Slides without narration get no file.
- Writes only inside `DIR`; overwrites only files it names in the manifest. Re-running on an unchanged script produces byte-identical output.

`manifest.json` (narration manifest):

```json
{
  "kind": "history-shorts.narration",
  "schema_version": "1.0",
  "script_title": "Nữ tướng thời Hai Bà Trưng",
  "segments": [
    { "id": "s01", "file": "s01.txt", "text_sha256": "<hex>", "chars": 142 }
  ]
}
```

`text_sha256` is the SHA-256 of the exact `.txt` file bytes, so the sound project can recompute it from the file alone. Segment order is slide order.

#### A.1.4 Producer rules (the sound project)

- For each narration segment, produce one audio file. Name it `<id>.wav` by convention; the manifest maps the name.
- Copy each segment's `text_sha256` unchanged from the `.txt` it read. Never recompute it from edited text.
- Leave loudness and silence trimming to history-shorts; light trimming of leading/trailing silence is allowed.
- Accepted audio: WAV (PCM 16/24-bit or float) or FLAC; mono or stereo; any sample rate (resampled to 48 kHz on mix). Length 0.3 s to 14.0 s.

`audio_manifest.json`:

```json
{
  "kind": "history-shorts.audio",
  "schema_version": "1.0",
  "segments": [
    { "id": "s01", "file": "s01.wav", "text_sha256": "<hex>" }
  ]
}
```

- `file` paths resolve relative to the manifest and must stay inside its directory (no `..`, no absolute paths).
- Optional per segment: `"gain_db"` (−12 to +12, default 0) for manual level fixes. Unknown keys warn.

#### A.1.5 Validation (`validate` and `render` with `--audio PATH`)

| Situation | Result |
|-----------|--------|
| Narrated slide with no segment of the same `id` | Error, names the slide id. |
| `text_sha256` differs from the current normalised narration | Error "narration changed since recording; re-record: s03, s07". |
| Audio file missing, outside the manifest dir, unreadable by `ffprobe`, or length outside 0.3–14.0 s | Error with resolved path. |
| Slide needs more than 15 s (A.1.6) | Error with voice length and limit. |
| Segment id not in the script, or segment for a slide without narration | Warning; the segment is ignored. |
| Script has `narration` but `render` runs without `--audio` | Warning; slides use FR-83 timing and no voice. |

Errors exit 3. Measuring audio needs `ffprobe`; when it is missing, exit 4 as in §11.

#### A.1.6 Timing

For a slide with voice, with `v` = measured voice length:

`required = ceil_to_frame(audio.lead_in + v + audio.tail)` (frame = 1/fps)

- `duration` absent → slide duration = `required`.
- `duration` present and ≥ `required` → `duration` wins; the voice still starts at `lead_in`.
- `duration` present and < `required` → validation error.
- Slides without voice keep FR-83.

Voice for a slide starts at slide start + `lead_in`. AC-02's "duration = Σ slides" still holds.

#### A.1.7 Mixing

- **Voice track:** each voice resampled to 48 kHz stereo, `gain_db` applied, placed with `adelay` at its slide offset, joined with `amix` (normalisation off).
- **Music** (`--music`, FR-85 unchanged otherwise): ducked under the voice with `sidechaincompress` keyed on the voice track.
- **Master:** voice + ducked music → `loudnorm` single pass to `audio.loudness_lufs` / `audio.true_peak_db`, then AAC 192 kbps 48 kHz stereo as today.
- No voice, music only → today's command, unchanged.
- No `--audio` → FFmpeg commands byte-identical to v2.0.
- All filter graphs are built as `list[str]` arguments (NFR-09).

Optional theme block `audio` (all keys optional; defaults shown):

```json
"audio": {
  "lead_in": 0.3, "tail": 0.5, "voice_gain_db": 0.0,
  "duck": { "threshold": 0.05, "ratio": 8, "attack_ms": 20, "release_ms": 300 },
  "loudness_lufs": -14.0, "true_peak_db": -1.5
}
```

#### A.1.8 CLI, report, errors

- `render` and `validate` gain `--audio PATH` (an `audio_manifest.json`). New sub-command `export-narration` (A.1.3).
- The render report adds `audio`: manifest path and SHA-256, and per slide `{id, voice_file, voice_seconds, duration}`. The console summary adds a voiced-slide count.
- New §11 rows: stale narration (exit 3), bad audio file (exit 3), slide too long for its voice (exit 3).
- Guard test extended: no TTS/ASR packages imported in `history_shorts/` (for example `pyttsx3`, `gtts`, `TTS`, `whisper`, `vosk`).
- New sub-command `audio-manifest --narration DIR [--voices DIR]` (owner-approved 2026-11-13). It pairs each segment of `DIR/manifest.json` with `<id>.wav` or `<id>.flac` in the voices folder (default: `DIR`), copies `text_sha256` unchanged and writes `audio_manifest.json` into the voices folder, so the sound project only has to save audio files. Errors (exit 3, nothing written): a `.txt` whose bytes no longer match the manifest (re-export), a missing voice, both `.wav` and `.flac` for one id, or a voice file older than its `.txt` (re-record). `gain_db` from an existing `audio_manifest.json` is kept for segments whose `text_sha256` is unchanged. It reads and writes files only and starts nothing (A.1.1).
- `export-narration` does not rewrite a file whose bytes are unchanged, so the `.txt` mtime only moves when its text changes.
- `tools/make_video.py` (outside the package, so A.1.1 still holds for `history_shorts/`) runs validate → export-narration → owner-supplied `--voice-cmd` for each missing or stale voice (argument list, no shell) → audio-manifest → render. Without `--voice-cmd` it lists the voices to record and exits 3.

#### A.1.9 Acceptance (M7)

| ID    | Criterion |
|-------|-----------|
| AC-16 | `export-narration` writes one `.txt` per narrated slide and a manifest whose `text_sha256` matches each file's bytes; a second run is byte-identical. |
| AC-17 | With `--audio`, each voiced slide lasts `ceil_to_frame(lead_in + v + tail)` (± 1 frame) and the video duration equals Σ slides ± 0.1 s. |
| AC-18 | Editing one slide's `narration` after export makes `validate --audio` exit 3, naming that slide's id. |
| AC-19 | Without `--audio`, every FFmpeg command equals the v2.0 command for the same input (command tests). |
| AC-20 | With voice and music, music level drops while voice plays (measured RMS in a voiced window vs a music-only window), and integrated loudness is within ±1 LU of `loudness_lufs`. |
| AC-21 | Guard: no TTS/ASR imports in `history_shorts/`; no network imports (C-01, C-02). |

M7 deliverables: `script.json` 2.1 fields, `export-narration`, audio manifest loading and validation, timing, mix graph, report fields, an example narrated script with owner-supplied voice files kept out of the repo, README section on the sound-project workflow.

**A.2 Motions, transitions and sound cues.** Milestone M8, owner-approved 2026-11-12 (transitions, camera motions, tone, text fade-in, sound effects, music cuts). Split screen and pop-up name cards stay planned. All new fields are optional, need `schema_version` `"2.1"`, and a script that uses none of them produces FFmpeg commands byte-identical to before (AC-19 still holds).

#### A.2.1 Slide fields

| Field        | Type   | Default | Notes |
|--------------|--------|---------|-------|
| `motion`     | enum   | `none`  | Adds `zoom_out` (106 % → 100 %), `pan_left`, `pan_right`, `pan_up`, `pan_down` (view held at 110 % and moved edge to edge over the slide). |
| `transition` | enum   | `cut`   | How this slide enters from the previous one: `cut` (theme fades, as v2.0), `fade`, `fadeblack`, `dissolve`, `slideleft`, `slideright`, `slideup`, `wipeleft`, `wiperight`, `circleopen`. Ignored with a warning on the first slide. |
| `tone`       | enum   | `none`  | Colour grade of ground, scene and chrome (not text): `warm`, `cold`, `gray`. Values from the theme `tones` block. |
| `text_in`    | enum   | `none`  | `fade`: title and subtitle stay still on a separate layer and fade in after `text_in.delay` over `text_in.duration`, while the scene keeps its motion. |
| `sfx`        | array  | `[]`    | Up to 4 cues `{ "file": path, "at": s, "gain_db": dB }`. `file` resolves relative to the script, must exist and contain audio; `at` ≥ 0 and before the slide ends; `gain_db` −24…+12, default 0. Files are the owner's; with `schema_version` `"2.2"` a cue may instead name a synthesized `sound` (A.4). history-shorts never downloads sound. |
| `music_cut`  | object | none    | `{ "at": s, "duration": s }`: music is silent from slide start + `at` for `duration` (0.1–5 s), with 50 ms ramps. Warning when rendered without `--music`. |

#### A.2.2 Theme additions (all optional; defaults shown)

```json
"transition": { "fade_in": 0.3, "fade_out": 0.3, "duration": 0.5 },
"text_in": { "delay": 0.3, "duration": 0.5 },
"tones": {
  "warm": { "saturation": 1.1, "brightness": 1.05, "tint": [255, 190, 120], "strength": 0.10 },
  "cold": { "saturation": 0.55, "brightness": 0.85, "tint": [90, 120, 150], "strength": 0.25 },
  "gray": { "saturation": 0.0, "brightness": 0.9, "tint": [128, 128, 128], "strength": 0.0 }
}
```

#### A.2.3 Timing and assembly

- A transition into slide k+1 overlaps the end of slide k: clip k is encoded `transition.duration` longer and the clips are joined with FFmpeg `xfade` at offset = start of slide k+1. Slide starts, voice offsets and the total (Σ slides, AC-02) do not change. The overlap is clamped to half of the shorter neighbouring slide. Theme fades are dropped at a boundary that has a transition.
- With any transition the join re-encodes (libx264, theme `crf`); without one it stays the stream-copy concat.
- Sound effects start at slide start + `at`, are mixed after ducking (they do not duck the music) and go through the same `loudnorm` as voices.

#### A.2.4 Acceptance (M8)

| ID    | Criterion |
|-------|-----------|
| AC-22 | Every new `motion`, `transition` and `text_in` value renders; video duration equals Σ slides ± 0.1 s with transitions. |
| AC-23 | A `tone` slide differs from the same slide without tone only outside the text boxes. |
| AC-24 | An `sfx` cue is audible at its offset (RMS in a 0.2 s window after `at` exceeds the window before); a `music_cut` window is silent in a music-only render. |
| AC-25 | A script without A.2 fields produces the same FFmpeg commands as before (command tests). |

**A.3 Poses.** Kneeling and riding an elephant (see FR-50).

**A.4 Living slides and synthesized sound.** Milestone M9, owner-approved 2026-11-13 (design: `docs/superpowers/specs/2026-11-13-living-scenes-sfx-design.md`). All fields need `schema_version` `"2.2"`; a 2.0/2.1 script renders exactly as before (AC-30).

#### A.4.1 Script fields

| Field | Where | Default | Notes |
|-------|-------|---------|-------|
| `living` | slide | `false` | The scene is split into planes (far, mid, near) that move at different speeds under the slide's `motion`; frame, seal, tag and text stay fixed. Ambient motion: clouds and birds drift, river ripples, boats bob, lotus sways, lanterns float and flicker, sun/moon glow pulses. `motion: none` drifts very slightly. |
| `particles` | slide | `none` | `petals`, `dust`, `embers`: a few light particles in the visual region, on living slides only. Schema 2.5 adds `mist`, `smoke`, `rain`, `light_rays`, and accepts an array of up to two distinct names (e.g. `["mist", "embers"]`); each is drawn as its own looping sprite. |
| `auto_sfx` | slide | `true` | A `whoosh` is added under a `slideleft`, `slideright`, `slideup`, `wipeleft`, `wiperight` or `circleopen` transition into this slide, panned with it, at theme `sfx.auto_whoosh_db`. |
| `sfx[].sound` | cue | — | Instead of `file`: `gong`, `drum`, `bell`, `whoosh`, `wind`, `water`, synthesized in code (numpy/scipy, no AI, no download). Exactly one of `file` and `sound`. |
| `sfx[].duration` | cue | — | Required for `wind` and `water` (0.5–14 s, must end within the slide); optional for `whoosh`; rejected for the others. |
| `sfx[].shake` | cue | `false` | `gong` and `drum` only: a short damped shake of the moving planes at `at` (warning on a still slide). |
| `scene.layers[].plane` | layer | type default | `far`, `mid` or `near` override. Planes never step back down the list; a raised plane is a warning. |

#### A.4.2 Theme additions (all optional)

`living`: `travel_px` per plane (far 30, mid 60, near 90), `zoom_factor` (0.35, 0.7, 1.0), `idle_drift` 0.15, `prescale` 2, `loop_seconds` 2.0, `shake_px` 6, `shake_seconds` 0.4, `cloud_drift_px_s` 6, `bird_drift_px_s` 18, `bob_px` 5, `roll_deg` 1.2, `sway_deg` 1.0, `ripple_px` 2, `flicker` 0.06, `glow_pulse` 0.03, `particle_count` 14, `particle_colors` (`petals` pink, `dust` gold_lt, `embers` vermilion, `mist` egg, `smoke` gray_lt, `rain` egg, `light_rays` gold_lt; palette keys).
`sfx`: `sample_rate` 48000 (or 44100), `auto_whoosh_db` −14, `reverb_wet` 0.25, `reverb_seconds` 2.2, `jitter` 0.03.

#### A.4.3 Rendering

- Planes are recovered exactly from the still pipeline (grain and tone are linear), so a living slide's first frame matches its `--preview` PNG. Planes are padded with edge replication by a whole multiple of 9×16 px covering travel, shake and drift.
- Ambient motions are periodic over `loop_seconds` and are the identity at the loop start. Banners and character flags wave from 2.3 on (A.5).
- FFmpeg cuts a moving window from each group of planes with `zoompan` on `yuva444p` at `prescale`; motion is eased `(1 − cos πt)/2`.
- Synthesized cues are written as 16-bit WAV in the render temp directory with RNG `[seed, slide, cue]` and mixed like file cues.

#### A.4.4 Acceptance (M9)

| ID | Criterion |
|----|-----------|
| AC-26 | Each synthesized sound is deterministic, finite, peaks at −1 dBFS and its power-weighted spectral centroid lies in its documented range. |
| AC-27 | Synthesized cues and the auto whoosh are audible at their offsets; no whoosh with `auto_sfx: false`. |
| AC-28 | In a living render the chrome band is stable, nearer planes move more than farther ones, no scene pixel is exposed, and an early frame matches the preview (region ΔE ≤ 2). |
| AC-29 | Every ambient loop is seamless and is the identity at its start. |
| AC-30 | Scripts without 2.2 fields produce the same FFmpeg commands and snapshots as before. |
| AC-31 | Render time of the updated `hai_ba_trung` example is reported against M8. |

**A.5 Character and scene animation.** Milestone M10, owner-approved 2026-11-20 (design: `docs/superpowers/specs/2026-11-20-character-scene-animation-design.md`). All fields need `schema_version` `"2.3"`; a 2.2 script, living or not, renders exactly as before. FR-50 `kneeling` and `seated` are delivered through a character's `pose`.

#### A.5.1 Script fields

| Field | Where | Default | Notes |
|-------|-------|---------|-------|
| `id` | character | none | `[a-z0-9_]{1,32}`, unique per slide; what an action's `who` names. Template characters have default ids: `group` `leader_1`, `leader_2`, `general_alt_1`, `general_alt_2`, `general_1`, `general_2`; `landscape` crew `crew_1` to `crew_4`. |
| `pose` | character | `standing` | `standing`, `kneeling`, `seated`: the pose at the slide start, also in the preview. |
| `idle` | character | `true` | On a living slide the character breathes and sways slightly; `false` keeps it still between actions. |
| `on` | character (characters layer) | none | Index of a `boat` layer of the same scene; the character bobs with that boat. All characters of one layer share one boat; crew never use it. |
| `actions` | slide | `[]` | `{"who", "do", "at", "duration"?}`: character `who` performs `do` from `at` s. `do` is `rally`, `bow`, `kneel`, `sit`, `stand_up`, `raise_flag`, `look`. Errors: unknown id or action, two actions of one character overlapping, an action ending after the slide (auto timing when no voice is given), `stand_up` without a kneeling or seated character, `raise_flag` without a flag. A warning on a still slide. |

On a 2.3 living slide, without any new field: furnace flames flicker, temple incense smoke sways, banners and the elephant flag wave, characters and boat crew breathe and sway and their flags wave.

#### A.5.2 Theme additions (all optional, `living` block)

`flame_px` 10, `flame_glow` 0.08, `smoke_sway_px` 8, `cloth_wave` 0.08, `idle_loop_seconds` 4.0, `breath_scale` 0.006, `idle_sway_deg` 0.6, `idle_head_deg` 1.0, `flag_wave_hz` 0.5.

#### A.5.3 Rendering

- Moving scene layers are redrawn at each loop phase (phase 0 is the still drawing), not warped.
- Characters are drawn through the kit's rig: joints at the waist, neck, shoulders and elbows; the robe is cut under the belt and a hanging sleeve at its elbow. A held prop moves with the hand without turning (a spear stays upright; when the hand drops the shaft slides through it). A raised sleeve shows the kit's fist. Kneeling squashes and widens the skirt and lowers the upper body.
- A characters layer (or a boat with crew) is one sprite drawn frame by frame inside a box from the posed geometry; with actions it spans the clip, otherwise it loops one idle breath.
- FR-48 is checked over the motion: 25 slide samples plus 11 per action; a new hit reads "overlaps X while moving".

#### A.5.4 Acceptance (M10)

| ID | Criterion |
|----|-----------|
| AC-32 | `--preview` and still slides are unchanged (snapshots); a living first frame matches the preview within region ΔE ≤ 2. |
| AC-33 | In every pose the hand centre is within 0.5 unit of the shaft and a held spear is upright. |
| AC-34 | No gap opens at the elbow or waist in any sampled pose. |
| AC-35 | Idle and redraw loops are seamless; non-moving pixels stay the same. |
| AC-36 | A carried character moves with its boat within 1 px. |
| AC-37 | Every 2.3 validation rule has a test; FR-48 uses the motion's union boxes. |
| AC-38 | Render time of the updated `hai_ba_trung` example is reported against 2.2. |

**A.6 Artwork files.** Milestone M11, owner-approved 2026-11-21 (design: `docs/superpowers/specs/2026-11-21-artwork-files-design.md`, guide: `docs/artwork-guide.md`). New scene objects are JSON files in `themes/<theme>/artwork/`, drawn by one layer; no Python per object. For scene objects this replaces FR-51's SVG authoring (no SVG renderer is added). Part of schema `"2.3"`.

#### A.6.1 Layer and file

- Layer: `{"type": "artwork", "name": "<file stem>", "x", "y", "scale" (1), "flip" (1 or -1), "plane"?}`; `name` matches `[a-z0-9_]{1,40}`. The plane defaults to the file's `plane`.
- File: `{"artwork": "1", "title", "description"?, "plane"?, "parts": [...]}`. A part has one geometry (`d` SVG path string, `ellipse`, `rect`), optional `fill` (`color` + `alpha`; `gradient` [key, key] + `dir`; `stops` [[key, alpha, offset], …] + `dir` (optional `span` [start, end], else the part's bounds) or `radial` [cx, cy, r]; `texture` `gold_leaf`/`eggshell` with `tile`/`worn`/`cell`/`gap` in units), `stroke` (`color`, `width` 0.2–20, `alpha`), `alpha`, `clip` (an earlier part id), `motion`.
- Limits: 1000 parts, 50 000 path numbers, coordinates within ±2000.

#### A.6.2 Motion

`flicker` (`amp`), `wave` (`amp`, `pole`), `sway` (`deg`, `pivot`), `rise` (`amp`), `pulse` (`amp`); each × theme `living.artwork_motion` (default 1, range 0–3). Phase 0 is the still drawing and every motion is periodic. Textured parts, parts clipped to them, and textured parts clipped to moving parts may not move.

#### A.6.3 Commands

`validate` checks every artwork a script names (unknown names suggest close ones; file problems are reported at `artwork/<name>.json › <path>`). `artwork check [--name N] [--dir D]` validates the library (or the folder `D`, A.6.5); `artwork preview --name N --out PNG [--phases 4]` writes phases side by side; `gallery` also writes `<out>_artwork.png`.

#### A.6.4 Acceptance (M11)

| ID | Criterion |
|----|-----------|
| AC-39 | The path parser handles every command, absolute and relative, arcs and exponents, and reports the character position of a mistake. |
| AC-40 | `tablet_altar` renders within mean ΔE ≤ 3 of the Python `tablet` layer in the visual region. |
| AC-41 | Textures stay inside their part's mask and are deterministic. |
| AC-42 | Phase 0 equals the still drawing, phase 1 equals phase 0, only moving parts change. |
| AC-43 | Every artwork validation rule has a test; a 2.2 script with `artwork` fails. |
| AC-44 | `artwork check`, `artwork preview` and the gallery sheet are tested. |

#### A.6.5 Per-script artwork (M14, 2026-11-26)

**Per-script artwork (M14, 2026-11-26).** A script may carry its own artwork files in an `artwork/` folder next to `script.json` (design: clip-publisher `docs/superpowers/specs/2026-11-26-claude-drawn-artwork-design.md` §5.1). An `artwork` layer named `N` resolves to `<script folder>/artwork/N.json` first, then `themes/<theme>/artwork/N.json`; the script folder is the script file's own folder, never the working directory. A name in the script folder that the theme library also has is a validation error at the layer (`artwork "N" in the script folder shadows the theme artwork`). Only `*.json` files whose stem matches `[a-z0-9_]{1,40}` count; other files and sub-folders are ignored. Unknown names suggest close names from both folders. `artwork check` and `artwork preview` take `--dir D`, which replaces the theme library by `D` (the palette still comes from `--theme`). `tools/publish_final.py` copies the script's `artwork/` folder (valid names only) into `final/<name>/artwork/`. No schema change: this applies to every script that can use `artwork` (2.3 and later). A script with no `artwork/` folder renders exactly as before.

| ID | Criterion | Tests |
|----|-----------|-------|
| AC-57 | Script-folder lookup before the theme library, independent of the cwd; shadowing is an error; unknown names suggest from both folders; edited files are re-read; junk files are ignored. | `tests/test_artwork_script_dir.py` |
| AC-58 | `artwork check --dir` and `artwork preview --dir` read only that folder. | `tests/test_artwork_cli.py` |
| AC-59 | `publish_final.py` copies the script's `artwork/` folder (valid names only) and a republish replaces it. | `tests/test_publish_final_tool.py` |

**A.7 Warrior kit.** Milestone M12, owner-approved 2026-11-22 (design: `docs/superpowers/specs/2026-11-22-male-warrior-kit-design.md`; approved look: `docs/reference/approved/warrior_male_roles.png`, `warrior_male_faces.png`). New fields need `schema_version` `"2.4"`.

#### A.7.1 Roles, props and fields

| Role | Kit | Helmet | Body | Default prop |
|------|-----|--------|------|--------------|
| `viet_general` | `warrior_male` | `viet_helmet` (plume) | `lamellar_cape` | `flag` |
| `viet_soldier` | `warrior_male` | `topknot_wrap` | `tunic` | `spear` |
| `northern_general` | `warrior_male` | `northern_helmet` (tassel) | `lamellar_cape` | `sword_sheathed` |
| `northern_soldier` | `warrior_male` | `northern_helmet` (tassel) | `lamellar` | `spear` |

- New props `sword_sheathed` (at the near hip, never drawn) and `shield` (on the far forearm); each kit accepts only its own props (`ancient_female`: flag, spear, oar, none; `warrior_male`: flag, spear, sword_sheathed, shield, none).
- Character fields: `helmet` (`topknot_wrap`, `viet_helmet`, `northern_helmet`, `cap`), `body` (`tunic`, `lamellar`, `lamellar_cape`), `armour` and `banner` (palette keys).
- Palette keys `steel`, `steel_dk`, `indigo`, `indigo_dk` (optional; fallbacks `gold_dk`, `brown`, `jade`, `black`).
- All male roles share one face (squarer jaw, no blush, level brows, thin lip line); sides differ only in headwear, armour, colours and banners.
- Actions: with a spear, flag or oar the far arm gestures; with a sheathed sword, a shield or nothing the near arm does.

#### A.7.2 Acceptance (M12)

| ID | Criterion |
|----|-----------|
| AC-45 | Owner-approved reference PNGs exist for the four roles. |
| AC-46 | Every role × facing × allowed prop draws; still and rest-pose rig match (M10 tolerance). |
| AC-47 | Hand on shaft for spear and flag in every pose; sword at the hip; shield on the far forearm. |
| AC-48 | All actions run on all four roles; no cracks at elbows, waist or cape. |
| AC-49 | The face and features of all male roles are pixel-identical. |
| AC-50 | Themes without the new palette keys still load. |

**A.8 Images and connected slides.** Milestone M13, owner-approved 2026-11-25 (design: `clip-publisher/docs/superpowers/specs/2026-11-25-scene-images-living-design.md` §5.2). New fields need `schema_version` `"2.5"`; a 2.0–2.4 script renders exactly as before (command tests and snapshots). The renderer runs no model and fetches nothing: photos and AI illustrations are files produced elsewhere and named by the script (C-01, C-02, C-06).

#### A.8.1 The `image` layer

| Field | Required | Notes |
|-------|----------|-------|
| `file` | yes | PNG or JPEG, relative to the script folder. Must exist and decode (validation decodes it, at reduced size for JPEG, so a truncated file is an error there and not at render time); a short side under 768 px is a warning. 16-bit gray PNGs are scaled to 8 bits. |
| `kind` | yes | `photo` (a real picture) or `illustration` (an AI image). |
| `fit` | no | `fill` (default for `illustration`): covers the visual region inside the gold frame, centre-cropped on `focus`, faded at its top and bottom edge (theme `image.feather_px`). `frame` (default for `photo`): the whole picture inside a lacquer "artefact" frame (two gold lines) on the lacquer ground; see "Framed layout" below. |
| `focus` | no | `[u, v]`, 0–1 each, default `[0.5, 0.5]`: crop centre, and the point `push_in` moves toward. |
| `planes` | no | `{ "far", "mid", "near" }`: three PNG files of the same pixel size as `file` (RGBA cut-outs made elsewhere), each path relative to the script folder like `file`. Only with `fit: fill`; not together with `plane`. Without it the whole image is one plane (`mid`, or the layer's `plane`). Each file is checked like `file`. |
| `credit` | photo: yes; illustration: no | Source line in the caption, at most 80 characters. Leading and trailing spaces are dropped first, so a blank credit counts as missing. |

- An illustration's caption is always the theme label (`image.label`, default "Ảnh minh hoạ"), followed by " · " and its `credit` when one is given; a script cannot switch the label off. A photo's caption is its `credit`.
- A slide with `claim: true` and an `illustration` layer is an error: an AI picture is never evidence.
- Photos keep the theme's fine grain like every drawn layer and slide `tone` applies to both kinds, but the warm sheen (theme `textures.sheen`) is left out where a photo covers the canvas (`fill` or `frame`): a photo is a record, not a painted surface. Illustrations and drawn layers keep the sheen. On a living slide the fixed sheen plane is masked only where the photo covers the canvas in every frame (its coverage eroded by its plane's largest camera move), so the ground a moving photo uncovers keeps its sheen; the photo's outer strip keeps a faint sheen there, the only place the first frame differs from the still slide.
- `image` layers mix with drawn layers in listed order (a `birds` or `lanterns` layer after an `image` is drawn over it).
- The caption is drawn in the chrome, so it stays still on living slides. Its ink, a soft dark backing included (theme `image.caption_shadow*`), stays inside the safe zone (x 80–930, clear of the Shorts buttons) and inside the chrome's inner frame line, 12 px from each. On a `fill` picture it sits 12 px inside the bottom-right corner (moved left to the safe zone); under a `frame` it sits on the lacquer ground below the frame's outer line, right-aligned with it, and below wherever the plane's motion can carry that line. A caption too wide for the safe zone is shortened with "…".
- Framed layout: the picture and its two lines fit inside the visual region and the chrome's inner frame line, less `image.frame_margin`, with room for the caption below. On a living slide the box also leaves room for its plane's largest camera move (A.4 travel plus hit shake for pans, `zoom_in`/`zoom_out` about the centre, `push_in` about `focus`), so the frame never crosses the chrome frame or leaves the visual region; the same picture is therefore a little smaller on a living slide than on a still one.
- On a living slide the planes move by depth under the slide's `motion` (the same far/mid/near travel and zoom as A.4); a layer without `planes` moves as one plane.

#### A.8.2 Theme block `image` (optional; defaults shown)

| Key | Default | Meaning |
|-----|---------|---------|
| `label` | `"Ảnh minh hoạ"` | Caption of an illustration. |
| `caption_size` | 22 | Caption font size, px (8–96). |
| `caption_color`, `caption_alpha` | `gold_lt`, 0.85 | Palette key and opacity of the caption. |
| `caption_shadow`, `caption_shadow_alpha`, `caption_shadow_px` | `shadow`, 0.8, 3 | Palette key, opacity and spread (px, 0–12; 0 turns it off) of the soft dark backing behind the caption, for legibility on bright pictures. |
| `frame_margin` | 16 | Clearance, px, between a framed image's outer line (wherever its plane moves) and the chrome's inner frame line, the visual region's edges and the caption. |
| `frame_width`, `frame_gap` | 6, 8 | Outer frame line (the inner one is a third of it) and the gap between the two lines, px. |
| `frame_color` | `gold` | Palette key of the frame lines. |
| `feather_px` | 28 | Fade of a `fill` image at the top and bottom of the visual region, px. |

#### A.8.3 Connected camera

| `motion` | Needs | Behaviour |
|----------|-------|-----------|
| `continue` | `living: true`; a moving, living previous slide | Keeps the previous slide's resolved motion (so a chain keeps one direction). The previous slide does not ease out and this one does not ease in at the join, so the camera does not stop between them. |
| `push_in` | `living: true` | Moves in toward the first image layer's `focus` (the centre if none), twice the `zoom_in` step, near planes faster than far ones. |

Easing is `in` = `t*t*(2-t)`, `out` = `t*(1+t-t*t)`, `none` = `t` and `both` = (1−cos(πt))/2 (the old curve, used whenever nothing continues). The `in` curve ends at linear speed and the `out` curve starts at it, so two chained slides meet at the same camera speed; a slide that both continues and is continued is linear.

#### A.8.4 Transitions

| `transition` | Behaviour |
|--------------|-----------|
| `zoomthrough` | `xfade` `zoomin`: the picture rushes toward the centre into the next slide. An automatic whoosh, panned to the centre, is added like A.4 (`auto_sfx`). |
| `depthfade` | `xfade` `dissolve`; and in the incoming living clip the `mid` then `near` planes fade in staggered during the overlap (`far` is there at once). On a still slide it warns ("needs living: true") and is a plain dissolve. |

Both use the overlap of A.2.3; every slide is still encoded alone.

#### A.8.5 Particles

`particles` takes `mist` (drifting bands), `smoke` (slow rising wisps), `rain` (streaks) and `light_rays` (slowly sweeping beams) besides `petals`, `dust` and `embers`, or an array of up to two distinct names, e.g. `["mist", "embers"]`. Living slides only; each is a looping sprite, deterministic from the seed. Default colours (theme `living.particle_colors`): `mist` and `rain` `egg`, `smoke` `gray_lt`, `light_rays` `gold_lt`. `gray_lt` is a new optional palette key (fallback `brown_lt`; `son_mai`: [176, 172, 164]).

#### A.8.6 Validation

| Case | Result |
|------|--------|
| 2.5 field under an older `schema_version` (`image` layer, `continue`, `push_in`, `zoomthrough`, `depthfade`, a new particle name or an array) | Error naming the version. |
| Image file (`file` or a `planes` file) missing, unreadable or truncated | Error with the resolved path (`not a readable image: …`). A file that still fails at render time stops it with `cannot read image <path>: …`. |
| `planes` size differs from `file` | Error with both sizes. |
| `credit` missing or blank on a photo, or over 80 characters | Error. |
| `fit: frame` with `planes`; both `plane` and `planes` | Error. |
| `illustration` on a slide with `claim: true` | Error. |
| `continue` or `push_in` without `living: true` | Error. |
| `continue` on the first slide, or after a `none` slide | Error. |
| `continue` after a slide without `living: true` (`continue needs a living previous slide`) | Error. |
| `depthfade` into a still slide | Warning. |
| Short side under 768 px | Warning. |

#### A.8.7 Acceptance (M13)

AC-40…AC-50 are taken by A.6 and A.7, so M13 starts at AC-51. M14 (A.6.5) continues at AC-57.

| ID | Criterion | Tests |
|----|-----------|-------|
| AC-51 | The `image` layer contract and its validation (A.8.1, A.8.6): kinds, fit defaults, `focus`, `planes` sizes, credit, claim rule, schema gate. | `tests/test_image_config.py` |
| AC-52 | `fill` and `frame` draw correctly (crop on `focus`, feather at top and bottom, frame lines, three planes composite to the flat image); theme `image` defaults and overrides. | `tests/test_image_layer.py` |
| AC-53 | The caption is drawn in the chrome: a photo's credit, the theme label on an illustration, none otherwise, still on living slides; inside the safe zone and the chrome's inner frame (shortened when too long), under a frame, with a dark backing. | `tests/test_image_caption.py` |
| AC-54 | Living slides move image planes by depth; a first frame matches the still; a single image is one `mid` plane; a framed photo stays inside the chrome's inner frame under every motion; the sheen skips photos. | `tests/test_living_image.py`, `tests/test_image_layer.py`, `tests/test_image_config.py` |
| AC-55 | `continue` and `push_in`: resolved motions, chained easing meets at equal speed, validation rules, `push_in` holds the focus point. | `tests/test_motion_continue.py` |
| AC-56 | `zoomthrough` and `depthfade` (xfade names, automatic centred whoosh, staggered planes, warning on still), and the four new particles with pairs and their colours. | `tests/test_transitions_m13.py`, `tests/test_particles_m13.py`, `tests/test_config_theme.py` |

---

**A.9 Animated shots (M14, schema 2.6).** Owner-approved 2026-12-06 ("gộp thành shot"; design: `docs/superpowers/specs/2026-12-06-shot-animation-design.md`). New fields need `schema_version` `"2.6"`; a 2.0–2.5 script renders exactly as before (command tests and snapshots). Every 2.6 slide goes through one per-frame Cairo compositor (`history_shorts/shots/`). The renderer runs no model and fetches nothing (C-01, C-02). Field names, limits and defaults below are as built; where the design document differs, this appendix wins.

#### A.9.1 Script fields

A top-level `shots` object maps a shot id (`^[a-z0-9][a-z0-9_-]{0,31}$`) to a shot. A slide names its shot with `shot`; consecutive slides with the same `shot` form that shot, and a shot id may not reappear after another shot. A 2.6 slide without `shot` is its own one-slide shot named `_<slide id>`, built from its `scene` (own `living`, `motion`, `transition`, `particles`, `auto_sfx`); its `transition` may be `cut` or `dissolve` only (anything else warns and becomes `dissolve`). `shots` and `shot`/`moves` under an older `schema_version` are errors naming the version.

| Shot field | Required | Notes |
|------------|----------|-------|
| `scene` | yes | A layer scene or a template scene, as on a slide. A layer may carry `id` (`^[a-z0-9_]{1,32}$`), making it an actor. A character with a `CharacterSpec.id` (in a characters layer `items`, a boat's `crew`, or a template's `characters` or boat `crew`) is a character actor. Ids are unique in a shot; `camera` is reserved. An `id` on an `image` layer is an error. |
| `actors` | no | Extra layer actors that are not in the scene, each `{ "id", "layer": {…}, "x", "y", "rotate", "scale", "opacity", "mirror", "depth" }`; they are appended to the scene's layers. Needs a layer scene (not a template). Image layers are rejected. Defaults come from the layer's own `x`, `y`, `scale`, `flip`; `depth` defaults to `mid`. |
| `camera` | no | Start view `{ "zoom": 0.25–8 (default 1), "center": [x, y] }`, `center` inside the 1080×1920 canvas, default `[540, 720]` (the centre of the visual region, where zoom 1 shows the scene unchanged). |
| `transition` | no | How the shot enters from the previous one: a name or `{ "kind", … }`; see A.9.4. Default `cut`. |
| `living`, `particles`, `auto_sfx` | no | The same meaning as on a 2.5 slide (A.4, A.8.5): living motion, particle layers, automatic whooshes. Parallax comes from each depth group moving with the camera scaled by the depth's `living.zoom_factor`. |

A slide in a shot must not carry `scene`, `living`, `motion` or `transition` (error: the shot holds them). Its `title`, `subtitle`, `tag`, `narration`, `duration`, `claim`/`source`, `tone`, `sfx` and `music_cut` stay per slide. `text_in` is accepted but has no effect inside a shot (A.9.3); a value other than `none` warns (A.9.5).

A slide's `moves` (at most 64) are timed **from that slide's start**, so they follow the fitted voice. A move is exactly one of `to`, `action`, `walk_to`, `follow`:

| Move field | Default | Notes |
|------------|---------|-------|
| `actor` | required | A layer or character actor id, a part actor `"<layer id>.<part id>"` of an `artwork` layer (the part must exist in that artwork file), or `camera`. |
| `at` | 0 | Seconds after the slide start, 0–600. |
| `for` | 0 | Duration in seconds, 0–600; 0 sets the value at `at`. |
| `ease` | `in_out` | `linear`, `in`, `out`, `in_out`, `back` (overshoot), `anticipate`, `settle` (bounce); strengths come from theme `animation`. |
| `to` | | Absolute targets: `x`, `y` (−10000…10000), `rotate` (degrees, ±3600), `scale` (> 0), `opacity` (0–1), `mirror` (1 or −1). A flip of `mirror` on a character is a turn (squash through the middle, mirror flips half-way). |
| `param` | | `{ name: number }`, in `to` or beside it (not both for one name): animatable numeric fields of a layer actor's own settings (for example a pit's depth). A name that is a transform property, an unknown or non-numeric field, or any `param` on a part or character is an error. Animation-only fields (not read from JSON; their defaults draw the still look): `dig_site` `dug` (0-1, default 1: how far the pit is dug) and `finds` (0-1, default 0: share of the hoard lying in a `pit`, lowest first), `arrowheads` `shown` (0-1, default 1: share drawn in drawing order, the next one fading in), `crossbow` `draw` (0-1, default 1: string drawn) and `nocked` (0-1, default 1: opacity of the arrow on the stock). |
| `path`, `bend` | `line`, 0 | `arc` bends the path sideways by `bend` (−1…1); `bend` on a `line` warns. |
| `action` | | A character action: `rally`, `bow`, `kneel`, `sit`, `stand_up`, `raise_flag`, `look` (A.3, A.6). Characters only. |
| `walk_to` | | `[x, y]` feet target of a character; `for` must be > 0. The feet glide with `in_out` easing and the figure bobs once per step. |
| `follow` | | Camera only: an actor id; the camera centre eases onto the actor, then stays locked on it until the next camera move. |

Camera moves use the ordinary `to` keys: `x` and `y` set the **centre** of the view (canvas coordinates) and `scale` sets the **zoom** (0.25–8). The camera has no `action` or `walk_to`.

#### A.9.2 Theme block `animation` (optional; defaults shown)

| Key | Default | Range | Meaning |
|-----|---------|-------|---------|
| `back_overshoot` | 0.12 | 0–0.5 | Peak overshoot of `ease: back`, as a fraction of the move. |
| `anticipation` | 0.08 | 0–0.5 | Depth of the pull-back of `ease: anticipate`. |
| `settle_bounce` | 0.04 | 0–0.3 | Amplitude of the ripple of `ease: settle`. |
| `blur_speed_px` | 18 | 0–200 | On-screen speed (px per frame) above which an actor is motion-blurred. |
| `blur_samples` | 5 | 1–16 | Sub-frame transforms averaged per frame; 1 turns blur off. |
| `walk_bob` | 0.015 | 0–0.1 | Vertical bob of a walking figure, as a fraction of its height. |
| `walk_step_s` | 0.45 | 0.1–2 | Seconds per step. |
| `text_fade_s` | 0.25 | 0–3 | Cross-fade of the text at a slide start. |
| `dissolve_s` | 0.5 | 0.05–3 | Overlap of a `dissolve`. |
| `match_s` | 0.8 | 0.05–5 | Overlap of a `match`. |
| `follow_s` | 0.45 | 0.05–5 | Overlap of a `follow`. |
| `camera_ease` | `in_out` | ease names | Easing of the automatic cameras and of `follow` slides. |
| `match_fill` | 0.9 | 0.1–1 | Share of the visual region that a matched actor's box fills. |
| `match_fade_from`, `match_fade_to` | 0.3, 0.7 | 0–1, `to` > `from` | The part of the `match` overlap over which the two pictures cross-fade. |

#### A.9.3 Rendering order

Per frame, at time `t` (frame `i` shows `i / fps`): (1) the **picture**: background layers that no move touches are baked once per depth group; actors, loops and parametric layers are drawn in the still's layer order, each placed by the camera scaled by its depth's parallax factor; everything (background planes included) is clipped to the picture window (`layout.PICTURE_WINDOW`: the visual region's rows inside the gold frame's inner rule), and outside it only the ground plane shows, unmoved; (2) the **waves**, over the scene; (3) **sheen and grain**, fixed to the screen (`clip((img + sheen) * grain)`); (4) the **gold frame**; (5) the slide's **tone**; (6) the **chrome**; (7) the slide's **text**, last, so sheen and grain never touch it.

- Motion blur: an actor whose on-screen speed exceeds `blur_speed_px` is drawn as the average of `blur_samples` sub-frame transforms centred on the frame time.
- Text: the title, subtitle and tag change at slide starts over `text_fade_s`: what only the previous text has fades out over the first half, what only this one has fades in over the second half, and what both share stays (the first slide of a shot fades from the previous shot's last text). `text_in` is not supported inside shots: it is ignored.
- Chrome (frame, scrolls, seal, tag pill, caption) is drawn once over the picture and never changes during a transition.
- Characters: `action` moves run through the M10 timeline with shot-local times; on a `living` shot idle breathing is added; `walk_to` and turns are A.9.1.
- Encoding: raw RGB24 frames are piped to FFmpeg (`list[str]`, no shell) in segments of 4 s (whole frames), each starting on a keyframe, joined by stream copy. Segment boundaries and the encoder thread count never depend on `--jobs`: the output is the same for any worker count. Voice, sfx and music reuse the existing audio code. Two renders of one script give identical frames.
- `render --preview` writes `<out dir>/shots/<shot id>.png`, one contact sheet per shot (a labelled frame at every slide start and move end, from the same code as the video), and no slide PNGs. The render report gains `shots`: `[{id, start, end, slides (1-based), transition}]`; its `slides` rows are `{index, duration}` with no `png` key, since a shot render writes no slide PNGs.

#### A.9.4 Transitions

A shot's `transition` is `"cut"`, `"dissolve"`, `{ "kind": "match", "from", "to" }` or `{ "kind": "follow", "direction" }`. A transition never adds time (A.2.3): shot B starts at its fitted time and shot A runs on past that start by the overlap (`dissolve_s`, `match_s`, `follow_s`, shortened to fit the slides). The join is drawn inside the visual region only; everything outside it (waves, sheen, grain, frame, tone, chrome, text) belongs to shot B from its start.

| Kind | Behaviour |
|------|-----------|
| `cut` | Shot B only. |
| `dissolve` | A cross-fades into B over the whole overlap. |
| `match` | `from` names an actor of the previous shot and `to` one of this shot (both required). The compositor adds its own camera (ruling R16): A pushes in on `from` (the actor's box fills `match_fill` of the visual region) over the overlap and holds it; B opens on `to`, holds it until `match_fade_to` of the overlap, then pulls back to its own camera by the end. The two pictures cross-fade between `match_fade_from` and `match_fade_to` of the overlap. |
| `follow` | `direction` (`left`, `right`, `up`, `down`, required) is the way the picture moves: A slides out and B slides in, eased with `camera_ease` and motion-blurred. |

`match` and `follow` on the first shot warn and are ignored. `from`/`to` on another kind and `direction` on a kind other than `follow` are errors.

#### A.9.5 Validation

| Case | Result |
|------|--------|
| `shot`, `moves` or `shots` under a `schema_version` older than 2.6 | Error naming the version. |
| Unknown `shot`; a shot id reappearing after another shot; shot ids or actor ids not matching their patterns; duplicate actor id; the id `camera` | Error with the path. |
| `scene`, `living`, `motion` or `transition` on a slide that names a `shot` | Error. |
| An `id` on an `image` layer, or an `image` layer in `scene` or `actors` of a declared shot (ruling R7) | Error: image layers are not supported inside shots yet. Plain one-slide shots may still hold image layers. |
| Unknown actor in a move; `action` or `walk_to` on a non-character or on the camera; `follow` on a non-camera or naming an unknown actor | Error. |
| A part actor on a layer that is not an `artwork` layer, or a part the artwork file does not have | Error. |
| `param` naming a transform property, an unknown or non-numeric field, or on a part or character | Error. |
| A move with none or more than one of `to`/`action`/`walk_to`/`follow`; an empty `to`; `walk_to` with `for` 0 | Error. |
| Two moves of one actor overlapping in time on the same property (`x`, `param.depth`, …), in one slide or across slides (ruling R6) | Error naming both start times. Pose moves (`action`, `walk_to`) are excluded across slides. |
| A move ending after its shot ends | Warning at render time; the move is clamped to the shot end. |
| Extra `actors` in a template scene | Error. |
| A character in a formation or a boat crew moved by `walk_to`, `action` or `to` (ruling R21) | Error: its group places it. |
| A moving character whose union box (walk path, bob, turns, scale, action poses) reaches the seal, a tag, title or subtitle, or another head (FR-48) | Error naming the actor. |
| `match`: unknown `from` (previous shot) or `to` (this shot) actor, or an actor off screen at the join | Error. |
| `bend` on a `line` path; a `no slide uses this shot` shot | Warning. |
| `text_in` other than `none` on a slide in a shot (ruling R13) | Warning naming the slide's `text_in`; it has no effect, the cross-fade of A.9.3 applies. |

`validate` runs the slide-to-shot rules and the part check; the timeline rules (overlap across slides, clamping, `match` actors on screen, formation actors, FR-48) need the fitted durations and run when `render` builds the timeline, including `--preview`. Errors stop the render with exit 3.

#### A.9.6 Acceptance (M14)

M13 ends at AC-56, so M14 starts at AC-57.

| ID | Criterion | Tests |
|----|-----------|-------|
| AC-57 | Schema 2.6 gate and contract: slide defaults, 2.0–2.5 scripts parse unchanged, the README example validates. | `tests/test_v26_contract.py` |
| AC-58 | Shot, actor, camera, transition and move parsing and the slide-to-shot validation rules of A.9.5. | `tests/test_shots_parse.py`, `tests/test_config_script.py` |
| AC-59 | Pure tracks: easing endpoints exact and `back` overshoot within the theme bound, arc paths through their endpoints, camera `to` and `follow`, walk and turn. | `tests/test_shots_easing.py`, `tests/test_shots_tracks.py`, `tests/test_walk.py` |
| AC-60 | Timeline: moves relative to the slide, runs into later slides, clamp warning, cross-slide overlap error, transitions overlap and never add time. | `tests/test_shots_timeline.py` |
| AC-61 | Baking and compositing: the rendering order of A.9.3, motion blur rule, text cross-fade, visual-region clipping, deterministic frames. | `tests/test_shots_bake.py`, `tests/test_shots_composite.py` |
| AC-62 | Transitions: `cut`, `dissolve`, `match` (push-in, hold, pull-back) and `follow`; chrome pixels unchanged across a join; `match` errors. | `tests/test_shots_transitions.py` |
| AC-63 | Character actors: walk, turn, actions, formation and crew rejection, FR-48 over the shot. | `tests/test_shots_characters.py` |
| AC-64 | Encoding: fixed 4 s segments, output identical for any `--jobs`, atomic output; `render` routing, `--preview` contact sheets and the report `shots` list. | `tests/test_shots_encode.py`, `tests/test_e2e_shots.py`, `tests/test_cli_render.py` |

---

## Appendix B — Era packs (planned after v2.0)

Recorded so v2.0 code leaves room for them. Nothing here is implemented in v2.0, and the hard constraints (§2) stay unchanged.

The series is meant to cover Vietnamese history end to end. Each era pack adds:

- owner-approved reference images first (prototype → approval → code), as for v2.0;
- new costume kits (FR-45), each a new kit module plus role presets, with no change to `figure.py`;
- new props (sword, rifle at rest, …), drawn by the kits that support them;
- new scene layers (nhà sàn, thành quách, làng tre, …).

| Pack | Era |
|------|-----|
| B.1 | Văn Lang–Âu Lạc |
| B.2 | Lý–Trần–Hồ |
| B.3 | Lê–Tây Sơn–Nguyễn |
| B.4 | Hiện đại 1945–1975 (bộ đội) |

Costumes stay stylised, not reconstructions (§15); no likeness of real people (C-06); weapons are held at rest.
