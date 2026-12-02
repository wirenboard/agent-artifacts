"""A placed pin's version and the distinct later review captures of its thread."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass

SCHEMA = """
CREATE TABLE draft_pin_origins (
    artifact_id TEXT NOT NULL,
    draft_id TEXT NOT NULL,
    version_id TEXT NOT NULL REFERENCES drive_versions(version_id) ON DELETE CASCADE,
    PRIMARY KEY (artifact_id, draft_id),
    FOREIGN KEY (artifact_id, draft_id) REFERENCES drafts(artifact_id, id) ON DELETE CASCADE
);
CREATE INDEX draft_pin_origins_version ON draft_pin_origins(version_id);
CREATE TABLE comment_pin_origins (
    artifact_id TEXT NOT NULL,
    n INTEGER NOT NULL,
    version_id TEXT NOT NULL REFERENCES drive_versions(version_id) ON DELETE CASCADE,
    PRIMARY KEY (artifact_id, n),
    FOREIGN KEY (artifact_id, n) REFERENCES comments(artifact_id, n) ON DELETE CASCADE
);
CREATE INDEX comment_pin_origins_version ON comment_pin_origins(version_id);
"""


@dataclass(frozen=True)
class PinHistory:
    origin: int
    extra: int


def origin_kind(db: sqlite3.Connection, artifact_id: str, version_id: str) -> str | None:
    row = db.execute(
        "SELECT v.kind FROM visible_artifacts a JOIN drive_refs r ON r.artifact_id=a.id "
        "JOIN drive_versions v ON v.artifact_id=a.id AND v.file_id=r.file_id "
        "WHERE a.id=? AND v.version_id=?",
        (artifact_id, version_id),
    ).fetchone()
    return row[0] if row else None


def pin_history(db: sqlite3.Connection, artifact_id: str, selected: str) -> dict[int, PinHistory]:
    """Use only with established viewer access. Never infer placement from a round."""
    origins = db.execute(
        "SELECT p.n,p.version_id FROM comment_pin_origins p "
        "JOIN comments c ON c.artifact_id=p.artifact_id AND c.n=p.n "
        "WHERE p.artifact_id=? AND c.anchor IS NOT NULL AND c.resolved_at IS NULL",
        (artifact_id,),
    ).fetchall()
    if not origins:
        return {}
    ordinal = {
        version: i
        for i, (version,) in enumerate(
            db.execute(
                "SELECT v.version_id FROM visible_artifacts a JOIN drive_refs r ON r.artifact_id=a.id "
                "JOIN drive_versions v ON v.artifact_id=a.id AND v.file_id=r.file_id WHERE a.id=? ORDER BY v.rowid",
                (artifact_id,),
            ),
            1,
        )
    }
    shown = ordinal.get(selected, 0)
    starts = {n: ordinal[v] for n, v in origins if v in ordinal and ordinal[v] < shown}
    if not starts:
        return {}
    seen: dict[int, set[int]] = {n: set() for n in starts}
    for version, threads, evidence in db.execute(
        "SELECT s.version_id,s.threads,s.evidence FROM review_submissions s "
        "JOIN visible_artifacts a ON a.id=s.artifact_id "
        "WHERE s.artifact_id=? AND s.evidence IS NOT NULL AND a.project IS NOT NULL AND a.expires_at IS NULL",
        (artifact_id,),
    ):
        at = ordinal.get(version, 0)
        if not 0 < at <= shown:
            continue
        try:
            numbers, captured = json.loads(threads), json.loads(evidence)
        except (ValueError, TypeError, RecursionError):
            continue
        if not isinstance(numbers, list) or not isinstance(captured, dict):
            continue
        # Closure evidence can contain earlier threads. Only count a thread
        # listed for this round itself, once per exact version.
        for n in numbers:
            if type(n) is not int or n not in starts or at <= starts[n]:
                continue
            boundary = captured.get(str(n))
            if (
                isinstance(boundary, list)
                and len(boundary) == 3
                and type(boundary[0]) is int
                and boundary[0] >= 0
                and boundary[1] in (None, "approved", "rejected")
                and type(boundary[2]) is bool
            ):
                seen[n].add(at)
    return {n: PinHistory(starts[n], len(versions)) for n, versions in seen.items() if versions}
