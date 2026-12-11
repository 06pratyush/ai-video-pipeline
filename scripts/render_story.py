"""Render a story file (stories/*.json) into a finished short, fully locally, on the GPU.

AI Video Studio v2 stages (each one skips work whose output already exists):

    voice      Kokoro (GPU) speaks each line; faster-whisper (GPU) times every word
    refs       FLUX schnell draws each recurring character once (the character sheet)
    keyframes  FLUX Kontext (or schnell) draws each scene's first frame with that character
    clips      Wan2.2 TI2V-5B animates each keyframe (image-to-video)
    smooth     RIFE 24->48 fps + Real-ESRGAN x2 (GPU, in ComfyUI)
    music      ACE-Step 3.5B scores the whole film (GPU, in ComfyUI)
    edit       crossfades, slow camera push, word-highlight captions, music ducked under voice

    venv311\\Scripts\\python.exe scripts\\render_story.py stories\\noahs_ark.json
    venv311\\Scripts\\python.exe scripts\\render_story.py stories\\noahs_ark.json --stage keyframes --only 3,4

Delete a file under outputs/<story>/ to redo just that piece, or use --only to redo scenes.

The refs, keyframes, clips and smooth stages live in ``app/backend/pipeline/stages.py`` so
the desktop app runs exactly the same code; this file is the command line around them.
"""
import argparse
import json
import shutil
import sys
import time
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.backend.pipeline import edit as EDIT  # noqa: E402
from app.backend.pipeline import ffmpeg_tools as FT  # noqa: E402
from app.backend.pipeline import render_spec as RS  # noqa: E402
from app.backend.pipeline import stages as ST  # noqa: E402
from app.backend.pipeline import story_edit as E  # noqa: E402

# Kept as module names because other code and the tests import them from here.
SIZES, FINAL = RS.SIZES, RS.FINAL
PAD_S, XFADE_S = RS.PAD_S, RS.XFADE_S
KEY_RE = RS.KEY_RE
run, ffprobe_duration = FT.run, FT.ffprobe_duration
has_nvenc, video_codec_args = FT.has_nvenc, FT.video_codec_args

STAGES = ["voice", "refs", "keyframes", "clips", "smooth", "music", "edit"]


def log(msg: str):
    print(msg, flush=True)


# --------------------------------------------------------------------------- story


def load_story(path: Path) -> dict:
    """Read and validate a story file, returning the raw dict.

    Validation is :func:`render_spec.story_to_spec`, so the command line and the app agree
    on what a valid story is; its ValueError becomes the SystemExit a CLI should give.
    """
    story = json.loads(Path(path).read_text(encoding="utf-8"))
    try:
        spec = RS.story_to_spec(story)
    except RS.SpecError as e:
        raise SystemExit(str(e))
    # v1 stories kept one top-level character; surface it the way callers expect.
    story["characters"] = {k: {"description": c.description, "seed": c.seed}
                           for k, c in spec.characters.items()}
    story.setdefault("consistency", "none")
    return story


def fill(text: str, story: dict) -> str:
    """Replace ``{key}`` with that character's description (story-dict form)."""
    for key, c in (story.get("characters") or {}).items():
        description = c["description"] if isinstance(c, dict) else getattr(c, "description", c)
        text = text.replace("{" + key + "}", description)
    return text


def spec_for(story: dict, steps: int | None = None) -> RS.RenderSpec:
    spec = RS.story_to_spec(story)
    if steps:
        spec = replace(spec, clip=replace(spec.clip, steps=steps))
    return spec


def hooks() -> ST.Hooks:
    return ST.Hooks(log=log)


def _free_torch():
    try:
        import gc
        import torch
        gc.collect()
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
    except ImportError:
        pass


# --------------------------------------------------------------------------- stages


def _silence_wav(path: Path, seconds: float, sample_rate: int = 24000) -> float:
    """Write a wordless beat, returning the duration actually written.

    The edit stage measures every slot from a real file, so a deadpan pause has to be one
    too. The length is taken from the samples written rather than from *seconds*, because
    a slot that disagrees with its own audio by a frame drifts the whole timeline.
    """
    import numpy as np
    import soundfile as sf
    path.parent.mkdir(parents=True, exist_ok=True)
    n = int(seconds * sample_rate)
    sf.write(str(path), np.zeros(n, dtype="float32"), sample_rate)
    return n / sample_rate


def stage_voice(spec: RS.RenderSpec, ws: ST.Workspace, only=None, **_):
    from app.backend.pipeline import whisper_client
    from app.backend.pipeline.kokoro_tts import KokoroTTSClient
    audio = ws.root / "audio"
    dur_file = audio / "durations.json"
    durs = json.loads(dur_file.read_text()) if dur_file.exists() else []
    # One client per (voice, speed) the story actually uses: a two-hander loads two, a
    # single-voice story one, and a story of nothing but silent beats none at all.
    clients: dict[tuple[str, float], KokoroTTSClient] = {}
    redone = False
    for sc in spec.scenes:
        wav = ws.audio(sc.index)
        if not ST.wanted(sc.index, wav, only) and len(durs) >= sc.index:
            continue
        if not sc.narration.strip():
            dur = _silence_wav(wav, sc.silence)
            log(f"  voice {sc.index:02d}: {dur:.2f}s silent beat")
        else:
            voice, speed = RS.scene_voice(sc, spec)
            tts = clients.get((voice, speed))
            if tts is None:
                tts = clients[(voice, speed)] = KokoroTTSClient(
                    voice=voice, speed=speed, lang="b" if voice.startswith("b") else "a")
            _, dur = tts.generate(sc.narration, str(wav))
            log(f"  voice {sc.index:02d}: {dur:.2f}s as {voice} on {tts.device}")
        durs = durs[:sc.index - 1] + [round(dur, 3)] + durs[sc.index:]
        redone = True
    dur_file.write_text(json.dumps(durs))
    clients.clear()
    _free_torch()
    words_file = audio / "words.json"
    if redone or not words_file.exists():
        if not whisper_client.is_available():
            log("  WARNING: faster-whisper is not installed; captions will be timed by word "
                "length instead of by the voice (pip install faster-whisper)")
        else:
            # Nothing is said in a silent beat, so there is nothing to time. Handing
            # whisper a flat waveform invites it to invent words for it.
            heard = [[] if not sc.narration.strip()
                     else whisper_client.word_timestamps(str(ws.audio(sc.index)), "small.en")
                     for sc in spec.scenes]
            words_file.write_text(json.dumps(heard))
            log(f"  words: {sum(len(h) for h in heard)} timed on {whisper_client._device()[0]}")
    log(f"  total narration {sum(durs):.1f}s")


def stage_refs(spec: RS.RenderSpec, ws: ST.Workspace, only=None, **_):
    ST.ensure_sheets(spec, ws, hooks())


def stage_keyframes(spec: RS.RenderSpec, ws: ST.Workspace, only=None, **_):
    sheets = ST.ensure_sheets(spec, ws, hooks())
    ST.ensure_keyframes(spec, ws, hooks(), sheets=sheets, only=only)


def stage_clips(spec: RS.RenderSpec, ws: ST.Workspace, only=None, **_):
    durs = json.loads((ws.root / "audio" / "durations.json").read_text())
    keyframes = {sc.index: ws.keyframe(sc.index) for sc in spec.scenes
                 if ws.keyframe(sc.index).exists()}
    ST.ensure_clips(spec, ws, hooks(), keyframes=keyframes, durations=durs, only=only)


def stage_smooth(spec: RS.RenderSpec, ws: ST.Workspace, only=None, **_):
    ST.ensure_smooth(spec, ws, hooks(), only=only)


def stage_music(spec: RS.RenderSpec, ws: ST.Workspace, only=None, **_):
    if not spec.music:
        return
    dest = ws.root / "music.flac"
    if dest.exists():
        return
    from app.backend.pipeline.music_client import MusicClient
    durs = json.loads((ws.root / "audio" / "durations.json").read_text())
    total = sum(d + PAD_S for d in durs)
    ST.connect(spec)
    t0 = time.time()
    MusicClient(spec.backend.comfyui_url, ST.session(spec)).generate(
        spec.music, total + 2.0, dest, seed=spec.music_seed)
    log(f"  music: {total + 2:.0f}s of audio in {time.time() - t0:.0f}s")


def stage_edit(spec: RS.RenderSpec, ws: ST.Workspace, **_):
    """Cut, caption, mix and encode. The work itself lives in pipeline/edit.py, which the
    desktop app now calls too -- this stage is the command line around it."""
    durs = json.loads((ws.root / "audio" / "durations.json").read_text())
    EDIT.render_edit(spec, ws, durs, hooks=hooks())


STAGE_FN = {"voice": stage_voice, "refs": stage_refs, "keyframes": stage_keyframes,
            "clips": stage_clips, "smooth": stage_smooth, "music": stage_music,
            "edit": stage_edit}


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("story")
    ap.add_argument("--stage", choices=STAGES + ["all"], default="all")
    ap.add_argument("--only", type=lambda s: [int(x) for x in s.split(",")],
                    help="scene numbers to (re)do, e.g. 3,4")
    ap.add_argument("--steps", type=int, default=None, help="Wan sampling steps")
    ap.add_argument("--out", help="output folder (default outputs/<story name>)")
    args = ap.parse_args()
    story_path = Path(args.story).resolve()
    story = load_story(story_path)
    spec = spec_for(story, args.steps)
    root = Path(args.out).resolve() if args.out else ROOT / "outputs" / story_path.stem
    ws = ST.Workspace(root)
    ws.mkdirs()
    t0 = time.time()
    for st in (STAGES if args.stage == "all" else [args.stage]):
        log(f"[{st}]")
        STAGE_FN[st](spec, ws, only=args.only)
    log(f"done in {time.time() - t0:.0f}s")


if __name__ == "__main__":
    main()
