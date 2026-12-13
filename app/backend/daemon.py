"""
Service orchestrator — called on app startup to bring up all dependencies
and tear them down cleanly on shutdown.
"""
import asyncio
import threading

from app.backend.services import ollama_manager, comfyui_manager, model_registry
from app.backend.services import generation_queue


_stopping = threading.Event()


def _bring_up():
    """Start Ollama and then the queue. Off the event loop: Ollama can take 20 s to answer,
    and the window should not wait for it. The queue does, because without the LLM a
    recovered job would fall back to its raw script."""
    print("[DAEMON] Starting Ollama...")
    print(f"[DAEMON] Ollama: {'running' if ollama_manager.start() else 'not found / failed'}")
    model_registry.refresh()
    print(f"[DAEMON] Registry built: {len(model_registry.get_all())} entries")
    if not _stopping.is_set():
        generation_queue.start_worker()
        print("[DAEMON] Generation queue worker started")


async def startup():
    # ComfyUI is not started here: the first render does it.
    # Re-queue anything stranded in 'running' by an unclean shutdown, before the
    # worker starts — otherwise those jobs are never picked up again.
    recovered = generation_queue.recover_orphaned_items()
    if recovered:
        print(f"[DAEMON] Recovered {recovered} interrupted job(s) back into the queue")

    _stopping.clear()
    generation_queue.set_event_loop(asyncio.get_running_loop())
    threading.Thread(target=_bring_up, daemon=True).start()


async def shutdown():
    print("[DAEMON] Shutting down services...")
    _stopping.set()
    generation_queue.stop_worker()
    comfyui_manager.stop()
    ollama_manager.stop()
    print("[DAEMON] Shutdown complete")
