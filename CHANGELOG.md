# Changelog

All notable changes to AI Video Studio will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

---

## [Unreleased]

## [2.3.0] — 2026-12-11

### Added
- **A proper Windows installer**, in the app's own look. It asks whether you want a desktop
  shortcut, and an upgrade remembers the answer. It can install Python 3.11 when the computer
  has no suitable version, and warns when the drive is too full for the AI models.
- Uninstalling offers to delete the downloaded models. Videos, projects and settings are kept.

### Fixed
- **Generate again reused old clips.** A changed prompt kept the old picture under the new
  narration. Each clip now remembers what it was made from; locked scenes are always kept.
- A render that fails part-way picks up where it stopped, and reports the real error.
- Cancelling a queued render left the project stuck on "queued" with no Generate button.
- A second render could lose its keyframes, because free GPU memory was read too early.
- Rendering on a remote ComfyUI always failed.
- Long-form dropped text: a last sentence with no full stop, and text before a decimal.
- Turning music or subtitles off had no effect when the skill turned them on.
- Batch and long-form jobs showed 0% throughout, and new scenes needed a reload to appear.
- Lowering the number of scenes was ignored, and a double click queued a render twice.
- Without Ollama, a skill's `{narration_chunk}` marker reached the models as literal text.
- First-run setup used the newest Python on the system, which the speech engine may not
  support, and could not recover on **Try again**. It now finds 3.10, 3.11 or 3.12.
- The app ran setup despite a working `venv311` unless opened through `start.bat`.
- First-run setup downloaded Wan2.1, which the app cannot use. It now gets Wan2.2.

### Performance
- **Closing the app on Windows left ComfyUI running** with the GPU still full.
- `start.bat` started a second engine, and could pick a Python with no packages in it.
- Hardware is detected once, and checks pause while the window is hidden.
- Whisper leaves the GPU when done, and a render's temporary files are deleted.

### Security
- Web pages you visit can no longer call the engine, and a skill's name can no longer
  point outside the skills folder.

### Removed
- The version 1 pipeline, the CPU smoothing and upscaling fallbacks, and the MusicGen fallback.
- Voice cloning: the engine had a route for it, but no screen ever used it.
- Wan2.1, LTX-Video and MusicGen from the model catalog.

## [2.2.0] — 2026-12-10

A new interface, **Arctic Ice Glass**, and an installed app that can actually start its
own engine. Before this release only a source checkout worked: the installers shipped the
engine in a folder layout it could not run from.

### Added
- **Arctic Ice Glass**, in a light and a dark theme. It follows the system setting until
  you choose, and remembers the choice. Fonts are bundled, so nothing is fetched online.
- **A search palette** (`Ctrl K`) for jumping to any project, tab or tool.
- **A pipeline tracker** showing which of the seven stages a render has reached.
- A new logo, app icon and start-up screen.
- `daemon.log`, so a start-up failure of the engine can be diagnosed.

### Fixed
- **Installed copies could not run.** The engine is now packaged in the layout it needs
  and kept in a per-user folder, so upgrades and the portable build no longer discard
  models, projects and settings.
- The setup installer ran on every launch instead of only the first, and a half-finished
  setup was mistaken for a complete one. A missing Python crashed the app; it now says so.
- The Windows window had no minimise, maximise or close buttons.
- "Save as template" did nothing in the installed app, and neither did naming a snapshot.
- Unsaved script edits were lost on changing tab or project.
- "Play" and "Show in folder" did nothing.
- On Windows the Models window's "Available" list was always empty, and checking system
  status took about nine seconds, which delayed every launch. It now takes about half a second.

### Known limitations
- First-run setup uses the Python on your system. Use 3.11: newer versions may not be able
  to install every speech package.
- The macOS and Linux builds are made automatically and have not been run by hand.

## [2.1.0] — 2026-12-02

Quality, correctness and capability. The headline is not a feature: three of the things
this release set out to add were built, rendered, and found not to work with the
installed model, so they were removed rather than shipped behind a flag.

### Added
- **A settings sweep that measures instead of guessing** (`scripts/sweep_clip.py`) —
  renders one scene across a grid of clip settings from a single shared keyframe and
  measures each cell with FFmpeg only. Every cell is a *distribution*: `--seeds N` renders
  it at N seeds and reports mean ± spread, because the seed moves a clip further than any
  prompt change measured in this project.
- **A Cast tab** for declaring recurring characters and who appears in each shot, with
  per-character reference sheets stitched side by side for multi-character scenes.
- **A warning when a scene talks about a character it has not cast**, which otherwise
  produced an invented one silently.
- **Opt-in remote rendering** over your own ComfyUI (SSH tunnel or HTTPS with auth). Off
  unless three separate things are true in a gitignored file; Local stays the default and
  there is no silent fallback.
- **Named camera moves**, per-scene cuts as well as dissolves, and an `edit.otio` beside
  every film so a bad cut can be fixed in an editor instead of re-rendered.

### Fixed
- The 1080p export is a real Real-ESRGAN upscale, not a lanczos stretch of 480p.
- The desktop app cuts the film the way the command line does: scenes timed to the voice,
  captions on the spoken word, and one encode instead of six.
- Two Skills named colour grades that did not exist and were therefore never graded.
- The reference sheet, its file name and the prompt could each describe a different set of
  characters.
- The app's render crashed before producing a film whenever its workspace path was
  relative, which it always was.
- `num_scenes` was a suggestion to the language model rather than a limit: asking for 3
  scenes could render 6.

### Changed
- `motion_jerk` is never reported without the frame-brightness spread beside it. On its
  own it cannot tell a morph from a lighting change, which caused one finding in this
  series to be read backwards.

### Removed
- **Camera trajectory conditioning.** `WanCameraEmbedding` builds its trajectory at
  Wan2.1's VAE stride and raises a tensor-size error against Wan2.2 TI2V-5B. Named camera
  moves reach the model as words instead.
- **First-and-last-frame rendering.** `WanFirstLastFrameToVideo` returns a well-formed
  clip whose content is unrelated to either conditioning image — it fails silently, which
  is worse than failing. `keyframe_end` is refused with an explanation.
- **`qwen` as a `consistency` value**, which was accepted and then quietly degraded to a
  different engine.

### Known limitations
- No physical causality. Diffusion video models do not simulate it, and the feature
  intended to address it is the first-and-last-frame path removed above.
- Clip exposure is unstable and varies by scene; the cause is measured but not remedied.
- A stitched character sheet encodes relative size, so a person and a large structure
  arrive in the scene at the same size.
- About 4% of a film's running time can be a held final frame when narration lines run
  longer than the per-clip cap.

See `CONTEXT.md` section 4 for the full gap register and section 5 for the per-change
record with the commands and numbers behind each claim.

---

## [2.0.1] — 2026-11-26

### Fixed
- A `v*` tag now actually produces a GitHub release with installers attached. The release
  workflow had never worked, so neither v1.0.0 nor v2.0.0 shipped a downloadable build.

---

## [2.0.0] — 2026-11-26

v1 shipped a pipeline that could not produce a single clip. This release makes it render,
on an 8 GB laptop GPU, end to end.

### Added
- **It renders.** A complete run from script to finished film: Gemma writes the scene
  prompts, Kokoro speaks them, FLUX draws a keyframe per scene, Wan2.2 animates it,
  and FFmpeg cuts the result to the voice.
- **Character consistency.** Each character is drawn once as a reference sheet and every
  scene's keyframe is edited from it, then animated image-to-video. v1 generated each clip
  from text alone, so a face, a beard or a boat changed from shot to shot.
- **Every model stage on the GPU.** v1's backend environment had a CPU-only build of
  PyTorch, so speech and transcription ran on the processor even on an NVIDIA laptop.
- **Smooth motion** — frame interpolation to 48 fps and a 2x upscale, both on the GPU.
  v1's equivalents were FFmpeg filters standing in for the real models.
- **Background music you can actually use**, generated on the GPU with ACE-Step 3.5B,
  which is Apache-2.0. The previous path needed a package that is difficult to install on
  Windows and produced music under a non-commercial licence, so it could not go into a
  monetised video.
- **A synced edit:** scenes cut to the narration line rather than held and frozen,
  dissolves on the line, captions that highlight the word as it is spoken, and music
  ducked under the voice.
- **`doctor.py` and a model setup script**, so every model is installable, licensed and
  budgeted before a render starts rather than failing in the middle of one.
- **A test suite that runs anywhere** — no GPU, no ComfyUI, no model weights — pinning v2's
  behaviour and its safety properties.
- **Auto-update banner** — checks GitHub Releases every 6 hours and shows a dismissible
  banner with a platform-specific download link when a newer version exists.
- **Skill export / import** — download the active Skill as `{id}.skill.json`; import any
  Skill JSON, validated, with a fresh id assigned on collision.
- **Voice cloning** — XTTS v2 with reference-clip synthesis and a `/voices/` route, which
  degrades cleanly when the TTS package is not installed.
- **Long-form mode** — splits long narration at sentence boundaries into 60–90 second
  sub-projects and queues them as a batch, with a preview of the split plan.
- **`/updates/check` and `/version`** endpoints with platform-specific asset detection.

### Changed
- The desktop app's render queue runs the same v2 stages as the command line, so both
  surfaces produce the same film.
- The backend `VERSION` constant moved to `app/backend/version.py` to break a circular
  import that could stop the daemon starting.
- The project library footer is a 2×2 grid: Templates, Batch, Long-form, Models.

### Fixed
- Cancelling a generation takes effect and interrupted jobs are recovered on restart,
  instead of being stranded in `running` forever.
- Restoring an old version snapshots the current state first, so a restore can be undone.
- Version numbering no longer reuses a number after a deletion, which could overwrite an
  archived render.
- Deleting a project removes its version rows instead of leaving them dangling.
- WebSocket clients are deregistered on any transport error.
- `python-multipart` is declared, without which voice upload failed.
- A circular import that prevented the daemon from starting at all.
- The frontend treats `cancelled` as a terminal state rather than showing "running"
  forever with the socket still open.

### Known limitations at this release
- NVIDIA only; the video model requires CUDA.
- Rendering a 13-scene film takes a few hours on an 8 GB laptop GPU.

---

## [1.0.0] — 2026-06-08

First public release. Eight phases of work, from CLI prototype to packaged desktop app.

### Added

#### Phase 1 — Backend Foundation
- FastAPI daemon on `localhost:7860` with WebSocket progress streaming
- SQLAlchemy + SQLite persistence for projects, scenes, queue items
- Service managers for Ollama and ComfyUI subprocess orchestration
- Hardware detection (GPU/VRAM tier, CPU, RAM)
- Generation queue worker with background-thread execution and persistence
- REST routes: `/system`, `/projects`, `/generation`, `/models`, `/skills`

#### Phase 2 — Frontend Shell
- Electron 31 + React 18 + Vite + Zustand + Tailwind CSS
- Boot screen with daemon health check
- Onboarding card with system status verification
- Project library sidebar with search and delete confirmations
- Script / Scenes / Render tabbed editor
- Generation queue strip with live WebSocket progress
- Custom dark color palette (Linear/Raycast aesthetic)

#### Phase 3 — Installer & Bootstrap
- `installer/bootstrap.py` with JSON-line progress protocol
- 11-step install pipeline (Python check, GPU detect, venv, PyTorch, deps,
  FFmpeg, Ollama, LLM pull, ComfyUI, Wan2.1 model, frontend)
- `SetupScreen.tsx` with step list, progress bar, log viewer, retry button
- VRAM-tier-aware model selection (1.3B for <16GB, 14B for 16GB+)
- Headless bootstrap fallback when Node.js is missing
- Cross-platform `start.bat` and `start.sh`

#### Phase 4 — Skills System
- 7 built-in Skills: Documentary, Explainer, Product, Cinematic, Short, Tutorial, News
- Skill JSON schema with voice, pacing, prompt template, aspect ratio, post-processing
- SkillPicker UI with quality badges (voice, fx count, CC indicator)
- ScriptEditor auto-applies skill voice with "set by skill" indicator
- FFmpeg color grading (7 named presets), letterbox, film grain effects
- Pipeline routes skill voice + speed through Kokoro TTS

#### Phase 5 — Quality Layer
- `whisper_client.py` — faster-whisper transcription to styled SRT
- `musicgen_client.py` — MusicGen with mood-to-prompt mapping
- `rife_client.py` — FFmpeg minterpolate (RIFE-compatible swap-in)
- `esrgan_client.py` — super2xbr + lanczos upscale (ESRGAN swap-in)
- `merge_with_background_music()` — auto-ducking narration over music
- RenderPanel Quality Settings with 4 toggles and skill auto-defaults
- Render options persisted in queue items; graceful degradation on missing deps

#### Phase 6 — Optimization & Polish
- `vram_manager.py` — Ollama keep_alive=0 unload, smart model routing on memory pressure
- `generation_cache.py` — sha256-keyed scene cache with hit_count tracking
- 15-second hardware status cache (eliminates 8s nvidia-smi delay per request)
- `/system/vram` fast endpoint for live VRAM polling
- Live VRAM bar in title bar (turns red above 85% usage)
- Model Browser overlay with Installed + Available tabs
- Cache stats widget with clear button
- One-click Ollama install for catalog models

#### Phase 7 — Templates, Batch, Versioning
- Template ORM + `/templates/` CRUD route
- Template Browser modal with use_count chips and apply dialog
- Batch generation: queue N projects from one form with optional template
- Project versioning: auto-snapshot on successful render to
  `app/projects/{id}/versions/v{N}/final.mp4`
- Version History modal with restore action and details accordion

#### Phase 8 — Packaging & Release
- Full `electron-builder` config for Windows (NSIS + portable), Linux (AppImage + .deb), macOS (DMG + zip, x64 + arm64)
- Code signing entitlements for macOS
- Build resources documentation
- Comprehensive docs: README, ARCHITECTURE, BUILDING, TROUBLESHOOTING, CONTRIBUTING, SKILLS
- MIT LICENSE
- GitHub Actions workflow for tagged releases

### Architecture

- Three-tier: Electron frontend → FastAPI daemon → external subprocesses (Ollama, ComfyUI, FFmpeg)
- Local-only: all traffic on 127.0.0.1, no cloud calls, no telemetry
- Modular pipeline: each stage (Gemma, Kokoro, Wan, Whisper, MusicGen, RIFE, ESRGAN, FFmpeg) is a standalone module behind a clean interface; one breaking doesn't cascade

### Known Limitations

- NVIDIA-only — Wan2.1 requires CUDA; AMD ROCm support pending upstream
- Whisper Base may mis-transcribe stylized voices; manual SRT editing is the workaround
- MusicGen capped at 30s segments — long videos loop the same composition
- Cross-platform code-signed builds require building on each native host

### Roadmap (post-1.0)

- Skill marketplace + community-submitted Skills
- Voice cloning (XTTS, Tortoise) for personal narration
- Mobile companion for remote triggering
- Multi-GPU rendering for 50%+ speedup
- Long-form mode (10-minute videos via intelligent chunking)
- Plugin system for third-party processing modules
