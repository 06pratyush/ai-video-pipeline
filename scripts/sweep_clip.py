"""Measure Wan clip settings on one scene, so a settings change can be justified.

Every clip setting in v2.0 lived inside ``app/workflows/wan22_ti2v_5b_gguf.json`` and was
unreachable from code, so "shift 8.0 is too high" and "the negative prompt fights
image-to-video" were opinions. This renders the *same* scene from the *same* keyframe
across a grid of settings and reports two numbers per cell, so they become findings.

    venv311\\Scripts\\python.exe scripts\\sweep_clip.py stories\\noahs_ark.json --scene 2 --dry-run
    venv311\\Scripts\\python.exe scripts\\sweep_clip.py stories\\noahs_ark.json --scene 2 --pstyle off,on --neg keep,trim

Each axis takes a comma-separated list; an axis you do not name stays at today's value, so
the one-cell default run reproduces the current pipeline exactly. Outputs land in
``outputs/_sweep/<story>-sNN/``:

    <slug>.mp4 / <slug>.json   one cell's clip and its measurements
    contact.mp4 / contact.png  every cell tiled, for looking at them side by side
    index.md                   the table, sorted by motion_jerk

The measurements, all from FFmpeg (no new dependency). Frame differences are taken with
``tblend=all_mode=difference`` and their mean luma read per frame; a second pass reads the
mean luma of the frames themselves:

    motion_mean   average of those per-frame means. Near zero means Wan returned a static
                  frame -- the failure that looks like "nothing happens".
    motion_jerk   standard deviation of the same series. Coherent motion gives a smooth
                  curve and a small number; morphing and frame-mixing give spikes and a
                  large one. This is the number that was meant to catch "the frames were
                  mixing", and on its own it cannot: see below.
    bright_sd     standard deviation of the raw frames' own mean luma, and
    bright_range  the span between the darkest and brightest frame. Together these say
                  whether the clip's exposure moved.

**Never read the jerk without the spread.** ``motion_jerk`` collapses each frame
difference to one number, so a whole-frame brightness pulse raises it exactly as much as a
face dissolving. The v2.1 verification render proved this the expensive way: scene 13 took
the worst jerk in the film, 5.82 against a baseline 0.45, from a clip whose character never
deformed and whose middle frames carried a flash. High jerk with a *low* ``bright_sd`` is a
morph suspect; high jerk beside a high ``bright_sd`` is a lighting artefact.

**A cell is a distribution, not a point.** ``--seeds N`` renders every cell at N seeds and
reports each metric as mean +- spread over them, still one row per cell. This is not
fastidiousness: on one scene, three seeds at identical prompt, keyframe and settings gave
``motion_jerk`` 0.94, 4.63 and 5.82, a six-fold spread wider than any difference this
project has measured between two prompt variants. A gap smaller than the spread is not a
finding, and at ``--seeds 1`` every gap is smaller than a spread you did not measure.

None of them is a quality score. They separate "static", "smooth", "thrashing" and
"flickering" so there is something to sort by before you watch the contact sheet; the
picture decides.

A cell is cached by its slug: re-running skips cells whose MP4 already exists, so a grid
can be grown a few cells at a time. Nothing here writes settings back into a workflow or a
story -- it prints a paste-ready fragment and leaves the decision to a human.
"""
from __future__ import annotations

import argparse
import itertools
import json
import math
import re
import statistics
import sys
import time
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.backend.pipeline import ffmpeg_tools as FT  # noqa: E402
from app.backend.pipeline import render_spec as RS  # noqa: E402
from app.backend.pipeline import stages as ST  # noqa: E402

# Negative-prompt variants. "keep" is whatever the workflow file says, untouched.
#
# The default negative prompt includes "static frame", which was written for v1's
# text-to-video path. With a keyframe leading, the first frame *is* a static frame, so the
# term asks the model to move away from the image it was told to start from. "trim" drops
# it and the terms that only describe stills; "off" is the control.
NEG_VARIANTS: dict[str, str | None] = {
    "keep": None,
    "trim": ("blurry, low quality, distorted face, deformed hands, extra limbs, flicker, "
             "jpeg artifacts, watermark, text, subtitles"),
    "off": "",
}

# Where drawtext can find a font, per platform. Without one the tiles go unlabelled and
# index.md is the key -- a missing font must not cost you the contact sheet.
FONTS = ("C:/Windows/Fonts/arial.ttf",
         "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
         "/System/Library/Fonts/Supplemental/Arial.ttf")

TILE_H = 320          # contact-sheet tile height in pixels
DEFAULT_MAX_CELLS = 16


def log(msg: str) -> None:
    print(msg, flush=True)


# --------------------------------------------------------------------------- the grid


def axis(raw: str | None, cast, default):
    """One axis of the grid: a comma-separated list, or today's single value."""
    if not raw:
        return [default]
    out = []
    for piece in str(raw).split(","):
        piece = piece.strip()
        if piece:
            out.append(cast(piece))
    return out or [default]


def cells(args, base: RS.ClipSettings) -> list[dict]:
    """Every combination of the axes, in a stable order."""
    grid = {
        "shift": axis(args.shift, float, base.shift),
        "cfg": axis(args.cfg, float, base.cfg),
        "steps": axis(args.steps, int, base.steps),
        "sampler": axis(args.sampler, str, base.sampler),
        "seconds": axis(args.seconds, float, args.default_seconds),
        "pstyle": axis(args.pstyle, str, "off"),
        "neg": axis(args.neg, str, "keep"),
        "rife": axis(args.rife, str, "off"),
    }
    for name in ("pstyle", "rife"):
        bad = [v for v in grid[name] if v not in ("on", "off")]
        if bad:
            raise SystemExit(f"--{name} takes on/off, not {bad[0]!r}")
    bad = [v for v in grid["neg"] if v not in NEG_VARIANTS]
    if bad:
        raise SystemExit(f"--neg takes {'/'.join(NEG_VARIANTS)}, not {bad[0]!r}")
    keys = list(grid)
    return [dict(zip(keys, combo)) for combo in itertools.product(*grid.values())]


def slug(cell: dict, seed: int | None = None) -> str:
    """A cell's name, and its cache key. Deterministic, and a legal file name.

    The seed belongs in the key. It is not a grid axis -- one sweep renders one seed --
    but it is an input to the render, and a key that omits an input is not a cache: a
    second ``--seed`` into the same folder would report every cell "reused" and hand back
    the first seed's numbers under the second seed's name, which is how a sampling check
    turns into three copies of one sample. ``None`` means "do not say", which is what the
    unit tests and the grid preview use when no seed is in hand yet.
    """
    raw = (f"sh{cell['shift']:g}_cfg{cell['cfg']:g}_st{cell['steps']}_{cell['sampler']}"
           f"_s{cell['seconds']:g}_p{cell['pstyle']}_n{cell['neg']}_r{cell['rife']}")
    if seed is not None:
        raw += f"_seed{int(seed)}"
    return re.sub(r"[^A-Za-z0-9_.+-]", "-", raw)


def seeds_for(base: int, n: int) -> list[int]:
    """The seeds one cell is rendered at. Replicates, deliberately not a grid axis.

    A seed is a nuisance parameter to average over, not a setting to choose between, so
    it must not become an axis: ranked one row per seed, ``index.md`` would invite reading
    a setting's luckiest roll as that setting's quality, which is the error [GAP-17] exists
    to warn about. One row per cell, ``mean +- spread`` over these seeds.

    The step is 1000 rather than 1 so the derived seeds are visibly deliberate in a file
    name, and so ``n=1`` is exactly the scene's own seed -- which keeps every cell rendered
    before this existed valid, instead of orphaning hours of GPU behind a new naming rule.
    """
    if n < 1:
        raise SystemExit(f"--seeds must be at least 1, got {n}")
    return [int(base) + 1000 * i for i in range(n)]


def settings_for(cell: dict, base: RS.ClipSettings) -> RS.ClipSettings:
    return replace(base, shift=cell["shift"], cfg=cell["cfg"], steps=cell["steps"],
                   sampler=cell["sampler"], negative=NEG_VARIANTS[cell["neg"]])


def prompt_for(cell: dict, scene: RS.SceneSpec, spec: RS.RenderSpec) -> str:
    """The clip prompt, with the style suffix as a measurable axis rather than an argument."""
    text = RS.clip_prompt(scene, spec, has_start_image=True)
    if cell["pstyle"] == "on" and spec.style:
        text = f"{text}, {spec.style}"
    return text


# --------------------------------------------------------------------------- measuring


_YAVG = re.compile(r"YAVG=([0-9.]+)")


_DIFF_GRAPH = ("tblend=all_mode=difference,signalstats,"
               "metadata=print:key=lavfi.signalstats.YAVG:file=-")
_RAW_GRAPH = "signalstats,metadata=print:key=lavfi.signalstats.YAVG:file=-"


def _yavg(video: Path, graph: str) -> list[float]:
    """Per-frame mean luma under one filter graph, as a plain list of floats."""
    out = FT.run(["ffmpeg", "-v", "error", "-i", str(video), "-vf", graph, "-f", "null", "-"])
    return [float(m) for m in _YAVG.findall(out.stdout)]


def motion_stats(video: Path) -> dict:
    """Motion and exposure, via FFmpeg only. Never report the jerk without the spread.

    Two passes, because one cannot answer the question. The difference pass gives
    ``motion_mean`` and ``motion_jerk``; the raw pass gives ``bright_sd`` and
    ``bright_range``, which exist solely to say *what kind* of change the jerk saw.

    ``motion_jerk`` reduces each frame difference to a single number, its mean luma, so a
    whole-frame brightness pulse moves it exactly as hard as a face dissolving. That is not
    a theoretical worry: in the v2.1 verification render, scene 13 scored the worst jerk in
    the film (5.82) with a subject that never deformed and a flash in the middle of the
    clip. A pulse moves the raw frame's own luma; a morph at constant exposure does not. So
    a cell is a morph suspect only when the jerk is high *and* ``bright_sd`` is low, and a
    high jerk beside a high ``bright_sd`` is a lighting artefact wearing a morph's number.
    """
    diff, raw = _yavg(video, _DIFF_GRAPH), _yavg(video, _RAW_GRAPH)
    if not diff:
        return {"motion_mean": None, "motion_jerk": None, "bright_sd": None,
                "bright_range": None, "frames_measured": 0}
    return {
        "motion_mean": round(statistics.fmean(diff), 4),
        "motion_jerk": round(statistics.pstdev(diff) if len(diff) > 1 else 0.0, 4),
        "bright_sd": round(statistics.pstdev(raw), 4) if len(raw) > 1 else 0.0,
        "bright_range": round(max(raw) - min(raw), 4) if raw else 0.0,
        "frames_measured": len(diff),
    }


# --------------------------------------------------------------------------- the sheet


def _font() -> str | None:
    return next((f for f in FONTS if Path(f).exists()), None)


def escape_drawtext(path: str) -> str:
    """A font path inside a filter graph: forward slashes, and the drive colon escaped once.

    Exactly one backslash. The graph is handed to FFmpeg as a single argument with no shell
    in between, so only FFmpeg's filtergraph parser is escaping anything; doubling the
    backslash (which is what you need when a shell sees it first) makes FFmpeg read an
    escaped backslash followed by a bare colon, and the colon then ends the option:
    "No option name near '/Windows/Fonts/arial.ttf:text=...'".
    """
    return path.replace("\\", "/").replace(":", r"\:")


def tile_size(sample: Path, tile_h: int = TILE_H) -> tuple[int, int]:
    """Tile size from the first clip's own shape, rounded to even numbers for H.264."""
    try:
        out = FT.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                      "stream=width,height", "-of", "csv=p=0:s=x", str(sample)])
        sw, sh = (int(v) for v in out.stdout.strip().split("x")[:2])
    except (RuntimeError, ValueError):
        sw, sh = 480, 832
    w = max(2, int(round(tile_h * sw / sh / 2)) * 2)
    return w, tile_h


def xstack_layout(count: int, cols: int, w: int, h: int) -> str:
    """Pixel offsets for an ``xstack`` grid of identically sized tiles."""
    return "|".join(f"{(k % cols) * w}_{(k // cols) * h}" for k in range(count))


def short_labels(cells: list[dict]) -> list[str]:
    """Caption each tile with only the axes that actually differ across the grid.

    The full slug does not fit across a tile, and it truncates from the right -- which is
    where the varying axes live, so every caption in a one-axis sweep came out identical.
    A sweep of one axis now labels its tiles `neg=trim` and `neg=keep`.
    """
    if not cells:
        return []
    varying = [k for k in cells[0] if len({str(c.get(k)) for c in cells}) > 1]
    if not varying:
        return [slug(c) for c in cells]
    return [" ".join(f"{k}={c[k]:g}" if isinstance(c[k], float) else f"{k}={c[k]}"
                     for k in varying) for c in cells]


def contact_sheet(clips: list[tuple[str, Path]], dest: Path,
                  tile_h: int = TILE_H) -> Path | None:
    """Every cell in one grid, each tile captioned with its slug when a font is available."""
    if not clips:
        return None
    w, h = tile_size(clips[0][1], tile_h)
    cols = max(1, math.ceil(math.sqrt(len(clips))))
    rows = math.ceil(len(clips) / cols)
    font = _font()
    ins: list[str] = []
    graph: list[str] = []
    labels: list[str] = []
    for i, (name, path) in enumerate(clips):
        ins += ["-i", str(path)]
        chain = f"scale={w}:{h}:flags=lanczos,setsar=1,fps=24"
        if font:
            chain += (f",drawtext=fontfile='{escape_drawtext(font)}':text='{name}'"
                      ":x=6:y=6:fontsize=14:fontcolor=white"
                      ":box=1:boxcolor=black@0.6:boxborderw=3")
        graph.append(f"[{i}:v]{chain}[t{i}]")
        labels.append(f"[t{i}]")
    # xstack needs every cell of the grid, so a short last row is filled with black.
    for b in range(cols * rows - len(clips)):
        ins += ["-f", "lavfi", "-t", "1", "-i", f"color=c=black:s={w}x{h}:r=24"]
        idx = len(clips) + b
        graph.append(f"[{idx}:v]null[t{idx}]")
        labels.append(f"[t{idx}]")
    graph.append(f"{''.join(labels)}xstack=inputs={cols * rows}"
                 f":layout={xstack_layout(cols * rows, cols, w, h)}:shortest=1[out]")
    dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        FT.run(["ffmpeg", "-y", "-v", "error", *ins, "-filter_complex", ";".join(graph),
                "-map", "[out]", *FT.video_codec_args(FT.has_nvenc(), 20), str(dest)])
    except RuntimeError as e:
        log(f"  contact sheet failed (index.md still lists every cell): {e}")
        return None
    try:
        FT.run(["ffmpeg", "-y", "-v", "error", "-i", str(dest), "-frames:v", "1",
                "-update", "1", str(dest.with_suffix(".png"))])
    except RuntimeError:
        pass
    return dest


# --------------------------------------------------------------------------- reporting


def _num(v) -> str:
    return "-" if v is None else f"{v:.4f}"


def _secs(v) -> str:
    return "-" if v is None else f"{v:.0f}s"


METRICS = ("motion_mean", "motion_jerk", "bright_sd", "bright_range")


def aggregate(cell: dict, runs: list[dict]) -> dict:
    """Collapse one cell's per-seed runs into the single row the table shows.

    Each metric keeps its own name for the mean across seeds, so ``reading()`` and
    ``rank()`` go on working unchanged, and gains a ``_sd`` companion for the spread. A
    cell rendered at one seed reports a spread of 0.0, which is honest -- it is the
    spread of one sample -- and ``n`` is printed beside it so nobody reads that as
    agreement.

    The representative clip, the one the contact sheet shows, is the run whose jerk is
    nearest the cell's own mean. Not the first, which is arbitrary, and emphatically not
    the calmest, which would put the luckiest roll of every setting on the sheet and
    reintroduce the bias the aggregation exists to remove.
    """
    row = {"cell": cell, "slug": slug(cell), "n": len(runs),
           "seeds": [r.get("seed") for r in runs],
           "wall_s": round(sum(r.get("wall_s") or 0.0 for r in runs), 1),
           "runs": [{k: r.get(k) for k in ("seed", "clip", "wall_s", *METRICS)}
                    for r in runs]}
    for key in METRICS:
        vals = [r[key] for r in runs if r.get(key) is not None]
        row[key] = round(statistics.fmean(vals), 4) if vals else None
        row[key + "_sd"] = (round(statistics.stdev(vals), 4) if len(vals) > 1
                            else (0.0 if vals else None))
    typical = [r for r in runs if r.get("motion_jerk") is not None]
    if typical and row["motion_jerk"] is not None:
        pick = min(typical, key=lambda r: abs(r["motion_jerk"] - row["motion_jerk"]))
    else:
        pick = runs[0] if runs else {}
    row["clip"] = pick.get("clip", "")
    row["seed"] = pick.get("seed")
    return row


def _pm(value, sd, n: int) -> str:
    """A metric as the table prints it: the mean, and the spread once there is one."""
    if value is None:
        return "-"
    return f"{value:.4f}" if n < 2 or not sd else f"{value:.4f} ±{sd:.4f}"


# Thresholds for the one-word reading, not for any decision. They are deliberately
# generous: the reading exists to stop someone calling an exposure pulse a morph, which is
# what happened before these two numbers were measured together. The picture still decides.
JERK_ACTIVE = 2.0   # above this, something is happening frame to frame
BRIGHT_MOVED = 3.0  # above this, the clip's own exposure is what moved


def reading(r: dict) -> str:
    """One word for what the jerk is actually seeing, from the jerk and the spread."""
    jerk, bright = r.get("motion_jerk"), r.get("bright_sd")
    if jerk is None or bright is None:
        return "-"
    if bright > BRIGHT_MOVED:
        return "exposure" if jerk > JERK_ACTIVE else "exposure drift"
    return "morph suspect" if jerk > JERK_ACTIVE else "calm"


def rank(results: list[dict]) -> list[dict]:
    """Calmest motion first; cells that could not be measured go last."""
    return sorted(results, key=lambda r: (r.get("motion_jerk") is None,
                                          r.get("motion_jerk") or 0.0))


def write_index(dest: Path, scene: RS.SceneSpec, results: list[dict]) -> None:
    ranked = rank(results)
    lines = [
        f"# Clip sweep: scene {scene.index}",
        "",
        f"- motion: `{scene.motion}`",
        f"- camera: `{scene.camera or '-'}`",
        f"- cells: {len(results)}",
        "",
        "`motion_mean` near zero means a static frame. `motion_jerk` is the spread of the",
        "frame-to-frame difference. **Read it with `bright_sd`, never alone:** the jerk",
        "rises the same way for a morph and for a whole-frame brightness pulse, so a cell",
        "is a morph suspect only when its jerk is high and its `bright_sd` is low. The",
        "`reading` column applies that rule. Sorted by jerk.",
        "",
        "Each row is one cell over `n` seeds, shown as mean ± spread. **A difference",
        "smaller than the spread is not a difference.** The seed moves a clip further",
        "than any prompt variant measured in this project so far, so two settings compared",
        "at n=1 are a comparison of dice; raise `--seeds` before believing a small gap.",
        "",
        "| cell | shift | cfg | steps | sampler | s | pstyle | neg | n "
        "| motion_mean | motion_jerk | bright_sd | bright_range | reading | wall |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for r in ranked:
        c, n = r["cell"], r.get("n", 1)
        lines.append(
            f"| `{r['slug']}` | {c['shift']:g} | {c['cfg']:g} | {c['steps']} | {c['sampler']} "
            f"| {c['seconds']:g} | {c['pstyle']} | {c['neg']} | {n} "
            f"| {_pm(r.get('motion_mean'), r.get('motion_mean_sd'), n)} "
            f"| {_pm(r.get('motion_jerk'), r.get('motion_jerk_sd'), n)} "
            f"| {_pm(r.get('bright_sd'), r.get('bright_sd_sd'), n)} "
            f"| {_pm(r.get('bright_range'), r.get('bright_range_sd'), n)} "
            f"| {reading(r)} | {_secs(r.get('wall_s'))} |")
    best = ranked[0] if ranked else None
    if best and best.get("motion_jerk") is not None:
        fragment = {"clip": {"shift": best["cell"]["shift"], "cfg": best["cell"]["cfg"],
                             "steps": best["cell"]["steps"],
                             "sampler": best["cell"]["sampler"]}}
        lines += ["", "## Calmest cell", "",
                  "Watch it before believing the number, then paste into the story's "
                  "`clip` block:", "", "```json", json.dumps(fragment, indent=2), "```"]
    dest.write_text("\n".join(lines) + "\n", encoding="utf-8")


# --------------------------------------------------------------------------- keyframe


def shared_keyframe(spec: RS.RenderSpec, scene: RS.SceneSpec, out: Path,
                    override: str | None, story_stem: str) -> Path | None:
    """One keyframe for every cell: the sweep must vary the clip settings and nothing else."""
    if override:
        path = Path(override).resolve()
        if not path.exists():
            raise SystemExit(f"--keyframe not found: {path}")
        return path
    existing = ROOT / "outputs" / story_stem / "keyframes" / f"{scene.index:02d}.png"
    if existing.exists():
        log(f"  keyframe: reusing {existing}")
        return existing
    if spec.keyframe_engine == "none":
        log('  keyframe: none (the story\'s consistency is "none", so this is text-to-video)')
        return None
    one = replace(spec, scenes=(scene,))
    ws = ST.Workspace(out / "_keyframe")
    ws.mkdirs()
    hooks = ST.Hooks(log=log)
    sheets = ST.ensure_sheets(one, ws, hooks)
    frames = ST.ensure_keyframes(one, ws, hooks, sheets=sheets)
    return frames.get(scene.index)


# --------------------------------------------------------------------------- main


def default_seconds(spec: RS.RenderSpec, story_stem: str, scene_index: int) -> float:
    """The length the real render would give this scene, so the default cell matches it."""
    line = 3.0
    path = ROOT / "outputs" / story_stem / "audio" / "durations.json"
    if path.exists():
        try:
            durs = json.loads(path.read_text())
            if len(durs) >= scene_index:
                line = float(durs[scene_index - 1])
        except (OSError, ValueError, TypeError):
            pass
    return round(min(line + RS.PAD_S + RS.XFADE_S, spec.clip.max_seconds), 2)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("story")
    ap.add_argument("--scene", type=int, default=1, help="which scene to sweep (1-based)")
    ap.add_argument("--shift", help="flow shift, e.g. 3.0,5.0,8.0")
    ap.add_argument("--cfg", help="classifier-free guidance, e.g. 3.5,5.0")
    ap.add_argument("--steps", help="sampling steps, e.g. 15,20,30")
    ap.add_argument("--sampler", help="sampler name, e.g. uni_pc,dpmpp_2m,euler")
    ap.add_argument("--seconds", help="clip length, e.g. 2.0,3.5,5.0")
    ap.add_argument("--pstyle", help="append the story style to the prompt: off,on")
    ap.add_argument("--neg", help=f"negative prompt: {','.join(NEG_VARIANTS)}")
    ap.add_argument("--rife", help="also smooth each cell to 48 fps: off,on")
    ap.add_argument("--seed", type=int, default=None, help="clip seed (default: the scene's)")
    ap.add_argument("--seeds", type=int, default=1,
                    help="render every cell at this many seeds and report mean +- spread "
                         "(default 1). Seeds are replicates, not a grid axis: the table "
                         "stays one row per cell. Multiplies render count and wall time.")
    ap.add_argument("--keyframe", help="use this image instead of rendering one")
    ap.add_argument("--out", help="output folder (default outputs/_sweep/<story>-sNN)")
    ap.add_argument("--max-cells", type=int, default=DEFAULT_MAX_CELLS,
                    help=f"refuse a grid larger than this (default {DEFAULT_MAX_CELLS})")
    ap.add_argument("--dry-run", action="store_true",
                    help="print the grid and stop. Do this first: a careless grid is hours.")
    args = ap.parse_args()

    story_path = Path(args.story).resolve()
    story = json.loads(story_path.read_text(encoding="utf-8"))
    try:
        spec = RS.story_to_spec(story)
    except RS.SpecError as e:
        raise SystemExit(str(e))
    try:
        scene = spec.scene(args.scene)
    except KeyError:
        raise SystemExit(f"story has no scene {args.scene} (it has {len(spec.scenes)})")

    out = Path(args.out).resolve() if args.out else \
        ROOT / "outputs" / "_sweep" / f"{story_path.stem}-s{args.scene:02d}"
    out.mkdir(parents=True, exist_ok=True)

    args.default_seconds = default_seconds(spec, story_path.stem, args.scene)
    grid = cells(args, spec.clip)
    seed = args.seed if args.seed is not None else scene.clip_seed

    seeds = seeds_for(seed, args.seeds)
    # One render per (cell, seed). The budget below counts these, not cells: with
    # --seeds 3 a "16 cell" grid is 48 renders and most of a day, and a limit that
    # counted cells would wave that through while looking like it was guarding.
    plan = [(cell, sd) for cell in grid for sd in seeds]

    log(f"[sweep] {story_path.name} scene {args.scene}: {len(grid)} cell(s) "
        f"x {len(seeds)} seed(s) = {len(plan)} render(s) -> {out}")
    log(f"  motion: {scene.motion}")
    log(f"  seeds: {', '.join(str(s) for s in seeds)}")
    for cell, sd in plan:
        done = (out / f"{slug(cell, sd)}.mp4").exists()
        log(f"  {'reuse ' if done else 'render'}  {slug(cell, sd)}")
    todo = [p for p in plan if not (out / f"{slug(p[0], p[1])}.mp4").exists()]
    timed = [json.loads(p.read_text()).get("wall_s") for p in sorted(out.glob("*.json"))
             if p.name != "summary.json"]
    timed = [t for t in timed if t]
    if timed:
        each = statistics.fmean(timed)
        log(f"  estimate: {len(todo)} to render, about {each * len(todo) / 60:.0f} min "
            f"({each:.0f}s each, from {len(timed)} earlier cell(s))")
    else:
        log(f"  estimate: {len(todo)} to render; nothing earlier to time against, so the "
            f"first cell tells you the per-cell cost")
    if args.dry_run:
        log("  dry run: nothing rendered")
        return
    if len(plan) > args.max_cells:
        extra = (f" ({len(grid)} cells x {len(seeds)} seeds)" if len(seeds) > 1 else "")
        raise SystemExit(f"{len(plan)} renders{extra} is more than --max-cells "
                         f"{args.max_cells}. Narrow the grid, lower --seeds, or raise the "
                         f"limit deliberately.")

    keyframe = shared_keyframe(spec, scene, out, args.keyframe, story_path.stem)
    if keyframe:
        log(f"  keyframe: {keyframe}")

    from app.backend.pipeline.wan_client import WanVideoClient, frames_for_seconds
    # The sweep must render at the size the film will, or it measures the wrong thing.
    width, height = RS.clip_render_size(spec)
    if spec.clip_size:
        log(f"  rendering at {width}x{height} by the story's clip_size")
    wan = None

    runs: dict[str, list[dict]] = {}

    for i, (cell, seed) in enumerate(plan, 1):
        name = slug(cell, seed)
        dest, meta = out / f"{name}.mp4", out / f"{name}.json"
        if dest.exists() and meta.exists():
            record = json.loads(meta.read_text())
            # A cell cached before a measurement existed would report a blank column
            # forever, which is worse than no column at all. Re-measuring is two FFmpeg
            # passes over a five-second clip and no GPU, so just do it and rewrite.
            if any(record.get(k) is None for k in ("motion_mean", "bright_sd")):
                record.update(motion_stats(dest))
                meta.write_text(json.dumps(record, indent=1), encoding="utf-8")
                log(f"  [{i}/{len(plan)}] {name}: reused, re-measured "
                    f"(bright_sd={_num(record['bright_sd'])} -> {reading(record)})")
            else:
                log(f"  [{i}/{len(plan)}] {name}: reused")
            runs.setdefault(slug(cell), []).append(record)
            continue
        if wan is None:
            ST.connect(spec)
            wan = WanVideoClient(comfyui_url=spec.backend.comfyui_url)
        settings = settings_for(cell, spec.clip)
        prompt = prompt_for(cell, scene, spec)
        frames = frames_for_seconds(cell["seconds"])
        log(f"  [{i}/{len(plan)}] {name}: {frames} frames")
        t0 = time.time()
        path = wan.generate(prompt=prompt, output_dir=str(out / "_raw"), width=width,
                            height=height, num_frames=frames, steps=None, seed=seed,
                            start_image=str(keyframe) if keyframe else None,
                            settings=settings)
        Path(path).replace(dest)
        wall = time.time() - t0
        if cell["rife"] == "on":
            from app.backend.pipeline.smooth_client import SmoothClient
            ST.connect(spec)
            SmoothClient(spec.backend.comfyui_url).smooth(dest, out / f"{name}_48.mp4",
                                                          src_fps=24.0, upscale=False)
        record = {"slug": name, "cell": cell, "prompt": prompt, "seed": seed,
                  "frames": frames, "wall_s": round(wall, 1), "clip": str(dest),
                  **motion_stats(dest)}
        meta.write_text(json.dumps(record, indent=1), encoding="utf-8")
        runs.setdefault(slug(cell), []).append(record)
        log(f"      {wall:.0f}s  motion_mean={_num(record['motion_mean'])} "
            f"motion_jerk={_num(record['motion_jerk'])} "
            f"bright_sd={_num(record['bright_sd'])} -> {reading(record)}")

    # One row per cell, over however many seeds it was rendered at.
    results = [aggregate(c, runs[slug(c)]) for c in grid if runs.get(slug(c))]
    write_index(out / "index.md", scene, results)
    shown = [r for r in results if Path(r["clip"]).exists()]
    captions = short_labels([r["cell"] for r in shown])
    sheet = contact_sheet(list(zip(captions, (Path(r["clip"]) for r in shown))),
                          out / "contact.mp4")
    (out / "summary.json").write_text(
        json.dumps({"story": story_path.name, "scene": args.scene, "cells": results}, indent=1),
        encoding="utf-8")
    log(f"[sweep] {out / 'index.md'}")
    if sheet:
        log(f"[sweep] {sheet} (and contact.png)")


if __name__ == "__main__":
    main()
