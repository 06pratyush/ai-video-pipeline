"""
Generation queue — runs pipeline jobs sequentially on a background thread.
Uses SQLite for persistence so jobs survive app restarts.
"""
import asyncio
import json
import shutil
import threading
import time
from pathlib import Path
from datetime import datetime
from typing import Callable

from sqlalchemy.orm import Session

from app.backend.db import SessionLocal
from app.backend.models.project import Project
from app.backend.models.scene import Scene
from app.backend.models.queue_item import QueueItem
from app.backend.models.project_version import next_version_num
from app.backend.services import (
    comfyui_manager, compute_backend, generation_cache, model_registry, paths, project_spec,
    versioning, vram_manager,
)

VIDEO_MODEL = "wan2.2-ti2v-5b"

# WebSocket broadcast hook — set by main.py at startup
broadcast_progress: Callable | None = None


def _emit(project_id: str, stage: str, progress: float, status: str, message: str = ""):
    if broadcast_progress and _event_loop and not _event_loop.is_closed():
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
    db: Session = SessionLocal()
    try:
        item = QueueItem(
            project_id=project_id,
            stage="full_pipeline",
            status="queued",
            render_opts=json.dumps(render_opts or {}),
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
            waiting = item.status == "queued"
            item.status = "cancelled"
            # A running job is unwound by the worker, which then says so itself. One still
            # waiting has nobody to do that, and its project would read "queued" forever.
            project = db.query(Project).filter_by(id=item.project_id).first()
            if waiting:
                item.completed_at = datetime.utcnow()
                if project:
                    project.status = "cancelled"
            db.commit()
            if waiting:
                _emit(item.project_id, "cancelled", 0.0, "cancelled", "Generation cancelled")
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
        db.flush()
        # A job cancelled just before the app closed never got to release its project.
        waiting = {pid for (pid,) in db.query(QueueItem.project_id).filter_by(status="queued")}
        for proj in db.query(Project).filter(Project.status.in_(["running", "queued"])):
            if proj.id not in waiting:
                proj.status = "cancelled"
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


def _choice(render_opts: dict, key: str, default) -> bool:
    """The user's choice when they made one, off included; otherwise the skill's."""
    chosen = render_opts.get(key)
    return bool(default if chosen is None else chosen)


def _run_pipeline(queue_item_id: str, project_id: str):
    db: Session = SessionLocal()
    render_opts: dict = {}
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
        render_opts = json.loads(raw_opts) if raw_opts else {}

        project.status = "running"
        db.commit()

        base_dir = paths.project_dir(project_id)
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

        skill_data = _load_skill(project.skill_id) if project.skill_id else None
        llm_name = model_registry.get_active_llm() or "gemma4:e4b"

        # ── Steps 1 and 2: narration and scene prompts ────────────────
        # Both come from an LLM, which words them differently every time, and a different
        # prompt is a different clip. So an unfinished run leaves its plan behind, and the
        # next one picks it up instead of rendering hours of finished scenes again.
        plan_file = base_dir / "plan.json"
        inputs = {"script": project.script, "num_scenes": project.num_scenes,
                  "skill": skill_data}
        narration = _unfinished_narration(plan_file, inputs)
        if narration is not None:
            print("[QUEUE] Resuming an unfinished render with the same scenes")
        else:
            narration = _write_plan(db, project, skill_data, llm_name)
            plan_file.write_text(json.dumps({"inputs": inputs, "narration": narration}),
                                 encoding="utf-8")

        # ── Step 3: Narrate one line per scene ────────────────────────
        # The app used to speak the whole script in a single pass. That is why its scenes
        # could not be cut to the voice or captioned on the word: there was no per-scene
        # line to time anything against. The script is split on sentence boundaries into
        # one line per scene, exactly as a story file has always been written by hand.
        _emit(project_id, "audio", 0.2, "running", "Generating voice audio...")
        from app.backend.pipeline import stages, story_edit
        from app.backend.pipeline.kokoro_tts import KokoroTTSClient

        # Only as many as were asked for: lowering the number leaves the old rows behind.
        scene_rows = (db.query(Scene).filter_by(project_id=project_id)
                      .filter(Scene.index < project.num_scenes)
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
        (base_dir / "audio" / "durations.json").write_text(json.dumps(durations))
        audio_duration = sum(durations)
        project.audio_duration = audio_duration
        db.commit()
        tts = None
        _free_torch()   # Kokoro leaves the card before anything else is loaded onto it

        # Word timings, so captions land on the spoken word rather than on a guess.
        heard: list = []
        from app.backend.pipeline import whisper_client
        try:
            if whisper_client.is_available():
                heard = [whisper_client.word_timestamps(str(ws.audio(i)), "small.en")
                         for i in range(1, len(durations) + 1)]
                (base_dir / "audio" / "words.json").write_text(json.dumps(heard))
            else:
                print("[QUEUE] faster-whisper not installed; captions timed by word length")
        except Exception as e:  # noqa: BLE001 - captions degrade, the render carries on
            print(f"[QUEUE] Word timing failed ({e}); captions timed by word length")
            heard = []
        finally:
            whisper_client.unload()
            _free_torch()

        # ── Step 3b: Generate background music (optional) ─────────────
        music_path: str | None = None
        want_music = _choice(render_opts, "music", (skill_data or {}).get("music_mood"))
        # Music is made on the GPU by ACE-Step in ComfyUI *after* the clips (below).
        music_mood = ((skill_data.get("music_mood") if skill_data else None) or "ambient_score")

        # ── Step 4: keyframes and clips, on the path the CLI also uses ───
        # Until v2.1 this was a second implementation of the same stages: it had no
        # character sheets, and it passed scene 1's *whole keyframe* as the reference for
        # every later scene, which bled entire compositions from one shot into the next.
        # Both surfaces now call app.backend.pipeline.stages.
        #
        # Where the GPU work runs. Remote is refused loudly rather than run here: see
        # app/backend/services/compute_backend.py.
        try:
            backend = compute_backend.resolve(render_opts.get("compute"))
        except compute_backend.BackendError as e:
            raise RuntimeError(f"Remote rendering was asked for but is not usable: {e}")

        vram_manager.unload_ollama_model(llm_name)   # the LLM leaves before Wan arrives

        scenes = scene_rows
        spec = project_spec.spec_from_project(
            project, scenes, skill_data, render_opts, backend=backend,
            budget_mb=vram_manager.engine_budget_mb(backend), narration_lines=narration_lines)

        by_index = {i: s for i, s in enumerate(scenes, 1)}

        def _record(kind: str, index: int, path):
            """Persist what a stage produced; a finished clip becomes the scene's video."""
            scene = by_index.get(index)
            if kind == "clip" and scene is not None:
                scene.video_path, scene.model_used = str(path), VIDEO_MODEL
                if scene.status != "locked":
                    scene.status = "done"
                scene.error_message = None
                db.commit()
                generation_cache.put(path)

        def _progress(stage: str, fraction: float, message: str):
            base = {"refs": 0.24, "keyframes": 0.26, "clips": 0.30, "smooth": 0.70,
                    "edit": 0.78}.get(stage, 0.3)
            span = {"refs": 0.02, "keyframes": 0.04, "clips": 0.40, "smooth": 0.04,
                    "edit": 0.2}.get(stage, 0.1)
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
            cached_clip=generation_cache.get,
        )

        # A locked scene keeps the clip it has, wherever that is.
        locked = set()
        for i, scene in by_index.items():
            dest = ws.clip(i)
            if scene.status != "locked":
                continue
            locked.add(i)
            if not dest.exists() and scene.video_path and Path(scene.video_path).exists():
                shutil.copy2(scene.video_path, dest)

        if backend.kind != "local":
            # A rented GPU with no models or no custom nodes on it used to fail deep inside
            # ComfyClient.wait. Ask once, up front, and say so in one sentence.
            problems = compute_backend.preflight(backend, session=stages.session(spec))
            if problems:
                raise RuntimeError("; ".join(problems))
            _emit(project_id, "scene_0", 0.29, "running",
                  f"Rendering on {backend.label} ({backend.comfyui_url})")

        try:
            sheets = stages.ensure_sheets(spec, ws, hooks)
            keyframes = stages.ensure_keyframes(spec, ws, hooks, sheets=sheets)
            stages.ensure_clips(spec, ws, hooks, keyframes=keyframes, durations=durations,
                                keep=locked, trust_unrecorded=False)
        except stages.Cancelled:
            raise _Cancelled()
        except Exception as e:
            for scene in scenes:
                if scene.status not in ("done", "locked"):
                    scene.status, scene.error_message = "error", str(e)
            db.commit()
            raise
        try:
            stages.ensure_smooth(spec, ws, hooks, trust_unrecorded=False)
        except stages.Cancelled:
            raise _Cancelled()
        except Exception as e:  # noqa: BLE001 - the film is complete without it
            print(f"[QUEUE] Frame interpolation failed, keeping 24 fps clips: {e}")

        # ── Step 5: Score it ──────────────────────────────────────────
        _abort_if_cancelled(queue_item_id)

        if want_music:
            _emit(project_id, "music", 0.75, "running", "Generating background music...")
            try:
                from app.backend.pipeline.music_client import MusicClient
                stages.connect(spec)
                music_path = str(
                    MusicClient(backend.comfyui_url, stages.session(spec)).generate(
                        music_mood, audio_duration + 1.0, audio_dir / "background_music.flac"))
            except Exception as e:  # noqa: BLE001 - a film without music is still a film
                print(f"[QUEUE] Music generation failed (non-fatal): {e}")

        # ── Step 6: the edit, on the path the CLI also uses ──────────
        # This was six serial encodes -- concatenate, interpolate, merge, convert aspect
        # ratio, post-process, burn subtitles -- each a full H.264 pass over an already
        # degraded 480p source. The last five were always expressible as one filter graph,
        # and pipeline/edit.py is that graph. It also brings the CLI's slot timeline and
        # word-synced captions, which the app never had.
        _emit(project_id, "merging", 0.76, "running", "Cutting the film...")
        from app.backend.pipeline import edit as edit_stage

        want_subtitles = _choice(render_opts, "subtitles", (skill_data or {}).get("subtitles"))

        final_path = str(edit_stage.render_edit(
            spec, ws, durations,
            heard=heard or None,
            hooks=hooks,
            post=(skill_data.get("post_processing", []) if skill_data else []),
            dest=final_dir / "final.mp4",
            music=Path(music_path) if music_path else None,
            captions=want_subtitles,
        ))

        # Re-check before writing the terminal state: a cancel landing during the
        # merge/post-process stage would otherwise be silently overwritten by 'done'.
        _abort_if_cancelled(queue_item_id)

        project.final_path = final_path
        project.status = "done"
        plan_file.unlink(missing_ok=True)

        item = db.query(QueueItem).filter_by(id=queue_item_id).first()
        if item:
            item.status = "done"
            item.completed_at = datetime.utcnow()
            item.progress = 1.0
        db.commit()

        # ── Auto-snapshot version on successful render ────────────────
        try:
            versioning.snapshot(db, project, f"Auto v{next_version_num(db, project_id)}",
                                render_opts=render_opts)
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
        if render_opts.get("compute", "local") == "local":
            comfyui_manager.clean_scratch()


def _unfinished_narration(plan_file: Path, inputs: dict) -> str | None:
    """The narration of a run that never finished, if this one asks for the same film."""
    try:
        plan = json.loads(plan_file.read_text(encoding="utf-8"))
        return plan["narration"] if plan["inputs"] == inputs else None
    except (OSError, ValueError, KeyError):
        return None


def _write_plan(db: Session, project: Project, skill: dict | None, llm_name: str) -> str:
    """Refine the narration and write one prompt per scene. Returns the narration."""
    from app.backend.pipeline.gemma_client import GemmaClient
    gemma = GemmaClient(model=llm_name)

    _emit(project.id, "refining", 0.05, "running", "Refining narration with Gemma...")
    narration = project.script
    try:
        # A model that answers with nothing must not leave the film with nothing to say.
        narration = (gemma.refine_narration(project.script) or "").strip() or project.script
        project.narration = narration
        db.commit()
    except Exception as e:  # noqa: BLE001 - the script as written is a fine fallback
        print(f"[QUEUE] Gemma refine failed: {e}, using raw script")

    _emit(project.id, "prompts", 0.1, "running", "Generating scene prompts...")
    prompts = gemma.generate_video_prompts(narration, project.num_scenes,
                                           (skill or {}).get("prompt_template"))
    for i, prompt in enumerate(prompts):
        scene = db.query(Scene).filter_by(project_id=project.id, index=i).first()
        if scene is None:
            db.add(Scene(project_id=project.id, index=i, prompt=prompt))
        elif scene.status != "locked":
            scene.prompt, scene.status, scene.error_message = prompt, "pending", None
    db.commit()
    return narration


def _load_skill(skill_id: str) -> dict | None:
    try:
        return json.loads(paths.skill_path(skill_id).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
