"""Tests for the render path the CLI and the desktop app now share.

    venv311\\Scripts\\python.exe app\\backend\\tests\\test_shared_render.py

Same shape as test_v2_pipeline.py: plain functions, bare asserts, no pytest needed. No
GPU, no ComfyUI, no models — the image client is replaced by a stub that writes a file.
"""
import ast
import json
import os
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
# A throwaway database, set before anything imports app.backend.db.
os.environ.setdefault("AIVS_DB_PATH", str(Path(tempfile.mkdtemp()) / "shared.db"))
os.environ.setdefault("AIVS_PROJECTS_DIR", tempfile.mkdtemp())

from app.backend.pipeline import render_spec as RS  # noqa: E402
from app.backend.pipeline import stages as ST  # noqa: E402

SAMPLE = ROOT / "stories" / "noahs_ark.json"


# ----------------------------------------------------------------------------- helpers


class _FakeImage:
    """Stands in for ImageClient: records the call and writes a byte to the destination."""
    calls: list[dict] = []

    def __init__(self, mode="schnell", comfyui_url=None, session=None):
        self.mode = mode

    def generate(self, prompt, dest, width=768, height=1344, seed=0, steps=None,
                 references=None, timeout_s=0):
        dest = Path(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(b"\x89PNG")
        refs = references if isinstance(references, (list, tuple)) else (
            [references] if references else [])
        _FakeImage.calls.append({"mode": self.mode, "prompt": prompt, "dest": dest,
                                 "seed": seed, "refs": [str(r) for r in refs]})
        return dest


@contextmanager
def _no_gpu(stitch=True):
    """Swap out everything that would need ComfyUI or ffmpeg."""
    real_client = ST.image_client.ImageClient
    real_comfy = ST.connect
    real_stitch = ST.ffmpeg_tools.stitch_horizontal
    ST.image_client.ImageClient = _FakeImage
    ST.connect = lambda spec: None
    if stitch:
        def _fake_stitch(sources, dest, height=0):
            Path(dest).parent.mkdir(parents=True, exist_ok=True)
            Path(dest).write_bytes(b"\x89PNG")
            return Path(dest)
        ST.ffmpeg_tools.stitch_horizontal = _fake_stitch
    _FakeImage.calls = []
    try:
        yield _FakeImage.calls
    finally:
        ST.image_client.ImageClient = real_client
        ST.connect = real_comfy
        ST.ffmpeg_tools.stitch_horizontal = real_stitch


def _story(**over):
    story = {
        "style": "pixar style",
        "aspect_ratio": "9:16",
        "consistency": "kontext",
        "characters": {"ann": {"description": "ANN THE SAILOR", "seed": 1},
                       "boat": {"description": "BOAT THE VESSEL", "seed": 2}},
        "scenes": [
            {"narration": "one", "prompt": "{ann} on a dock", "motion": "she waves, slow push-in",
             "cast": ["ann"]},
            {"narration": "two", "prompt": "{ann} beside {boat}", "motion": "the sail lifts",
             "cast": ["ann", "boat"]},
        ],
    }
    story.update(over)
    return story


def _ws():
    ws = ST.Workspace(Path(tempfile.mkdtemp()))
    ws.mkdirs()
    return ws


_db_ready = False


def _models():
    """Register every ORM class. Project alone cannot map: it relates to three others."""
    global _db_ready
    if not _db_ready:
        from app.backend.db import init_db
        init_db()
        _db_ready = True
    from app.backend.models.project import Project
    from app.backend.models.scene import Scene
    return Project, Scene


# ----------------------------------------------------------------------------- prompts


def test_clip_prompt_drops_style_when_a_keyframe_leads():
    """Wan image-to-video takes motion and camera; the still already carries the style."""
    spec = RS.story_to_spec(_story())
    sc = spec.scene(1)
    with_key = RS.clip_prompt(sc, spec, has_start_image=True)
    without = RS.clip_prompt(sc, spec, has_start_image=False)
    assert "she waves" in with_key and "she waves" in without
    assert spec.style not in with_key, with_key
    # With no keyframe it really is text-to-video, so the style still belongs in the prompt.
    assert spec.style in without, without


def test_clip_prompt_fills_characters_and_leaves_no_placeholder():
    story = _story()
    story["scenes"][0]["motion"] = "{ann} waves, slow push-in"
    spec = RS.story_to_spec(story)
    out = RS.clip_prompt(spec.scene(1), spec, has_start_image=True)
    assert "{" not in out and "ANN THE SAILOR" in out


def test_keyframe_prompt_names_each_reference_by_position():
    spec = RS.story_to_spec(_story())
    one = RS.keyframe_prompt(spec.scene(1), spec, "kontext", ("ann",))
    two = RS.keyframe_prompt(spec.scene(2), spec, "kontext", ("ann", "boat"))
    assert "this exact character" in one
    assert "Left: ANN THE SAILOR" in two and "Right: BOAT THE VESSEL" in two
    assert "do not blend them together" in two


# ----------------------------------------------------------------------------- stages


def test_keyframe_uses_every_cast_member():
    """A two-character scene must reference both. Passing only cast[0] was the bug."""
    spec = RS.story_to_spec(_story())
    ws = _ws()
    with _no_gpu() as calls:
        sheets = ST.ensure_sheets(spec, ws)
        ST.ensure_keyframes(spec, ws, sheets=sheets)
    assert set(sheets) == {"ann", "boat"}, sheets
    keyframes = [c for c in calls if c["dest"].parent.name == "keyframes"]
    assert len(keyframes) == 2
    # Scene 2 has two characters; both descriptions must reach the prompt.
    assert "ANN THE SAILOR" in keyframes[1]["prompt"]
    assert "BOAT THE VESSEL" in keyframes[1]["prompt"], keyframes[1]["prompt"]
    # Kontext conditions on one image, so the two sheets arrive stitched into one.
    assert len(keyframes[1]["refs"]) == 1
    assert "ann+boat" in keyframes[1]["refs"][0]


def test_reference_image_and_prompt_describe_the_same_characters():
    """The prompt names characters by position, so it must match the picture that exists.

    The stitched sheet was named after the scene's cast but built from whichever sheets
    happened to exist, and the prompt was written from the cast as well. A character with
    no sheet drawn yet therefore produced a file called `_sheet_a+b+c.png` holding two
    people, a prompt announcing three, and -- worse -- a cache entry that a later scene
    with all three present would happily reuse.
    """
    story = _story(characters={k: {"description": k.upper(), "seed": i}
                               for i, k in enumerate(("ann", "boat", "gull", "dog"))})
    story["scenes"] = [{"narration": "one", "prompt": "all four",
                        "motion": "they move", "cast": ["ann", "boat", "gull", "dog"]}]
    spec = RS.story_to_spec(story)
    ws = _ws()
    with _no_gpu() as calls:
        sheets = ST.ensure_sheets(spec, ws)
        ST.ensure_keyframes(spec, ws, sheets=sheets)
    key = [c for c in calls if c["dest"].parent.name == "keyframes"][0]
    assert len(key["refs"]) == 1
    name = Path(key["refs"][0]).name
    # Capped at three, and the file name lists exactly the three in it.
    assert name == "_sheet_ann+boat+gull.png", name
    assert "showing 3 characters" in key["prompt"], key["prompt"]
    assert "DOG" not in key["prompt"], "the prompt described a character not in the picture"
    for who in ("ANN", "BOAT", "GULL"):
        assert who in key["prompt"]


def test_a_character_with_no_sheet_does_not_desync_the_stitch():
    """A missing sheet must shrink the name and the prompt together, not just the image."""
    story = _story(characters={k: {"description": k.upper(), "seed": i}
                               for i, k in enumerate(("ann", "boat", "gull"))})
    story["scenes"] = [{"narration": "one", "prompt": "three of them",
                        "motion": "they move", "cast": ["ann", "boat", "gull"]}]
    spec = RS.story_to_spec(story)
    ws = _ws()
    with _no_gpu() as calls:
        sheets = ST.ensure_sheets(spec, ws)
        ws.sheet("boat").unlink()          # as if that sheet had never been drawn
        ST.ensure_keyframes(spec, ws, sheets=sheets)
    key = [c for c in calls if c["dest"].parent.name == "keyframes"][0]
    name = Path(key["refs"][0]).name
    assert name == "_sheet_ann+gull.png", name
    assert "showing 2 characters" in key["prompt"], key["prompt"]
    assert "BOAT" not in key["prompt"], "the prompt still announced the missing character"


def test_keyframes_only_ever_reference_character_sheets():
    """Never another scene's keyframe: that bled whole compositions between shots."""
    spec = RS.story_to_spec(_story())
    ws = _ws()
    with _no_gpu() as calls:
        ST.ensure_keyframes(spec, ws, sheets=ST.ensure_sheets(spec, ws))
    for call in calls:
        for ref in call["refs"]:
            assert Path(ref).parent.name == "refs", f"keyframe referenced {ref}"
    # And the variable that used to carry that reference is gone from both surfaces.
    for rel in ("app/backend/pipeline/stages.py",
                "app/backend/services/generation_queue.py"):
        tree = ast.parse((ROOT / rel).read_text(encoding="utf-8"))
        names = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
        assert not {n for n in names if "first_key" in n}, rel


def test_keyframe_sidecar_invalidates_when_the_cast_changes():
    """Bare file existence would silently reuse a one-character keyframe."""
    ws = _ws()
    story = _story()
    with _no_gpu() as calls:
        spec = RS.story_to_spec(story)
        ST.ensure_keyframes(spec, ws, sheets=ST.ensure_sheets(spec, ws))
        first = len([c for c in calls if c["dest"].parent.name == "keyframes"])
        # Nothing changed: a second run must render nothing at all.
        ST.ensure_keyframes(spec, ws, sheets=ST.ensure_sheets(spec, ws))
        assert len([c for c in calls if c["dest"].parent.name == "keyframes"]) == first
        # Scene 1 gains a character: its keyframe is now stale and must be redrawn.
        story["scenes"][0]["cast"] = ["ann", "boat"]
        changed = RS.story_to_spec(story)
        ST.ensure_keyframes(changed, ws, sheets=ST.ensure_sheets(changed, ws))
        redone = [c for c in calls if c["dest"].name == "01.png"]
    assert len(redone) == 2, f"scene 1 was not redrawn after its cast changed: {len(redone)}"


def test_only_redoes_exactly_the_named_scenes():
    """--only 2 must not quietly render scene 1 as well just because it is missing."""
    spec = RS.story_to_spec(_story())
    ws = _ws()
    with _no_gpu() as calls:
        ST.ensure_keyframes(spec, ws, sheets=ST.ensure_sheets(spec, ws), only={2})
        drawn = [c["dest"].name for c in calls if c["dest"].parent.name == "keyframes"]
    assert drawn == ["02.png"], drawn
    assert not ws.keyframe(1).exists()


def test_sheets_are_skipped_for_engines_that_cannot_use_them():
    """FLUX schnell takes no reference, so drawing character sheets for it is wasted time."""
    spec = RS.story_to_spec(_story(consistency="schnell"))
    ws = _ws()
    with _no_gpu() as calls:
        assert ST.ensure_sheets(spec, ws) == {}
    assert calls == []


def test_engine_none_renders_no_keyframes():
    spec = RS.story_to_spec(_story(consistency="none"))
    ws = _ws()
    with _no_gpu() as calls:
        assert ST.ensure_keyframes(spec, ws, sheets={}) == {}
    assert calls == []


def test_cancel_hook_aborts_before_any_file_is_written():
    spec = RS.story_to_spec(_story())
    ws = _ws()
    hooks = ST.Hooks(cancelled=lambda: True)
    with _no_gpu() as calls:
        try:
            ST.ensure_keyframes(spec, ws, hooks, sheets={"ann": ws.sheet("ann")})
            raise AssertionError("a cancelled render kept going")
        except ST.Cancelled:
            pass
    assert calls == []
    assert not ws.keyframe(1).exists()


def test_hooks_default_to_no_ops():
    spec = RS.story_to_spec(_story(consistency="none"))
    ws = _ws()
    with _no_gpu():
        ST.ensure_keyframes(spec, ws)        # no hooks argument at all
        ST.ensure_smooth(spec, ws)


def test_workspace_paths_are_two_digit_and_stable():
    ws = ST.Workspace(Path("/tmp/x"))
    assert ws.keyframe(3).name == "03.png" and ws.clip(12).name == "12.mp4"
    assert ws.keyframe_meta(3).name == "03.json"
    assert ws.stitch(["ann", "boat"]).name == "_sheet_ann+boat.png"
    assert ws.sheet("ann").parent.name == "refs"


# ----------------------------------------------------------------------------- the spec


def test_story_to_spec_round_trips_the_sample_story():
    spec = RS.story_to_spec(json.loads(SAMPLE.read_text(encoding="utf-8")))
    assert len(spec.scenes) >= 10 and spec.characters
    for sc in spec.scenes:
        assert sc.narration and sc.composition and sc.motion
        assert "{" not in RS.fill(sc.motion, spec.characters), sc.motion
        assert all(k in spec.characters for k in sc.cast), sc.cast
    assert any(len(sc.cast) > 1 for sc in spec.scenes), "no multi-character scene to exercise"


def test_story_to_spec_rejects_bad_input():
    bad = [
        _story(characters={"../../x": {"description": "y"}}),   # a key that is a path
        _story(consistency="magic"),                            # unknown engine
        _story(scenes=[]),                                      # nothing to render
        _story(aspect_ratio="4:3"),                             # unsupported ratio
        _story(scenes=[{"narration": "a"}]),                    # no prompt and no motion
        _story(scenes=[{"narration": "a", "prompt": "b", "cast": ["nobody"]}]),
    ]
    for story in bad:
        try:
            RS.story_to_spec(story)
            raise AssertionError(f"accepted a bad story: {story}")
        except RS.SpecError:
            pass


def test_story_without_motion_still_renders_and_keeps_its_prompt():
    """Stories written before the composition/motion split must keep working."""
    story = _story()
    for sc in story["scenes"]:
        sc.pop("motion")
    spec = RS.story_to_spec(story)
    assert spec.scene(1).motion == spec.scene(1).composition == "{ann} on a dock"


def test_resolve_engine_degrades_instead_of_failing():
    from app.backend.pipeline import image_client as IC
    empty = Path(tempfile.mkdtemp())
    assert IC.resolve_engine("kontext", models_dir=empty) == "none"
    assert IC.resolve_engine(None, models_dir=empty) == "none"
    assert IC.resolve_engine("none", models_dir=empty) == "none"
    # With the files present, an explicit request is honoured and auto stays commercial-safe.
    for name in IC.REQUIRED_FILES["kontext"] + IC.REQUIRED_FILES["schnell"]:
        p = empty / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"x")
    assert IC.resolve_engine("kontext", models_dir=empty) == "kontext"
    assert IC.resolve_engine(None, models_dir=empty) == "schnell", "auto picked a non-commercial model"
    # A budget too small for the asked-for engine falls back rather than dying.
    assert IC.resolve_engine("kontext", models_dir=empty, budget_mb=6200) == "schnell"
    assert IC.resolve_engine("kontext", models_dir=empty, budget_mb=1) == "none"


def test_spec_from_project_without_characters_uses_no_references():
    """The app's default path draws every scene on its own, referencing nothing."""
    from app.backend.services import project_spec
    Project, Scene = _models()

    project = Project(name="p", topic="t", voice="af_sarah")
    scenes = [Scene(project_id="p", index=i, prompt=f"scene {i}") for i in range(2)]
    skill = {"aspect_ratio": "9:16", "style_suffix": "neon", "scene_pacing": "fast"}
    spec = project_spec.spec_from_project(project, scenes, skill, {"consistency": "kontext"})
    assert spec.keyframe_engine in ("schnell", "none"), spec.keyframe_engine
    assert all(sc.cast == () for sc in spec.scenes)
    assert spec.clip.max_seconds == 2.5, "scene_pacing was declared but never consumed"
    assert spec.style == "neon" and spec.aspect_ratio == "9:16"


def test_spec_from_project_reads_declared_characters():
    from app.backend.services import project_spec
    Project, Scene = _models()

    project = Project(name="p", topic="t",
                      characters=json.dumps({"ann": {"description": "ANN", "seed": 3},
                                             "../bad": {"description": "no"}}))
    scenes = [Scene(project_id="p", index=0, prompt="{ann} waits",
                    motion_prompt="she turns, slow push-in")]
    spec = project_spec.spec_from_project(project, scenes, {}, {})
    assert set(spec.characters) == {"ann"}, "a path-like character key was accepted"
    assert spec.scenes[0].cast == ("ann",)
    assert spec.scenes[0].motion == "she turns, slow push-in"
    assert spec.scenes[0].composition == "{ann} waits"


# --------------------------------------------------------- the edit, shared by both


def test_narration_splits_into_one_line_per_scene():
    """The app had one block of narration, which is why its scenes could not be timed."""
    from app.backend.pipeline.story_edit import split_narration
    text = ("Long ago the world had forgotten. Rain began to fall. Noah built a boat of "
            "wood. The animals came two by two. Then the waters rose. At last a dove "
            "returned.")
    for n in (2, 3, 6):
        lines = split_narration(text, n)
        assert len(lines) == n, (n, lines)
        assert all(line.strip() for line in lines), lines
        # Nothing is lost and nothing is duplicated.
        assert " ".join(lines).split() == text.split()
        # Lines break on sentence ends, so none starts mid-sentence.
        for line in lines:
            assert line[0].isupper(), line
    # Degenerate inputs do not explode.
    assert split_narration("", 4) == []
    assert split_narration("one two", 1) == ["one two"]
    short = split_narration("Hello there world.", 9)
    assert 0 < len(short) <= 3 and all(s for s in short), short


def test_the_app_and_the_cli_now_cut_the_film_the_same_way():
    """One edit, one encode, driven by a spec the app builds from its own database rows."""
    import shutil as _shutil
    import subprocess
    if not _shutil.which("ffmpeg"):
        print("    (no ffmpeg on PATH; the edit was not rendered)")
        return
    from app.backend.pipeline import edit as EDIT
    from app.backend.pipeline import ffmpeg_tools as FT
    from app.backend.pipeline import story_edit as E
    from app.backend.services import project_spec
    Project, Scene = _models()

    narration = ("Rain began to fall. Noah built a boat of wood. At last a dove returned.")
    project = Project(name="ark", topic="t", voice="af_sarah", script=narration)
    rows = [Scene(project_id="p", index=i, prompt=f"scene {i}",
                  motion_prompt="it moves, slow push-in") for i in range(3)]
    lines = E.split_narration(narration, len(rows))
    assert len(lines) == 3
    spec = project_spec.spec_from_project(
        project, rows, {"aspect_ratio": "16:9", "scene_pacing": "fast"}, {},
        narration_lines=lines)
    assert [sc.narration for sc in spec.scenes] == lines, "per-scene narration never arrived"

    ws = _ws()
    durations = [2.0, 1.5, 2.5]
    for i, seconds in enumerate(durations, 1):
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi",
                        "-i", f"sine=f=330:d={seconds}", "-ar", "24000",
                        str(ws.audio(i))], check=True, capture_output=True)
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi",
                        "-i", f"testsrc2=s=192x108:r=24:d={seconds + 1}",
                        "-pix_fmt", "yuv420p", str(ws.clip(i))], check=True,
                       capture_output=True)

    final = EDIT.render_edit(spec, ws, durations, heard=[[], [], []],
                             post=["color_grade_cinematic", "film_grain_subtle"])
    assert final.exists(), "no film came out of the edit"

    # Again with a relative `dest` and `music`, which is how the app passes them. The
    # final pass runs under cwd=ws.root, so an unresolved relative path is looked for
    # inside the workspace: the app's first real render died exactly here, on a
    # background_music.flac that was sitting where it said it was.
    try:
        rel_dest = Path(os.path.relpath(ws.root / "relative.mp4", Path.cwd()))
        rel_music = Path(os.path.relpath(ws.root / "music.flac", Path.cwd()))
    except ValueError:        # a different drive; nothing to prove here
        print("    (workspace is on another drive; relative-path edit not exercised)")
    else:
        assert not rel_dest.is_absolute() and not rel_music.is_absolute()
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi",
                        "-i", "anullsrc=r=48000:cl=mono", "-t", "3",
                        str(ws.root / "music.flac")], check=True, capture_output=True)
        second = EDIT.render_edit(spec, ws, durations, heard=[[], [], []],
                                  dest=rel_dest, music=rel_music)
        assert second.is_absolute(), f"render_edit returned a relative path: {second}"
        assert second.exists(), "a relative dest produced no film"
        # Where the caller asked, not where cwd=ws.root would have put it. Stated as an
        # equality rather than "not inside the workspace": rel_dest reaches the temp dir
        # with `..` segments, so ws.root/rel_dest normalises back to the same file and
        # that check is vacuous on Linux -- which is how CI caught it and this machine
        # did not.
        assert second == rel_dest.resolve(), (
            f"the film landed at {second}, not at the caller's {rel_dest.resolve()}")

    # The film ends where the voice ends: that is the whole point of the slot timeline.
    want = sum(d + RS.PAD_S for d in durations)
    got = FT.ffprobe_duration(final)
    assert abs(got - want) < 0.2, f"film is {got:.3f}s, narration timeline is {want:.3f}s"

    # Captions were timed and burned, and the OTIO landed beside the film.
    assert (ws.root / "captions.ass").exists()
    words = json.loads((ws.root / "captions_words.json").read_text(encoding="utf-8"))
    assert [w["word"] for w in words] == narration.split(), "captions lost the script"
    assert words[0]["start"] >= 0 and words[-1]["end"] <= want + 0.01
    assert (ws.root / "edit.otio").exists()
    timeline = json.loads((ws.root / "edit.otio").read_text(encoding="utf-8"))
    assert timeline["metadata"]["ai_video_studio"]["scenes"] == 3

    # One encode, not six: the old app path wrote concat/interpolated/merged/upscaled/
    # aspect/postprocessed MP4s on the way, and none of those exist any more.
    leftovers = [n for n in ("concat.mp4", "interpolated.mp4", "merged.mp4",
                             "upscaled.mp4", "aspect.mp4", "postprocessed.mp4")
                 if (ws.root / "scenes" / n).exists() or (ws.root / "final" / n).exists()]
    assert not leftovers, leftovers


def test_skill_post_processing_is_filters_not_extra_encodes():
    from app.backend.pipeline import edit as EDIT
    chain = EDIT.post_filters(["color_grade_cinematic", "nonsense", "film_grain_subtle"])
    assert "curves=" in chain and "noise=" in chain
    assert "nonsense" not in chain, "an unknown effect reached the filter graph"
    assert EDIT.post_filters([]) == ""
    for skill in sorted((ROOT / "app" / "skills").glob("*.json")):
        data = json.loads(skill.read_text(encoding="utf-8"))
        for effect in data.get("post_processing", []) or []:
            assert effect in EDIT.POST_FILTERS, f"{skill.name} asks for {effect}"


# ------------------------------------------------- camera words, closing stills, OTIO


@contextmanager
def _no_wan():
    """Swap WanVideoClient for a stub that records which workflow it was built with."""
    from app.backend.pipeline import wan_client as WC
    real = WC.WanVideoClient
    calls: list[dict] = []

    class _FakeWan:
        def __init__(self, workflow_path=WC.DEFAULT_WORKFLOW, comfyui_url=None, session=None):
            self.workflow = workflow_path

        def generate(self, prompt, output_dir, **kw):
            dest = Path(output_dir) / f"fake_{len(calls)}.mp4"
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(b"\x00")
            calls.append({"workflow": self.workflow, "prompt": prompt, **kw})
            return str(dest)

    WC.WanVideoClient = _FakeWan
    try:
        yield calls
    finally:
        WC.WanVideoClient = real


def test_named_camera_moves_become_the_same_words_every_time():
    """A move named once is a move described identically in every scene that names it."""
    spec = RS.story_to_spec(_story())
    for key, words in RS.CAMERA_MOVES.items():
        sc = RS.SceneSpec(index=1, narration="n", composition="c", motion="he turns",
                          camera=key.upper() + "  ")          # case and space tolerated
        assert RS.camera_phrase(sc) == words, key
        prompt = RS.clip_prompt(sc, spec, has_start_image=True)
        assert words in prompt
        assert key not in prompt, f"the raw key {key!r} leaked into the prompt"
    # Free text is still free text, so stories written before this keep working.
    free = RS.SceneSpec(index=1, narration="n", composition="c", motion="he turns",
                        camera="handheld, drifting slightly")
    assert RS.camera_phrase(free) == "handheld, drifting slightly"
    # And a scene with no camera says nothing about one.
    quiet = RS.SceneSpec(index=1, narration="n", composition="c", motion="he turns")
    assert RS.camera_phrase(quiet) is None
    assert RS.clip_prompt(quiet, spec, has_start_image=True) == "he turns"


def test_every_scene_renders_through_the_one_verified_workflow():
    """Only wan22_ti2v_5b_gguf.json ships, because it is the only one that was rendered.

    ComfyUI also has WanCameraImageToVideo and WanFirstLastFrameToVideo built in, and
    workflows using them pass the /object_info check that doctor.py runs -- that check only
    proves the node classes load. Rendering through them with Wan2.2 TI2V-5B does not work:
    the camera node raises on a tensor built at Wan2.1's VAE stride, and the first/last
    frame node returns a clip with no relation to either conditioning image. Both were
    deleted after being rendered. This test is here so neither comes back untested.
    """
    from app.backend.pipeline import wan_client as WC
    shipped = sorted(p.name for p in (ROOT / "app" / "workflows").glob("wan*.json"))
    assert shipped == ["wan22_ti2v_5b_gguf.json"], shipped
    assert WC.DEFAULT_WORKFLOW.endswith(shipped[0])

    spec = RS.story_to_spec(_story())
    ws = _ws()
    with _no_gpu():
        ST.ensure_keyframes(spec, ws, sheets=ST.ensure_sheets(spec, ws))
        with _no_wan() as clips:
            ST.ensure_clips(spec, ws, durations=[3.0, 3.0])
    assert len(clips) == 2
    for call in clips:
        assert call["workflow"] == WC.DEFAULT_WORKFLOW, call["workflow"]
        assert call["start_image"], "a keyframe existed but was not used to lead the clip"
        assert "end_image" not in call and "camera" not in call


def test_a_story_asking_for_a_closing_still_is_told_why_it_cannot_have_one():
    """Silently ignoring keyframe_end would let someone author a scene that never works."""
    story = _story()
    story["scenes"][0]["keyframe_end"] = "{ann} on the dock, the rope now untied"
    try:
        RS.story_to_spec(story)
        raise AssertionError("keyframe_end was accepted")
    except RS.SpecError as e:
        text = str(e).lower()
        assert "keyframe_end" in text and "scene 1" in text, str(e)
        # The message has to say why, or it reads as an arbitrary restriction.
        assert "ti2v-5b" in text or "first" in text, str(e)


def test_otio_export_lands_every_clip_on_its_slot():
    """The .otio and the .mp4 come from one set of numbers, so they cannot disagree."""
    from app.backend.pipeline import otio_export as OT
    from app.backend.pipeline import story_edit as E
    durs, pad, rate = [5.625, 4.475, 5.15, 6.5], 0.35, 48.0
    xfades = [0.4, 0.0, 0.4]                     # scene 2 cuts into scene 3
    slots = E.slots(durs, pad)
    timeline = OT.build_timeline(
        "demo", [(f"scene {i:02d}", Path(f"clips/{i:02d}.mp4"), length)
                 for i, (_, length) in enumerate(slots, 1)],
        xfades, rate, narration=Path("narration.wav"))
    starts = OT.clip_starts(timeline)
    for got, (want, _) in zip(starts, slots):
        # Whole frames, so each start may sit up to half a frame off its exact second.
        assert abs(got - want) <= 0.5 / rate, f"clip at {got}s, slot starts at {want}s"
    # Rounding must not accumulate: the last clip still ends on the narration timeline.
    track = timeline["tracks"]["children"][0]["children"]
    total = sum(c["source_range"]["duration"]["value"] for c in track
                if c["OTIO_SCHEMA"].startswith("Clip")) / rate
    assert abs(total - sum(d + pad for d in durs)) <= 0.5 / rate, total
    # One transition per dissolve and none per cut, each beginning on the cut itself.
    kinds = [c["OTIO_SCHEMA"] for c in track]
    assert kinds.count("Transition.1") == 2, kinds
    dissolve = next(c for c in track if c["OTIO_SCHEMA"] == "Transition.1")
    assert dissolve["in_offset"]["value"] == 0
    assert dissolve["out_offset"]["value"] == round(0.4 * rate)
    assert timeline["metadata"]["ai_video_studio"] == {
        "fps": rate, "scenes": 4, "cuts": 1, "dissolves": 2}
    # Audio rides alongside, and every media reference is a real URL.
    assert [t["name"] for t in timeline["tracks"]["children"]] == ["Video", "Narration"]
    for c in track:
        if c["OTIO_SCHEMA"].startswith("Clip"):
            assert c["media_reference"]["target_url"].startswith("file:")


# ------------------------------------------------------- clip settings and the sweep
#
# Until v2.1 every clip setting lived inside the Wan workflow JSON and no code path could
# change one, so the settings most suspected of hurting motion were unmeasurable. These
# tests pin both halves: that a ClipSettings reaches the sampler, and that passing none
# leaves the workflow exactly as it is on disk (every pre-v2.1 caller relies on that).


def _sweep():
    """Load scripts/sweep_clip.py, which is a script rather than an importable module."""
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "sweep_clip", ROOT / "scripts" / "sweep_clip.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _wan_template():
    from app.backend.pipeline.comfy_client import load_workflow
    return load_workflow(str(ROOT / "app" / "workflows" / "wan22_ti2v_5b_gguf.json"))


def test_clip_settings_reach_the_wan_sampler():
    from app.backend.pipeline import wan_client
    tpl = _wan_template()
    settings = RS.ClipSettings(shift=3.0, cfg=2.5, steps=31, sampler="dpmpp_2m",
                               scheduler="beta", negative="mush")
    wf = wan_client.build_workflow(tpl, "a boat", 480, 832, 121, None, 7, settings=settings)
    sampler = wf["sampler"]["inputs"]
    assert sampler["cfg"] == 2.5, "cfg never reached the sampler"
    assert sampler["sampler_name"] == "dpmpp_2m"
    assert sampler["scheduler"] == "beta"
    assert sampler["steps"] == 31, "ClipSettings.steps was ignored"
    assert wf["shift"]["inputs"]["shift"] == 3.0, "flow shift never reached ModelSamplingSD3"
    assert wf["negative"]["inputs"]["text"] == "mush"
    # An explicit steps argument is the CLI's --steps override and must still win.
    wf2 = wan_client.build_workflow(tpl, "a boat", 480, 832, 121, 8, 7, settings=settings)
    assert wf2["sampler"]["inputs"]["steps"] == 8


def test_wan_workflow_is_untouched_without_settings():
    from app.backend.pipeline import wan_client
    tpl = _wan_template()
    wf = wan_client.build_workflow(tpl, "a boat", 480, 832, 121, 20, 7)
    for node, field in (("sampler", "cfg"), ("sampler", "sampler_name"),
                        ("sampler", "scheduler"), ("shift", "shift"), ("negative", "text")):
        assert wf[node]["inputs"][field] == tpl[node]["inputs"][field], (
            f"{node}.{field} changed when no settings were passed")


def test_sweep_grid_is_the_product_of_its_axes():
    import argparse
    sweep = _sweep()
    base = RS.ClipSettings()
    args = argparse.Namespace(shift=None, cfg="3.5,5.0", steps=None, sampler=None,
                              seconds=None, pstyle="off,on", neg="keep,trim", rife=None,
                              default_seconds=3.5)
    grid = sweep.cells(args, base)
    assert len(grid) == 8, f"2 x 2 x 2 should be 8 cells, got {len(grid)}"
    assert len({sweep.slug(c) for c in grid}) == 8, "two cells produced the same slug"
    # An axis nobody names stays at today's value, so the default run is today's pipeline.
    plain = argparse.Namespace(shift=None, cfg=None, steps=None, sampler=None, seconds=None,
                               pstyle=None, neg=None, rife=None, default_seconds=3.5)
    one = sweep.cells(plain, base)
    assert len(one) == 1
    assert one[0]["shift"] == base.shift and one[0]["cfg"] == base.cfg
    assert one[0]["steps"] == base.steps and one[0]["sampler"] == base.sampler
    assert one[0]["neg"] == "keep" and one[0]["pstyle"] == "off"
    assert sweep.settings_for(one[0], base) == base, (
        "the default cell does not reproduce today's settings")


def test_sweep_slug_is_stable_and_safe_as_a_filename():
    import argparse
    sweep = _sweep()
    cell = {"shift": 8.0, "cfg": 5.0, "steps": 20, "sampler": "uni_pc", "seconds": 3.5,
            "pstyle": "off", "neg": "keep", "rife": "off"}
    first = sweep.slug(cell)
    assert first == sweep.slug(dict(cell)), "the slug is not deterministic"
    assert first == "sh8_cfg5_st20_uni_pc_s3.5_poff_nkeep_roff", first
    # The slug is a cache key *and* a file name, so a sampler with a slash cannot escape.
    nasty = sweep.slug({**cell, "sampler": "a/b\c:d"})
    assert "/" not in nasty and "\\" not in nasty and ":" not in nasty, nasty

    # The seed is an input to the render, so it has to be in the key. It was not: --seed
    # reached wan.generate() and the record, but not the slug, so a second seed into the
    # same folder reported every cell "reused" and returned the first seed's numbers.
    # That turns a three-seed sampling check into one sample printed three times.
    a, b = sweep.slug(cell, 11), sweep.slug(cell, 24)
    assert a != b, f"two seeds share one cache key: {a}"
    assert a.endswith("_seed11") and b.endswith("_seed24"), (a, b)
    assert a.startswith(first), "the seed suffix changed the rest of the name"
    assert sweep.slug(cell, 11) == a, "the seeded slug is not deterministic"
    assert sweep.slug(cell) == first, "omitting the seed changed the unseeded name"
    args = argparse.Namespace(shift=None, cfg=None, steps=None, sampler=None, seconds=None,
                              pstyle="sometimes", neg=None, rife=None, default_seconds=3.5)
    try:
        sweep.cells(args, RS.ClipSettings())
    except SystemExit:
        pass
    else:
        raise AssertionError("an unknown --pstyle value was accepted")


def test_sweep_pstyle_axis_is_bug_three_as_a_measurement():
    """The style suffix is the bug PR 1 removed; here it is an axis, not an argument."""
    sweep = _sweep()
    spec = RS.story_to_spec(json.loads(SAMPLE.read_text(encoding="utf-8")))
    scene = spec.scenes[1]
    off = sweep.prompt_for({"pstyle": "off"}, scene, spec)
    on = sweep.prompt_for({"pstyle": "on"}, scene, spec)
    assert spec.style and spec.style not in off, "pstyle=off still carried the style"
    assert on.endswith(spec.style), "pstyle=on did not append the style"
    assert on.startswith(off)


def test_sweep_contact_sheet_tiles_without_overlap():
    sweep = _sweep()
    w, h = 270, 320
    spots = sweep.xstack_layout(6, 3, w, h).split("|")
    assert len(spots) == len(set(spots)) == 6, "two tiles landed on the same spot"
    assert spots[0] == "0_0" and spots[2] == f"{2 * w}_0" and spots[3] == f"0_{h}"


def test_sweep_tile_captions_name_only_what_differs():
    """A tile caption truncates at the tile's width, so it must start with the difference."""
    sweep = _sweep()
    base = {"shift": 8.0, "cfg": 5.0, "steps": 20, "sampler": "uni_pc", "seconds": 5.0,
            "pstyle": "off", "neg": "keep", "rife": "off"}
    cells = [base, {**base, "neg": "trim"}]
    assert sweep.short_labels(cells) == ["neg=keep", "neg=trim"]
    two = [base, {**base, "neg": "trim", "cfg": 3.5}]
    assert sweep.short_labels(two) == ["cfg=5 neg=keep", "cfg=3.5 neg=trim"]
    # A single cell has nothing to contrast with, so it keeps its full slug.
    assert sweep.short_labels([base]) == [sweep.slug(base)]
    assert sweep.short_labels([]) == []


def test_sweep_contact_sheet_actually_renders_with_its_caption():
    """The captioned filter graph has to survive FFmpeg's own parser, not just look right.

    The first real sweep built its graph with a double-escaped Windows font path. FFmpeg
    read the doubled backslash as an escaped backslash and the drive colon then ended the
    option ("No option name near '/Windows/Fonts/arial.ttf:text=...'"), so the whole
    contact sheet was lost. Checking tile geometry alone never touched that.
    """
    import shutil as _shutil
    import subprocess
    if not _shutil.which("ffmpeg"):
        print("    (no ffmpeg on PATH; the contact sheet was not rendered)")
        return
    sweep = _sweep()
    assert sweep.escape_drawtext("C:/Windows/Fonts/arial.ttf") == r"C\:/Windows/Fonts/arial.ttf"
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        clips = []
        for i, name in enumerate(("neg=keep", "neg=trim", "neg=off")):
            src = tmp / f"{i}.mp4"
            subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi",
                            "-i", "testsrc2=s=160x288:r=24:d=1", "-pix_fmt", "yuv420p",
                            str(src)], check=True, capture_output=True)
            clips.append((name, src))
        dest = sweep.contact_sheet(clips, tmp / "contact.mp4", tile_h=160)
        assert dest is not None and dest.exists(), "the contact sheet did not render"
        # Three clips tile as a 2x2 grid with one black cell, so the sheet is 2 tiles wide.
        probe = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0",
                                "-show_entries", "stream=width,height", "-of",
                                "csv=p=0:s=x", str(dest)], capture_output=True, text=True)
        w, h = (int(v) for v in probe.stdout.strip().split("x")[:2])
        tw, th = sweep.tile_size(clips[0][1], 160)
        assert (w, h) == (tw * 2, th * 2), f"sheet is {w}x{h}, wanted {tw * 2}x{th * 2}"
        assert dest.with_suffix(".png").exists(), "no still was written beside the sheet"


def test_motion_stats_separates_a_static_clip_from_a_moving_one():
    """The metric's whole job: tell 'nothing happened' apart from 'something moved'."""
    import shutil as _shutil
    import subprocess
    if not _shutil.which("ffmpeg"):
        print("    (no ffmpeg on PATH; motion_stats not exercised)")
        return
    sweep = _sweep()
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        still, moving = tmp / "still.mp4", tmp / "moving.mp4"
        for src, dest in (("color=c=navy:s=160x160:r=24:d=1", still),
                          ("testsrc2=s=160x160:r=24:d=1", moving)):
            subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", src,
                            "-pix_fmt", "yuv420p", str(dest)], check=True,
                           capture_output=True)
        flat, busy = sweep.motion_stats(still), sweep.motion_stats(moving)
        assert flat["frames_measured"] > 10 and busy["frames_measured"] > 10
        assert flat["motion_mean"] < 0.1, (
            f"a single-colour clip measured as moving: {flat['motion_mean']}")
        assert busy["motion_mean"] > flat["motion_mean"] * 10, (
            f"a moving clip did not out-measure a still one: {busy} vs {flat}")
        assert sweep.rank([{"motion_jerk": 2.0}, {"motion_jerk": 0.5},
                           {"motion_jerk": None}])[0]["motion_jerk"] == 0.5


def test_a_relative_workspace_root_still_finds_its_own_files():
    """The app's first real render died here, on a file that was sitting right there.

    `generation_queue` builds `Path("app/projects")/<id>` -- relative. The edit's final
    pass runs with `cwd` set to the workspace so the subtitles filter can name
    `captions.ass` without escaping an absolute path into a filtergraph. Every other path
    in that command is then resolved against the workspace too, so a relative root became
    `app/projects/<id>/app/projects/<id>/narration.wav` and ffmpeg reported it missing.

    The CLI never saw it: `render_story` builds from ROOT, so its paths are absolute. Nor
    could the existing end-to-end edit test, whose fixture is a `TemporaryDirectory` --
    absolute by construction. The fixture differed from production in the one detail that
    mattered, which is why this is pinned on the Workspace itself rather than on the edit.
    """
    ws = ST.Workspace(Path("app/projects/pinned-relative"))
    assert ws.root.is_absolute(), f"a relative root survived: {ws.root}"
    for path in (ws.root / "narration.wav", ws.audio(1), ws.clip(2), ws.keyframe(3),
                 ws.smooth(4), ws.sheet("ann"), ws.stitch(("ann", "boat"))):
        assert path.is_absolute(), f"{path} is relative; cwd changes will break it"
    # The names and layout are unchanged by resolving -- only the leading part.
    assert ws.clip(2).name == "02.mp4" and ws.clip(2).parent.name == "clips"
    assert ws.root.name == "pinned-relative"
    assert ST.Workspace(Path("app/projects/x")).root != ST.Workspace(Path("app/y")).root


def test_gemma_returns_exactly_the_number_of_scenes_asked_for():
    """num_scenes reaches the model as a sentence, so it is a request, not a constraint.

    Nothing downstream clamped it and a scene row is written per prompt returned, so the
    app asked for 3 scenes and rendered 6 -- double the time and double the film, with
    the interface still showing the 3 that were requested. Gemma did this on the app's
    first verification render; it is not a hypothetical.
    """
    from app.backend.pipeline import gemma_client as G
    narration = "One sentence here. A second one follows. And a third to close."

    too_many = [f"prompt {i}" for i in range(6)]
    got = G.fit_to_scenes(too_many, narration, 3)
    assert len(got) == 3 and got == too_many[:3], got

    exact = [f"prompt {i}" for i in range(3)]
    assert G.fit_to_scenes(exact, narration, 3) == exact

    too_few = ["only one"]
    topped = G.fit_to_scenes(too_few, narration, 3)
    assert len(topped) == 3, topped
    assert topped[0] == "only one", "a model's own prompts must be kept, not replaced"
    assert all(isinstance(p, str) and p for p in topped), topped

    assert G.fit_to_scenes([], narration, 2) == G.narration_prompts(narration, 2)[:2]

    # And the helper is actually wired in, with no Ollama: a client whose `call` hands
    # back six prompts must still produce three. Testing the helper alone would pass
    # happily with the call site reverted to `return prompts`.
    client = G.GemmaClient() if hasattr(G, "GemmaClient") else G.Gemma()
    client.call = lambda prompt, system=None: json.dumps([f"scene {i}" for i in range(6)])
    out = client.generate_video_prompts(narration, 3)
    assert len(out) == 3, f"the model's six prompts were not clamped to three: {out}"
    assert out == [f"scene {i}" for i in range(3)], out


def test_a_scene_that_names_an_uncast_character_is_warned_about():
    """Scene 5 drew a sailing ship because it talked about the ark without casting it.

    The render was never wrong in the sense of failing: the cast said one character, so
    one reference went to the model, and the rest of the sentence was invented. Nothing
    anywhere said that the scene's own words had asked for more than its cast supplied.
    """
    story = _story(scenes=[
        # Explicit cast, and the text writes a placeholder it leaves out. fill() will
        # paste BOAT THE VESSEL into the prompt with no reference image behind it.
        {"narration": "one", "prompt": "{ann} beside {boat}", "motion": "she waves",
         "cast": ["ann"]},
        # The key as a plain word rather than a placeholder: a guess, reported quietly.
        {"narration": "two", "prompt": "the boat at anchor", "motion": "{ann} climbs aboard",
         "cast": ["ann"]},
        # Correct: cast matches what the text names. Must stay silent.
        {"narration": "three", "prompt": "{ann} beside {boat}", "motion": "the sail lifts",
         "cast": ["ann", "boat"]},
        # The case this CANNOT catch, pinned so nobody believes otherwise: the character
        # is described without being named, which is exactly what sample scene 5 does.
        {"narration": "four", "prompt": "an enormous half-built wooden vessel on dry land",
         "motion": "{ann} carries a plank", "cast": ["ann"]},
    ])
    spec = RS.story_to_spec(story)

    named, implied = RS.uncast_mentions(spec.scenes[0], spec.characters)
    assert named == ("boat",) and implied == (), (named, implied)
    named, implied = RS.uncast_mentions(spec.scenes[1], spec.characters)
    assert named == () and implied == ("boat",), (named, implied)
    assert RS.uncast_mentions(spec.scenes[2], spec.characters) == ((), ())
    assert RS.uncast_mentions(spec.scenes[3], spec.characters) == ((), ()), (
        "a described-but-unnamed character is not detectable by scanning; if this ever "
        "starts passing, GAP-16 can be closed rather than narrowed")

    warnings = RS.cast_warnings(spec)
    assert len(warnings) == 2, warnings
    assert "scene 01" in warnings[0] and "{boat}" in warnings[0], warnings[0]
    assert "will invent one" in warnings[0], warnings[0]
    assert "scene 02" in warnings[1] and "'boat'" in warnings[1], warnings[1]
    assert not any("scene 03" in w or "scene 04" in w for w in warnings), warnings

    # A scene with no explicit cast takes its cast from its placeholders, so it cannot
    # trip the loud branch however it is written. Only a hand-written cast can.
    loose = RS.story_to_spec(_story(scenes=[
        {"narration": "one", "prompt": "{ann} beside {boat}", "motion": "she waves"}]))
    assert RS.cast_warnings(loose) == [], RS.cast_warnings(loose)

    # And the warning actually reaches a surface: both of them log through Hooks.
    said: list[str] = []
    ws = _ws()
    with _no_gpu():
        ST.ensure_keyframes(spec, ws, ST.Hooks(log=said.append),
                            sheets=ST.ensure_sheets(spec, ws))
    assert any("WARNING" in line and "scene 01" in line for line in said), said


def test_sweep_seeds_are_replicates_and_a_cell_is_a_distribution():
    """A seed is averaged over, never chosen between, and the table must say so.

    The seed moved a clip six-fold on one scene at identical settings -- further than any
    prompt variant measured here -- so a cell rendered at one seed is a point estimate
    with no error bar, and two such points are a comparison of dice. The aggregation keeps
    one row per cell on purpose: as a grid axis, seeds would be ranked individually and
    invite reading a setting's luckiest roll as that setting's quality.
    """
    sweep = _sweep()

    assert sweep.seeds_for(1013, 1) == [1013], "one seed must be the scene's own"
    assert sweep.seeds_for(1013, 3) == [1013, 2013, 3013], sweep.seeds_for(1013, 3)
    assert len(set(sweep.seeds_for(7, 5))) == 5, "derived seeds collide"
    try:
        sweep.seeds_for(11, 0)
        raise AssertionError("--seeds 0 was accepted")
    except SystemExit:
        pass

    cell = {"shift": 8.0, "cfg": 5.0, "steps": 20, "sampler": "uni_pc", "seconds": 5.0,
            "pstyle": "off", "neg": "keep", "rife": "off"}
    # The real scene-13 numbers, which is where the single-seed reading went wrong.
    runs = [{"seed": 1013, "clip": "a.mp4", "wall_s": 371.0, "motion_mean": 3.0918,
             "motion_jerk": 5.8174, "bright_sd": 12.6965, "bright_range": 44.267},
            {"seed": 2013, "clip": "b.mp4", "wall_s": 472.0, "motion_mean": 1.8762,
             "motion_jerk": 0.9372, "bright_sd": 2.3707, "bright_range": 8.332},
            {"seed": 3013, "clip": "c.mp4", "wall_s": 410.0, "motion_mean": 3.8866,
             "motion_jerk": 4.6341, "bright_sd": 9.0264, "bright_range": 28.226}]
    row = sweep.aggregate(cell, runs)

    assert row["n"] == 3 and row["seeds"] == [1013, 2013, 3013], row
    assert abs(row["motion_jerk"] - 3.7962) < 1e-3, row["motion_jerk"]
    assert abs(row["motion_jerk_sd"] - 2.5457) < 1e-3, row["motion_jerk_sd"]
    # The spread is most of the gap this cell was once compared across. That is the
    # whole point of printing it, so it must be carried, not dropped.
    assert row["motion_jerk_sd"] > 2.0, row
    assert row["wall_s"] == 1253.0, row["wall_s"]
    assert row["slug"] == sweep.slug(cell), "an aggregated row is named for the cell"

    # The sheet shows the typical run, not the calmest -- otherwise every setting is
    # represented by its luckiest seed and the bias comes straight back.
    assert row["clip"] == "c.mp4", f"expected the run nearest the mean, got {row['clip']}"
    assert row["seed"] == 3013, row["seed"]

    one = sweep.aggregate(cell, [runs[0]])
    assert one["n"] == 1 and one["motion_jerk_sd"] == 0.0, one
    assert sweep._pm(3.7962, 2.5457, 3) == "3.7962 ±2.5457"
    assert sweep._pm(3.7962, 0.0, 1) == "3.7962", "n=1 must not print a fake spread"
    assert sweep._pm(None, None, 3) == "-"


def test_motion_stats_tells_an_exposure_pulse_from_a_morph():
    """A brightness flash raises motion_jerk as hard as a morph; bright_sd is the tell.

    This is the hole that let the v2.1 verification render be misread: scene 13 took the
    worst jerk in the film from a clip whose subject never deformed and whose middle
    frames carried a whole-image flash. The two clips here are the extreme cases -- one
    changes only its exposure and nothing else, the other moves at a steady exposure --
    and the metric has to tell them apart, because the jerk alone cannot.
    """
    import shutil as _shutil
    import subprocess
    if not _shutil.which("ffmpeg"):
        print("    (no ffmpeg on PATH; the exposure discriminator is not exercised)")
        return
    sweep = _sweep()
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        pulse, moving = tmp / "pulse.mp4", tmp / "moving.mp4"
        # A solid colour fading in and out: every pixel changes together, no geometry at
        # all. Whatever jerk this scores is purely exposure, by construction.
        builds = (
            ("color=c=gray:s=160x160:r=24:d=2,"
             "fade=t=in:st=0:d=1,fade=t=out:st=1:d=1", pulse),
            ("testsrc2=s=160x160:r=24:d=2", moving),
        )
        for src, dest in builds:
            subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", src,
                            "-pix_fmt", "yuv420p", str(dest)], check=True,
                           capture_output=True)
        flash, busy = sweep.motion_stats(pulse), sweep.motion_stats(moving)

        for name, got in (("pulse", flash), ("moving", busy)):
            for key in ("motion_mean", "motion_jerk", "bright_sd", "bright_range"):
                assert got.get(key) is not None, f"{name} is missing {key}: {got}"

        assert flash["bright_sd"] > sweep.BRIGHT_MOVED, (
            f"a clip that only changes brightness measured a steady exposure: {flash}")
        assert busy["bright_sd"] < flash["bright_sd"], (
            f"moving geometry moved the exposure more than a fade did: {busy} vs {flash}")
        assert sweep.reading(flash).startswith("exposure"), (
            f"a pure brightness fade did not read as exposure: {sweep.reading(flash)} "
            f"from {flash}")
        assert not sweep.reading(busy).startswith("exposure"), (
            f"steady-exposure motion read as exposure: {sweep.reading(busy)} from {busy}")

        # And the rule itself, on the numbers the real render produced: scene 13's two
        # sweep cells, which differ only in whether the style suffix was appended.
        poff = {"motion_jerk": 5.8174, "bright_sd": 12.697}
        pon = {"motion_jerk": 1.3738, "bright_sd": 1.039}
        assert sweep.reading(poff) == "exposure", sweep.reading(poff)
        assert sweep.reading(pon) == "calm", sweep.reading(pon)
        assert sweep.reading({"motion_jerk": 4.0, "bright_sd": 0.5}) == "morph suspect"
        assert sweep.reading({"motion_jerk": None, "bright_sd": 1.0}) == "-"


def _one_scene_story(**scene_overrides):
    """The smallest story story_to_spec accepts, with its single scene to vary.

    Distinct from ``_story`` above, which builds a two-scene cast story; the overrides
    here land on the scene, not on the story.
    """
    scene = {"narration": "A line.", "prompt": "a shot"}
    scene.update(scene_overrides)
    return {"title": "t", "style": "s", "scenes": [scene]}


def test_the_specs_voice_list_matches_the_one_the_app_offers():
    """render_spec copies the voice list so a typo fails at load. Pin the copy.

    This used to be pinned against ``kokoro_tts.VOICES``, which was removed as dead code
    once this test was its only reader. The list the app actually offers is the stronger
    anchor anyway: if the two disagree, the voice picker shows a voice stories refuse, or
    hides one they accept.
    """
    from app.backend.services.model_registry import scan_kokoro_voices
    offered = tuple(v.id.split(":", 1)[1] for v in scan_kokoro_voices())
    assert offered == RS.VOICES, (offered, RS.VOICES)


def test_a_scene_holds_either_words_or_a_bounded_silence():
    # Speaking scene: no silence, and that is not the same as a zero-length beat.
    assert RS.story_to_spec(_one_scene_story()).scenes[0].silence == 0.0

    # A wordless scene must say how long it holds for.
    try:
        RS.story_to_spec(_one_scene_story(narration=""))
        raise AssertionError("a scene with neither narration nor silence was accepted")
    except RS.SpecError as e:
        assert "silence" in str(e)

    # Inside the bounds it is kept exactly, not rounded or clamped.
    assert RS.story_to_spec(_one_scene_story(narration="", silence=2.6)).scenes[0].silence == 2.6
    for edge in (RS.MIN_SILENCE_S, RS.MAX_SILENCE_S):
        assert RS.story_to_spec(_one_scene_story(narration="", silence=edge)).scenes[0].silence == edge

    # Outside them it is refused rather than quietly shortened, so a story asking for
    # thirty seconds of silence hears about it before anything renders.
    for bad in (0.0, 0.19, 5.01, 30, "soon", None):
        try:
            RS.story_to_spec(_one_scene_story(narration="", silence=bad))
            raise AssertionError(f"silence {bad!r} was accepted")
        except RS.SpecError:
            pass


def test_a_two_hander_resolves_a_voice_per_scene():
    story = {"title": "t", "style": "s", "voice": "af_heart", "voice_speed": 1.0,
             "scenes": [{"narration": "Hello.", "prompt": "a"},
                        {"narration": "Hello yourself.", "prompt": "b",
                         "voice": "bm_george", "voice_speed": 0.95},
                        {"narration": "", "silence": 2.0, "prompt": "c"}]}
    spec = RS.story_to_spec(story)
    # Scene 1 says nothing about a voice, so it inherits the story's.
    assert RS.scene_voice(spec.scenes[0], spec) == ("af_heart", 1.0)
    # Scene 2 names its own, speed included.
    assert RS.scene_voice(spec.scenes[1], spec) == ("bm_george", 0.95)
    # A scene may override only the speed and keep the story's speaker.
    only_speed = RS.story_to_spec(_one_scene_story(voice_speed=1.2))
    assert RS.scene_voice(only_speed.scenes[0], only_speed)[0] == only_speed.voice
    assert RS.scene_voice(only_speed.scenes[0], only_speed)[1] == 1.2

    # A voice Kokoro does not have is refused at load, on either level.
    for story_kwargs in ({"voice": "af_nobody"}, {"voice_speed": 4.0}):
        bad = dict(_one_scene_story(), **story_kwargs)
        try:
            RS.story_to_spec(bad)
            raise AssertionError(f"story {story_kwargs!r} was accepted")
        except RS.SpecError:
            pass
    for scene_kwargs in ({"voice": "af_nobody"}, {"voice_speed": 0.1},
                         {"voice_speed": "quick"}):
        try:
            RS.story_to_spec(_one_scene_story(**scene_kwargs))
            raise AssertionError(f"scene {scene_kwargs!r} was accepted")
        except RS.SpecError:
            pass


def test_a_silent_beat_writes_a_slot_of_the_length_it_claims():
    """The duration returned must match the file, or the timeline drifts under it."""
    sys.path.insert(0, str(ROOT / "scripts"))
    import render_story as R
    import soundfile as sf
    with tempfile.TemporaryDirectory() as d:
        wav = Path(d) / "beat.wav"
        # 2.6 s is a whole number of samples, so it would pass even if the function
        # returned its argument. 2.6111 s is not: 62666 samples is 2.611083... s, so this
        # only passes if the duration really comes from the file that was written.
        asked = 2.6111
        reported = R._silence_wav(wav, asked)
        data, sr = sf.read(str(wav))
        assert sr == 24000, sr
        assert len(data) / sr == reported, (len(data), sr, reported)
        assert reported != asked, "the slot should be measured in samples, not in seconds"
        assert abs(reported - asked) < 1 / sr, (reported, asked)
        assert not data.any(), "a silent beat must actually be silent"


@contextmanager
def _no_voice_models():
    """Swap Kokoro and faster-whisper for stubs that record what they were asked to do."""
    from app.backend.pipeline import kokoro_tts as KT
    from app.backend.pipeline import whisper_client as WH
    real = (KT.KokoroTTSClient, WH.is_available, WH.word_timestamps, WH._device)
    spoken: list[tuple[str, str, float]] = []
    timed: list[str] = []

    class _FakeTTS:
        device = "cpu"

        def __init__(self, voice="af_sarah", speed=1.0, lang="a"):
            self.voice, self.speed = voice, speed

        def generate(self, text, output_path):
            import numpy as np
            import soundfile as sf
            Path(output_path).parent.mkdir(parents=True, exist_ok=True)
            sf.write(output_path, np.zeros(24000, dtype="float32"), 24000)
            spoken.append((text, self.voice, self.speed))
            return output_path, 1.0

    def _timestamps(path, model):
        timed.append(Path(path).name)
        return [{"word": "x", "start": 0.0, "end": 0.3}]

    KT.KokoroTTSClient = _FakeTTS
    WH.is_available = lambda: True
    WH.word_timestamps = _timestamps
    WH._device = lambda: ("cpu", "int8")
    try:
        yield spoken, timed
    finally:
        KT.KokoroTTSClient, WH.is_available, WH.word_timestamps, WH._device = real


def test_a_silent_beat_is_never_sent_to_whisper_or_to_kokoro():
    """A flat waveform has no words, and whisper invents some if asked.

    This is the one part of a silent beat no other test reaches: the stage must skip both
    models for it and still write a slot, so the words file lines up with the scenes.
    """
    sys.path.insert(0, str(ROOT / "scripts"))
    import render_story as R
    story = {"title": "t", "style": "s", "voice": "af_heart",
             "scenes": [{"narration": "Say no more.", "prompt": "a"},
                        {"narration": "", "silence": 2.4, "prompt": "b"},
                        {"narration": "Notes of wet pavement.", "prompt": "c",
                         "voice": "bm_george"}]}
    spec = RS.story_to_spec(story)
    with tempfile.TemporaryDirectory() as d:
        ws = ST.Workspace(Path(d))
        with _no_voice_models() as (spoken, timed):
            R.stage_voice(spec, ws)

        # Kokoro was given the two spoken lines only, each in its own voice.
        assert [t for t, _, _ in spoken] == ["Say no more.", "Notes of wet pavement."], spoken
        assert [v for _, v, _ in spoken] == ["af_heart", "bm_george"], spoken
        # Whisper was given those two files and not the silent one.
        assert timed == ["01.wav", "03.wav"], timed
        # The words file still has a row per scene, the beat's being empty, so captions
        # and durations cannot slip out of step with the scene list.
        heard = json.loads((ws.root / "audio" / "words.json").read_text(encoding="utf-8"))
        assert len(heard) == 3 and heard[1] == [] and heard[0] and heard[2], heard
        # And the beat still owns a slot of its own length.
        durs = json.loads((ws.root / "audio" / "durations.json").read_text(encoding="utf-8"))
        assert len(durs) == 3 and durs[1] == 2.4, durs


def test_clip_size_is_validated_at_load_not_hours_in():
    """Wan needs both sides on a 32 grid, and a bad size must fail before any render."""
    assert RS.story_to_spec(_one_scene_story()).clip_size is None
    good = dict(_one_scene_story(), clip_size=[704, 1280])
    assert RS.story_to_spec(good).clip_size == (704, 1280)

    for bad in ([700, 1280], [704], "704x1280", [704, 1280, 1], [0, 32], [32, 0],
                [-32, 32], [704.0, 1280.0], [True, 32], {"w": 704}, []):
        try:
            RS.story_to_spec(dict(_one_scene_story(), clip_size=bad))
            raise AssertionError(f"clip_size {bad!r} was accepted")
        except RS.SpecError:
            pass


def test_clip_size_overrides_only_the_clip_stage():
    """It is the clip stage that was discarding detail; the keyframe already had it."""
    plain = RS.story_to_spec(_one_scene_story())
    big = RS.story_to_spec(dict(_one_scene_story(), clip_size=[704, 1280]))
    assert RS.clip_render_size(plain) == RS.video_size(plain.aspect_ratio)
    assert RS.clip_render_size(big) == (704, 1280)
    # The keyframe size is still derived from the aspect ratio, as before: a story asking
    # for a bigger clip is not asking for a differently framed keyframe.
    from app.backend.pipeline import image_client
    assert (image_client.keyframe_size(*RS.video_size(big.aspect_ratio))
            == image_client.keyframe_size(*RS.video_size(plain.aspect_ratio)))


def test_the_clip_stage_renders_at_the_size_the_story_asked_for():
    """The one that matters: the override must reach Wan, not just the spec."""
    story = dict(_one_scene_story(), clip_size=[704, 1280])
    spec = RS.story_to_spec(story)
    default = RS.video_size(spec.aspect_ratio)
    with _no_gpu():
        with _no_wan() as calls:
            ST.ensure_clips(spec, _ws(), durations=[3.0])
        assert calls, "the stub was never called"
        assert (calls[0]["width"], calls[0]["height"]) == (704, 1280), calls[0]
        assert (calls[0]["width"], calls[0]["height"]) != default

        # And without it, the aspect ratio's default still reaches Wan.
        with _no_wan() as calls:
            ST.ensure_clips(RS.story_to_spec(_one_scene_story()), _ws(), durations=[3.0])
        assert (calls[0]["width"], calls[0]["height"]) == default, calls[0]


# ------------------------------------------- what "Generate again" redoes, and what not


def _clips_rendered(spec, ws, **kw):
    with _no_gpu(), _no_wan() as clips:
        ST.ensure_clips(spec, ws, durations=[3.0] * len(spec.scenes), **kw)
        return [c["prompt"] for c in clips]


def _prompted(*prompts):
    return RS.RenderSpec("t", "", "9:16", {}, tuple(
        RS.SceneSpec(index=i, narration="n", composition=p, motion=p, clip_seed=i)
        for i, p in enumerate(prompts, 1)))


def test_a_changed_scene_is_rendered_again_and_an_unchanged_one_is_not():
    """A clip used to be kept whenever its file existed, so an edited script came out as
    new narration over the previous script's pictures."""
    ws = _ws()
    assert len(_clips_rendered(_prompted("a red car", "a hill"), ws)) == 2
    assert _clips_rendered(_prompted("a red car", "a hill"), ws) == []
    again = _clips_rendered(_prompted("a blue boat", "a hill"), ws)
    assert len(again) == 1 and "blue boat" in again[0], again


def test_a_new_keyframe_makes_its_clip_stale():
    ws = _ws()
    spec = _prompted("a red car")
    ws.keyframe(1).write_bytes(b"one")
    assert len(_clips_rendered(spec, ws)) == 1
    ws.keyframe(1).write_bytes(b"one")  # redrawn identically: only its mtime moved
    assert _clips_rendered(spec, ws) == []
    ws.keyframe(1).write_bytes(b"two")
    assert len(_clips_rendered(spec, ws)) == 1


def test_a_locked_scene_is_never_rendered_again():
    ws = _ws()
    _clips_rendered(_prompted("a red car", "a hill"), ws)
    again = _clips_rendered(_prompted("a blue boat", "a sea"), ws, keep={1})
    assert len(again) == 1 and "sea" in again[0], again


def test_a_clip_with_no_record_is_kept_for_the_cli_and_redone_for_the_app():
    """Clips rendered before the record existed, or swapped in by hand from a sweep."""
    ws = _ws()
    ws.clip(1).write_bytes(b"x")
    assert _clips_rendered(_prompted("a red car"), ws) == []
    assert len(_clips_rendered(_prompted("a red car"), ws, trust_unrecorded=False)) == 1


def test_asking_for_upscaling_smooths_the_clip_again():
    from dataclasses import replace
    from app.backend.pipeline import smooth_client as SC
    made = []

    class _Fake:
        def __init__(self, *a): pass

        def smooth(self, src, dest, src_fps=24.0, upscale=True):
            made.append(upscale)
            Path(dest).write_bytes(b"x")

    real, SC.SmoothClient = SC.SmoothClient, _Fake
    try:
        with _no_gpu():
            ws, spec = _ws(), _prompted("a red car")
            ws.clip(1).write_bytes(b"x")
            ST.ensure_smooth(spec, ws)
            ST.ensure_smooth(spec, ws)
            ST.ensure_smooth(replace(spec, upscale=True), ws)
    finally:
        SC.SmoothClient = real
    assert made == [False, True], made


def test_long_form_splitting_loses_no_words():
    """It dropped a last sentence with no full stop, and everything before a decimal."""
    from app.backend.services.long_form_chunker import split_into_chunks
    for script in ("It costs 3.14 dollars. Then we left.",
                   "First sentence. And then a trailing thought with no full stop",
                   "No punctuation at all",
                   "One. " * 400 + "The end"):
        for chunk_words in (3, 180):
            got = " ".join(split_into_chunks(script, chunk_words=chunk_words))
            assert got.split() == script.split(), (script[:40], got[:80])


def test_a_skill_template_is_filled_in_when_there_is_no_llm():
    from app.backend.pipeline.gemma_client import narration_prompts
    for skill in sorted((ROOT / "app" / "skills").glob("*.json")):
        style = json.loads(skill.read_text(encoding="utf-8"))["prompt_template"]
        first, second = narration_prompts("A fox runs. It rests.", 2, style)
        assert first.startswith("A fox runs, "), first
        assert second.startswith("It rests, "), second
        assert "{" not in first + second, f"{skill.stem}: a placeholder reached the model"
    assert narration_prompts("A fox runs.", 1, "ink drawing") == ["A fox runs, ink drawing"]


def test_a_remote_render_is_not_limited_by_this_machines_memory():
    from types import SimpleNamespace
    from app.backend.services import vram_manager as V
    from app.backend.pipeline import image_client as IC
    assert V.engine_budget_mb(SimpleNamespace(kind="remote")) is None
    real = V.vram_mb
    try:
        V.vram_mb = lambda: None             # no nvidia-smi: unknown, not zero
        assert V.engine_budget_mb(SimpleNamespace(kind="local")) is None
        V.vram_mb = lambda: (8188, 900)      # the last render's models are still loaded
        assert IC.fits("schnell", V.engine_budget_mb(SimpleNamespace(kind="local")))
    finally:
        V.vram_mb = real


def test_one_slow_reply_does_not_kill_a_render():
    import requests
    from app.backend.pipeline import comfy_client as C

    class _Http:
        def __init__(self, failures): self.left = failures

        def get(self, url, timeout):
            self.left -= 1
            if self.left >= 0:
                raise requests.ConnectionError("busy")
            return type("R", (), {"json": lambda s: {"p": {
                "status": {"completed": True}, "outputs": {"ok": 1}}}})()

    assert C.ComfyClient(session=_Http(3)).wait("p", poll_s=0) == {"ok": 1}
    try:
        C.ComfyClient(session=_Http(10 ** 6)).wait("p", poll_s=0)
        raise AssertionError("a dead ComfyUI was waited on for the full hour")
    except requests.ConnectionError:
        pass


if __name__ == "__main__":
    tests = [(n, f) for n, f in sorted(globals().items()) if n.startswith("test_") and callable(f)]
    failed = []
    for name, fn in tests:
        try:
            fn()
            print(f"  PASS  {name}")
        except Exception as e:  # noqa: BLE001
            failed.append(name)
            print(f"  FAIL  {name}: {type(e).__name__}: {e}")
    print(f"\n{len(tests) - len(failed)} passed, {len(failed)} failed")
    raise SystemExit(1 if failed else 0)
