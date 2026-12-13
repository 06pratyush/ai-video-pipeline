"""
Scene-level generation cache.
Keyed on the fingerprint stages.ensure_clips records beside every clip it makes, which is
everything that decides what the clip looks like.

An entry names a clip inside the project that made it, and that project may since have
rendered over it. So an entry counts only while the record beside the file still matches.
"""
import hashlib
import json
from datetime import datetime
from pathlib import Path
from typing import Optional

from app.backend.db import SessionLocal
from app.backend.models.cache_entry import CacheEntry


def _make_key(fingerprint: dict) -> str:
    return hashlib.sha256(json.dumps(fingerprint, sort_keys=True).encode()).hexdigest()


def _record(video_path: str | Path) -> Optional[dict]:
    try:
        return json.loads(Path(video_path).with_suffix(".json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def get(fingerprint: dict) -> Optional[Path]:
    """A clip already made from exactly these inputs, or None."""
    key = _make_key(fingerprint)
    db = SessionLocal()
    try:
        entry = db.query(CacheEntry).filter_by(cache_key=key).first()
        if entry and Path(entry.video_path).exists() and _record(entry.video_path) == fingerprint:
            entry.hit_count += 1
            entry.last_hit = datetime.utcnow()
            db.commit()
            return Path(entry.video_path)
        if entry:
            # The file is gone, or is no longer that clip
            db.delete(entry)
            db.commit()
        return None
    finally:
        db.close()


def put(video_path: str | Path) -> None:
    """Remember a finished clip, by the record beside it."""
    fingerprint = _record(video_path)
    if fingerprint is None:
        return
    key, video_path = _make_key(fingerprint), str(video_path)
    db = SessionLocal()
    try:
        existing = db.query(CacheEntry).filter_by(cache_key=key).first()
        if existing:
            existing.video_path = video_path
            existing.last_hit = datetime.utcnow()
        else:
            db.add(CacheEntry(cache_key=key, video_path=video_path))
        db.commit()
    finally:
        db.close()


def stats() -> dict:
    db = SessionLocal()
    try:
        total = db.query(CacheEntry).count()
        hits  = db.query(CacheEntry).filter(CacheEntry.hit_count > 0).count()
        return {"total_entries": total, "entries_with_hits": hits}
    finally:
        db.close()


def clear() -> int:
    """Remove all cache entries. Returns number deleted."""
    db = SessionLocal()
    try:
        n = db.query(CacheEntry).delete()
        db.commit()
        return n
    finally:
        db.close()
