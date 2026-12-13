"""System health, hardware info, and service status endpoints."""
from functools import lru_cache

from fastapi import APIRouter
from app.backend.services import comfyui_manager, ollama_manager, vram_manager
from app.backend.services.hardware_monitor import detect_hardware

router = APIRouter(prefix="/system", tags=["system"])


@lru_cache
def _get_hardware() -> dict:
    """What this computer is. Asked once: it does not change while the engine runs, and
    the app polls this. Free memory does change, and /vram is where that is read."""
    hw = detect_hardware()
    return {
        "gpu_name": hw.gpu_name,
        "vram_total_gb": round(hw.vram_total_gb, 1),
        "vram_tier": hw.vram_tier,
        "cpu_cores": hw.cpu_cores,
        "ram_total_gb": hw.ram_total_gb,
        "platform": hw.platform,
    }


@router.get("/health")
def health():
    return {"status": "ok"}


@router.get("/status")
def full_status():
    return {
        "hardware": _get_hardware(),
        "services": {
            "ollama":  ollama_manager.status(),
            "comfyui": comfyui_manager.status(),
        },
    }


@router.get("/vram")
def vram_live():
    total_mb, free_mb = vram_manager.vram_mb() or (0, 0)
    used_mb = total_mb - free_mb
    return {
        "free_mb":  free_mb,
        "used_mb":  used_mb,
        "total_mb": total_mb,
        "pct_used": round(used_mb / total_mb * 100, 1) if total_mb > 0 else 0,
    }


@router.get("/cache")
def cache_stats():
    from app.backend.services.generation_cache import stats
    return stats()


@router.delete("/cache")
def clear_cache():
    from app.backend.services.generation_cache import clear
    n = clear()
    return {"cleared": n}


@router.post("/services/ollama/start")
def start_ollama():
    ok = ollama_manager.start()
    return {"started": ok, "status": ollama_manager.status()}


@router.post("/services/comfyui/start")
def start_comfyui():
    ok = comfyui_manager.start()
    return {"started": ok, "status": comfyui_manager.status()}


@router.post("/services/ollama/stop")
def stop_ollama():
    ollama_manager.stop()
    return {"stopped": True}


@router.post("/services/comfyui/stop")
def stop_comfyui():
    comfyui_manager.stop()
    return {"stopped": True}
