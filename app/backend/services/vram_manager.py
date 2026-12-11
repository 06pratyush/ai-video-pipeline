"""GPU memory: how much there is, and getting the LLM out of it before a render."""
import subprocess

import requests

from app.backend.services.ollama_manager import OLLAMA_URL


def vram_mb() -> tuple[int, int] | None:
    """(total, free) in MB on the first NVIDIA GPU, or None where that cannot be known."""
    try:
        result = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.total,memory.free",
             "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=5,
        )
        total, free = result.stdout.splitlines()[0].split(",")
        return int(total), int(free)
    except (OSError, subprocess.SubprocessError, ValueError, IndexError):
        return None


def engine_budget_mb(backend) -> int | None:
    """Memory a keyframe engine may plan on, or None for "do not check".

    The whole card, not what is free right now: every stage empties it before loading its
    own model, so at this moment the last render's models are still counted as used and a
    second render would be refused its keyframes. On a rented GPU this machine's memory
    says nothing at all.
    """
    known = vram_mb() if backend.kind == "local" else None
    return known[0] if known else None


def unload_ollama_model(model: str) -> bool:
    """Ask Ollama to drop a model from VRAM now (keep_alive=0). True if it agreed."""
    try:
        resp = requests.post(
            f"{OLLAMA_URL}/api/generate",
            json={"model": model, "prompt": "", "keep_alive": 0},
            timeout=10,
        )
        return resp.status_code == 200
    except requests.RequestException:
        return False
