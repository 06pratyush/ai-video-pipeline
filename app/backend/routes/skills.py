"""Skills system endpoints."""
import json
import re
from pathlib import Path

from fastapi import APIRouter, HTTPException

from app.backend.services.paths import SKILLS_DIR, skill_path

router = APIRouter(prefix="/skills", tags=["skills"])


def _path(skill_id: str) -> Path:
    try:
        return skill_path(skill_id)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@router.get("/")
def list_skills():
    skills = []
    for f in sorted(SKILLS_DIR.glob("*.json")):
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
            skills.append(data)
        except Exception:
            pass
    return skills


@router.get("/{skill_id}")
def get_skill(skill_id: str):
    path = _path(skill_id)
    if not path.exists():
        raise HTTPException(status_code=404, detail=f"Skill '{skill_id}' not found")
    return json.loads(path.read_text(encoding="utf-8"))


@router.post("/")
def create_skill(skill: dict):
    skill_id = skill.get("id")
    if not skill_id:
        raise HTTPException(status_code=400, detail="Skill must have an 'id' field")
    path = _path(skill_id)
    if path.exists():
        raise HTTPException(status_code=409, detail=f"Skill '{skill_id}' already exists")
    SKILLS_DIR.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(skill, indent=2))
    return skill


@router.put("/{skill_id}")
def update_skill(skill_id: str, skill: dict):
    path = _path(skill_id)
    skill["id"] = skill_id
    SKILLS_DIR.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(skill, indent=2))
    return skill


@router.delete("/{skill_id}")
def delete_skill(skill_id: str):
    path = _path(skill_id)
    if not path.exists():
        raise HTTPException(status_code=404, detail=f"Skill '{skill_id}' not found")
    path.unlink()
    return {"deleted": skill_id}


@router.get("/{skill_id}/export")
def export_skill(skill_id: str):
    """Return a Skill as a downloadable JSON file."""
    from fastapi.responses import FileResponse
    path = _path(skill_id)
    if not path.exists():
        raise HTTPException(status_code=404, detail=f"Skill '{skill_id}' not found")
    return FileResponse(
        path,
        media_type="application/json",
        filename=f"{skill_id}.skill.json",
    )


@router.post("/import")
def import_skill(skill: dict):
    """
    Import a Skill from a JSON payload (e.g. uploaded file).
    Validates required fields, assigns a fresh id if it would collide.
    """
    required = ["name", "voice", "prompt_template", "aspect_ratio"]
    missing = [f for f in required if f not in skill]
    if missing:
        raise HTTPException(
            status_code=400,
            detail=f"Skill missing required fields: {', '.join(missing)}",
        )

    skill_id = skill.get("id") or re.sub(r"[^a-z0-9]+", "-", str(skill["name"]).lower()).strip("-")[:60]
    path = _path(skill_id)

    # Collision handling — suffix with -1, -2, ...
    if path.exists():
        i = 1
        while _path(f"{skill_id}-{i}").exists():
            i += 1
        skill_id = f"{skill_id}-{i}"
        path = _path(skill_id)

    skill["id"] = skill_id
    skill.setdefault("voice_speed", 1.0)
    skill.setdefault("scene_pacing", "medium")
    skill.setdefault("resolution", "1080p")
    skill.setdefault("subtitles", False)
    skill.setdefault("music_mood", "ambient_score")
    skill.setdefault("post_processing", [])
    # The look applied to every keyframe. Read by the keyframe stage, so an imported skill
    # without one must still render — it just gets no style of its own.
    skill.setdefault("style_suffix", "")
    skill.setdefault("description", "")
    skill.setdefault("icon", f"{skill_id}.svg")

    SKILLS_DIR.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(skill, indent=2))
    return skill
