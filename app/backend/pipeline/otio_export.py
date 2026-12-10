"""Write the edit as an OpenTimelineIO file, so a bad cut can be fixed without re-rendering.

A thirteen-scene render is a couple of hours. If one dissolve lands wrong, or one shot
wants trimming by half a second, re-running the whole pipeline to change it is absurd --
the clips on disk are fine. ``edit.otio`` lands beside ``final.mp4`` and opens in Resolve,
Premiere, Flow or anything else that reads OpenTimelineIO, with every clip already at its
place on the timeline.

Nothing here imports the ``opentimelineio`` package. The file is JSON with a documented
schema, and the few types this edit uses -- Timeline, Stack, Track, Clip, Transition,
ExternalReference, RationalTime, TimeRange -- are written directly. That keeps the export
free of a dependency that drags in its own C++ build, and it means the whole thing is
testable by asserting on a dict.

The timing comes from exactly the numbers ``stage_edit`` already computes, so the OTIO and
the MP4 cannot disagree: scene ``i`` occupies its slot ``dur[i] + pad``, and a dissolve at
a boundary sits entirely inside the *next* scene's slot, because that is where
``xfade_graph`` puts it -- ``offset`` is the next scene's start time and the fade runs
forward from there. In OTIO terms that is ``in_offset = 0`` and ``out_offset = xfade``,
rather than the centred dissolve most editors default to.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Sequence


def rational(seconds: float, rate: float) -> dict:
    """A RationalTime in whole frames at ``rate``; OTIO counts frames, not seconds."""
    return {"OTIO_SCHEMA": "RationalTime.1", "rate": float(rate),
            "value": float(round(seconds * rate))}


def timerange(start: float, duration: float, rate: float) -> dict:
    return {"OTIO_SCHEMA": "TimeRange.1", "start_time": rational(start, rate),
            "duration": rational(duration, rate)}


def _url(path: str | Path) -> str:
    return Path(path).resolve().as_uri()


def clip(name: str, media: str | Path, duration: float, rate: float,
         source_start: float = 0.0, available: float | None = None) -> dict:
    """One clip, trimmed to ``duration`` from ``source_start`` of its own media."""
    return {
        "OTIO_SCHEMA": "Clip.1",
        "name": name,
        "source_range": timerange(source_start, duration, rate),
        "media_reference": {
            "OTIO_SCHEMA": "ExternalReference.1",
            "target_url": _url(media),
            "available_range": timerange(0.0, available if available is not None else duration,
                                         rate),
        },
    }


def transition(seconds: float, rate: float) -> dict:
    """A dissolve that begins exactly on the cut, which is where this edit puts it."""
    return {
        "OTIO_SCHEMA": "Transition.1",
        "name": f"dissolve {seconds:.2f}s",
        "transition_type": "SMPTE_Dissolve",
        "in_offset": rational(0.0, rate),
        "out_offset": rational(seconds, rate),
    }


def track(name: str, kind: str, children: list[dict]) -> dict:
    return {"OTIO_SCHEMA": "Track.1", "name": name, "kind": kind, "children": children}


def build_timeline(name: str, scenes: Sequence[tuple[str, Path, float]],
                   xfades: Sequence[float], rate: float,
                   narration: Path | None = None, music: Path | None = None,
                   total: float | None = None) -> dict:
    """The whole edit as an OTIO Timeline dict.

    ``scenes`` is ``(name, media path, slot length in seconds)`` per scene, in order, and
    ``xfades`` holds one dissolve length per boundary, ``0.0`` for a cut -- the same two
    lists the FFmpeg edit is built from.
    """
    # Snap every clip to an absolute frame boundary and take each duration as the gap
    # between two of them. Rounding each slot on its own instead lets half a frame of
    # error accumulate per scene, and thirteen scenes of that is a visible drift against
    # the narration the MP4 is cut to.
    edges, t = [0.0], 0.0
    for _, _, length in scenes:
        t += length
        edges.append(t)
    marks = [round(e * rate) for e in edges]

    video: list[dict] = []
    for i, (label, media, length) in enumerate(scenes):
        if i and i - 1 < len(xfades) and xfades[i - 1] > 0:
            video.append(transition(xfades[i - 1], rate))
        # The clip is trimmed to its slot; the extra tail that the dissolve eats lives in
        # the media, not on the timeline, which is what available_range records.
        tail = xfades[i] if i < len(xfades) else 0.0
        exact = (marks[i + 1] - marks[i]) / rate
        video.append(clip(label, media, exact, rate, available=exact + tail))

    children = [track("Video", "Video", video)]
    span = total if total is not None else sum(length for _, _, length in scenes)
    if narration is not None:
        children.append(track("Narration", "Audio",
                              [clip("narration", narration, span, rate)]))
    if music is not None:
        children.append(track("Music", "Audio", [clip("music", music, span, rate)]))

    return {
        "OTIO_SCHEMA": "Timeline.1",
        "name": name,
        "global_start_time": rational(0.0, rate),
        "metadata": {"ai_video_studio": {"fps": float(rate), "scenes": len(scenes),
                                         "cuts": sum(1 for x in xfades if not x),
                                         "dissolves": sum(1 for x in xfades if x)}},
        "tracks": {"OTIO_SCHEMA": "Stack.1", "name": "tracks", "children": children},
    }


def clip_starts(timeline: dict) -> list[float]:
    """Where each video clip begins on the timeline, in seconds. For checking the export.

    Transitions do not occupy time in OTIO -- they overlap their neighbours -- so a clip's
    start is the sum of the clip durations before it.
    """
    out, t = [], 0.0
    for child in timeline["tracks"]["children"][0]["children"]:
        if child["OTIO_SCHEMA"].startswith("Clip"):
            duration = child["source_range"]["duration"]
            out.append(round(t, 3))
            t += duration["value"] / duration["rate"]
    return out


def write(dest: str | Path, timeline: dict) -> Path:
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(timeline, indent=2) + "\n", encoding="utf-8")
    return dest
