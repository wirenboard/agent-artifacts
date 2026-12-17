"""The archive: files and projects a person put away, out of every list and read only.

It is a mark on the row and nothing else. The link, the people who can open it,
the versions, the comments and the place in Google Drive stay as they are, and
only deletion ends it. A project is put away whole. A file put away on its own
keeps its own mark, so a project that goes and returns leaves such a file where
it was.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from contextlib import AbstractContextManager

SCHEMA = """
ALTER TABLE artifacts ADD COLUMN archived_at REAL;
ALTER TABLE projects ADD COLUMN archived_at REAL;
CREATE VIEW active_projects AS SELECT * FROM visible_projects WHERE archived_at IS NULL;
CREATE VIEW active_artifacts AS
    SELECT a.* FROM visible_artifacts a WHERE a.archived_at IS NULL AND NOT EXISTS (
        SELECT 1 FROM projects p WHERE p.id = a.project AND p.archived_at IS NOT NULL
    );
"""

# A file goes to the archive this much before its lifetime ends: the job that does it runs every second
# (web.py) and may have to wait for another write, and the link must not answer 404 in between.
EARLY_SECONDS = 5

READ_ONLY = "It is in the archive and is read only. Restore it first."


class ArchiveError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code, self.message = code, message


def _moving(db: sqlite3.Connection, *, artifact: str | None = None, project: str | None = None) -> bool:
    """Whether Google Drive was asked to move it and the outcome is open: read only, it could not finish."""
    return bool(
        db.execute(
            "SELECT 1 FROM drive_project_moves WHERE project_id = ?2 UNION ALL "
            "SELECT 1 FROM drive_moves m LEFT JOIN artifacts a ON a.id = m.artifact_id "
            "WHERE (m.artifact_id = ?1 OR ?2 IN (a.project, m.old_project, m.new_project)) "
            "AND m.blob_sent + m.doc_sent > 0 LIMIT 1",
            (artifact, project),
        ).fetchone()
    )


class Archive:
    def __init__(
        self,
        connect: Callable[..., AbstractContextManager[sqlite3.Connection]],
        clock: Callable[[], float],
        lifetime: Callable[[sqlite3.Connection], float],
        draft_ttl: int,
        max_projects: int,
    ) -> None:
        """``lifetime``: of a file on this server's disk outside a project, in seconds."""
        self._conn, self._clock, self._lifetime = connect, clock, lifetime
        self._draft_ttl, self._max_projects = draft_ttl, max_projects

    def found(self, account_id: str, kind: str, item: str) -> tuple[str, str, float | None] | None:
        """The agent and the title of this account's file or project, and its own date in the archive."""
        sql = (
            "SELECT p.owner, p.title, p.archived_at FROM visible_projects p JOIN account_agents g ON g.agent = p.owner "
            "WHERE p.id = :item AND g.account_id = :account"
            if kind == "project"
            else "SELECT a.owner, COALESCE(a.title, a.name), a.archived_at FROM visible_artifacts a "
            "JOIN account_agents g ON g.agent = a.owner "
            "WHERE a.id = :item AND g.account_id = :account AND (a.expires_at IS NULL OR a.expires_at > :now)"
        )
        with self._conn() as db:
            return db.execute(sql, {"item": item, "account": account_id, "now": self._clock()}).fetchone()

    def holds(self, kind: str, item: str) -> bool:
        """Whether this file or project is read only: in the archive itself or with its project."""
        active, every = (
            ("active_projects", "visible_projects") if kind == "project" else ("active_artifacts", "visible_artifacts")
        )
        with self._conn() as db:
            row = db.execute(
                f"SELECT 1 FROM {every} WHERE id = ?1 AND NOT EXISTS (SELECT 1 FROM {active} WHERE id = ?1)",  # noqa: S608
                (item,),
            ).fetchone()
        return row is not None

    def put(self, kind: str, item: str, *, owner: str) -> bool:
        """Put it away. The date stays when it is there already; False when ``owner`` has no such item."""
        with self._conn(write=True) as db:
            return self._put_project(db, item, owner) if kind == "project" else self._put_file(db, item, owner)

    def restore(self, kind: str, item: str, *, owner: str) -> bool:
        """Back to its place, with the drafts as old as they were when it was put away."""
        with self._conn(write=True) as db:
            return self._restore_project(db, item, owner) if kind == "project" else self._restore_file(db, item, owner)

    def put_expired(self) -> int:
        """Files whose lifetime ends go to the archive by themselves; how many did."""
        now = self._clock()
        due = (
            "expires_at <= ? AND id IN (SELECT id FROM visible_artifacts) "
            "AND id NOT IN (SELECT artifact_id FROM drive_refs)"
        )
        with self._conn() as db:
            if not db.execute(f"SELECT 1 FROM artifacts WHERE {due} LIMIT 1", (now + EARLY_SECONDS,)).fetchone():  # noqa: S608
                return 0
        with self._conn(write=True) as db:
            return db.execute(
                f"UPDATE artifacts SET archived_at = MIN(expires_at, ?), expires_at = NULL WHERE {due}",  # noqa: S608
                (now, now + EARLY_SECONDS),
            ).rowcount

    def _file(self, db: sqlite3.Connection, item: str, owner: str) -> tuple | None:
        """Its project, its own mark and the project's, if it is live."""
        return db.execute(
            "SELECT a.project, a.archived_at, p.archived_at FROM visible_artifacts a "
            "LEFT JOIN projects p ON p.id = a.project "
            "WHERE a.id = ? AND a.owner = ? AND (a.expires_at IS NULL OR a.expires_at > ?)",
            (item, owner, self._clock()),
        ).fetchone()

    def _put_file(self, db: sqlite3.Connection, item: str, owner: str) -> bool:
        row = self._file(db, item, owner)
        if row is None:
            return False
        _, own, project = row
        if own is not None:
            return True
        if project is not None:
            raise ArchiveError("project_archived", "Its project is in the archive, and the file with it.")
        if _moving(db, artifact=item):
            raise ArchiveError("storage_conflict", "This file is being moved. Try again in a few minutes.")
        db.execute("UPDATE artifacts SET archived_at = ?, expires_at = NULL WHERE id = ?", (self._clock(), item))
        return True

    def _put_project(self, db: sqlite3.Connection, item: str, owner: str) -> bool:
        row = db.execute(
            "SELECT archived_at FROM visible_projects WHERE id = ? AND owner = ?", (item, owner)
        ).fetchone()
        if row is None:
            return False
        if row[0] is not None:
            return True
        if _moving(db, project=item):
            raise ArchiveError(
                "storage_conflict", "This project or a file of it is being moved. Try again in a few minutes."
            )
        db.execute("UPDATE projects SET archived_at = ? WHERE id = ?", (self._clock(), item))
        return True

    def _restore_file(self, db: sqlite3.Connection, item: str, owner: str) -> bool:
        row = self._file(db, item, owner)
        if row is None:
            return False
        place, own, project = row
        if project is not None:
            raise ArchiveError("project_archived", "Its project is in the archive. Restore the project first.")
        if own is None:
            return True
        now = self._clock()
        on_disk = not db.execute("SELECT 1 FROM drive_refs WHERE artifact_id = ?", (item,)).fetchone()
        expires = now + self._lifetime(db) if place is None and on_disk else None
        db.execute("UPDATE artifacts SET archived_at = NULL, expires_at = ? WHERE id = ?", (expires, item))
        self._wake_drafts(db, "artifact_id = ?", item, own, now)
        return True

    def _restore_project(self, db: sqlite3.Connection, item: str, owner: str) -> bool:
        row = db.execute(
            "SELECT archived_at FROM visible_projects WHERE id = ? AND owner = ?", (item, owner)
        ).fetchone()
        if row is None:
            return False
        if row[0] is None:
            return True
        (active,) = db.execute(
            "SELECT COUNT(*) FROM projects WHERE owner = ? AND archived_at IS NULL", (owner,)
        ).fetchone()
        if active >= self._max_projects:
            raise ArchiveError("too_many", f"An agent has at most {self._max_projects} projects outside the archive.")
        db.execute("UPDATE projects SET archived_at = NULL WHERE id = ?", (item,))
        self._wake_drafts(
            db,
            "artifact_id IN (SELECT id FROM artifacts WHERE project = ? AND archived_at IS NULL)",
            item,
            row[0],
            self._clock(),
        )
        return True

    def _wake_drafts(self, db: sqlite3.Connection, whose: str, item: str, since: float, now: float) -> None:
        """Time in the archive does not count towards a draft's lifetime."""
        db.execute(
            f"UPDATE drafts SET updated_at = updated_at + ? WHERE updated_at > ? AND {whose}",  # noqa: S608 (constant SQL)
            (max(0.0, now - since), since - self._draft_ttl, item),
        )
