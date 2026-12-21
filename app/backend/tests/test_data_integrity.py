"""
Integration tests for the defects fixed in the data-integrity pass.

Each test pins one previously-broken behaviour so it cannot silently regress.
Runs against a throwaway SQLite file via AIVS_DB_PATH — never the user's real DB.
"""
import json
import os
import sys
import tempfile
import uuid
from pathlib import Path

# Point the engine at a temp DB *before* importing anything that builds it.
_TMP_DB = Path(tempfile.mkdtemp(prefix="aivs_test_")) / "test.sqlite"
os.environ["AIVS_DB_PATH"] = str(_TMP_DB)
os.environ["AIVS_PROJECTS_DIR"] = str(_TMP_DB.parent / "projects")
sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from app.backend.db import SessionLocal, init_db  # noqa: E402
from app.backend.models.project import Project  # noqa: E402
from app.backend.models.scene import Scene  # noqa: E402
from app.backend.models.queue_item import QueueItem  # noqa: E402
from app.backend.models.project_version import (  # noqa: E402
    ProjectVersion, next_version_num,
)
from app.backend.services import generation_queue  # noqa: E402

init_db()

PASS, FAIL = [], []


def check(name: str, condition: bool, detail: str = ""):
    (PASS if condition else FAIL).append(name)
    print(f"{'PASS' if condition else 'FAIL'}: {name}" + (f" — {detail}" if detail and not condition else ""))


def _failures() -> str:
    """Name the checks that failed, for the asserts that close each test.

    check() records a failure in FAIL and prints it, but only the __main__
    block below ever turned a non-empty FAIL into a non-zero exit status. Run
    any other way — pytest, or anything that imports this module and calls the
    test functions — every test passed no matter what broke, because not one
    of them asserted. The assert at the end of each test closes that hole.

    FAIL is module-level and cumulative, so a failure in an earlier test trips
    the later ones too. That is deliberate: over-reporting a real failure is
    better than the silence it replaces.
    """
    return "failed checks: " + ", ".join(FAIL)


def _make_project(db, name="p") -> Project:
    p = Project(id=str(uuid.uuid4()), name=name, topic="t", script="original script")
    db.add(p)
    db.flush()
    db.add(Scene(id=str(uuid.uuid4()), project_id=p.id, index=0, prompt="original prompt", seed=11))
    db.commit()
    return p


def _make_version(db, project_id, num, label="v"):
    v = ProjectVersion(
        id=str(uuid.uuid4()), project_id=project_id, version_num=num,
        label=label, snapshot=json.dumps({"script": f"snap{num}", "scenes": []}),
    )
    db.add(v)
    db.commit()
    return v


def test_version_num_survives_deletion():
    """count()+1 collided after a delete and overwrote an existing version's video."""
    db = SessionLocal()
    try:
        p = _make_project(db)
        for n in (1, 2, 3):
            _make_version(db, p.id, n)
        v2 = db.query(ProjectVersion).filter_by(project_id=p.id, version_num=2).first()
        db.delete(v2)
        db.commit()

        nxt = next_version_num(db, p.id)
        existing = {v.version_num for v in db.query(ProjectVersion).filter_by(project_id=p.id)}
        check("next_version_num does not collide after deletion",
              nxt == 4 and nxt not in existing, f"got {nxt}, existing={sorted(existing)}")
    finally:
        db.close()

    assert not FAIL, _failures()


def test_project_delete_cascades_versions():
    """Version rows used to survive their parent project, dangling forever."""
    db = SessionLocal()
    try:
        p = _make_project(db)
        _make_version(db, p.id, 1)
        pid = p.id
        db.delete(p)
        db.commit()
        left = db.query(ProjectVersion).filter_by(project_id=pid).count()
        scenes_left = db.query(Scene).filter_by(project_id=pid).count()
        check("deleting a project cascades to its versions", left == 0, f"{left} orphan version rows")
        check("deleting a project cascades to its scenes", scenes_left == 0, f"{scenes_left} orphan scenes")
    finally:
        db.close()

    assert not FAIL, _failures()


def test_recover_orphaned_items():
    """A job left 'running' by a crash was stranded — the worker only picks up 'queued'."""
    db = SessionLocal()
    try:
        p = _make_project(db)
        p.status = "running"
        item = QueueItem(project_id=p.id, stage="full_pipeline", status="running", progress=0.5)
        db.add(item)
        db.commit()
        item_id, pid = item.id, p.id
    finally:
        db.close()

    recovered = generation_queue.recover_orphaned_items()

    db = SessionLocal()
    try:
        item = db.query(QueueItem).filter_by(id=item_id).first()
        proj = db.query(Project).filter_by(id=pid).first()
        check("recover_orphaned_items requeues interrupted jobs",
              recovered >= 1 and item.status == "queued", f"status={item.status}")
        check("recovery resets the project back to queued", proj.status == "queued", f"status={proj.status}")
    finally:
        db.close()

    assert not FAIL, _failures()


def test_cancellation_is_observed_across_sessions():
    """cancel() commits from another session; the pipeline must actually see it."""
    db = SessionLocal()
    try:
        p = _make_project(db)
        item = QueueItem(project_id=p.id, stage="full_pipeline", status="running")
        db.add(item)
        db.commit()
        item_id = item.id
    finally:
        db.close()

    before = generation_queue._is_cancelled(item_id)
    generation_queue.cancel(item_id)
    after = generation_queue._is_cancelled(item_id)
    check("_is_cancelled sees a cancel committed by another session",
          before is False and after is True, f"before={before} after={after}")

    assert not FAIL, _failures()


def test_characters_and_cast_round_trip_through_the_api():
    """The app had nowhere to declare a character, so reference keyframes were unreachable.

    A character key becomes a file name on disk (refs/<key>.png). The render path drops a
    bad one, but dropping it there loses a character with no message, so the route refuses
    it instead and says which name is wrong.
    """
    from fastapi.testclient import TestClient
    from app.backend.main import app

    with TestClient(app, base_url="http://127.0.0.1:7860") as client:
        made = client.post("/projects/", json={
            "name": "ark", "topic": "flood", "script": "Rain fell. The boat rose."})
        check("project creates", made.status_code == 200, made.text[:160])
        project = made.json()
        check("a new project has no characters", project.get("characters") == {},
              repr(project.get("characters")))

        people = {"noah": {"description": "an old man, white beard, brown robe", "seed": 11},
                  "ark": {"description": "a great wooden boat", "seed": 24}}
        saved = client.patch(f"/projects/{project['id']}", json={"characters": people})
        check("characters save", saved.status_code == 200, saved.text[:160])
        check("characters come back as objects", saved.json().get("characters") == people,
              repr(saved.json().get("characters")))
        again = client.get(f"/projects/{project['id']}").json()
        check("characters survive a reload", again.get("characters") == people,
              repr(again.get("characters")))

        bad = client.patch(f"/projects/{project['id']}",
                           json={"characters": {"../escape": {"description": "no"}}})
        check("a path-like character name is refused", bad.status_code == 400,
              f"{bad.status_code}: {bad.text[:120]}")
        check("the refusal names the offending key", "../escape" in bad.text, bad.text[:160])
        kept = client.get(f"/projects/{project['id']}").json()
        check("a refused write changes nothing", kept.get("characters") == people,
              repr(kept.get("characters")))

        # A scene can say who is in frame and what moves, which the app could not express.
        db = SessionLocal()
        try:
            db.add(Scene(project_id=project["id"], index=0, prompt="{noah} beside {ark}"))
            db.commit()
        finally:
            db.close()
        rows = client.get(f"/projects/{project['id']}/scenes").json()
        check("a scene reports an empty cast", rows and rows[0].get("cast") == [],
              repr(rows[0] if rows else None))
        patched = client.patch(
            f"/projects/{project['id']}/scenes/{rows[0]['id']}",
            json={"cast": ["noah", "ark"], "motion_prompt": "the door swings closed"})
        check("cast saves", patched.status_code == 200, patched.text[:160])
        check("cast comes back as a list", patched.json().get("cast") == ["noah", "ark"],
              repr(patched.json().get("cast")))
        check("motion_prompt saves",
              patched.json().get("motion_prompt") == "the door swings closed",
              repr(patched.json().get("motion_prompt")))

        # And the render path now sees all of it: declared characters mean a
        # reference-capable engine instead of the independent-scene fallback.
        from app.backend.services import project_spec
        db = SessionLocal()
        try:
            proj = db.query(Project).filter_by(id=project["id"]).first()
            scenes = db.query(Scene).filter_by(project_id=project["id"]).all()
            spec = project_spec.spec_from_project(proj, scenes, {}, {"consistency": "kontext"})
        finally:
            db.close()
        check("the spec sees both characters", set(spec.characters) == {"noah", "ark"},
              repr(sorted(spec.characters)))
        check("the scene is cast", spec.scenes[0].cast == ("noah", "ark"),
              repr(spec.scenes[0].cast))
        check("the motion prompt reaches the spec",
              spec.scenes[0].motion == "the door swings closed", spec.scenes[0].motion)

    assert not FAIL, _failures()


def test_restore_backs_up_current_state():
    """Restore overwrote live work in place with no way back."""
    from fastapi.testclient import TestClient
    from app.backend.main import app

    db = SessionLocal()
    try:
        p = _make_project(db, name="restore-target")
        pid = p.id
        _make_version(db, pid, 1, label="old")
        vid = db.query(ProjectVersion).filter_by(project_id=pid, version_num=1).first().id
    finally:
        db.close()

    with TestClient(app, base_url="http://127.0.0.1:7860") as client:
        resp = client.post(f"/projects/{pid}/versions/{vid}/restore")
        check("restore endpoint succeeds", resp.status_code == 200, f"{resp.status_code} {resp.text[:200]}")
        # A non-200 leaves no body worth inspecting. The early `return`
        # that stood here also hid the failure from any runner that only
        # watches for exceptions, so assert instead of returning.
        assert not FAIL, _failures()
        body = resp.json()
        check("restore reports the auto-backup it created", "backup_version" in body, str(body))

    db = SessionLocal()
    try:
        backups = [
            v for v in db.query(ProjectVersion).filter_by(project_id=pid)
            if (v.label or "").startswith("Auto-backup")
        ]
        check("restore snapshots pre-restore state", len(backups) == 1, f"found {len(backups)}")
        if backups:
            snap = json.loads(backups[0].snapshot)
            check("backup captured the original script",
                  snap.get("script") == "original script", f"got {snap.get('script')!r}")
            check("backup captured the original scene prompt",
                  snap.get("scenes", [{}])[0].get("prompt") == "original prompt", str(snap.get("scenes")))
    finally:
        db.close()

    assert not FAIL, _failures()


def test_cancelling_a_queued_job_releases_its_project():
    """Only the queue row was updated, so the project read "queued" forever and the app
    never offered Generate again."""
    db = SessionLocal()
    try:
        p = _make_project(db)
        p.status = "queued"
        db.commit()
        pid = p.id
    finally:
        db.close()
    generation_queue.cancel(generation_queue.enqueue(pid))

    # A cancel lands, then the app is closed before the worker unwinds it.
    db = SessionLocal()
    try:
        check("cancelling a queued job frees its project",
              db.get(Project, pid).status == "cancelled", db.get(Project, pid).status)
        db.get(Project, pid).status = "running"
        db.commit()
    finally:
        db.close()
    generation_queue.recover_orphaned_items()
    db = SessionLocal()
    try:
        check("a project with no job left does not stay running",
              db.get(Project, pid).status == "cancelled", db.get(Project, pid).status)
    finally:
        db.close()

    assert not FAIL, _failures()


def test_other_websites_cannot_call_the_engine():
    """CORS was "*", so any page the user visited could start renders and write files."""
    from fastapi.testclient import TestClient
    from app.backend.main import app

    client = TestClient(app, base_url="http://127.0.0.1:7860")  # no lifespan: no worker
    got = {o: client.get("/system/health", headers={"Origin": o} if o else {}).status_code
           for o in (None, "file://", "http://localhost:5173", "null", "https://evil.example")}
    check("the app itself is let in", got[None] == got["file://"]
          == got["http://localhost:5173"] == 200, str(got))
    check("other origins are refused", got["null"] == got["https://evil.example"] == 403, str(got))
    check("a rebound hostname is refused",
          client.get("/system/health", headers={"Host": "evil.example"}).status_code == 400)

    skill = {"name": "x", "voice": "af_sarah", "prompt_template": "x", "aspect_ratio": "16:9"}
    for bad in ("../../evil", "..\\evil", "a/b", ""):
        check(f"skill id {bad!r} cannot become a path", bad == "" or client.post(
            "/skills/import", json={**skill, "id": bad}).status_code == 400)
    check("nor in a delete", client.delete("/skills/..%5Cevil").status_code in (400, 404))

    assert not FAIL, _failures()


def test_a_double_click_queues_one_render():
    from fastapi.testclient import TestClient
    from app.backend.main import app
    db = SessionLocal()
    try:
        pid = _make_project(db).id
    finally:
        db.close()
    client = TestClient(app, base_url="http://127.0.0.1:7860")
    codes = [client.post("/generation/start", json={"project_id": pid}).status_code
             for _ in range(2)]
    check("the second click is refused", codes == [200, 409], str(codes))
    db = SessionLocal()
    try:
        items = db.query(QueueItem).filter_by(project_id=pid).all()
        check("one job was queued", len(items) == 1, str(len(items)))
        for i in items:
            generation_queue.cancel(i.id)
    finally:
        db.close()

    assert not FAIL, _failures()


def test_every_voice_picker_offers_exactly_the_voices_the_backend_knows():
    """The voice list is written out in five places; this is what keeps them equal.

    It has already gone wrong once. ``kokoro_tts`` held the list, nothing imported it
    once the app grew its own pickers, and the pruning pass removed it as dead code --
    correctly, on the evidence available. The backend now keeps one copy, in
    ``pipeline.voices``, and the registry derives from it; the three pickers in the app
    cannot import a Python module, so they are pinned here instead.

    Only the ids are compared. Each picker words its labels to fit its own layout --
    "Sarah -- American Female" in the editor, a bare "Sarah" in the skill summary -- and
    that is presentation, not fact. An id is a filename Kokoro has to recognise, so a
    wrong one is a render that fails or a voice a story is refused.
    """
    import re
    from app.backend.pipeline.voices import VOICE_IDS
    from app.backend.services.model_registry import scan_kokoro_voices

    canonical = set(VOICE_IDS)
    check("the canonical list holds eight voices", len(VOICE_IDS) == 8, str(VOICE_IDS))
    check("no id is repeated", len(canonical) == len(VOICE_IDS), str(VOICE_IDS))

    # What /models/tts serves, with the "kokoro:" prefix the registry adds stripped off.
    served = {m.id.split(":", 1)[1] for m in scan_kokoro_voices()}
    check("the registry serves the canonical voices", served == canonical,
          f"served {sorted(served)}")

    # A Kokoro id is two letters, an underscore and a name: af_heart, bm_george. Anything
    # of that shape in these files is meant to be one, so an id that is not canonical
    # turns up as an extra and fails loudly instead of being passed over.
    id_re = re.compile(r"\b[ab][fm]_[a-z]+\b")
    root = Path(__file__).resolve().parents[3]
    for rel in ("app/frontend/src/components/ScriptEditor.tsx",
                "app/frontend/src/components/LongFormModal.tsx",
                "app/frontend/src/components/SkillPicker.tsx",
                "CONTRIBUTING.md"):
        f = root / rel
        name = rel.rsplit("/", 1)[-1]
        if not f.exists():
            check(f"{name} is still where the voices are pinned", False, "file is gone")
            continue
        found = set(id_re.findall(f.read_text(encoding="utf-8")))
        check(f"{name} names the canonical voices", found == canonical,
              f"extra {sorted(found - canonical)}, missing {sorted(canonical - found)}")

    assert not FAIL, _failures()


# These share one database and one PASS/FAIL list, so they run in a written order rather
# than in whatever order discovery returns. The order is explicit; the *coverage* is not
# allowed to be -- a test added to this file and forgotten here would silently never run,
# which is exactly how test_characters_and_cast_round_trip_through_the_api first behaved.
#
# The characters test runs before the two that leave queue items behind. It is the only
# one that boots the real app through TestClient, which starts the queue worker -- and a
# worker that starts after test_recover_orphaned_items has deliberately requeued an item
# will pick that item up and try to render a fixture project.
ORDER = [
    # Touches no database and boots nothing, so it is safe anywhere; first means it still
    # runs when a later test leaves the queue in a state that trips the ones after it.
    "test_every_voice_picker_offers_exactly_the_voices_the_backend_knows",
    "test_characters_and_cast_round_trip_through_the_api",
    "test_version_num_survives_deletion",
    "test_project_delete_cascades_versions",
    "test_recover_orphaned_items",
    "test_cancellation_is_observed_across_sessions",
    "test_cancelling_a_queued_job_releases_its_project",
    "test_other_websites_cannot_call_the_engine",
    "test_a_double_click_queues_one_render",
    "test_restore_backs_up_current_state",
]


if __name__ == "__main__":
    missing = sorted({n for n, f in list(globals().items())
                      if n.startswith("test_") and callable(f)} - set(ORDER))
    if missing:
        raise SystemExit("test(s) defined but never run: " + ", ".join(missing))
    for _name in ORDER:
        globals()[_name]()
    print(f"\n{len(PASS)} passed, {len(FAIL)} failed")
    if FAIL:
        print("FAILED: " + ", ".join(FAIL))
    raise SystemExit(1 if FAIL else 0)
