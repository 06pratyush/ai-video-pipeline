"""Wan2.2 video generation via ComfyUI (text-to-video and image-to-video).

The workflow JSON is in ComfyUI's API format with readable node ids (``positive``,
``negative``, ``latent``, ``sampler``, ``save``). Values are set on those nodes by id, so
the negative prompt is never overwritten with the scene prompt.

v2: pass ``start_image`` to animate from a keyframe. The client uploads the image and
wires a ``LoadImage`` node into ``Wan22ImageToVideoLatent.start_image``, so one workflow
file serves both modes and the character drawn in the keyframe carries into the clip.

v2.1: pass ``settings`` (a :class:`~app.backend.pipeline.render_spec.ClipSettings`) to
change flow shift, CFG, the sampler, the scheduler or the negative prompt. These lived
only in the JSON and were unreachable from code, which meant the settings most suspected
of hurting motion quality could not be measured. ``settings=None`` leaves the workflow
exactly as it is on disk, so every existing caller is unaffected.

Default workflow: ``app/workflows/wan22_ti2v_5b_gguf.json`` (Wan2.2 TI2V 5B, GGUF,
fits an 8 GB laptop GPU).
"""
from __future__ import annotations

import time
from pathlib import Path

from app.backend.pipeline.comfy_client import (
    COMFYUI_URL, VIDEO_EXT, ComfyClient, load_workflow, require_nodes, set_inputs,
)

DEFAULT_WORKFLOW = "app/workflows/wan22_ti2v_5b_gguf.json"
# Neither a camera-trajectory nor a first-and-last-frame workflow ships, and both were
# removed after being rendered rather than on suspicion. ComfyUI has WanCameraEmbedding,
# WanCameraImageToVideo and WanFirstLastFrameToVideo built in, and workflows using them
# validate against /object_info -- which only ever proved the node classes load.
#
# Camera, with Wan2.2 TI2V-5B, fails inside the node:
#   The expanded size of the tensor (60) must match the existing size (30) at
#   non-singleton dimension 4. Target sizes: [1, 16, 1, 104, 60]. Tensor: [48, 1, 52, 30]
# 104x60 is 832x480 over 8 and 52x30 is the same over 16: the trajectory is built at
# Wan2.1's VAE stride and this model's VAE compresses twice as hard.
#
# First-and-last-frame is worse, because it does not fail. It returns a clip -- 120 frames,
# exit 0 -- whose content is unrelated to either conditioning image: given a night shot of
# a man beside a wooden ark as both ends, it produced a sunlit temple gateway. Measured,
# its last frame sits 49.3 mean-luma from the requested end frame while the two inputs are
# only 24.1 apart, and its motion_jerk is 2.6x the plain image-to-video clip. That node
# wants the Wan2.1 FLF2V checkpoint and a CLIP-Vision encoder; with this model it silently
# throws the conditioning away, which would have ruined every scene that used it.
#
# A named camera move therefore reaches the model as words (render_spec.CAMERA_MOVES).

# There is deliberately no camera-trajectory workflow. ComfyUI has WanCameraEmbedding
# and WanCameraImageToVideo built in, and a workflow using them validates against
# /object_info -- but rendering one with Wan2.2 TI2V-5B fails inside the node:
#   The expanded size of the tensor (60) must match the existing size (30) at
#   non-singleton dimension 4. Target sizes: [1, 16, 1, 104, 60]. Tensor: [48, 1, 52, 30]
# 104x60 is 832x480 over 8 and 52x30 is the same over 16: those nodes build the
# trajectory at Wan2.1's VAE stride, and the 2.2 5B VAE compresses twice as hard. They
# belong to the Wan2.1 camera-control checkpoint, not this one. Named camera moves
# therefore reach the model as words (render_spec.CAMERA_MOVES), as they always have.

# Wan2.2 TI2V-5B: width/height must be multiples of 32, length = 4k + 1 frames, 24 fps.
FPS = 24


def frames_for_seconds(seconds: float) -> int:
    """Nearest valid Wan frame count (4k + 1) for a clip length in seconds."""
    k = max(1, round(seconds * FPS / 4))
    return 4 * k + 1


def _sampler_overrides(settings) -> dict:
    """The sampler inputs a ClipSettings changes. Empty when it matches the workflow."""
    if settings is None:
        return {}
    return {"cfg": float(settings.cfg), "sampler_name": str(settings.sampler),
            "scheduler": str(settings.scheduler)}


def build_workflow(template: dict, prompt: str, width: int, height: int, num_frames: int,
                   steps: int | None = None, seed: int = 0,
                   negative_prompt: str | None = None, start_image: str | None = None,
                   settings=None) -> dict:
    """Pure function: the API workflow for one clip.

    ``start_image`` is a ComfyUI input name (already uploaded).

    ``settings`` is a ClipSettings (duck-typed: anything with ``shift``, ``cfg``, ``steps``,
    ``sampler``, ``scheduler`` and ``negative``). An explicit ``steps`` wins over the
    settings' own, because the CLI's ``--steps`` flag has always been an override.
    """
    if steps is None:
        steps = int(settings.steps) if settings is not None else 20
    values = {
        "positive": {"text": prompt},
        "latent": {"width": int(width) // 32 * 32, "height": int(height) // 32 * 32,
                   "length": int(num_frames)},
        "sampler": {"seed": int(seed), "steps": int(steps), **_sampler_overrides(settings)},
    }
    # The flow-shift node is separate from the sampler, and a workflow may not have one.
    if settings is not None and "shift" in template:
        values["shift"] = {"shift": float(settings.shift)}
    negative = negative_prompt
    if negative is None and settings is not None:
        negative = settings.negative
    if negative is not None and "negative" in template:
        values["negative"] = {"text": negative}
    wf = set_inputs(template, values)
    if start_image:
        wf["start"] = {"class_type": "LoadImage", "inputs": {"image": start_image},
                       "_meta": {"title": "Keyframe"}}
        wf["latent"]["inputs"]["start_image"] = ["start", 0]
    return wf


class WanVideoClient:
    def __init__(self, workflow_path: str = DEFAULT_WORKFLOW, comfyui_url: str = COMFYUI_URL,
                 session=None):
        self.comfy = ComfyClient(comfyui_url, session)
        self.workflow_template = load_workflow(workflow_path)
        require_nodes(self.workflow_template, "positive", "latent", "sampler", "save",
                      name=workflow_path)

    def generate(
        self,
        prompt: str,
        output_dir: str,
        width: int = 480,
        height: int = 832,
        num_frames: int = 73,
        steps: int | None = 20,
        seed: int | None = None,
        negative_prompt: str | None = None,
        start_image: str | None = None,
        timeout_s: float = 3600,
        progress_callback=None,
        settings=None,
    ) -> str:
        """Render one clip and wait for it. Returns the saved MP4 path.

        ``start_image`` is a local image path; the clip starts from that frame.
        """
        seed = int(seed) if seed is not None else int(time.time() * 1000) % (2**32)
        start_name = self.comfy.upload(start_image) if start_image else None
        wf = build_workflow(self.workflow_template, prompt, width, height, num_frames, steps,
                            seed, negative_prompt, start_name, settings)
        dest = Path(output_dir) / f"wan_{seed}_{int(time.time())}.mp4"
        return str(self.comfy.run(wf, dest, VIDEO_EXT, timeout_s, progress_callback))

    def health_check(self) -> bool:
        return self.comfy.is_up()
