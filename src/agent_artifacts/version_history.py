"""Read one live Drive file's exact versions and selected review captures."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from typing import Literal

from . import kinds
from .api import ApiError
from .comments import _anchor
from .pin_history import PinHistory, pin_history
from .store import MAX_REPLIES, Store


@dataclass(frozen=True)
class DriveVersion:
    version_id: str
    name: str
    kind: str
    size: int
    saved_at: float | None = None


@dataclass(frozen=True)
class CapturedReply:
    author: str
    text: str
    by_agent: bool


@dataclass(frozen=True)
class CapturedThread:
    """Thread context at capture, not attribution of a pin or reply to bytes."""

    n: int
    author: str
    text: str
    by_agent: bool
    decision: Literal["approved", "rejected"] | None
    resolved: bool
    replies: tuple[CapturedReply, ...]
    anchor: dict | None  # stored position to locate on this snapshot; not origin provenance


@dataclass(frozen=True)
class CapturedReviewRound:
    published_at: float
    closing: bool
    threads: tuple[CapturedThread, ...]


@dataclass(frozen=True)
class VersionHistory:
    versions: tuple[DriveVersion, ...]
    latest_version_id: str | None
    selected_version_id: str
    captured_rounds: tuple[CapturedReviewRound, ...]
    marks: dict[int, PinHistory]


def _version_index(
    db: sqlite3.Connection,
    artifact_id: str,
    file_id: str,
    now: float,
) -> tuple[tuple[DriveVersion, ...], str | None]:
    rows = db.execute(
        "SELECT v.version_id, v.name, v.kind, v.size, v.saved_at, "
        "v.revision_id=r.revision_id AND v.name=a.name AND v.kind=a.kind AND v.size=a.size "
        "FROM visible_artifacts a JOIN drive_refs r ON r.artifact_id=a.id "
        "JOIN drive_versions v ON v.artifact_id=a.id AND v.file_id=r.file_id "
        "WHERE a.id=? AND r.file_id=? AND (a.expires_at IS NULL OR a.expires_at>?) "
        "ORDER BY v.rowid DESC",
        (artifact_id, file_id, now),
    ).fetchall()
    versions = tuple(DriveVersion(*row[:5]) for row in rows)
    # Match the live version's tie-break for repeated identical snapshots.
    latest = next((row[0] for row in rows if row[5]), None)
    return versions, latest


def read_version_index(
    store: Store,
    artifact_id: str,
    *,
    authorized_file_id: str,
) -> tuple[tuple[DriveVersion, ...], str | None]:
    """List facts for the already authorized Drive file."""
    with store._conn() as db:
        return _version_index(db, artifact_id, authorized_file_id, store.clock())


def record_version_dates(store: Store, artifact_id: str, file_id: str, dates: dict[str, float]) -> None:
    if dates:
        with store._conn(write=True) as db:
            db.executemany(
                "UPDATE drive_versions SET saved_at=? WHERE artifact_id=? AND file_id=? "
                "AND revision_id=? AND saved_at IS NULL",
                ((saved_at, artifact_id, file_id, revision_id) for revision_id, saved_at in dates.items()),
            )


def read_version_history(
    store: Store,
    artifact_id: str,
    *,
    authorized_file_id: str,
    selected_version_id: str,
) -> VersionHistory | None:
    """Call only after the existing viewer and Drive access checks for this artifact.

    Pass the checked Drive file ID, not a value from the request. A missing
    selection does not fall back to latest. Local metadata cannot verify that
    Drive still serves the selected revision.
    """
    with store._conn() as db:
        # Versions, visibility and reply boundaries must share one read snapshot.
        db.execute("BEGIN")
        versions, latest = _version_index(db, artifact_id, authorized_file_id, store.clock())
        selected = next((v for v in versions if v.version_id == selected_version_id), None)
        if selected is None:
            return None
        rounds = []
        for published_at, closing, threads, evidence in db.execute(
            "SELECT s.published_at, s.closing, s.threads, s.evidence "
            "FROM review_submissions s JOIN visible_artifacts a ON a.id=s.artifact_id "
            "WHERE s.artifact_id=? AND s.version_id=? AND s.evidence IS NOT NULL "
            "AND a.project IS NOT NULL AND a.expires_at IS NULL ORDER BY s.sequence",
            (artifact_id, selected_version_id),
        ):
            captured = _captured_threads(db, artifact_id, threads, evidence, kinds.get(selected.kind).pin)
            if captured:
                rounds.append(CapturedReviewRound(published_at, bool(closing), captured))
        return VersionHistory(
            versions, latest, selected_version_id, tuple(rounds), pin_history(db, artifact_id, selected_version_id)
        )


def _checked_position(raw: str | None, pin: str | None) -> dict | None:
    if raw is None or pin is None:
        return None
    try:
        checked = _anchor(json.loads(raw), pin)
        return json.loads(checked) if checked is not None else None
    except (ApiError, ValueError, TypeError, RecursionError):
        # An old, malformed or mismatched anchor does not hide the thread.
        return None


def _captured_threads(
    db: sqlite3.Connection,
    artifact_id: str,
    threads: str,
    evidence: str,
    pin: str | None,
) -> tuple[CapturedThread, ...]:
    try:
        touched, boundaries = json.loads(threads), json.loads(evidence)
    except ValueError:
        return ()
    if not isinstance(touched, list) or not isinstance(boundaries, dict):
        return ()
    found = []
    # Closure evidence also captures earlier rounds. Only this submission's
    # own touched threads have a recorded association with its version.
    for n in touched:
        if type(n) is not int or n <= 0:
            continue
        boundary = boundaries.get(str(n))
        if not isinstance(boundary, list) or len(boundary) != 3:
            continue
        count, decision, resolved = boundary
        if (
            type(count) is not int
            or not 0 <= count <= MAX_REPLIES
            or decision not in (None, "approved", "rejected")
            or type(resolved) is not bool
        ):
            continue
        thread = db.execute(
            "SELECT author, text, by_agent, anchor FROM comments WHERE artifact_id=? AND n=? AND resolved_at IS NULL",
            (artifact_id, n),
        ).fetchone()
        if thread is None:
            continue
        author, text, by_agent, raw_anchor = thread
        # Same append order as review_submissions.read_evidence, not dates.
        replies = tuple(
            CapturedReply(a, t, bool(agent))
            for a, t, agent in db.execute(
                "SELECT author, text, by_agent FROM replies WHERE artifact_id=? AND n=? ORDER BY rowid LIMIT ?",
                (artifact_id, n, count),
            )
        )
        if len(replies) == count:
            found.append(
                CapturedThread(
                    n, author, text, bool(by_agent), decision, resolved, replies, _checked_position(raw_anchor, pin)
                )
            )
    return tuple(found)
