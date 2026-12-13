"""Generation queue endpoints and WebSocket progress streaming."""
from fastapi import APIRouter, Depends, HTTPException, WebSocket, WebSocketDisconnect
from sqlalchemy.orm import Session
from pydantic import BaseModel
from typing import Literal, Optional
import asyncio
import json

from app.backend.db import get_db
from app.backend.models.project import Project
from app.backend.models.queue_item import QueueItem
from app.backend.services import generation_queue

router = APIRouter(prefix="/generation", tags=["generation"])

# Active WebSocket connections keyed by project_id
_ws_clients: dict[str, list[WebSocket]] = {}


async def broadcast_progress(project_id: str, stage: str, progress: float, status: str, message: str = ""):
    """Called by generation_queue worker to push progress to connected frontends."""
    clients = _ws_clients.get(project_id, [])
    payload = json.dumps({
        "project_id": project_id,
        "stage": stage,
        "progress": progress,
        "status": status,
        "message": message,
    })
    dead = []
    for ws in clients:
        try:
            await ws.send_text(payload)
        except Exception:
            dead.append(ws)
    for ws in dead:
        clients.remove(ws)


# Register broadcast hook with queue service
generation_queue.broadcast_progress = broadcast_progress


@router.websocket("/ws/{project_id}")
async def progress_ws(websocket: WebSocket, project_id: str):
    await websocket.accept()
    _ws_clients.setdefault(project_id, []).append(websocket)
    try:
        while True:
            await asyncio.sleep(30)
            await websocket.send_text(json.dumps({"ping": True}))
    except WebSocketDisconnect:
        pass
    except Exception as e:  # noqa: BLE001 - any transport fault still has to deregister
        print(f"[WS] Progress socket for {project_id} closed unexpectedly: {e}")
    finally:
        # Deregister in `finally`: cleaning up only on WebSocketDisconnect leaked a
        # dead socket into _ws_clients on any other error, and broadcast_progress
        # then retried it on every emit, forever.
        remaining = [w for w in _ws_clients.get(project_id, []) if w is not websocket]
        if remaining:
            _ws_clients[project_id] = remaining
        else:
            _ws_clients.pop(project_id, None)


class RenderOpts(BaseModel):
    """The render options both /generation and /batch accept.

    One model, imported by both. They used to be two, and had drifted: batch defaulted
    `interpolation` to False where this one defaults it to True, and batch had no
    `consistency` at all, so a batched render could not ask for reference keyframes.
    """
    # None leaves it to the project's skill; False means off, whatever the skill says.
    subtitles: Optional[bool] = None
    music: Optional[bool] = None
    interpolation: bool = True   # v2: RIFE 48 fps on the GPU is on unless switched off
    upscaling: bool = False      # Real-ESRGAN x2 adds ~7 min per clip on an 8 GB laptop GPU
    # v2 keyframes: None = schnell when installed; "kontext" is non-commercial (FLUX.1 dev licence)
    consistency: Optional[Literal["none", "schnell", "kontext"]] = None
    # v2.1: where the GPU work runs. "remote" needs app/config/remote.json and is refused
    # outright when that is absent, rather than quietly running here (see /generation/compute).
    compute: Literal["local", "remote"] = "local"


class GenerateRequest(BaseModel):
    project_id: str
    render_opts: Optional[RenderOpts] = None


@router.post("/start")
def start_generation(req: GenerateRequest, db: Session = Depends(get_db)):
    project = db.query(Project).filter_by(id=req.project_id).first()
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    if project.status in ("queued", "running"):
        raise HTTPException(status_code=409, detail="Project is already generating")
    opts_dict = req.render_opts.model_dump() if req.render_opts else {}
    # Fail here, not forty minutes into a render: a queued job that cannot reach its
    # backend is a job that will sit in the queue and then error.
    if opts_dict.get("compute", "local") != "local":
        from app.backend.services import compute_backend
        try:
            compute_backend.resolve(opts_dict["compute"])
        except compute_backend.BackendError as e:
            raise HTTPException(status_code=400, detail=str(e))
    project.status = "queued"   # before the worker can see the job and say "running"
    db.commit()
    queue_id = generation_queue.enqueue(req.project_id, opts_dict)
    return {"queued": True, "queue_item_id": queue_id}


@router.get("/compute")
def compute_backends():
    """Which compute backends exist, and for an unavailable one, exactly why.

    The UI shows Remote as a disabled choice with this reason attached rather than hiding
    it, so "why can I not use my own GPU box" is answerable without reading the source.
    """
    from app.backend.services import compute_backend
    return compute_backend.status()


@router.post("/cancel/{queue_item_id}")
def cancel_generation(queue_item_id: str):
    generation_queue.cancel(queue_item_id)
    return {"cancelled": queue_item_id}


@router.get("/queue")
def get_queue(db: Session = Depends(get_db)):
    items = (
        db.query(QueueItem)
        .filter(QueueItem.status.in_(["queued", "running"]))
        .order_by(QueueItem.created_at)
        .all()
    )
    return [
        {
            "id": i.id,
            "project_id": i.project_id,
            "stage": i.stage,
            "status": i.status,
            "progress": i.progress,
            "eta_seconds": i.eta_seconds,
            "created_at": i.created_at.isoformat() if i.created_at else None,
        }
        for i in items
    ]


@router.get("/history")
def get_history(db: Session = Depends(get_db), limit: int = 20):
    items = (
        db.query(QueueItem)
        .filter(QueueItem.status.in_(["done", "error", "cancelled"]))
        .order_by(QueueItem.completed_at.desc())
        .limit(limit)
        .all()
    )
    return [
        {
            "id": i.id,
            "project_id": i.project_id,
            "stage": i.stage,
            "status": i.status,
            "error_message": i.error_message,
            "completed_at": i.completed_at.isoformat() if i.completed_at else None,
        }
        for i in items
    ]
