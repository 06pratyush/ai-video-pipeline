"""The edit, shared by both surfaces: one narration track, one picture, one encode.

This is the last piece of the pipeline the desktop app had its own worse copy of. The CLI
cut each scene to its narration line, timed captions to the spoken word, dissolved on the
first word of the next line and encoded once. The app concatenated the clips, interpolated
them, merged the audio, converted the aspect ratio, ran a post-processing chain and burned
subtitles -- six passes, each a full H.264 re-encode of an already-degraded 480p source,
and the last five of those could always have been one filter graph.

Three encodes happen here, and they are the three that cannot be merged:

1. the narration track (audio only, no video involved),
2. one segment per scene (each clip is time-fitted and pushed separately, so they cannot
   share a graph) and the dissolve chain over them,
3. the final pass: grade, the skill's effects, burned captions, the music ducked under the
   voice, loudness normalised, in a single filter graph and a single encode.

Everything about *timing* comes from ``story_edit``, so the picture, the captions and the
OTIO export are all built from one set of numbers and cannot drift apart.
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Sequence

from app.backend.pipeline import ffmpeg_tools as FT
from app.backend.pipeline import otio_export, render_spec as RS, story_edit as E
from app.backend.pipeline.stages import Hooks, Workspace, _HOOKS

# A skill's post_processing names, as filter fragments rather than whole extra encodes.
# The strings are the ones the v1 merger applied one pass at a time; folding them into the
# final graph is the whole point, so they live here as text and not as subprocess calls.
POST_FILTERS: dict[str, str] = {
    "color_grade_cinematic":
        "curves=red='0/0 0.5/0.58 1/1':green='0/0 0.5/0.48 1/1':blue='0/0.06 0.5/0.42 1/0.92',"
        "eq=saturation=1.15:contrast=1.05",
    "color_grade_documentary":
        "curves=red='0/0.02 0.5/0.54 1/0.98':green='0/0 0.5/0.50 1/1':blue='0/0 0.5/0.46 1/0.88',"
        "eq=saturation=0.9:brightness=0.02:contrast=1.03",
    "color_grade_bright":
        "curves=all='0/0 0.4/0.45 0.7/0.78 1/1',eq=saturation=1.1:contrast=1.08:brightness=0.03",
    "color_grade_vibrant":
        "curves=red='0/0 0.5/0.56 1/1':blue='0/0 0.5/0.44 1/0.95',eq=saturation=1.35:contrast=1.1",
    "color_grade_product":
        "curves=all='0/0.02 0.5/0.52 1/0.98',eq=saturation=1.05:brightness=0.03:contrast=1.05",
    "color_grade_news": "eq=saturation=0.85:contrast=1.12:brightness=0.01",
    "color_grade_tutorial": "eq=saturation=1.0:contrast=1.02:brightness=0.01",
    "letterbox": "crop=iw:iw/2.39,pad=iw:ih+2*ceil((iw/2.39-oh)/2+0.5):0:(oh-ih)/2:black",
    "film_grain": "noise=c0s=20:c0f=t+u",
    "film_grain_subtle": "noise=c0s=10:c0f=t+u",
}

# The house grade, applied before any skill effect. It was inline in the CLI's edit.
BASE_GRADE = "eq=contrast=1.04:saturation=1.08"


def post_filters(effects: Sequence[str]) -> str:
    """The skill's post-processing as one comma-joined filter chain. Unknown names drop."""
    return ",".join(POST_FILTERS[e] for e in effects if e in POST_FILTERS)


def boundary_xfades(spec: RS.RenderSpec, n: int, xfade: float = RS.XFADE_S) -> list[float]:
    """One dissolve length per boundary, clipped and padded to the real scene count.

    A story whose audio and scene counts disagree degrades to all-dissolve rather than
    raising in the middle of an edit that has already spent GPU time.
    """
    want = max(0, n - 1)
    out = list(RS.transition_xfades(spec, xfade))[:want]
    return out + [xfade] * (want - len(out))


def render_edit(spec: RS.RenderSpec, ws: Workspace, durations: Sequence[float], *,
                heard: Sequence[Sequence[dict]] | None = None, hooks: Hooks = _HOOKS,
                post: Sequence[str] = (), dest: Path | None = None,
                music: Path | None = None, captions: bool = True) -> Path:
    """Cut, caption, mix and encode the finished film. Returns the path to it.

    Every path handed in is resolved first. The final pass runs with ``cwd`` set to the
    workspace, so the subtitles filter can name ``captions.ass`` relatively and avoid
    escaping an absolute path into a filtergraph -- but that makes every *other* path in
    the command relative to the workspace too. A caller passing
    ``app/projects/<id>/audio/background_music.flac`` would have it looked for inside
    ``app/projects/<id>/``. That is not the caller's mistake to avoid: this function
    chose the cwd, so it owns the consequence.
    """
    out = ws.root
    dest = Path(dest).resolve() if dest is not None else None
    music = Path(music).resolve() if music is not None else None
    durs = [float(d) for d in durations]
    n = len(durs)
    if not n:
        raise ValueError("nothing to edit: no narration durations")
    fw, fh = RS.final_size(spec.aspect_ratio)
    smooth = all(ws.smooth(i).exists() for i in range(1, n + 1))
    fps = 48 if smooth else 24
    nvenc = FT.has_nvenc()
    hooks.log(f"  edit: {n} scenes, {fps} fps, encoder "
              f"{'NVENC (GPU)' if nvenc else 'libx264'}")
    hooks.progress("edit", 0.0, "Building the narration track...")
    seg_dir = out / "segments"
    if seg_dir.exists():
        shutil.rmtree(seg_dir)
    seg_dir.mkdir(parents=True)
    slots = E.slots(durs, RS.PAD_S)

    # 1. Narration track: each line padded to its slot on the timeline.
    ins, graph = [], []
    for i, (_, length) in enumerate(slots):
        ins += ["-i", str(ws.audio(i + 1))]
        graph.append(f"[{i}:a]aresample=48000,apad=whole_dur={length:.3f},"
                     f"atrim=duration={length:.3f}[a{i}]")
    graph.append("".join(f"[a{i}]" for i in range(n)) + f"concat=n={n}:v=0:a=1[aout]")
    narration = out / "narration.wav"
    FT.run(["ffmpeg", "-y", *ins, "-filter_complex", ";".join(graph), "-map", "[aout]",
            "-c:a", "pcm_s16le", str(narration)])

    # 2. One segment per scene: length fitted, scaled, slow push, never frozen.
    xfades = boundary_xfades(spec, n)
    seg_lens = E.segment_lengths(durs, RS.PAD_S, xfades)
    segs = []
    for i in range(1, n + 1):
        hooks.check()
        clip = ws.smooth(i) if smooth else ws.clip(i)
        seg = seg_dir / f"{i:02d}.mp4"
        vf = E.segment_filter(FT.ffprobe_duration(clip), seg_lens[i - 1], fw, fh, fps)
        hooks.progress("edit", 0.1 + 0.4 * (i - 1) / n, f"Fitting scene {i}/{n}...")
        FT.run(["ffmpeg", "-y", "-i", str(clip), "-vf", vf, "-an",
                "-t", f"{seg_lens[i - 1]:.3f}", *FT.video_codec_args(nvenc, 17), str(seg)])
        segs.append(seg)

    # 3. Dissolves (or cuts) between scenes, each landing on the next line's first word.
    cuts = sum(1 for x in xfades if x == 0)
    if cuts:
        hooks.log(f"  edit: {cuts} cut(s), {len(xfades) - cuts} dissolve(s)")
    hooks.progress("edit", 0.55, "Joining the scenes...")
    chain, label = E.xfade_graph(n, E.xfade_offsets(durs, RS.PAD_S), xfades)
    ins = [a for s in segs for a in ("-i", str(s))]
    FT.run(["ffmpeg", "-y", *ins, "-filter_complex", chain, "-map", label,
            *FT.video_codec_args(nvenc, 17), str(out / "picture.mp4")])

    # 4. Captions: the script's words on whisper's timings, the active word highlighted.
    if heard is None:
        words_file = out / "audio" / "words.json"
        heard = (json.loads(words_file.read_text(encoding="utf-8"))
                 if words_file.exists() else [[] for _ in durs])
    words: list[dict] = []
    if captions:
        for (start, _), sc, d, h in zip(slots, spec.scenes, durs, heard):
            words += E.align_words(sc.narration, h, start, d)
        (out / "captions.ass").write_text(E.build_ass(E.chunk_words(words, 3), fw, fh),
                                          encoding="utf-8")
        (out / "captions_words.json").write_text(json.dumps(words, indent=1),
                                                 encoding="utf-8")

    # 5. One final pass: grade, the skill's effects, captions, ducked music, -14 LUFS.
    hooks.progress("edit", 0.75, "Grading, captioning and mixing...")
    total = round(sum(d + RS.PAD_S for d in durs), 3)
    music = music if music and Path(music).exists() else None
    if music is None and (out / "music.flac").exists():
        music = out / "music.flac"
    vf = ",".join(f for f in (BASE_GRADE, post_filters(post),
                              "subtitles=captions.ass" if words else "") if f)
    dest = Path(dest) if dest else out / "final.mp4"
    dest.parent.mkdir(parents=True, exist_ok=True)
    cmd = ["ffmpeg", "-y", "-i", "picture.mp4", "-i", str(narration)]
    if music is not None:
        cmd += ["-i", str(music), "-filter_complex",
                f"[0:v]{vf}[vout];" + E.mix_filter(total, voice="[1:a]", music="[2:a]"),
                "-map", "[vout]", "-map", "[aout]"]
    else:
        cmd += ["-vf", vf, "-af", "loudnorm=I=-14:TP=-1.5:LRA=11", "-map", "0:v", "-map", "1:a"]
    cmd += [*FT.video_codec_args(nvenc, 19), "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
            "-movflags", "+faststart", "-t", f"{total:.3f}", str(dest)]
    # cwd is the workspace so `subtitles=captions.ass` stays a relative name: an absolute
    # Windows path inside a filter graph needs its drive colon escaped, and that escaping
    # is the kind of thing that works until someone installs to another drive.
    FT.run(cmd, cwd=out)
    hooks.log(f"  final: {dest} ({FT.ffprobe_duration(dest):.1f}s)")

    # 6. The same timeline as OpenTimelineIO. A bad cut is then a minute in an editor
    # instead of a two-hour re-render; the clips on disk were never the problem.
    otio_export.write(out / "edit.otio", otio_export.build_timeline(
        spec.title or out.name,
        [(f"scene {i:02d}", ws.smooth(i) if smooth else ws.clip(i), length)
         for i, (_, length) in enumerate(slots, 1)],
        xfades, fps, narration=narration, music=music, total=total))
    hooks.log(f"  edit: {out / 'edit.otio'} ({n} clips, {fps} fps)")
    hooks.progress("edit", 1.0, "Edit complete")
    return dest
