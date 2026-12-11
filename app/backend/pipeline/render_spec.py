"""What to render, as plain data, plus the pure functions that turn it into prompts.

Both surfaces build a :class:`RenderSpec` and hand it to :mod:`app.backend.pipeline.stages`:
the CLI from a story file (:func:`story_to_spec`), the app from its database rows
(``app.backend.services.project_spec``). Nothing here touches the disk, the database, the
GPU or the network, so every decision below is testable without any of them.

The split that matters is on a scene: ``composition`` is what the keyframe *shows* and
``motion`` is what Wan *animates*. v1 had only one prompt because it was text-to-video;
v2 draws a keyframe first, so the two jobs want different words. See :func:`clip_prompt`.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from typing import Mapping, Sequence

from app.backend.pipeline.comfy_client import COMFYUI_URL

# Render size per aspect ratio, and the size the finished film is scaled to.
SIZES = {"9:16": (480, 832), "16:9": (832, 480), "1:1": (640, 640)}
FINAL = {"9:16": (1080, 1920), "16:9": (1920, 1080), "1:1": (1080, 1080)}

PAD_S = 0.35      # breath after each narration line
XFADE_S = 0.4     # dissolve between scenes
MAX_CLIP_S = 5.0  # Wan2.2 TI2V-5B is trained for clips up to about this long

# A wordless beat still costs a clip to render, so it is bounded at both ends: under
# MIN_SILENCE_S it is not a beat, over MAX_SILENCE_S it is longer than Wan can animate.
# Out-of-range values are refused rather than clamped -- a story asking for thirty seconds
# of silence means something, and quietly giving it five would betray that.
# Wan needs both sides of a clip on a 32-pixel grid; a size off the grid fails inside
# ComfyUI rather than at load, which is hours too late.
CLIP_GRID = 32

MIN_SILENCE_S, MAX_SILENCE_S = 0.2, 5.0
MIN_SPEED, MAX_SPEED = 0.5, 2.0  # outside this Kokoro either slurs or gabbles

# The voices a story may name. Duplicated from pipeline/kokoro_tts.py on purpose: a
# mistyped voice is then refused as the story loads, rather than after the voice stage has
# loaded a model. Importing the real list would pull numpy and soundfile into a module
# every route imports; the copy is pinned by test_the_specs_voice_list_matches_kokoros,
# which fails if either side gains or loses a voice.
VOICES = ("af_heart", "af_bella", "af_sarah", "af_nicole",
          "am_adam", "am_michael", "bf_emma", "bm_george")

# A character key becomes a filename (refs/<key>.png), so it may not become a path.
KEY_RE = re.compile(r"^[a-z0-9_-]{1,40}$")

# Keyframe engines a story may ask for. "qwen" is deliberately absent: see the note in
# app/backend/pipeline/image_client.py. An engine listed here must be renderable.
ENGINES = ("none", "schnell", "kontext")
TRANSITIONS = ("cut", "dissolve")

# The camera moves a scene may name, and the words each one puts in the prompt.
#
# A scene's ``camera`` can still be any free text; naming one of these gets the same
# phrase every time, which matters because one move described three different ways across
# a film is three different instructions to the model.
#
# The keys are the nine moves ComfyUI's WanCameraEmbedding node offers. They are *words*
# here rather than real trajectory conditioning: that node computes its trajectory at
# Wan2.1's VAE stride and Wan2.2 TI2V-5B compresses twice as hard, so rendering through it
# fails inside the node -- app/backend/pipeline/wan_client.py carries the exact error.
# Keeping its vocabulary means stories need no rewriting the day a compatible checkpoint
# is installed.
#
# "static" is here deliberately. Saying nothing about the camera does NOT give a still
# camera -- the model invents a move. Only naming it does.
CAMERA_MOVES: Mapping[str, str] = {
    "static": "the camera does not move",
    "pan_up": "the camera pans up",
    "pan_down": "the camera pans down",
    "pan_left": "the camera pans left",
    "pan_right": "the camera pans right",
    "push_in": "slow push in towards the subject",
    "pull_out": "slow pull out away from the subject",
    "orbit_left": "the camera orbits left around the subject",
    "orbit_right": "the camera orbits right around the subject",
}


class SpecError(ValueError):
    """A story or project cannot be turned into a RenderSpec. The message is for a human."""


@dataclass(frozen=True)
class CharacterSpec:
    key: str
    description: str
    seed: int = 7


@dataclass(frozen=True)
class SceneSpec:
    index: int                       # 1-based; matches the NN in every filename
    narration: str
    composition: str                 # what the keyframe shows
    motion: str                      # what Wan animates: motion and camera, not scenery
    cast: tuple[str, ...] = ()
    keyframe_seed: int = 0
    clip_seed: int = 0
    camera: str | None = None        # free text, or a key of CAMERA_MOVES
    continue_from_prev: bool = False
    transition: str = "dissolve"     # how the NEXT scene arrives: "cut" or "dissolve"
    silence: float = 0.0             # a wordless beat in seconds; 0 means the scene speaks
    voice: str | None = None         # who says this line; None takes the story's voice
    voice_speed: float | None = None  # None takes the story's speed


@dataclass(frozen=True)
class ClipSettings:
    """Everything the sweep harness varies. Defaults are exactly today's workflow values."""
    shift: float = 8.0
    cfg: float = 5.0
    steps: int = 20
    sampler: str = "uni_pc"
    scheduler: str = "simple"
    max_seconds: float = MAX_CLIP_S
    negative: str | None = None      # None keeps the workflow's own negative prompt


@dataclass(frozen=True)
class BackendSpec:
    """Which ComfyUI does the work. Local unless something explicitly opts out."""
    kind: str = "local"
    comfyui_url: str = COMFYUI_URL
    label: str = "This computer"


@dataclass(frozen=True)
class RenderSpec:
    title: str
    style: str
    aspect_ratio: str
    characters: Mapping[str, CharacterSpec]
    scenes: tuple[SceneSpec, ...]
    keyframe_engine: str = "none"
    clip: ClipSettings = field(default_factory=ClipSettings)
    voice: str = "af_sarah"
    voice_speed: float = 1.0
    smooth: bool = True
    upscale: bool = False
    music: str | None = None
    music_seed: int = 42
    clip_size: tuple[int, int] | None = None  # None takes the aspect ratio's default
    backend: BackendSpec = field(default_factory=BackendSpec)

    def scene(self, index: int) -> SceneSpec:
        for sc in self.scenes:
            if sc.index == index:
                return sc
        raise KeyError(f"no scene {index}")

    def with_backend(self, backend: BackendSpec) -> "RenderSpec":
        return replace(self, backend=backend)


# --------------------------------------------------------------------------- sizes


def video_size(aspect_ratio: str) -> tuple[int, int]:
    if aspect_ratio not in SIZES:
        raise SpecError(f"aspect_ratio must be one of {sorted(SIZES)}, not {aspect_ratio!r}")
    return SIZES[aspect_ratio]


def clip_render_size(spec: "RenderSpec") -> tuple[int, int]:
    """The size Wan animates at: the story's own ``clip_size``, else the ratio's default.

    ``SIZES`` is well below what Wan2.2 TI2V-5B is trained at -- 480x832 against 704x1280
    for 9:16 -- and the keyframe stage already produces more detail than the clip stage
    keeps, so the default throws away detail that has been paid for. A story may ask for
    the model's native size instead, at roughly 4.3x the time per frame per step on an
    8 GB card: more than the 2.26x pixel ratio, because the larger latents force
    offloading. Opt-in for that reason, and recorded as [GAP-23] in CONTEXT.md.
    """
    return spec.clip_size or video_size(spec.aspect_ratio)


def final_size(aspect_ratio: str) -> tuple[int, int]:
    if aspect_ratio not in FINAL:
        raise SpecError(f"aspect_ratio must be one of {sorted(FINAL)}, not {aspect_ratio!r}")
    return FINAL[aspect_ratio]


# --------------------------------------------------------------------------- text


def fill(text: str, characters: Mapping[str, CharacterSpec]) -> str:
    """Replace ``{key}`` with that character's description."""
    for key, c in characters.items():
        text = text.replace("{" + key + "}", c.description)
    return text


_PLACEHOLDER = re.compile(r"\{([A-Za-z0-9_-]{1,40})\}")


def uncast_mentions(scene: "SceneSpec",
                    characters: Mapping[str, CharacterSpec]) -> tuple[tuple[str, ...],
                                                                      tuple[str, ...]]:
    """Declared characters a scene's own text refers to while its cast leaves them out.

    Returns ``(named, implied)``. ``named`` is a ``{key}`` placeholder for a declared
    character missing from the cast: unambiguous, because ``fill`` will paste that
    character's full description into the prompt while no reference image is supplied, so
    the model is told to draw them and shown nothing. ``implied`` is the character's key
    appearing as a plain word, which is a guess -- a key like ``dove`` could turn up by
    accident -- and so is reported more quietly.

    A scene with no explicit cast takes its cast from its placeholders (see ``cast_of``),
    so ``named`` can only be non-empty when someone wrote a cast by hand and left somebody
    out of it. That is the mistake worth naming.

    What this cannot catch: a scene that *describes* a declared character without using
    its name. Scene 5 of the sample story says "an enormous half-built wooden boat" and
    never writes "ark", and the model duly invented a boat with masts and sails against an
    ark description that forbids both. Seeing that needs to read the sentence, not scan
    it, so [GAP-16] is narrowed by this function and not closed.
    """
    text = " ".join(t for t in (scene.composition, scene.motion) if t)
    cast = set(scene.cast)
    named, seen = [], set()
    for key in _PLACEHOLDER.findall(text):
        if key in characters and key not in cast and key not in seen:
            seen.add(key)
            named.append(key)
    implied = [k for k in characters
               if k not in cast and k not in seen
               and re.search(rf"\b{re.escape(k)}\b", text, re.IGNORECASE)]
    return tuple(named), tuple(implied)


def cast_warnings(spec: "RenderSpec") -> list[str]:
    """One line per scene that talks about a character it has not cast.

    Warnings, never errors. The render is still correct in the sense that it does what it
    was told; it is the story that is inconsistent, and refusing to render it would be a
    worse trade than saying so -- several stories in this repository would stop working.
    """
    out = []
    for sc in spec.scenes:
        named, implied = uncast_mentions(sc, spec.characters)
        if named:
            out.append(
                f"scene {sc.index:02d} writes {', '.join('{' + k + '}' for k in named)} "
                f"but its cast is {list(sc.cast)}: the prompt will carry that character's "
                f"description with no reference image, so the model will invent one. Add "
                f"{named[0]!r} to the scene's cast, or stop naming it.")
        if implied:
            out.append(
                f"scene {sc.index:02d} mentions {', '.join(repr(k) for k in implied)} "
                f"but its cast is {list(sc.cast)}; if that is the declared character, cast "
                f"it so its reference sheet is used.")
    return out


def cast_of(scene: Mapping, characters: Mapping[str, CharacterSpec]) -> tuple[str, ...]:
    """The characters in a scene: its explicit ``cast``, else whoever it interpolates.

    Unknown names in an explicit cast are an error rather than a silent drop — a typo in a
    cast list used to mean a character quietly went missing from the keyframe.
    """
    if "cast" in scene:
        unknown = [c for c in scene["cast"] if c not in characters]
        if unknown:
            raise SpecError(f"scene cast names unknown character(s): {', '.join(unknown)}")
        return tuple(scene["cast"])
    text = f"{scene.get('prompt', '')} {scene.get('keyframe', '')} {scene.get('motion', '')}"
    return tuple(k for k in characters if "{" + k + "}" in text)


def sheet_prompt(char: CharacterSpec, style: str) -> str:
    """The character sheet: one full-body view, drawn once, reused by every scene."""
    return (f"character reference sheet, single full-body view of {char.description}, "
            f"standing, facing the camera, neutral pose, plain soft light background, {style}")


def keyframe_prompt(sc: SceneSpec, spec: RenderSpec, engine: str,
                    ref_keys: Sequence[str] = ()) -> str:
    """The still that opens a scene. With references, name each one so they stay distinct."""
    scene_text = fill(sc.composition, spec.characters)
    if not ref_keys:
        return f"{scene_text}, {spec.style}"
    if len(ref_keys) == 1:
        return (f"Place this exact character, keeping the face, hair, beard, body and clothing "
                f"identical, into a new scene: {scene_text}. Cinematic frame, {spec.style}")
    # Several characters arrive as one sheet (stitched for Kontext, side by side for Qwen).
    # Naming them by position is what stops the model blending them into one person.
    places = ("Left", "Right") if len(ref_keys) == 2 else ("Left", "Middle", "Right")
    who = ". ".join(f"{place}: {spec.characters[k].description}"
                    for place, k in zip(places, ref_keys))
    return (f"The reference image is a character sheet showing {len(ref_keys)} characters side "
            f"by side. {who}. Place all {len(ref_keys)} into one new scene, keeping each one's "
            f"face, hair, build and clothing exactly as shown, and do not blend them together. "
            f"Scene: {scene_text}. Cinematic frame, {spec.style}")


def transition_xfades(spec: RenderSpec, xfade: float = XFADE_S) -> tuple[float, ...]:
    """Dissolve length per boundary, ``0.0`` where the story asks for a cut.

    A scene's ``transition`` says how the NEXT scene arrives, so the last scene's value is
    never used: there is no boundary after it.
    """
    return tuple(0.0 if sc.transition == "cut" else float(xfade)
                 for sc in spec.scenes[:-1])


def clip_tail(sc: SceneSpec, xfade: float = XFADE_S) -> float:
    """The overlap a scene's clip must supply for the next one to dissolve in. Cuts: none."""
    return 0.0 if sc.transition == "cut" else float(xfade)


def camera_phrase(sc: SceneSpec) -> str | None:
    """What the prompt says about the camera: a named move's words, or the free text."""
    return CAMERA_MOVES.get((sc.camera or "").strip().lower()) or sc.camera


def _checked_voice(voice, speed, where: str) -> tuple[str | None, float | None]:
    """Validate a voice name and speed, naming *where* the bad one is. None passes through."""
    if voice is not None and voice not in VOICES:
        raise SpecError(f"{where} voice must be one of {', '.join(VOICES)}, not {voice!r}")
    if speed is not None:
        try:
            speed = float(speed)
        except (TypeError, ValueError):
            raise SpecError(f"{where} voice_speed must be a number") from None
        if not MIN_SPEED <= speed <= MAX_SPEED:
            raise SpecError(f"{where} voice_speed must be between {MIN_SPEED:g} and "
                            f"{MAX_SPEED:g}, not {speed:g}")
    return voice, speed


def scene_voice(sc: SceneSpec, spec: RenderSpec) -> tuple[str, float]:
    """Who says this line, and how fast: the scene's own choice, else the story's.

    A two-hander names a voice per scene. Everything written before dialogue existed names
    one voice for the whole film and inherits it here, so those stories are unaffected.
    """
    return (sc.voice or spec.voice,
            spec.voice_speed if sc.voice_speed is None else sc.voice_speed)


def clip_prompt(sc: SceneSpec, spec: RenderSpec, *, has_start_image: bool) -> str:
    """What Wan is told.

    With a keyframe this is image-to-video: the picture already carries the subject and the
    look, so the prompt supplies motion and camera only. Appending the style again (which v2
    inherited from v1's text-to-video path) competes with the image for control of the frame.

    Without a keyframe it really is text-to-video, and the style belongs in the prompt.
    """
    motion = fill(sc.motion, spec.characters)
    camera = camera_phrase(sc)
    if has_start_image:
        return ", ".join(p for p in (motion, camera) if p)
    return ", ".join(p for p in (motion, camera, spec.style) if p)


# --------------------------------------------------------------------------- story files


def _character_specs(story: Mapping) -> dict[str, CharacterSpec]:
    raw = dict(story.get("characters") or {})
    # v1 story files carried a single top-level "noah" description.
    if "noah" in story and "noah" not in raw and isinstance(story["noah"], str):
        raw["noah"] = {"description": story["noah"]}
    out: dict[str, CharacterSpec] = {}
    for key, c in raw.items():
        if not KEY_RE.match(key):
            raise SpecError(f"character key {key!r} must match {KEY_RE.pattern}")
        description = c["description"] if isinstance(c, Mapping) else str(c)
        seed = int(c.get("seed", 7)) if isinstance(c, Mapping) else 7
        out[key] = CharacterSpec(key=key, description=description, seed=seed)
    return out


def story_to_spec(story: Mapping) -> RenderSpec:
    """Validate a story file and turn it into a RenderSpec. Raises :class:`SpecError`."""
    characters = _character_specs(story)

    engine = story.get("consistency", "none")
    if engine not in ENGINES:
        raise SpecError(f"consistency must be one of {', '.join(ENGINES)}, not {engine!r}")

    aspect = story.get("aspect_ratio", "9:16")
    video_size(aspect)  # raises on an unknown ratio before anything expensive starts

    # A size off the 32-pixel grid is refused here rather than by ComfyUI mid-render.
    # No separate ``bool`` guard: True and False are ints of 1 and 0, and the CLIP_GRID
    # floor already excludes both, so such a guard could never fire. A mutation test
    # proved that before this comment claimed otherwise.
    clip_size = story.get("clip_size")
    if clip_size is not None:
        ok = (isinstance(clip_size, (list, tuple)) and len(clip_size) == 2
              and all(isinstance(v, int)
                      and v >= CLIP_GRID and v % CLIP_GRID == 0 for v in clip_size))
        if not ok:
            raise SpecError(f"clip_size must be [width, height], both whole multiples of "
                            f"{CLIP_GRID} and at least {CLIP_GRID}, not {clip_size!r}")
        clip_size = (int(clip_size[0]), int(clip_size[1]))

    raw_scenes = story.get("scenes") or []
    if not raw_scenes:
        raise SpecError("story has no scenes")

    scenes = []
    for i, sc in enumerate(raw_scenes, 1):
        # A scene either says something or holds a deliberate beat of silence. Both own a
        # slot on the timeline; only a speaking one has words to time captions against.
        silence = 0.0
        if not sc.get("narration"):
            if sc.get("silence") is None:
                raise SpecError(f"scene {i} has no narration: give it one, or a silence "
                                f"in seconds")
            try:
                silence = float(sc["silence"])
            except (TypeError, ValueError):
                raise SpecError(f"scene {i} silence must be a number of seconds") from None
            if not MIN_SILENCE_S <= silence <= MAX_SILENCE_S:
                raise SpecError(f"scene {i} silence must be between {MIN_SILENCE_S:g} and "
                                f"{MAX_SILENCE_S:g} seconds, not {silence:g}")
        sc_voice, sc_speed = _checked_voice(sc.get("voice"), sc.get("voice_speed"),
                                            f"scene {i}")
        if not sc.get("prompt") and not sc.get("motion"):
            raise SpecError(f"scene {i} has neither a prompt nor a motion description")
        if "keyframe_end" in sc:
            # Removed rather than ignored: a scene that asks for a closing still and
            # silently does not get one is worse than one that refuses to load.
            raise SpecError(
                f"scene {i} sets keyframe_end, which is not supported. Rendering a clip "
                f"between a first and a last frame needs ComfyUI's "
                f"WanFirstLastFrameToVideo, and with Wan2.2 TI2V-5B that node returns a "
                f"clip unrelated to either image instead of interpolating between them. "
                f"Split the moment into two scenes instead.")
        transition = sc.get("transition", "dissolve")
        if transition not in TRANSITIONS:
            raise SpecError(f"scene {i} transition must be one of {', '.join(TRANSITIONS)}")
        scenes.append(SceneSpec(
            index=i,
            narration=sc.get("narration") or "",
            composition=sc.get("keyframe") or sc.get("prompt") or sc["motion"],
            # Stories written before the split have only "prompt"; it stays the motion source
            # so their behaviour is unchanged apart from losing the appended style suffix.
            motion=sc.get("motion") or sc["prompt"],
            cast=cast_of(sc, characters),
            keyframe_seed=int(sc.get("keyframe_seed", 2000 + i)),
            clip_seed=int(sc.get("seed", 1000 + i)),
            camera=sc.get("camera"),
            continue_from_prev=bool(sc.get("continue",
                                           story.get("continue_from_previous", False))),
            transition=transition,
            silence=silence,
            voice=sc_voice,
            voice_speed=sc_speed,
        ))

    clip = ClipSettings(**{k: v for k, v in (story.get("clip") or {}).items()
                          if k in ClipSettings.__dataclass_fields__})
    voice, story_speed = _checked_voice(story.get("voice", "bm_george"),
                                        story.get("voice_speed", 1.0), "story")
    return RenderSpec(
        title=story.get("title", "untitled"),
        style=story.get("style", ""),
        aspect_ratio=aspect,
        characters=characters,
        scenes=tuple(scenes),
        keyframe_engine=engine,
        clip=clip,
        voice=voice,
        voice_speed=float(story_speed),
        smooth=bool(story.get("smooth", True)),
        upscale=bool(story.get("upscale", False)),
        music=story.get("music"),
        music_seed=int(story.get("music_seed", 42)),
        clip_size=clip_size,
    )
