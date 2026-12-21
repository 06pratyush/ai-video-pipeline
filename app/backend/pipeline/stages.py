"""The render stages both surfaces share: character sheets, keyframes, clips, smoothing.

The CLI resumes by looking at files on disk; the app resumes from its database and reports
progress over a WebSocket. Neither model belongs in here, so this module knows only two
things: a :class:`Workspace` (where files go) and :class:`Hooks` (what to call as work
happens). Everything else arrives as a :class:`~app.backend.pipeline.render_spec.RenderSpec`.

Resumability is by file existence, as it has always been, plus a small JSON sidecar beside
each keyframe and clip recording what it was made from. Bare existence is not enough once
the inputs can change: without the sidecar, an edited script comes out as new narration
over the previous script's pictures.
"""
from __future__ import annotations

import hashlib
import json
import shutil
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Callable, Collection, Mapping, Sequence

from app.backend.pipeline import ffmpeg_tools, image_client, render_spec
from app.backend.pipeline.render_spec import PAD_S, RenderSpec, SceneSpec, XFADE_S


# A stitched reference holds at most this many characters. Kontext conditions on one
# image, and four sheets side by side leaves each one too small to carry a face.
STITCH_MAX = 3


class Cancelled(Exception):
    """Raised inside a stage when the caller's ``cancelled`` hook says to stop."""


@dataclass(frozen=True)
class Workspace:
    """Where a render's files live. The same layout for both surfaces."""
    root: Path

    def __post_init__(self):
        # Absolute, always. The edit's final pass runs with ``cwd`` set to this directory
        # so the burned-in subtitle filter can name ``captions.ass`` relatively (ASS paths
        # inside a filtergraph are miserable to escape otherwise). That makes every other
        # path in the same command relative to here too: given a relative root, the app's
        # `app/projects/<id>/narration.wav` resolved against `app/projects/<id>/` and
        # ffmpeg reported a missing file that was sitting right there. The CLI never saw
        # it because it builds its workspace from ROOT; the app passes a relative path.
        object.__setattr__(self, "root", Path(self.root).resolve())

    def sheet(self, key: str) -> Path:
        return self.root / "refs" / f"{key}.png"

    def stitch(self, keys: Sequence[str]) -> Path:
        return self.root / "refs" / ("_sheet_" + "+".join(keys) + ".png")

    def keyframe(self, i: int) -> Path:
        return self.root / "keyframes" / f"{i:02d}.png"

    def keyframe_meta(self, i: int) -> Path:
        return self.root / "keyframes" / f"{i:02d}.json"

    def clip(self, i: int) -> Path:
        return self.root / "clips" / f"{i:02d}.mp4"

    def clip_meta(self, i: int) -> Path:
        return self.root / "clips" / f"{i:02d}.json"

    def clip_raw(self) -> Path:
        return self.root / "clips" / "raw"

    def smooth(self, i: int) -> Path:
        return self.root / "smooth" / f"{i:02d}.mp4"

    def smooth_meta(self, i: int) -> Path:
        return self.root / "smooth" / f"{i:02d}.json"

    def audio(self, i: int) -> Path:
        return self.root / "audio" / f"{i:02d}.wav"

    def mkdirs(self) -> None:
        for d in ("audio", "refs", "keyframes", "clips", "smooth"):
            (self.root / d).mkdir(parents=True, exist_ok=True)


@dataclass
class Hooks:
    """Callbacks a surface supplies. Every one defaults to doing nothing."""
    log: Callable[[str], None] = lambda message: None
    progress: Callable[[str, float, str], None] = lambda stage, fraction, message: None
    cancelled: Callable[[], bool] = lambda: False
    on_artifact: Callable[[str, int, Path], None] = lambda kind, index, path: None
    # A finished clip made from exactly these inputs, if the surface happens to have one.
    cached_clip: Callable[[dict], Path | None] = lambda fingerprint: None
    # Warnings get their own channel because the two surfaces owe them different things.
    # On the command line a warning is a log line and that is enough, the operator is
    # watching the terminal. In the app, `log` goes to the daemon's stdout where nobody
    # looks, so a warning sent down `log` is a warning that does not exist. Left as None
    # it falls back to `log`, so a surface that has nothing special to do keeps working.
    warn: Callable[[str], None] | None = None

    def warning(self, message: str) -> None:
        (self.warn or self.log)(message)

    def check(self) -> None:
        if self.cancelled():
            raise Cancelled()


_HOOKS = Hooks()


# --------------------------------------------------------------------------- helpers


def wanted(index: int, dest: Path, only: Collection[int] | None) -> bool:
    """Render this one? With ``only``, exactly those (redone); otherwise the missing ones."""
    return (index in only) if only else not dest.exists()


def session(spec: RenderSpec):
    """The HTTP session the stages' clients should use: authenticated, or ``None`` locally.

    Any auth token lives in the session, which is built in ``services.compute_backend``
    from a file this module never reads. It is deliberately not a field on ``BackendSpec``:
    a spec gets printed and logged, and a token on it would eventually be printed too.
    """
    if spec.backend.kind == "local":
        return None
    from app.backend.services import compute_backend
    return compute_backend.session_for(spec.backend)


def connect(spec: RenderSpec):
    """Make sure a ComfyUI is reachable and hand back a client with the GPU to itself."""
    from app.backend.pipeline.comfy_client import ComfyClient
    if spec.backend.kind == "local":
        from app.backend.services import comfyui_manager
        if not comfyui_manager.start():
            raise RuntimeError("ComfyUI did not start (see app/runtime/comfyui/comfyui.log)")
    client = ComfyClient(spec.backend.comfyui_url, session(spec))
    if spec.backend.kind != "local" and not client.is_up():
        # Never quietly fall back to this machine: after someone has chosen a rented GPU, a
        # ten-times slowdown with no message is worse than stopping here.
        raise RuntimeError(f"{spec.backend.label} is not answering at "
                           f"{spec.backend.comfyui_url}; the render was not moved to this "
                           f"computer")
    client.free()  # each stage starts with the whole GPU
    return client


def _fingerprint(engine: str, prompt: str, seed: int, size: tuple[int, int],
                 refs: Sequence[Path]) -> dict:
    return {
        "engine": engine,
        "prompt": prompt,
        "seed": seed,
        "size": list(size),
        "refs": [{"name": Path(r).name,
                  "mtime": round(Path(r).stat().st_mtime, 3) if Path(r).exists() else None}
                 for r in refs],
    }


def _is_stale(meta_path: Path, fingerprint: dict) -> bool:
    """True when the recorded inputs differ from what the spec now asks for."""
    try:
        return json.loads(meta_path.read_text(encoding="utf-8")) != fingerprint
    except (OSError, ValueError):
        return True  # no sidecar (or an unreadable one) means we cannot vouch for the file


def _digest(path: Path | None) -> str | None:
    """By content, not by mtime: a keyframe redrawn identically must not cost a clip."""
    return hashlib.sha256(path.read_bytes()).hexdigest() if path else None


def _current(dest: Path, meta: Path, fingerprint: dict, trust_unrecorded: bool) -> bool:
    """Is the file at ``dest`` already what these inputs would produce?"""
    if not dest.exists():
        return False
    if trust_unrecorded and not meta.exists():
        return True
    return not _is_stale(meta, fingerprint)


def reference_keys(spec: RenderSpec, scene: SceneSpec, engine: str) -> tuple[str, ...]:
    """Which characters' sheets go into this scene's keyframe, in order."""
    if image_client.MAX_REFS.get(engine, 0) < 1:
        return ()
    return tuple(k for k in scene.cast if k in spec.characters)


# --------------------------------------------------------------------------- stages


def ensure_sheets(spec: RenderSpec, ws: Workspace, hooks: Hooks = _HOOKS,
                  *, only: Collection[str] | None = None) -> dict[str, Path]:
    """Draw each character once. Only engines that take a reference need these."""
    engine = spec.keyframe_engine
    if image_client.MAX_REFS.get(engine, 0) < 1 or not spec.characters:
        return {}
    ws.mkdirs()
    out: dict[str, Path] = {}
    client = None
    for key, char in spec.characters.items():
        dest = ws.sheet(key)
        out[key] = dest
        prompt, meta = render_spec.sheet_prompt(char, spec.style), dest.with_suffix(".json")
        fingerprint = _fingerprint("schnell", prompt, char.seed, (768, 1344), [])
        if _current(dest, meta, fingerprint, True) and not (only and key in only):
            continue
        hooks.check()
        if client is None:
            connect(spec)
            client = image_client.ImageClient("schnell", spec.backend.comfyui_url,
                                              session(spec))
        hooks.progress("refs", 0.0, f"Drawing the character sheet for {key}...")
        client.generate(prompt, dest, 768, 1344, seed=char.seed)
        meta.write_text(json.dumps(fingerprint, indent=1), encoding="utf-8")
        hooks.log(f"  ref {key}: {dest.name}")
        hooks.on_artifact("sheet", 0, dest)
    return out


def _sheet_for_scene(spec: RenderSpec, ws: Workspace, keys: Sequence[str],
                     sheets: Mapping[str, Path], hooks: Hooks
                     ) -> tuple[Path | None, tuple[str, ...]]:
    """One reference image for a scene, and exactly which characters are in it.

    The second half of that return is the point. The prompt names each character by its
    position in the picture ("Left: ... Right: ..."), so the caller must be told what the
    picture actually contains, not what the scene asked for. Those two can differ: a
    character whose sheet was never drawn is skipped, and more than
    :data:`STITCH_MAX` of them will not fit side by side at a size Kontext can condition on.
    """
    have = [k for k in keys if k in sheets and Path(sheets[k]).exists()]
    if not have:
        return None, ()
    if len(have) > STITCH_MAX:
        hooks.log(f"  NOTE: a reference sheet holds at most {STITCH_MAX} characters; "
                  f"{', '.join(have[STITCH_MAX:])} left out of this scene's reference")
        have = have[:STITCH_MAX]
    if len(have) == 1:
        return Path(sheets[have[0]]), tuple(have)
    dest = ws.stitch(have)
    newest = max(Path(sheets[k]).stat().st_mtime for k in have)
    if not dest.exists() or dest.stat().st_mtime < newest:
        hooks.log(f"  sheet {'+'.join(have)}: stitching {len(have)} characters")
        ffmpeg_tools.stitch_horizontal([sheets[k] for k in have], dest)
    return dest, tuple(have)


def ensure_keyframes(spec: RenderSpec, ws: Workspace, hooks: Hooks = _HOOKS, *,
                     sheets: Mapping[str, Path] | None = None,
                     only: Collection[int] | None = None) -> dict[int, Path]:
    """Draw each scene's opening still. This is what Wan animates."""
    engine = spec.keyframe_engine
    if engine == "none":
        return {}
    ws.mkdirs()
    sheets = dict(sheets or {})
    if engine in image_client.NON_COMMERCIAL:
        hooks.log(f"  NOTE: the {engine} keyframe model is licensed for non-commercial use only.")
    # Said here because this is the stage where a cast decides what the model is shown. A
    # scene that names a character it has not cast still renders; it just renders an
    # invented one, which is the kind of wrong that looks fine until someone compares two
    # scenes. Warn, never refuse: the story is inconsistent, not unrenderable.
    for warning in render_spec.cast_warnings(spec):
        hooks.warning(f"  WARNING: {warning}")
    width, height = image_client.keyframe_size(*render_spec.video_size(spec.aspect_ratio))
    clients: dict[str, image_client.ImageClient] = {}
    started = False
    out: dict[int, Path] = {}

    def draw(index: int, dest: Path, meta: Path, prompt: str, seed: int, use: str,
             reference: Path | None, what: str) -> tuple[Path | None, bool]:
        """Render one still unless it is already current. Returns (path, was_rendered)."""
        nonlocal started
        fingerprint = _fingerprint(use, prompt, seed, (width, height),
                                   [reference] if reference else [])
        # With `only`, exactly those scenes are redone and every other one is left alone,
        # even if it is missing. Without it, a still is redrawn when its file is absent or
        # when the sidecar says it was made from different inputs.
        if only:
            if index not in only:
                return (dest if dest.exists() else None), False
        elif dest.exists() and not _is_stale(meta, fingerprint):
            return dest, False
        hooks.check()
        if not started:
            connect(spec)
            started = True
        client = clients.get(use)
        if client is None:
            client = clients[use] = image_client.ImageClient(use, spec.backend.comfyui_url,
                                                             session(spec))
        hooks.progress("keyframes", (index - 1) / max(len(spec.scenes), 1),
                       f"Drawing keyframe {index}/{len(spec.scenes)}{what}...")
        client.generate(prompt, dest, width, height, seed=seed,
                        references=[reference] if reference else None)
        meta.write_text(json.dumps(fingerprint, indent=1), encoding="utf-8")
        return dest, True

    for sc in spec.scenes:
        keys = reference_keys(spec, sc, engine)
        reference, ref_keys = (_sheet_for_scene(spec, ws, keys, sheets, hooks) if keys
                               else (None, ()))
        use = engine if reference else "schnell"
        who = ", " + "+".join(ref_keys) if ref_keys else ""

        prompt = render_spec.keyframe_prompt(sc, spec, use, ref_keys)
        dest, rendered = draw(sc.index, ws.keyframe(sc.index), ws.keyframe_meta(sc.index),
                              prompt, sc.keyframe_seed, use, reference, "")
        if dest is not None:
            out[sc.index] = dest
        if rendered:
            hooks.log(f"  keyframe {sc.index:02d} ({use}{who})")
            hooks.on_artifact("keyframe", sc.index, dest)

    return out


def ensure_clips(spec: RenderSpec, ws: Workspace, hooks: Hooks = _HOOKS, *,
                 keyframes: Mapping[int, Path] | None = None,
                 durations: Sequence[float] | None = None,
                 only: Collection[int] | None = None, keep: Collection[int] = (),
                 trust_unrecorded: bool = True) -> dict[int, Path]:
    """Animate each keyframe into a clip just long enough for its narration line.

    ``keep`` names scenes whose existing clip stays whatever has changed (locked ones).
    ``trust_unrecorded`` decides about a clip with no sidecar: on the command line that is
    one someone put there by hand from a sweep, and it stays.
    """
    from app.backend.pipeline import wan_client
    from app.backend.pipeline.wan_client import WanVideoClient, frames_for_seconds
    ws.mkdirs()
    keyframes = dict(keyframes or {})
    width, height = render_spec.clip_render_size(spec)
    if spec.clip_size:
        default = render_spec.video_size(spec.aspect_ratio)
        hooks.log(f"  clips: rendering at {width}x{height} by the story's clip_size, "
                  f"not {default[0]}x{default[1]} -- several times the time per clip")
    wans: dict[str, WanVideoClient] = {}
    out: dict[int, Path] = {}

    for sc in spec.scenes:
        dest = ws.clip(sc.index)
        if (only and sc.index not in only) or (sc.index in keep and dest.exists()):
            out[sc.index] = dest
            continue

        prev = ws.clip(sc.index - 1) if sc.continue_from_prev and sc.index > 1 else None
        if prev is not None and not prev.exists():
            prev = None
        start: Path | None = None
        if prev is None:
            candidate = Path(keyframes.get(sc.index) or ws.keyframe(sc.index))
            start = candidate if candidate.exists() else None

        line = durations[sc.index - 1] if durations and len(durations) >= sc.index else 3.0
        # A scene the next one cuts into needs no dissolve tail, so it renders shorter:
        # less GPU time, and less clip for the model to lose coherence over.
        seconds = min(line + PAD_S + render_spec.clip_tail(sc, XFADE_S),
                      spec.clip.max_seconds)
        frames = frames_for_seconds(seconds)
        prompt = render_spec.clip_prompt(sc, spec, has_start_image=bool(start or prev))

        settings = asdict(spec.clip)
        del settings["max_seconds"]  # already counted in frames
        fingerprint = {"workflow": wan_client.DEFAULT_WORKFLOW, "prompt": prompt,
                       "seed": sc.clip_seed, "frames": frames, "size": [width, height],
                       "start": _digest(start or prev), "settings": settings}
        meta = ws.clip_meta(sc.index)
        if not only and _current(dest, meta, fingerprint, trust_unrecorded):
            out[sc.index] = dest
            continue
        hooks.check()

        def done(note: str) -> None:
            meta.write_text(json.dumps(fingerprint, indent=1), encoding="utf-8")
            ws.smooth(sc.index).unlink(missing_ok=True)  # stale the moment the clip changes
            hooks.log(f"  clip {sc.index:02d}: {note}")
            hooks.on_artifact("clip", sc.index, dest)
            out[sc.index] = dest

        cached = None if only else hooks.cached_clip(fingerprint)
        if cached and Path(cached) != dest:
            shutil.copy2(cached, dest)
            done("from the cache")
            continue

        if prev is not None:
            start = ffmpeg_tools.last_frame(
                prev, ws.root / "keyframes" / f"{sc.index:02d}_from_prev.png")
        wan = wans.get(wan_client.DEFAULT_WORKFLOW)
        if wan is None:
            connect(spec)
            wan = wans[wan_client.DEFAULT_WORKFLOW] = WanVideoClient(
                wan_client.DEFAULT_WORKFLOW, spec.backend.comfyui_url, session(spec))

        hooks.progress("clips", (sc.index - 1) / max(len(spec.scenes), 1),
                       f"Generating scene {sc.index}/{len(spec.scenes)}...")
        path = wan.generate(prompt=prompt, output_dir=str(ws.clip_raw()), width=width,
                            height=height, num_frames=frames, steps=spec.clip.steps,
                            seed=sc.clip_seed, start_image=str(start) if start else None,
                            settings=spec.clip)
        Path(path).replace(dest)
        done(f"{frames} frames{' from keyframe' if start else ' from text'}")
    return out


def ensure_smooth(spec: RenderSpec, ws: Workspace, hooks: Hooks = _HOOKS,
                  *, only: Collection[int] | None = None,
                  trust_unrecorded: bool = True) -> dict[int, Path]:
    """RIFE each clip to 48 fps, optionally sharpening with Real-ESRGAN on the way."""
    if not spec.smooth:
        return {}
    from app.backend.pipeline.smooth_client import SmoothClient
    ws.mkdirs()
    smoother = None
    out: dict[int, Path] = {}
    for sc in spec.scenes:
        src, dest = ws.clip(sc.index), ws.smooth(sc.index)
        if not src.exists():
            continue
        meta, fingerprint = ws.smooth_meta(sc.index), {"upscale": spec.upscale}
        if (sc.index not in only if only
                else _current(dest, meta, fingerprint, trust_unrecorded)):
            out[sc.index] = dest
            continue
        hooks.check()
        if smoother is None:
            connect(spec)
            smoother = SmoothClient(spec.backend.comfyui_url, session(spec))
        hooks.progress("smooth", (sc.index - 1) / max(len(spec.scenes), 1),
                       f"Smoothing clip {sc.index}/{len(spec.scenes)} to 48 fps...")
        smoother.smooth(src, dest, src_fps=24.0, upscale=spec.upscale)
        meta.write_text(json.dumps(fingerprint), encoding="utf-8")
        hooks.log(f"  smooth {sc.index:02d}: 48 fps{' + ESRGAN x2' if spec.upscale else ''}")
        hooks.on_artifact("smooth", sc.index, dest)
        out[sc.index] = dest
    return out
