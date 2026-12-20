"""Move a whole project between the shared folder and its owner's own folder.

One Drive request changes the parent of the project's folder; its files stay in
it. The move is recorded before the request is sent. While it is open nothing is
written into the project, and when Google's answer was lost, the service looks a
few minutes later where the folder is and finishes or drops the move.
"""

from __future__ import annotations

import logging
import secrets
import sqlite3
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import astuple, dataclass, replace
from typing import TYPE_CHECKING

from .drive_erase import UPLOAD_SECONDS
from .drive_layout import (
    _available_name,
    _key,
    _label,
    folder_name_taken,
    project_scope,
    require_own_root,
)
from .drive_reparent import ITEM_FIELDS, metadata, shared_directly
from .drive_storage import (
    _API,
    DriveAccessError,
    DriveCapacityError,
    DriveError,
    DriveProtocolError,
    DriveStorage,
    _reference,
    _segment,
)
from .store import DriveConflict, Project

if TYPE_CHECKING:
    from .store import Store

log = logging.getLogger(__name__)

SCHEMA = """
CREATE TABLE drive_project_moves (
    project_id TEXT PRIMARY KEY REFERENCES projects(id) ON DELETE RESTRICT,
    operation_id TEXT NOT NULL UNIQUE,
    folder_id TEXT NOT NULL UNIQUE,
    old_root TEXT NOT NULL,
    new_root TEXT NOT NULL,
    name TEXT NOT NULL,
    name_key TEXT NOT NULL,
    created_at REAL NOT NULL,
    sent INTEGER NOT NULL DEFAULT 0 CHECK (sent IN (0, 1)),
    UNIQUE (new_root, name_key)
);
ALTER TABLE drive_moves ADD COLUMN new_root_id TEXT;
ALTER TABLE drive_moves ADD COLUMN created_at REAL NOT NULL DEFAULT 0;
UPDATE drive_moves SET new_root_id = root_id, created_at = strftime('%s', 'now');
"""
_COLUMNS = "project_id, operation_id, folder_id, old_root, new_root, name, name_key, created_at, sent"
SETTLE_AFTER = 300.0  # since the request was sent: longer than it and those after it can last
GIVE_UP_AFTER = 86400.0

# What must end before the folder goes: a writer checks where the folder is before and after it writes.
# An upload that failed leaves its row for good, so only those that may still run count.
_BUSY = """
SELECT 1 FROM drive_moves WHERE :project IN (old_project, new_project)
UNION ALL SELECT 1 FROM drive_project_renames WHERE project_id = :project
UNION ALL SELECT 1 FROM drive_erasures WHERE folder_id = :folder
UNION ALL SELECT 1 FROM drive_names n JOIN drive_attempts t USING (artifact_id)
    WHERE n.folder_id = :folder AND t.created_at > :uploading
UNION ALL SELECT 1 FROM drive_names n JOIN drive_renames r USING (artifact_id) WHERE n.folder_id = :folder
UNION ALL SELECT 1 FROM drive_names n JOIN review_operations o USING (artifact_id)
    WHERE n.folder_id = :folder AND o.confirmed_at IS NULL
LIMIT 1
"""


def hopeless(exc: Exception, created_at: float, now: float) -> bool:
    """Whether to stop looking where something is: it is gone, or nobody could look for a day. An
    unfinished move must not keep it from being saved or deleted."""
    return getattr(exc, "status", None) == 404 or now - created_at > GIVE_UP_AFTER


class ProjectNotMovable(Exception):
    """Some of its files are not in the project's folder in Drive and would stay behind."""


@dataclass(frozen=True)
class ProjectMove:
    project_id: str
    operation_id: str
    folder_id: str
    old_root: str
    new_root: str
    name: str
    name_key: str
    created_at: float
    sent: int = 0


@dataclass(frozen=True)
class Moved:
    item: object  # the project or the file, as it is now
    into_own: bool = False  # it was moved, and is in a person's own folder now
    shared_directly: bool | None = None  # then: can people open it whom the folder does not let in? None: not known


class DriveProjectMoves:
    def __init__(
        self,
        store: Store,
        open_drive: Callable[..., AbstractContextManager[DriveStorage]],
        beside: Callable[[DriveStorage, str], DriveStorage],
        shared_root: str,
    ) -> None:
        """``beside`` gives the same person's Drive for another root, in the same session."""
        self.store, self._open, self._beside, self._shared = store, open_drive, beside, shared_root

    # The database side

    @staticmethod
    def _active(db: sqlite3.Connection, project_id: str) -> ProjectMove | None:
        row = db.execute(f"SELECT {_COLUMNS} FROM drive_project_moves WHERE project_id = ?", (project_id,)).fetchone()  # noqa: S608 (constant SQL; values are parameters)
        return ProjectMove(*row) if row else None

    def _busy(self, db: sqlite3.Connection, project_id: str, folder: str) -> bool:
        since = self.store.clock() - UPLOAD_SECONDS
        return bool(db.execute(_BUSY, {"project": project_id, "folder": folder, "uploading": since}).fetchone())

    def _prepare(self, project_id: str, owner: str, own_root: str | None) -> ProjectMove | Project | None:
        """Record the move, or make it at once while the project has no folder in Drive."""
        target = own_root or self._shared
        with self.store._conn(write=True) as db:
            project = self.store._project(db, project_id, owner)
            if project is None:
                return None
            if self._active(db, project_id) is not None:
                raise DriveConflict("the project is being moved already")
            (current,) = db.execute("SELECT drive_root FROM projects WHERE id = ?", (project_id,)).fetchone()
            if (current or self._shared) == target:
                return project
            if own_root is not None:
                require_own_root(db, own_root)
            found = db.execute(
                "SELECT root_id, folder_id, ready FROM drive_folders WHERE scope = ?", (project_scope(project_id),)
            ).fetchone()
            folder = found[1] if found else None
            if db.execute(
                "SELECT 1 FROM artifacts a LEFT JOIN drive_names n ON n.artifact_id = a.id "
                "WHERE a.project = ? AND n.folder_id IS NOT ? LIMIT 1",
                (project_id, folder or ""),
            ).fetchone():
                raise ProjectNotMovable
            if found is None:
                db.execute("UPDATE projects SET drive_root = ? WHERE id = ?", (own_root, project_id))
                return project
            if not found[2] or self._busy(db, project_id, folder):
                raise DriveConflict("something of the project is being written to Drive")
            name = _available_name(_label(project.title), project_id, lambda key: folder_name_taken(db, target, key))
            move = ProjectMove(
                project_id, secrets.token_urlsafe(16), folder, found[0], target, name, _key(name), self.store.clock()
            )
            db.execute(
                f"INSERT INTO drive_project_moves ({_COLUMNS}) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",  # noqa: S608 (constant SQL; values are parameters)
                astuple(move),
            )
            return move

    def _claim(self, move: ProjectMove) -> ProjectMove:
        """The move as it is sent now; its time starts again."""
        now = self.store.clock()
        with self.store._conn(write=True) as db:
            if not db.execute(
                "UPDATE drive_project_moves SET sent = 1, created_at = ? WHERE operation_id = ? AND sent = 0",
                (now, move.operation_id),
            ).rowcount:
                raise DriveConflict("the move has been sent or dropped already")
        return replace(move, sent=1, created_at=now)

    def _drop(self, move: ProjectMove) -> None:
        """Only as it was seen: not when it has been sent since."""
        with self.store._conn(write=True) as db:
            db.execute(
                "DELETE FROM drive_project_moves WHERE operation_id = ? AND sent = ? AND created_at = ?",
                (move.operation_id, move.sent, move.created_at),
            )

    def _commit(self, move: ProjectMove) -> Project:
        own_root = None if move.new_root == self._shared else move.new_root
        with self.store._conn(write=True) as db:
            active = self._active(db, move.project_id)
            if active is None or active.operation_id != move.operation_id:
                raise DriveConflict("the move was settled already")
            db.execute(
                "UPDATE drive_folders SET root_id = ?, name = ?, name_key = ? WHERE folder_id = ?",
                (move.new_root, move.name, move.name_key, move.folder_id),
            )
            db.execute("UPDATE projects SET drive_root = ? WHERE id = ?", (own_root, move.project_id))
            # Files deleted while the folder was on its way are looked for where it is now.
            db.execute("UPDATE drive_erasures SET root_id = ? WHERE folder_id = ?", (move.new_root, move.folder_id))
            db.execute("DELETE FROM drive_project_moves WHERE operation_id = ?", (move.operation_id,))
            project = self.store._project(db, move.project_id, None)
        if project is None:
            raise DriveConflict("project no longer available")
        return project

    # The Drive side

    @staticmethod
    def _look(old: DriveStorage, new: DriveStorage, move: ProjectMove) -> tuple[bool, dict]:
        """Whether the folder is in its new place, and its metadata."""
        data, _ = metadata(old, move.folder_id, ITEM_FIELDS)
        for drive, there in ((old, False), (new, True)):
            if data.get("parents") == [drive.folder_id]:
                drive._validate_child(data, move.folder_id, None, scope=project_scope(move.project_id))
                return there, data
        raise DriveConflict("the project's folder is not where the service put it")

    def _send(self, old: DriveStorage, new: DriveStorage, move: ProjectMove, found: dict) -> None:
        caps = found.get("capabilities")
        if not isinstance(caps, dict) or caps.get("canMoveItemWithinDrive") is not True:
            raise DriveAccessError("the linked Drive grant cannot move this folder")
        if new.validate_folder() is not None:
            raise DriveAccessError("moving to a Shared Drive is not enabled")
        move = self._claim(move)
        try:
            response = old._request(
                "PATCH",
                f"{_API}/{_segment(move.folder_id)}",
                params={
                    "supportsAllDrives": "true",
                    "addParents": _reference(move.new_root),
                    "removeParents": _reference(move.old_root),
                    "fields": "id",
                },
                json={} if found.get("name") == move.name else {"name": move.name},
            )
        except (DriveAccessError, DriveCapacityError, DriveProtocolError):
            self._drop(move)  # Google refused, so nothing has moved
            raise
        response.close()

    def move(self, project_id: str, owner: str, subject: str, own_root: str | None) -> Moved | None:
        """Into ``own_root``, or into the shared folder when it is None. A project that is there already stays."""
        move = self._prepare(project_id, owner, own_root)
        if not isinstance(move, ProjectMove):
            return Moved(move) if move else None
        try:
            with self._open(subject, root=move.old_root) as old:
                new = self._beside(old, move.new_root)
                there, found = self._look(old, new, move)
                if not there:
                    self._send(old, new, move, found)
                    there, _ = self._look(old, new, move)
                    if not there:
                        raise DriveConflict("Google has not moved the folder yet")
                project = self._commit(move)
                if not new.personal:
                    return Moved(project)
                return Moved(project, True, shared_directly(new, move.folder_id, inside=True))
        finally:
            self._drop(move)  # if it has not been sent

    def settle_due(self) -> None:
        """Finish or drop the moves whose outcome was not seen."""
        with self.store._conn() as db:
            rows = db.execute(
                f"SELECT {', '.join('m.' + c for c in _COLUMNS.split(', '))}, h.google_subject "  # noqa: S608 (constant SQL; values are parameters)
                "FROM drive_project_moves m JOIN projects p ON p.id = m.project_id "
                "LEFT JOIN account_agents g ON g.agent = p.owner LEFT JOIN human_accounts h ON h.id = g.account_id "
                "WHERE m.created_at <= ?",
                (self.store.clock() - SETTLE_AFTER,),
            ).fetchall()
        for *fields, subject in rows:
            move = ProjectMove(*fields)
            try:
                with self._open(subject, root=move.old_root) as old:
                    there, _ = self._look(old, self._beside(old, move.new_root), move)
                if there:
                    self._commit(move)
            except DriveConflict:
                there = False  # somebody put it elsewhere by hand
            except DriveError as exc:
                in_trash = isinstance(exc, DriveAccessError) and exc.status is None  # refused by our own check
                if not in_trash and not hopeless(exc, move.created_at, self.store.clock()):
                    log.warning("a project's move is still unknown: %s", type(exc).__name__)
                    continue
                there = False  # asking to move it again finds it where it is
            if not there:
                self._drop(move)
            log.info("a project's move was %s", "finished" if there else "dropped")
