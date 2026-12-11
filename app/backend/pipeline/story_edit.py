"""v2 edit: word-synced captions, crossfades, gentle camera push, music ducked under voice.

Everything here builds data or FFmpeg argument lists; nothing goes through a shell, and
caption text is escaped for ASS so a quote, brace or backslash in a script is just text.

Timeline model: scene ``i`` has a narration line of ``dur[i]`` seconds plus ``pad`` of
breath, so it occupies ``[T_i, T_i + L_i)`` with ``L_i = dur[i] + pad``. Each video segment
is rendered ``xfade`` seconds longer than its slot (except the last) and the next scene
dissolves in over that extra tail, so the picture changes exactly when the next line
starts and the total length equals the narration timeline.
"""
from __future__ import annotations

import difflib
import re

# --------------------------------------------------------------------------- timeline


def slots(durations: list[float], pad: float) -> list[tuple[float, float]]:
    """(start, length) of each scene on the timeline."""
    out, t = [], 0.0
    for d in durations:
        out.append((round(t, 3), round(d + pad, 3)))
        t += d + pad
    return out


def boundary_xfades(n: int, xfade) -> list[float]:
    """The ``n - 1`` dissolve lengths between ``n`` scenes. ``0.0`` is a cut.

    A scalar means every boundary dissolves for that long, which is what the whole v2 edit
    assumed. A list gives one value per boundary, so a story can cut where a dissolve would
    only be hiding an incoherent clip.
    """
    want = max(0, n - 1)
    if isinstance(xfade, (int, float)):
        return [float(xfade)] * want
    out = [float(x) for x in xfade]
    if len(out) != want:
        raise ValueError(f"{n} scenes need {want} transition value(s), got {len(out)}")
    return out


def segment_lengths(durations: list[float], pad: float, xfade) -> list[float]:
    """How long each rendered segment must be: its slot, plus the tail the next one eats.

    A segment followed by a cut is not extended -- there is no overlap to supply.
    """
    lens = [d + pad for d in durations]
    tails = boundary_xfades(len(lens), xfade) + [0.0]
    return [round(l + tails[i], 3) for i, l in enumerate(lens)]


def xfade_offsets(durations: list[float], pad: float) -> list[float]:
    """Offset of each dissolve = start time of the next scene."""
    return [s for s, _ in slots(durations, pad)[1:]]


# --------------------------------------------------------------------------- words


# Closing punctuation that can sit after a full stop, so `he said "stop."` still reads as
# a sentence end.
TRAILING = '")' + "'" + "]"


def split_narration(text: str, n: int) -> list[str]:
    """Cut one block of narration into ``n`` lines, one per scene, on sentence boundaries.

    The command line has always had a line per scene, written by hand. The app generates
    one script and narrated it in a single pass, which is why its scenes could not be
    timed to the voice: there was nothing to time them against. Splitting the text is what
    lets the app use the same slot timeline.

    Word counts are divided as evenly as the sentences allow -- each boundary starts at its
    even position and then moves to the nearest sentence end within 40% of a line, so lines
    come out comparable in length without cutting mid-sentence. Returns at most ``n`` lines
    and never an empty one; a script with fewer words than scenes yields fewer lines, and
    the caller renders that many scenes.
    """
    words = text.split()
    if n <= 1 or len(words) <= 1:
        return [" ".join(words)] if words else []
    n = min(n, len(words))
    enders = {i for i, w in enumerate(words)
              if w.rstrip(TRAILING).endswith((".", "!", "?"))}
    size = len(words) / n
    window = max(1, int(size * 0.4))
    bounds = [0]
    for k in range(1, n):
        ideal = round(k * size)
        near = [i + 1 for i in enders if abs(i + 1 - ideal) <= window]
        best = min(near, key=lambda b: abs(b - ideal)) if near else ideal
        # Never cross a previous boundary, and always leave a word for each line left.
        best = max(bounds[-1] + 1, min(best, len(words) - (n - k)))
        bounds.append(best)
    bounds.append(len(words))
    return [" ".join(words[a:b]) for a, b in zip(bounds, bounds[1:])]


def _norm(w: str) -> str:
    return re.sub(r"[^a-z0-9']", "", w.lower())


def align_words(script_text: str, heard: list[dict], line_start: float,
                line_dur: float) -> list[dict]:
    """Put whisper's timings on the *script's* words (so captions never show a mishearing).

    Matched words take whisper's times; unmatched words are spread between their matched
    neighbours. With no whisper words at all, timing falls back to word-length proportion.
    """
    words = script_text.split()
    if not words:
        return []
    times: list[tuple[float, float] | None] = [None] * len(words)
    if heard:
        sm = difflib.SequenceMatcher(a=[_norm(w) for w in words],
                                     b=[_norm(h["word"]) for h in heard], autojunk=False)
        for a, b, n in sm.get_matching_blocks():
            for k in range(n):
                h = heard[b + k]
                times[a + k] = (h["start"], h["end"])
    # Fill gaps by interpolating between known anchors (or the line's edges).
    weights = [max(1, len(_norm(w))) for w in words]
    i = 0
    while i < len(words):
        if times[i] is not None:
            i += 1
            continue
        j = i
        while j < len(words) and times[j] is None:
            j += 1
        left = times[i - 1][1] if i > 0 else 0.0
        right = times[j][0] if j < len(words) else line_dur
        right = max(right, left + 0.05 * (j - i))
        total = sum(weights[i:j])
        t = left
        for k in range(i, j):
            span = (right - left) * weights[k] / total
            times[k] = (t, t + span)
            t += span
        i = j
    return [{"word": w, "start": round(line_start + s, 3), "end": round(line_start + e, 3)}
            for w, (s, e) in zip(words, times)]


def chunk_words(words: list[dict], size: int = 3) -> list[list[dict]]:
    """Groups of ~``size`` words, breaking early after sentence punctuation, never a lone word."""
    chunks, cur = [], []
    for w in words:
        cur.append(w)
        if len(cur) >= size or w["word"][-1:] in ".!?;:":
            chunks.append(cur)
            cur = []
    if cur:
        chunks.append(cur)
    # A lone word reads as a stutter: join it to the chunk it is closest to in time.
    merged: list[list[dict]] = []
    for ch in chunks:
        if len(ch) == 1 and merged and ch[0]["start"] - merged[-1][-1]["end"] < 0.6:
            merged[-1].extend(ch)
        else:
            merged.append(ch)
    out: list[list[dict]] = []
    for k, ch in enumerate(merged):
        if len(ch) == 1 and k + 1 < len(merged):
            merged[k + 1][:0] = ch
        else:
            out.append(ch)
    return out


def caption_words(scenes: list[dict], durations: list[float], heard: list[list[dict]],
                  pad: float) -> list[dict]:
    """Every scene's spoken words placed on one timeline.

    A scene holding a deliberate beat of silence has no narration at all and so
    contributes no words: it still owns its slot, the captions just go quiet.
    """
    words: list[dict] = []
    for (start, _), sc, d, h in zip(slots(durations, pad), scenes, durations, heard):
        words += align_words(sc.get("narration", ""), h, start, d)
    return words


# --------------------------------------------------------------------------- captions


def ass_escape(text: str) -> str:
    """Make arbitrary text literal inside an ASS Dialogue line."""
    return (text.replace("\\", "\\\\").replace("{", "\\{").replace("}", "\\}")
                .replace("\n", " ").replace("\r", " "))


def ass_time(t: float) -> str:
    cs = int(round(max(0.0, t) * 100))
    return f"{cs // 360000}:{cs // 6000 % 60:02d}:{cs // 100 % 60:02d}.{cs % 100:02d}"


def build_ass(chunks: list[list[dict]], width: int, height: int,
              font: str = "Arial Black", size: int = 72, margin_v: int = 330,
              highlight: str = "&H0000D7FF&", uppercase: bool = True) -> str:
    """One Dialogue per spoken word: the whole chunk on screen, the active word highlighted.

    Colours are ASS &HBBGGRR&: white text, black outline, highlight defaults to amber.
    """
    head = (
        "[Script Info]\nScriptType: v4.00+\nWrapStyle: 2\nScaledBorderAndShadow: yes\n"
        f"PlayResX: {width}\nPlayResY: {height}\n\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, "
        "BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, "
        "BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
        f"Style: Cap,{font},{size},&H00FFFFFF,&H00FFFFFF,&H00000000,&H64000000,"
        f"-1,0,0,0,100,100,0,0,1,6,2,2,60,60,{margin_v},1\n\n"
        "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )
    lines = []
    for chunk in chunks:
        for k, w in enumerate(chunk):
            end = chunk[k + 1]["start"] if k + 1 < len(chunk) else w["end"]
            end = max(end, w["start"] + 0.06)
            parts = []
            for m, x in enumerate(chunk):
                t = ass_escape(x["word"].upper() if uppercase else x["word"])
                parts.append(f"{{\\c{highlight}}}{t}{{\\c&H00FFFFFF&}}" if m == k else t)
            lines.append(f"Dialogue: 0,{ass_time(w['start'])},{ass_time(end)},Cap,,0,0,0,,"
                         + " ".join(parts))
    return head + "\n".join(lines) + "\n"


# --------------------------------------------------------------------------- ffmpeg


def segment_filter(clip_len: float, seg_len: float, out_w: int, out_h: int, fps: int,
                   push: float = 0.0, max_slow: float = 1.26) -> str:
    """Video filter for one scene: fit length, scale to the frame, optional camera push.

    ``push`` defaults to off. ``scale`` rounds to whole pixels, so a per-frame zoom holds
    still for several frames and then jumps two pixels: a 5% push over a five-second shot
    is 27 such jumps, one every tenth frame, which reads as a tick and undoes the 48 fps
    interpolation it sits on top of. A generated clip already carries its own camera move,
    so the push buys nothing and costs that. It stays available for genuinely still
    footage, where the stepping is the lesser of two evils.

    ``max_slow`` is high enough to stretch the longest clip across its slot, so the
    ``tpad`` hold below is a safety net rather than something a scene relies on.
    """
    slow = max(1.0, min(seg_len / max(clip_len, 0.1), max_slow))
    chain = [
        f"setpts={slow:.4f}*PTS", f"fps={fps}",
        f"scale={out_w}:{out_h}:flags=lanczos:force_original_aspect_ratio=increase",
        f"crop={out_w}:{out_h}",
        f"tpad=stop_mode=clone:stop_duration={seg_len:.3f}",
        f"trim=duration={seg_len:.3f}",
    ]
    if push > 0:
        # Only build the zoom when there is one. At push 0 the expression is a constant,
        # but ffmpeg would still resample every frame through lanczos for no change,
        # softening a frame that was already upscaled from the clip's own resolution.
        z = f"(1+{push:.4f}*t/{seg_len:.3f})"
        chain += [f"scale=w='trunc({out_w}*{z}/2)*2':h='trunc({out_h}*{z}/2)*2':"
                  f"eval=frame:flags=lanczos", f"crop={out_w}:{out_h}"]
    chain += ["setsar=1", "format=yuv420p"]
    return ",".join(chain)


def xfade_graph(n: int, offsets: list[float], xfade) -> tuple[str, str]:
    """filter_complex chaining ``n`` inputs. Returns (graph, output label).

    A boundary with a dissolve uses ``xfade``, which consumes the previous segment's extra
    tail; a boundary with none uses ``concat``, which simply appends. ``xfade`` rejects
    ``duration=0``, so a cut cannot be written as a zero-length dissolve -- but a cut
    segment carries no tail either, so both cases leave the running length equal to the
    narration timeline and either filter can sit at any boundary of the same chain.
    """
    if n == 1:
        return "[0:v]null[vout]", "[vout]"
    durations = boundary_xfades(n, xfade)
    parts, prev = [], "[0:v]"
    for i in range(1, n):
        out = "[vout]" if i == n - 1 else f"[x{i}]"
        d = durations[i - 1]
        if d > 0:
            parts.append(f"{prev}[{i}:v]xfade=transition=fade:duration={d:.3f}:"
                         f"offset={offsets[i - 1]:.3f}{out}")
        else:
            parts.append(f"{prev}[{i}:v]concat=n=2:v=1:a=0{out}")
        prev = out
    return ";".join(parts), "[vout]"


def mix_filter(total: float, voice: str = "[0:a]", music: str = "[1:a]",
               music_db: float = -12.0) -> str:
    """voice + music -> [aout]: music ducked whenever the voice speaks, faded in and out,
    whole mix loudness-normalised to -14 LUFS (YouTube/Shorts target)."""
    fade_out_at = max(0.0, total - 2.5)
    return (
        # amix takes its layout from the first input: lift the mono voice to stereo (centred)
        # so the music keeps its width instead of being folded down to mono.
        f"{voice}aresample=48000,aformat=channel_layouts=stereo,asplit=2[vkey][vmix];"
        f"{music}aresample=48000,aformat=channel_layouts=stereo,atrim=duration={total:.3f},volume={music_db}dB,"
        f"afade=t=in:d=1.5,afade=t=out:st={fade_out_at:.3f}:d=2.5[m];"
        "[m][vkey]sidechaincompress=threshold=0.03:ratio=8:attack=30:release=500[duck];"
        "[vmix][duck]amix=inputs=2:duration=first:normalize=0,"
        "loudnorm=I=-14:TP=-1.5:LRA=11[aout]"
    )
