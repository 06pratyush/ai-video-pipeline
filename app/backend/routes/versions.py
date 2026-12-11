"""Project versioning — snapshots and restore."""
import json
from pathlib import Path
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from pydantic import BaseModel
from typing import Optional

from app.backend.db import get_db
from app.backend.models.project import Project
from app.backend.models.scene import Scene
from app.backend.models.project_version import ProjectVersion
from app.backend.services import versioning

router = APIRouter(prefix="/projects/{project_id}/versions", tags=["versions"])


class VersionCreate(BaseModel):
    label: Optional[str] = None


def _to_dict(v: ProjectVersion) -> dict:
    return {
        "id":          v.id,
        "project_id":  v.project_id,
        "version_num": v.version_num,
        "label":       v.label,
        "snapshot":    json.loads(v.snapshot) if v.snapshot else {},
        "final_path":  v.final_path,
        "thumbnail":   v.thumbnail,
        "duration":    v.duration,
        "created_at":  v.created_at.isoformat() if v.created_at else None,
    }


@router.get("/")
def list_versions(project_id: str, db: Session = Depends(get_db)):
    items = (
        db.query(ProjectVersion)
        .filter_by(project_id=project_id)
        .order_by(ProjectVersion.version_num.desc())
        .all()
    )
    return [_to_dict(v) for v in items]


@router.post("/")
def create_version(
    project_id: str,
    data: VersionCreate,
    db: Session = Depends(get_db),
):
    """Snapshot the current project state."""
    p = db.query(Project).filter_by(id=project_id).first()
    if not p:
        raise HTTPException(status_code=404, detail="Project not found")

    v = versioning.snapshot(db, p, data.label)
    db.commit()
    db.refresh(v)
    return _to_dict(v)


@router.get("/{version_id}")
def get_version(project_id: str, version_id: str, db: Session = Depends(get_db)):
    v = db.query(ProjectVersion).filter_by(id=version_id, project_id=project_id).first()
    if not v:
        raise HTTPException(status_code=404, detail="Version not found")
    return _to_dict(v)


@router.post("/{version_id}/restore")
def restore_version(project_id: str, version_id: str, db: Session = Depends(get_db)):
    """Apply a version's snapshot back onto the live project (does not delete current scenes)."""
    v = db.query(ProjectVersion).filter_by(id=version_id, project_id=project_id).first()
    if not v:
        raise HTTPException(status_code=404, detail="Version not found")
    p = db.query(Project).filter_by(id=project_id).first()
    if not p:
        raise HTTPException(status_code=404, detail="Project not found")

    # Snapshot the live state first. Restoring overwrites the project's script,
    # narration and every scene prompt/seed in place; without this the user's
    # current work is destroyed with no way back.
    backup = versioning.snapshot(db, p, f"Auto-backup before restoring v{v.version_num}",
                                 archive=False)

    snap = json.loads(v.snapshot)
    p.script     = snap.get("script", p.script)
    p.narration  = snap.get("narration", p.narration)
    p.skill_id   = snap.get("skill_id", p.skill_id)
    p.voice      = snap.get("voice", p.voice)
    p.num_scenes = snap.get("num_scenes", p.num_scenes)
    p.characters = snap.get("characters", p.characters)

    # Restore scene prompts and seeds (keep ids stable)
    snap_scenes = {s["index"]: s for s in snap.get("scenes", [])}
    existing_scenes = db.query(Scene).filter_by(project_id=project_id).all()
    for s in existing_scenes:
        if s.index in snap_scenes:
            old = snap_scenes[s.index]
            s.prompt = old["prompt"]
            s.seed   = old.get("seed")
            s.motion_prompt = old.get("motion_prompt", s.motion_prompt)
            s.cast   = old.get("cast", s.cast)

    db.commit()
    return {"restored": v.version_num, "backup_version": backup.version_num}


@router.delete("/{version_id}")
def delete_version(project_id: str, version_id: str, db: Session = Depends(get_db)):
    v = db.query(ProjectVersion).filter_by(id=version_id, project_id=project_id).first()
    if not v:
        raise HTTPException(status_code=404, detail="Version not found")
    # Cleanup archived video
    if v.final_path and Path(v.final_path).exists():
        try:
            Path(v.final_path).unlink()
        except OSError:
            pass
    db.delete(v)
    db.commit()
    return {"deleted": version_id}
