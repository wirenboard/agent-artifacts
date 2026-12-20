"""Deletion for good, on the same SQLite transaction as ownership.

Up to and including 0.13.2 the account's Delete could be undone for a minute. What was deleted
that way right before the update still waits here: the views hide it, and
cleanup finishes it when its time is over.
"""

from __future__ import annotations

import hashlib
import sqlite3
from collections.abc import Callable, Iterable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from typing import Literal

from .drive_erase import EraseBlocked, forget_files, forget_project, in_drive, moving

Kind = Literal["file", "project"]

SCHEMA = """
CREATE TABLE account_deletions (
    id TEXT PRIMARY KEY NOT NULL,
    account_id TEXT NOT NULL REFERENCES human_accounts(id),
    artifact_id TEXT UNIQUE REFERENCES artifacts(id) ON DELETE CASCADE,
    project_id TEXT UNIQUE REFERENCES projects(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    files INTEGER NOT NULL,
    marked_at REAL NOT NULL,
    deadline REAL NOT NULL,
    CHECK ((artifact_id IS NULL) != (project_id IS NULL))
);
CREATE INDEX account_deletions_owner ON account_deletions(account_id, deadline);
CREATE INDEX account_deletions_deadline ON account_deletions(deadline);
CREATE VIEW visible_projects AS
    SELECT p.* FROM projects p WHERE NOT EXISTS (
        SELECT 1 FROM account_deletions d WHERE d.project_id = p.id
    );
CREATE VIEW visible_artifacts AS
    SELECT a.* FROM artifacts a WHERE NOT EXISTS (
        SELECT 1 FROM account_deletions d WHERE d.artifact_id = a.id
    ) AND NOT EXISTS (
        SELECT 1 FROM account_deletions d WHERE d.project_id = a.project
    );
"""


@dataclass(frozen=True)
class Scope:
    title: str
    count: int
    fingerprint: str


def delete_scope(title: str, file_ids: Iterable[str]) -> Scope:
    """What a person was asked about: the name, and exactly these files."""
    ids = sorted(file_ids)
    stamp = hashlib.sha256(title.encode() + b"\0" + b"\0".join(id_.encode() for id_ in ids))
    return Scope(title, len(ids), stamp.hexdigest())


@dataclass(frozen=True)
class DeleteResult:
    status: Literal["missing", "retained", "busy", "confirm", "changed", "deleted"]
    scope: Scope | None = None
    in_drive: bool = False


def forget(db: sqlite3.Connection, kind: Kind, target: str, erase_as: str | None, now: float) -> list[str]:
    """Delete the rows of a file or a project, and queue what it has in Drive to be erased with the grant of
    ``erase_as``. Returns the IDs whose bytes are on this server's disk. Raises EraseBlocked."""
    if kind == "file":
        if in_drive(db, artifact=target):
            forget_files(db, [target], erase_as, now)
            return []
        db.execute("DELETE FROM artifacts WHERE id = ?", (target,))
        return [target]
    if erase_as is not None:
        forget_project(db, target, erase_as, now)
    ids = [row[0] for row in db.execute("SELECT id FROM artifacts WHERE project = ?", (target,))]
    db.execute("DELETE FROM projects WHERE id = ?", (target,))
    return ids


class Trash:
    """The account's Delete."""

    def __init__(
        self,
        connect: Callable[..., AbstractContextManager[sqlite3.Connection]],
        clock: Callable[[], float],
        account_for: Callable[[sqlite3.Connection, str | None, str | None], str | None],
        remove_bytes: Callable[[str], None],
    ) -> None:
        self._conn, self._clock, self._account_for, self._remove = connect, clock, account_for, remove_bytes

    def _scope(self, db: sqlite3.Connection, account_id: str, kind: Kind, target: str, now: float) -> Scope | None:
        if kind == "project":
            project = db.execute(
                "SELECT p.title FROM visible_projects p JOIN account_agents own ON own.agent = p.owner "
                "WHERE p.id = ? AND own.account_id = ?",
                (target, account_id),
            ).fetchone()
            if project is None:
                return None
            # Those in the archive count: they go with their project.
            files = db.execute("SELECT id FROM visible_artifacts WHERE project = ?", (target,))
            return delete_scope(project[0], (row[0] for row in files))
        if kind != "file":
            return None
        file = db.execute(
            "SELECT COALESCE(a.title, a.name) FROM visible_artifacts a JOIN account_agents own ON own.agent = a.owner "
            "WHERE a.id = ? AND own.account_id = ? AND (a.expires_at IS NULL OR a.expires_at > ?)",
            (target, account_id, now),
        ).fetchone()
        return delete_scope(file[0], [target]) if file else None

    def delete(
        self,
        kind: Kind,
        target: str,
        *,
        confirm: str | None = None,
        device_token: str | None = None,
        google_subject: str | None = None,
        erase_drive: bool = False,
    ) -> DeleteResult:
        """Delete what the person confirmed: ``confirm`` is the fingerprint of the name and the files they
        were asked about. ``erase_drive``: files in Google Drive may be erased there."""
        try:
            with self._conn(write=True) as db:
                account_id = self._account_for(db, device_token, google_subject)
                if account_id is None:
                    return DeleteResult("missing")
                now = self._clock()
                scope = self._scope(db, account_id, kind, target, now)
                if not scope:
                    return DeleteResult("missing")
                which = {"project" if kind == "project" else "artifact": target}
                drive = in_drive(db, **which)
                (subject,) = db.execute(
                    "SELECT google_subject FROM human_accounts WHERE id = ?", (account_id,)
                ).fetchone()
                if drive and (not erase_drive or subject is None):
                    return DeleteResult("retained")
                if moving(db, **which):
                    return DeleteResult("busy")  # said before the question, not after it
                if confirm != scope.fingerprint:
                    return DeleteResult("confirm" if confirm is None else "changed", scope, drive)
                on_disk = forget(db, kind, target, subject if erase_drive else None, now)
        except EraseBlocked:
            return DeleteResult("busy")
        for artifact_id in on_disk:
            self._remove(artifact_id)
        return DeleteResult("deleted", scope, drive)

    def kept_in_drive(self, account_id: str) -> set[str]:
        """The account's files in Google Drive, and its projects with anything there."""
        with self._conn() as db:
            rows = db.execute(
                "SELECT a.id, a.project FROM drive_refs d JOIN artifacts a ON a.id = d.artifact_id "
                "JOIN account_agents own ON own.agent = a.owner WHERE own.account_id = ?1 "
                "UNION ALL SELECT NULL, p.id FROM projects p JOIN drive_folders f ON f.scope = 'p-' || p.id "
                "JOIN account_agents own ON own.agent = p.owner WHERE own.account_id = ?1",
                (account_id,),
            ).fetchall()
        return {item for row in rows for item in row if item}


def collect_due(db: sqlite3.Connection, now: float) -> list[str]:
    """Finish deletions an older version left pending, under the caller's write lock; the IDs on disk."""
    ids = [
        r[0]
        for r in db.execute(
            "SELECT a.id FROM artifacts a WHERE "
            "NOT EXISTS (SELECT 1 FROM drive_refs r WHERE r.artifact_id = a.id) "
            "AND EXISTS (SELECT 1 FROM account_deletions d "
            "WHERE d.deadline <= ? AND (d.artifact_id = a.id OR d.project_id = a.project))",
            (now,),
        )
    ]
    db.execute(
        "DELETE FROM projects WHERE id IN (SELECT project_id FROM account_deletions "
        "WHERE project_id IS NOT NULL AND deadline <= ?) AND NOT EXISTS ("
        "SELECT 1 FROM drive_refs d JOIN artifacts a ON a.id = d.artifact_id "
        "WHERE a.project = projects.id) AND NOT EXISTS ("
        # Its folder in Drive is not queued yet (drive_erase.collect_due does that).
        "SELECT 1 FROM drive_folders f WHERE f.scope = 'p-' || projects.id) AND NOT EXISTS ("
        "SELECT 1 FROM drive_moves m WHERE m.old_project = projects.id OR m.new_project = projects.id)",
        (now,),
    )
    db.executemany("DELETE FROM artifacts WHERE id = ?", [(id_,) for id_ in ids])
    return ids
