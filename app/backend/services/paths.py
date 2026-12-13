"""Where the app keeps its files, and the only way an id becomes a path.

Relative to the working directory on purpose: the engine is always started from its own
root, whether that is a checkout or the installed copy.
"""
import os
import re
from pathlib import Path

# Overridable for the same reason AIVS_DB_PATH is: tests must not leave folders behind in
# the user's real projects.
PROJECTS_DIR = Path(os.environ.get("AIVS_PROJECTS_DIR", "app/projects"))
SKILLS_DIR = Path("app/skills")

_SKILL_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")


def project_dir(project_id: str) -> Path:
    """A project's folder, created if it is not there yet."""
    d = PROJECTS_DIR / project_id
    d.mkdir(parents=True, exist_ok=True)
    return d


def skill_path(skill_id: str) -> Path:
    """The file a skill lives in. Raises ValueError for an id that is not a plain name.

    The id arrives in a URL or an imported file, and it names a file that gets written and
    deleted, so ``../`` in it would reach anything on the disk ending in .json.
    """
    if not _SKILL_ID.fullmatch(str(skill_id)):
        raise ValueError("A skill id may only use letters, digits, '-' and '_'")
    return SKILLS_DIR / f"{skill_id}.json"
