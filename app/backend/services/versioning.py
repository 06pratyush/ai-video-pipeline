"""Snapshots of a project: what one holds, and archiving the finished film beside it."""
import json
import shutil
import uuid
from pathlib import Path

from sqlalchemy.orm import Session

from app.backend.models.project import Project
from app.backend.models.project_version import ProjectVersion, next_version_num
from app.backend.models.scene import Scene
from app.backend.services.paths import project_dir

PROJECT_FIELDS = ("name", "topic", "script", "narration", "skill_id", "voice", "num_scenes",
                  "audio_duration", "characters")
SCENE_FIELDS = ("index", "prompt", "motion_prompt", "cast", "seed", "status")


def snapshot(db: Session, project: Project, label: str | None, *,
             render_opts: dict | None = None, archive: bool = True) -> ProjectVersion:
    """Add a version holding the project as it is now. The caller commits.

    ``archive`` copies the finished film in too. Never point a version at the live film:
    deleting a version deletes its file.
    """
    scenes = db.query(Scene).filter_by(project_id=project.id).order_by(Scene.index).all()
    data = {f: getattr(project, f) for f in PROJECT_FIELDS}
    data["scenes"] = [{f: getattr(s, f) for f in SCENE_FIELDS} for s in scenes]
    if render_opts is not None:
        data["render_opts"] = render_opts

    number = next_version_num(db, project.id)
    archived = None
    if archive and project.final_path and Path(project.final_path).exists():
        archived = project_dir(project.id) / "versions" / f"v{number}" / "final.mp4"
        archived.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(project.final_path, archived)

    version = ProjectVersion(
        id=str(uuid.uuid4()),
        project_id=project.id,
        version_num=number,
        label=label,
        snapshot=json.dumps(data),
        final_path=str(archived) if archived else None,
        duration=int(project.audio_duration) if project.audio_duration else None,
    )
    db.add(version)
    db.flush()  # reserves the number within this transaction
    return version
