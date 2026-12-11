"""Manages the Ollama subprocess lifecycle."""
import subprocess
import time
import requests
import shutil

# Not "localhost": Windows tries ::1 first and waits 2 s for a refusal before 127.0.0.1.
OLLAMA_URL = "http://127.0.0.1:11434"
_process: subprocess.Popen | None = None


def _tags() -> list[dict] | None:
    """The installed models, or None when Ollama is not answering."""
    try:
        resp = requests.get(f"{OLLAMA_URL}/api/tags", timeout=(0.5, 3))
        resp.raise_for_status()
        return resp.json().get("models", [])
    except (requests.RequestException, ValueError):
        return None


def is_running() -> bool:
    return _tags() is not None


def list_models() -> list[dict]:
    return _tags() or []


def start() -> bool:
    global _process
    if is_running():
        return True

    ollama_bin = shutil.which("ollama")
    if not ollama_bin:
        return False

    _process = subprocess.Popen(
        [ollama_bin, "serve"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    for _ in range(20):
        time.sleep(1)
        if is_running():
            return True
    return False


def stop():
    global _process
    if _process and _process.poll() is None:
        _process.terminate()
        try:
            _process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            _process.kill()
    _process = None


def status() -> dict:
    models = _tags()
    return {
        "running": models is not None,
        "url": OLLAMA_URL,
        "managed": _process is not None,
        "models": models or [],
    }
