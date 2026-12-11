"""
Generation queue — runs pipeline jobs sequentially on a background thread.
Uses SQLite for persistence so jobs survive app restarts.
"""
import asyncio
import threading
import time
import os
import subprocess
from pathlib import Path
from datetime import datetime
from typing import Callable

from sqlalchemy.orm import Session

from app.backend.db import SessionLocal
from app.backend.models.project import Project
from app.backend.models.scene import Scene
from app.backend.models.queue_item import QueueItem
from app.backend.services import model_registry

# WebSocket broadcast hook — set by main.py at startup
broadcast_progress: Callable | None = None


def _emit(project_id: str, stage: str, progress: float, status: str, message: str = ""):
    if broadcast_progress:
        asyncio.run_coroutine_threadsafe(
            broadcast_progress(project_id, stage, progress, status, message),
            _event_loop,
        )


_event_loop: asyncio.AbstractEventLoop | None = None
_worker_thread: threading.Thread | None = None
_running = False


def set_event_loop(loop: asyncio.AbstractEventLoop):
    global _event_loop
    _event_loop = loop


def start_worker():
    global _worker_thread, _running
    _running = True
    _worker_thread = threading.Thread(target=_worker_loop, daemon=True)
    _worker_thread.start()


def stop_worker():
    global _running
    _running = False


def enqueue(project_id: str, render_opts: dict | None = None) -> str:
    """Add a project's full pipeline to the queue. Returns the queue item id."""
    import json as _json
    db: Session = SessionLocal()
    try:
        item = QueueItem(
            project_id=project_id,
            stage="full_pipeline",
            status="queued",
            render_opts=_json.dumps(render_opts or {}),
        )
        db.add(item)
        db.commit()
        db.refresh(item)
        return item.id
    finally:
        db.close()


def cancel(queue_item_id: str):
    db: Session = SessionLocal()
    try:
        item = db.query(QueueItem).filter_by(id=queue_item_id).first()
        if item and item.status in ("queued", "running"):
            item.status = "cancelled"
            db.commit()
    finally:
        db.close()


def _free_torch():
    """Drop whatever a finished torch stage left on the card before the next one loads."""
    try:
        import gc
        import torch
        gc.collect()
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
    except ImportError:
        pass


class _Cancelled(Exception):
    """Raised inside the pipeline to unwind cleanly when the user cancels a running job."""


def _is_cancelled(queue_item_id: str) -> bool:
    """
    Check for an out-of-band cancellation using a fresh session.

    The pipeline's own session holds an open SQLite read transaction, so it would
    keep seeing its original snapshot and never observe a cancel committed by the
    request thread. A short-lived session gets a current read.
    """
    probe: Session = SessionLocal()
    try:
        row = probe.query(QueueItem).filter_by(id=queue_item_id).first()
        return row is not None and row.status == "cancelled"
    finally:
        probe.close()


def _abort_if_cancelled(queue_item_id: str):
    if _is_cancelled(queue_item_id):
        raise _Cancelled()


def recover_orphaned_items() -> int:
    """
    Re-queue jobs left in 'running' by an unclean shutdown (crash, kill, power loss).

    The worker only ever selects items with status 'queued', so without this an
    interrupted job is stranded forever: it never resumes and never reports failure.
    Returns the number of items recovered.
    """
    db: Session = SessionLocal()
    try:
        stale = db.query(QueueItem).filter_by(status="running").all()
        for item in stale:
            item.status = "queued"
            item.started_at = None
            item.progress = 0.0
            proj = db.query(Project).filter_by(id=item.project_id).first()
            if proj and proj.status == "running":
                proj.status = "queued"
        if stale:
            db.commit()
        return len(stale)
    finally:
        db.close()


def _worker_loop():
    while _running:
        db: Session = SessionLocal()
        try:
            item = (
                db.query(QueueItem)
                .filter_by(status="queued")
                .order_by(QueueItem.created_at)
                .first()
            )
            if item:
                item.status = "running"
                item.started_at = datetime.utcnow()
                db.commit()
                _run_pipeline(item.id, item.project_id)
            else:
                time.sleep(2)
        except Exception as e:
            print(f"[QUEUE] Worker error: {e}")
            time.sleep(5)
        finally:
            db.close()


def _run_pipeline(queue_item_id: str, project_id: str):
    import json as _json
    db: Session = SessionLocal()
    try:
        project = db.query(Project).filter_by(id=project_id).first()
        if not project:
            # Mark terminal before bailing out. A bare return would leave the item
            # in 'running' forever, since the worker only ever picks up 'queued'.
            item = db.query(QueueItem).filter_by(id=queue_item_id).first()
            if item:
                item.status = "error"
                item.error_message = f"Project {project_id} no longer exists"
                item.completed_at = datetime.utcnow()
                db.commit()
            return

        # Load render opts from queue item
        item_for_opts = db.query(QueueItem).filter_by(id=queue_item_id).first()
        raw_opts = item_for_opts.render_opts if item_for_opts else None
        render_opts: dict = _json.loads(raw_opts) if raw_opts else {}

        project.status = "running"
        db.commit()

        base_dir = Path("app/projects") / project_id
        audio_dir = base_dir / "audio"
        final_dir = base_dir / "final"
        for d in (audio_dir, final_dir):
            d.mkdir(parents=True, exist_ok=True)

        # Projects are created with an empty script (the user writes it in the editor).
        # Fail fast and clearly, rather than feeding "" to the LLM and TTS and dying
        # several expensive minutes later with an unrelated-looking error.
        if not (project.script or "").strip():
            raise RuntimeError(
                "This project has no script yet. Add a script before generating."
            )

        # ── Step 1: Refine narration ──────────────────────────────────
        _emit(project_id, "refining", 0.05, "running", "Refining narration with Gemma...")
        from app.backend.pipeline.gemma_client import GemmaClient
        llm_name = model_registry.get_active_llm() or "gemma4:e4b"
        gemma = GemmaClient(model=llm_name)

        narration = project.script
        try:
            narration = gemma.refine_narration(project.script)
            project.narration = narration
            db.commit()
        except Exception as e:
            print(f"[QUEUE] Gemma refine failed: {e}, using raw script")
            narration = project.script

        # ── Load skill early — used across all steps ──────────────────
        skill_data = _load_skill(project.skill_id) if project.skill_id else None

        # ── Step 2: Generate video prompts ───────────────────────────
        _emit(project_id, "prompts", 0.1, "running", "Generating scene prompts...")
        skill_template = skill_data.get("prompt_template") if skill_data else None

        prompts = gemma.generate_video_prompts(narration, project.num_scenes, skill_template)

        # Persist scene records
        for i, p in enumerate(prompts):
            existing = db.query(Scene).filter_by(project_id=project_id, index=i).first()
            if existing:
                if existing.status != "locked":
                    existing.prompt = p
                    existing.status = "pending"
            else:
                db.add(Scene(project_id=project_id, index=i, prompt=p))
        db.commit()

        # ── Step 3: Narrate one line per scene ────────────────────────
        # The app used to speak the whole script in a single pass. That is why its scenes
        # could not be cut to the voice or captioned on the word: there was no per-scene
        # line to time anything against. The script is split on sentence boundaries into
        # one line per scene, exactly as a story file has always been written by hand.
        _emit(project_id, "audio", 0.2, "running", "Generating voice audio...")
        from app.backend.pipeline import stages, story_edit
        from app.backend.pipeline.kokoro_tts import KokoroTTSClient

        scene_rows = (db.query(Scene).filter_by(project_id=project_id)
                      .order_by(Scene.index).all())
        ws = stages.Workspace(base_dir)
        ws.mkdirs()
        narration_lines = story_edit.split_narration(narration, len(scene_rows))
        if not narration_lines:
            raise RuntimeError("This project's script has no words to narrate.")
        # A script shorter than the scene count yields fewer lines; render that many.
        scene_rows = scene_rows[:len(narration_lines)]

        # Skill voice takes precedence; fall back to project voice, then default
        effective_voice = (
            (skill_data.get("voice") if skill_data else None)
            or project.voice
            or "af_sarah"
        )
        effective_speed = float(skill_data.get("voice_speed", 1.0)) if skill_data else 1.0
        tts = KokoroTTSClient(voice=effective_voice, speed=effective_speed,
                              lang="b" if effective_voice.startswith("b") else "a")
        durations: list[float] = []
        for i, line in enumerate(narration_lines, 1):
            _, dur = tts.generate(line, str(ws.audio(i)))
            durations.append(round(dur, 3))
            _emit(project_id, "audio", 0.2 + 0.04 * i / len(narration_lines), "running",
                  f"Narrating line {i}/{len(narration_lines)}...")
        (base_dir / "audio" / "durations.json").write_text(_json.dumps(durations))
        audio_duration = sum(durations)
        project.audio_duration = audio_duration
        db.commit()
        tts = None
        _free_torch()   # Kokoro leaves the card before anything else is loaded onto it

        # Word timings, so captions land on the spoken word rather than on a guess.
        heard: list = []
        try:
            from app.backend.pipeline import whisper_client
            if whisper_client.is_available():
                heard = [whisper_client.word_timestamps(str(ws.audio(i)), "small.en")
                         for i in range(1, len(durations) + 1)]
                (base_dir / "audio" / "words.json").write_text(_json.dumps(heard))
                _free_torch()
            else:
                print("[QUEUE] faster-whisper not installed; captions timed by word length")
        except Exception as e:  # noqa: BLE001 - captions degrade, the render carries on
            print(f"[QUEUE] Word timing failed ({e}); captions timed by word length")
            heard = []

        # ── Step 3b: Generate background music (optional) ─────────────
        music_path: str | None = None
        want_music = render_opts.get("music", False)
        if not want_music and skill_data:
            # Also auto-enable if skill has a music_mood set
            want_music = bool(skill_data.get("music_mood"))
        # v2: music is made on the GPU by ACE-Step in ComfyUI *after* the clips (below),
        # once the LLM has left the GPU. MusicGen remains the fallback.
        music_mood = ((skill_data.get("music_mood") if skill_data else None) or "ambient_score")

        # ── Step 4: keyframes and clips, on the path the CLI also uses ───
        # Until v2.1 this was a second implementation of the same stages: it had no
        # character sheets, and it passed scene 1's *whole keyframe* as the reference for
        # every later scene, which bled entire compositions from one shot into the next.
        # Both surfaces now call app.backend.pipeline.stages.
        import shutil as _shutil

        from app.backend.services import comfyui_manager, compute_backend, generation_cache
        from app.backend.services import project_spec, vram_manager

        # Where the GPU work runs. Remote is refused loudly rather than run here: see
        # app/backend/services/compute_backend.py.
        try:
            backend = compute_backend.resolve(render_opts.get("compute"))
        except compute_backend.BackendError as e:
            raise RuntimeError(f"Remote rendering was asked for but is not usable: {e}")

        vram_manager.prepare_for_video(llm_name)   # the LLM leaves the GPU before Wan arrives
        # This machine's free VRAM only limits which engine fits when this machine is doing
        # the work. On a remote GPU it would wrongly degrade Kontext to schnell.
        free_vram = vram_manager.get_free_vram_mb() if backend.kind == "local" else None

        skill_resolution = (skill_data.get("resolution", "1080p") if skill_data else "1080p")
        scenes = scene_rows

        spec = project_spec.spec_from_project(project, scenes, skill_data, render_opts,
                                              free_vram_mb=free_vram, backend=backend,
                                              narration_lines=narration_lines)

        model_id, routing_warning = vram_manager.route_video_model("wan2.2-ti2v-5b", free_vram)
        if routing_warning:
            _emit(project_id, "scene_0", 0.29, "running", f"Note: {routing_warning}")

        by_index = {i: s for i, s in enumerate(scenes, 1)}
        cache_model = f"{model_id}+{spec.keyframe_engine}"

        def _record(kind: str, index: int, path):
            """Persist what a stage produced; a finished clip becomes the scene's video."""
            scene = by_index.get(index)
            if kind == "clip" and scene is not None:
                scene.video_path = str(path)
                scene.status = "done"
                scene.model_used = model_id
                db.commit()
                generation_cache.put(scene.prompt or "", scene.seed, cache_model,
                                     skill_resolution, str(path))

        def _progress(stage: str, fraction: float, message: str):
            base = {"refs": 0.24, "keyframes": 0.26, "clips": 0.30, "smooth": 0.70}.get(stage, 0.3)
            span = {"refs": 0.02, "keyframes": 0.04, "clips": 0.40, "smooth": 0.04}.get(stage, 0.1)
            _emit(project_id, stage, base + span * fraction, "running", message)

        def _warn(m: str):
            # A warning on the daemon's stdout is a warning nobody reads, so it also goes
            # down the channel the interface is already listening to. Status and progress
            # are left exactly where the stage had them: this reports, it does not advance.
            print(f"[QUEUE]{m}")
            _emit(project_id, "warning", 0.0, "running", m.strip())

        hooks = stages.Hooks(
            log=lambda m: print(f"[QUEUE]{m}"),
            warn=_warn,
            progress=_progress,
            cancelled=lambda: _is_cancelled(queue_item_id),
            on_artifact=_record,
        )

        # A locked scene, or one already in the cache, is placed into the workspace so the
        # stages skip it. Resumability here is the same file-existence rule as the CLI's,
        # which is why the cache can feed it without the stages knowing a cache exists.
        for i, scene in by_index.items():
            dest = ws.clip(i)
            if dest.exists():
                continue
            if scene.status == "locked" and scene.video_path and Path(scene.video_path).exists():
                _shutil.copy2(scene.video_path, dest)
                continue
            hit = generation_cache.get(scene.prompt or "", scene.seed, cache_model,
                                       skill_resolution)
            if hit:
                generation_cache.copy_cached(hit, str(dest))
                scene.video_path, scene.status = str(dest), "done"
                db.commit()
                _emit(project_id, f"scene_{i}", 0.3, "running",
                      f"Scene {i}/{len(scenes)} — loaded from cache")

        comfy_ready = True
        if backend.kind == "local":
            try:
                comfyui_manager.start()
            except Exception as e:  # noqa: BLE001 — no ComfyUI must not look like a crash
                print(f"[QUEUE] ComfyUI unavailable: {e}")
                comfy_ready = False
        else:
            # A rented GPU with no models or no custom nodes on it used to fail deep inside
            # ComfyClient.wait. Ask once, up front, and say so in one sentence.
            problems = compute_backend.preflight(backend, session=stages.session(spec))
            if problems:
                raise RuntimeError("; ".join(problems))
            _emit(project_id, "scene_0", 0.29, "running",
                  f"Rendering on {backend.label} ({backend.comfyui_url})")

        video_clips: list[str] = []
        if comfy_ready:
            try:
                sheets = stages.ensure_sheets(spec, ws, hooks)
                keyframes = stages.ensure_keyframes(spec, ws, hooks, sheets=sheets)
                clips = stages.ensure_clips(spec, ws, hooks, keyframes=keyframes,
                                            durations=durations)
                video_clips = [str(p) for p in clips.values() if Path(p).exists()]
                smoothed = stages.ensure_smooth(spec, ws, hooks)
                if smoothed and len(smoothed) == len(video_clips):
                    video_clips = [str(p) for p in smoothed.values()]
            except stages.Cancelled:
                raise _Cancelled()
            except Exception as e:  # noqa: BLE001
                print(f"[QUEUE] Render stage failed: {e}")
                for scene in scenes:
                    if scene.status != "done":
                        scene.status, scene.error_message = "error", str(e)
                db.commit()
        if not video_clips:
            video_clips = [str(ws.clip(i)) for i in by_index if ws.clip(i).exists()]

        # ── Step 5: Score it ──────────────────────────────────────────
        _abort_if_cancelled(queue_item_id)

        if not video_clips:
            raise RuntimeError("No video clips generated")

        # Interpolation and upscaling are no longer decided here: they reached the spec
        # through spec_from_project and were applied by ensure_smooth on the GPU, so the
        # CPU fallbacks this step used to run after the fact are gone with the old path.
        # ── v2: background music on the GPU (ACE-Step), MusicGen as fallback ──
        if want_music:
            _emit(project_id, "music", 0.75, "running", "Generating background music...")
            music_out = audio_dir / "background_music.flac"
            try:
                from app.backend.pipeline.music_client import MusicClient
                from app.backend.pipeline.comfy_client import ComfyClient
                comfy = ComfyClient(backend.comfyui_url, stages.session(spec))
                if not comfy_ready or not comfy.is_up():
                    raise RuntimeError(f"ComfyUI is not reachable at {backend.comfyui_url}")
                comfy.free()
                music_path = str(MusicClient(backend.comfyui_url, stages.session(spec))
                                 .generate(music_mood, audio_duration + 1.0, music_out))
            except Exception as e:
                print(f"[QUEUE] ACE-Step music failed ({e}); trying MusicGen")
                try:
                    from app.backend.pipeline.musicgen_client import generate_music, is_available
                    if is_available():
                        music_path = generate_music(music_mood, audio_duration,
                                                    str(audio_dir / "background_music.wav"))
                except Exception as e2:
                    print(f"[QUEUE] Music generation failed (non-fatal): {e2}")

        # ── Step 6: the edit, on the path the CLI also uses ──────────
        # This was six serial encodes -- concatenate, interpolate, merge, convert aspect
        # ratio, post-process, burn subtitles -- each a full H.264 pass over an already
        # degraded 480p source. The last five were always expressible as one filter graph,
        # and pipeline/edit.py is that graph. It also brings the CLI's slot timeline and
        # word-synced captions, which the app never had.
        _emit(project_id, "merging", 0.76, "running", "Cutting the film...")
        from app.backend.pipeline import edit as edit_stage

        want_subtitles = render_opts.get("subtitles", False)
        if not want_subtitles and skill_data:
            want_subtitles = skill_data.get("subtitles", False)

        final_path = str(edit_stage.render_edit(
            spec, ws, durations,
            heard=heard or None,
            hooks=hooks,
            post=(skill_data.get("post_processing", []) if skill_data else []),
            dest=final_dir / "final.mp4",
            music=Path(music_path) if music_path else None,
            captions=bool(want_subtitles),
        ))

        # Re-check before writing the terminal state: a cancel landing during the
        # merge/post-process stage would otherwise be silently overwritten by 'done'.
        _abort_if_cancelled(queue_item_id)

        project.final_path = final_path
        project.status = "done"

        item = db.query(QueueItem).filter_by(id=queue_item_id).first()
        if item:
            item.status = "done"
            item.completed_at = datetime.utcnow()
            item.progress = 1.0
        db.commit()

        # ── Auto-snapshot version on successful render ────────────────
        try:
            from app.backend.models.project_version import ProjectVersion
            from pathlib import Path as _Path
            import shutil as _shutil, uuid as _uuid

            from app.backend.models.project_version import next_version_num

            next_num = next_version_num(db, project_id)
            archived_path = None
            if _Path(final_path).exists():
                version_dir = _Path(f"app/projects/{project_id}/versions/v{next_num}")
                version_dir.mkdir(parents=True, exist_ok=True)
                archived = version_dir / "final.mp4"
                _shutil.copy2(final_path, archived)
                archived_path = str(archived)

            snap_scenes = db.query(Scene).filter_by(project_id=project_id).order_by(Scene.index).all()
            snapshot = {
                "name":         project.name,
                "topic":        project.topic,
                "script":       project.script,
                "narration":    project.narration,
                "skill_id":     project.skill_id,
                "voice":        project.voice,
                "num_scenes":   project.num_scenes,
                "audio_duration": project.audio_duration,
                "render_opts":  render_opts,
                "scenes": [
                    {"index": s.index, "prompt": s.prompt, "seed": s.seed, "status": s.status}
                    for s in snap_scenes
                ],
            }
            v = ProjectVersion(
                id=str(_uuid.uuid4()),
                project_id=project_id,
                version_num=next_num,
                label=f"Auto v{next_num}",
                snapshot=_json.dumps(snapshot),
                final_path=archived_path,
                duration=int(project.audio_duration) if project.audio_duration else None,
            )
            db.add(v)
            db.commit()
        except Exception as e:
            print(f"[QUEUE] Auto-snapshot failed (non-fatal): {e}")

        _emit(project_id, "done", 1.0, "done", "Generation complete!")

    except _Cancelled:
        # User-initiated stop — a terminal state, not a failure.
        db.rollback()
        project = db.query(Project).filter_by(id=project_id).first()
        if project:
            project.status = "cancelled"
        item = db.query(QueueItem).filter_by(id=queue_item_id).first()
        if item:
            item.status = "cancelled"
            item.completed_at = datetime.utcnow()
        db.commit()
        _emit(project_id, "cancelled", 0.0, "cancelled", "Generation cancelled")
        print(f"[QUEUE] Pipeline cancelled for {project_id}")

    except Exception as e:
        db.rollback()
        project = db.query(Project).filter_by(id=project_id).first()
        if project:
            project.status = "error"
            db.commit()
        item = db.query(QueueItem).filter_by(id=queue_item_id).first()
        if item:
            item.status = "error"
            item.error_message = str(e)
            item.completed_at = datetime.utcnow()  # terminal states must be timestamped
            db.commit()
        _emit(project_id, "error", 0.0, "error", str(e))
        print(f"[QUEUE] Pipeline failed for {project_id}: {e}")
    finally:
        db.close()


def _load_skill(skill_id: str) -> dict | None:
    skill_file = Path("app/skills") / f"{skill_id}.json"
    if skill_file.exists():
        import json
        with open(skill_file, encoding="utf-8") as f:
            return json.load(f)
    return None
