"""Erase the Drive objects of deleted files, for good and past Google's trash.

The empty folder of a deleted project goes to the trash instead: erasing a
folder takes along whatever somebody put there a moment ago.

The local rows go first, in one transaction that also queues the objects. The
queue survives a restart and is worked through with the owner's own grant, so a
deletion does not wait for Google and is not lost when Google does not answer.
"""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Callable, Iterable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from itertools import groupby

from .drive_layout import project_scope
from .drive_storage import (
    _API,
    _FIELDS,
    _FOLDER,
    _FOLDER_MARKER,
    _MARKER,
    DOC_MIME,
    REPORT_MARKER,
    DriveAccessError,
    DriveCapacityError,
    DriveProtocolError,
    DriveStorage,
    DriveTransientError,
    _segment,
)

log = logging.getLogger(__name__)

SCHEMA = """
CREATE TABLE drive_erasures (
    sequence INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL CHECK (kind IN ('file', 'report', 'folder')),
    object_id TEXT,
    marker TEXT NOT NULL,
    folder_id TEXT,
    root_id TEXT NOT NULL,
    subject TEXT NOT NULL,
    tries INTEGER NOT NULL DEFAULT 0,
    lookups INTEGER NOT NULL DEFAULT 0,
    next_at REAL NOT NULL,
    CHECK (object_id IS NOT NULL OR (kind = 'report' AND folder_id IS NOT NULL))
);
CREATE INDEX drive_erasures_due ON drive_erasures(next_at);
"""

# An upload that began this recently may still be running: its folder must stay.
UPLOAD_SECONDS = 3600
_LOOKUPS = 3  # for a report whose creation Drive never confirmed
_BATCH = 100
_GONE_TRIES = 6  # about an hour of Google saying that a person's own folder does not exist
_ALARM = 10  # tries, about a day: from here on the log says error
_ERASE_FIELDS = _FIELDS.replace("canRename)", "canRename,canDelete,canTrash)")


class EraseBlocked(Exception):
    """Something of it is being written to Drive right now."""


@dataclass(frozen=True)
class Erasure:
    sequence: int
    kind: str
    object_id: str | None
    marker: str
    folder_id: str | None
    root_id: str
    subject: str
    tries: int
    lookups: int


def in_drive(db: sqlite3.Connection, *, artifact: str | None = None, project: str | None = None) -> bool:
    """Whether a file, or any file of a project, is kept in Drive."""
    return (
        db.execute(
            "SELECT 1 FROM drive_refs d JOIN artifacts a ON a.id = d.artifact_id WHERE a.id = ?1 OR a.project = ?2 "
            "UNION ALL SELECT 1 FROM drive_folders WHERE scope = 'p-' || ?2 LIMIT 1",
            (artifact, project),
        ).fetchone()
        is not None
    )


def moving(db: sqlite3.Connection, *, artifact: str | None = None, project: str | None = None) -> bool:
    """Whether a file or a project is on its way between the shared folder and an own one, so that the
    service does not know under which of them to look for it; or whether a file may be half way into
    the project or out of it: it must not be erased with a project it has left."""
    return bool(
        db.execute(
            "SELECT 1 FROM drive_project_moves WHERE project_id = ?2 UNION ALL SELECT 1 FROM drive_moves "
            "WHERE artifact_id = ?1 AND root_id <> new_root_id AND blob_sent + doc_sent > 0 UNION ALL "
            "SELECT 1 FROM drive_moves WHERE ?2 IN (old_project, new_project) AND blob_sent + doc_sent > 0 LIMIT 1",
            (artifact, project),
        ).fetchone()
    )


def _queue(db: sqlite3.Connection, kind: str, object_id, marker: str, folder, root: str, subject: str, now) -> None:
    db.execute(
        "INSERT INTO drive_erasures (kind, object_id, marker, folder_id, root_id, subject, next_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (kind, object_id, marker, folder, root, subject, now),
    )


def forget_files(db: sqlite3.Connection, artifacts: Iterable[str], subject: str, now: float) -> None:
    """Delete the rows of Drive-backed files and queue what they have in Drive.

    Unfinished renames and moves go too: a file is erased by its ID, wherever
    among the managed folders of its root it is."""
    for artifact in artifacts:
        if moving(db, artifact=artifact):
            raise EraseBlocked("the file is being moved to another folder")
        file_id, folder, root = db.execute(
            "SELECT d.file_id, f.folder_id, COALESCE(f.root_id, (SELECT folder_id FROM drive_destination)) "
            "FROM drive_refs d LEFT JOIN drive_names n ON n.artifact_id = d.artifact_id "
            "LEFT JOIN drive_folders f ON f.folder_id = n.folder_id WHERE d.artifact_id = ?",
            (artifact,),
        ).fetchone()
        report = db.execute(
            "SELECT doc_id FROM review_documents WHERE artifact_id = ? AND (create_sent = 1 OR doc_id IS NOT NULL)",
            (artifact,),
        ).fetchone()
        if report and (report[0] or folder):
            _queue(db, "report", report[0], artifact, folder, root, subject, now)
        _queue(db, "file", file_id, artifact, folder, root, subject, now)
        for table in (
            "review_operations",
            "review_documents",
            "drive_renames",
            "drive_moves",
            "drive_attempts",
            "drive_names",
            "drive_refs",
        ):
            db.execute(f"DELETE FROM {table} WHERE artifact_id = ?", (artifact,))  # noqa: S608 (fixed tables)
        db.execute("DELETE FROM artifacts WHERE id = ?", (artifact,))


def _forget_uploads(db: sqlite3.Connection, folder: str, root: str, subject: str, now: float) -> None:
    """Names in a folder without a file: uploads that run now, or whose outcome Drive never told.
    One that has sent nothing yet stops when it finds its name gone."""
    for artifact, file_id, started in db.execute(
        "SELECT n.artifact_id, t.file_id, t.created_at FROM drive_names n "
        "LEFT JOIN drive_attempts t ON t.artifact_id = n.artifact_id WHERE n.folder_id = ?",
        (folder,),
    ).fetchall():
        if file_id is not None:
            if started > now - UPLOAD_SECONDS:
                raise EraseBlocked("a file is being uploaded")
            _queue(db, "file", file_id, artifact, folder, root, subject, now)
            db.execute("DELETE FROM drive_attempts WHERE artifact_id = ?", (artifact,))
        db.execute("DELETE FROM drive_names WHERE artifact_id = ?", (artifact,))


def forget_project(db: sqlite3.Connection, project: str, subject: str, now: float) -> None:
    """The same for a project's files in Drive and its folder; its own row stays to the caller."""
    artifacts = [
        row[0]
        for row in db.execute(
            "SELECT a.id FROM artifacts a JOIN drive_refs d ON d.artifact_id = a.id WHERE a.project = ?", (project,)
        )
    ]
    if moving(db, project=project):
        raise EraseBlocked("the project, or a file into or out of it, is being moved")
    db.execute("DELETE FROM drive_moves WHERE ? IN (old_project, new_project) AND blob_sent + doc_sent = 0", (project,))
    forget_files(db, artifacts, subject, now)
    scope = project_scope(project)
    found = db.execute("SELECT folder_id, root_id, ready FROM drive_folders WHERE scope = ?", (scope,)).fetchone()
    db.execute("DELETE FROM drive_project_renames WHERE project_id = ?", (project,))
    if found is None:
        return
    folder, root, ready = found
    _forget_uploads(db, folder, root, subject, now)
    # A folder that Drive has not confirmed may still be on its way: look later.
    _queue(db, "folder", folder, scope, folder, root, subject, now if ready else now + UPLOAD_SECONDS)
    db.execute("DELETE FROM drive_folders WHERE scope = ?", (scope,))


def give_up_folders(db: sqlite3.Connection, root: str, subject: str, now: float) -> None:
    """Queue the service's folders under a root that a person stops using: no file is in them, but an
    upload that failed may have left something."""
    for scope, folder, ready in db.execute(
        "SELECT scope, folder_id, ready FROM drive_folders WHERE root_id = ?", (root,)
    ).fetchall():
        _forget_uploads(db, folder, root, subject, now)
        _queue(db, "folder", folder, scope, folder, root, subject, now if ready else now + UPLOAD_SECONDS)
    db.execute("DELETE FROM drive_folders WHERE root_id = ?", (root,))


def collect_due(db: sqlite3.Connection, now: float) -> None:
    """Take the Drive side of account deletions whose Undo time has passed."""
    for artifact, project, subject in db.execute(
        "SELECT d.artifact_id, d.project_id, h.google_subject FROM account_deletions d "
        "JOIN human_accounts h ON h.id = d.account_id WHERE d.deadline <= ? AND h.google_subject IS NOT NULL AND ("
        "EXISTS (SELECT 1 FROM drive_refs r JOIN artifacts a ON a.id = r.artifact_id "
        "WHERE a.id = d.artifact_id OR a.project = d.project_id) "
        "OR EXISTS (SELECT 1 FROM drive_folders f WHERE f.scope = 'p-' || d.project_id))",
        (now,),
    ).fetchall():
        db.execute("SAVEPOINT erase")
        try:
            if project is not None:
                forget_project(db, project, subject, now)
            elif in_drive(db, artifact=artifact):  # else it went with its project just now
                forget_files(db, [artifact], subject, now)
        except EraseBlocked as reason:
            db.execute("ROLLBACK TO erase")
            log.debug("a deletion waits: %s", reason)
        except Exception as exc:  # one broken row must not keep the others
            db.execute("ROLLBACK TO erase")
            log.error("a deletion could not be queued for Drive: %s", type(exc).__name__)
        db.execute("RELEASE erase")


def _get(drive: DriveStorage, url: str, params: dict) -> dict:
    response = drive._request("GET", url, params={"supportsAllDrives": "true"} | params)
    try:
        return drive._json(response)
    finally:
        response.close()


def _has_children(drive: DriveStorage, folder: str, drive_id: str | None) -> bool:
    data = _list(drive, f"'{folder}' in parents and trashed = false", drive_id)
    return bool(data["files"]) or bool(data.get("nextPageToken")) or data.get("incompleteSearch") is True


def _list(drive: DriveStorage, query: str, drive_id: str | None) -> dict:
    corpus = {"corpora": "drive", "driveId": drive_id} if drive_id else {"corpora": "user"}
    params = {"q": query, "includeItemsFromAllDrives": "true", **corpus, "pageSize": 2}
    data = _get(drive, _API, params | {"fields": "nextPageToken,incompleteSearch,files(id)"})
    files = data.get("files")
    if not isinstance(files, list) or not all(isinstance(f, dict) and isinstance(f.get("id"), str) for f in files):
        raise DriveProtocolError("unexpected Drive file list")
    return data


def _ours(drive: DriveStorage, item: Erasure, data: dict, drive_id: str | None) -> bool:
    """Whether this is still the object the service made, in a folder of the service."""
    props, parents, kind = data.get("appProperties"), data.get("parents"), data.get("mimeType")
    if (
        data.get("driveId") != drive_id
        or not isinstance(props, dict)
        or not isinstance(parents, list)
        or len(parents) != 1
    ):
        return False
    if item.kind == "folder":
        return kind == _FOLDER and props.get(_FOLDER_MARKER) == item.marker and parents == [drive.folder_id]
    if item.kind == "report":
        if kind != DOC_MIME or props.get(REPORT_MARKER) != item.marker:
            return False
    elif (
        not isinstance(props.get(_MARKER), str) or not isinstance(kind, str) or kind.startswith("application/vnd.goog")
    ):
        return False
    if parents == [drive.folder_id]:
        return True
    try:
        drive._validate_child(drive._metadata(parents[0]), parents[0], drive_id)
    except DriveAccessError as exc:
        if exc.status in (None, 404):
            return False
        raise
    return True


def erase(drive: DriveStorage, item: Erasure) -> bool:
    """Erase one object. True when there is nothing left to do, also because the
    object is gone, was moved out of the service's folders, or is a folder that
    still holds something."""
    if drive.folder_id != item.root_id:
        raise DriveAccessError("the object belongs to another Drive root")
    try:
        drive_id = drive.validate_folder(write=False)
    except DriveAccessError as exc:
        if drive.personal and exc.status == 404 and item.tries >= _GONE_TRIES:
            log.warning("a deleted %s counts as erased: its owner's own folder is gone", item.kind)
            return True
        raise
    object_id = item.object_id
    if object_id is None:
        query = (
            f"'{item.folder_id}' in parents and appProperties has {{ key='{REPORT_MARKER}' and value='{item.marker}' }}"
        )
        found = _list(drive, query, drive_id)["files"]
        if not found:
            return item.lookups + 1 >= _LOOKUPS
        object_id = found[0]["id"]
    try:
        data = _get(drive, f"{_API}/{_segment(object_id)}", {"fields": _ERASE_FIELDS})
    except DriveAccessError as exc:
        if exc.status == 404:
            return True
        raise
    if not _ours(drive, item, data, drive_id):
        log.warning("a deleted %s stays in Drive: it is no longer where the service put it", item.kind)
        return True
    if item.kind == "folder" and _has_children(drive, object_id, drive_id):
        log.info("the folder of a deleted project stays in Drive: it is not empty")
        return True
    caps = data.get("capabilities")
    caps = caps if isinstance(caps, dict) else {}
    url, params = f"{_API}/{_segment(object_id)}", {"supportsAllDrives": "true"}
    if item.kind != "folder" and caps.get("canDelete") is True:
        response = drive._request("DELETE", url, params=params)
    elif caps.get("canTrash") is True:  # a folder; or a Shared Drive, which lets only its managers erase
        response = drive._request("PATCH", url, params=params | {"fields": "id"}, json={"trashed": True})
    else:
        raise DriveAccessError("the linked Drive grant cannot delete this object")
    response.close()
    return True


class DriveErasures:
    def __init__(self, store, open_drive: Callable[..., AbstractContextManager[DriveStorage]]) -> None:  # noqa: ANN001
        self._store, self._open = store, open_drive

    def run_due(self) -> int:
        """One pass over the queue; returns how many objects are done with."""
        now = self._store.clock()
        with self._store._conn(write=True) as db:
            collect_due(db, now)
            rows = [
                Erasure(*row)
                for row in db.execute(
                    "SELECT sequence, kind, object_id, marker, folder_id, root_id, subject, tries, lookups "
                    "FROM drive_erasures WHERE next_at <= ? "
                    "AND (folder_id IS NULL OR folder_id NOT IN (SELECT folder_id FROM drive_project_moves)) "
                    "ORDER BY subject, root_id, kind = 'folder', tries, sequence LIMIT ?",
                    (now, _BATCH),
                )
            ]
        done = 0
        for (subject, root), items in groupby(rows, key=lambda row: (row.subject, row.root_id)):
            items = list(items)
            unanswered = 0  # in a row: one object may be broken, two mean that Google is busy or away
            refused = None
            try:
                with self._open(subject, root=root) as drive:
                    while items and unanswered < 2:
                        outcome = self._one(drive, items[0])
                        items.pop(0)
                        done += outcome is True
                        unanswered = unanswered + 1 if outcome is None else 0
            except Exception as exc:
                refused = type(exc).__name__  # no grant, mostly
            if items:  # the same for the rest of these, and no reason to keep the next person's waiting
                tries = max(item.tries for item in items)
                level = logging.ERROR if tries >= _ALARM else logging.WARNING
                log.log(level, "erasing %d objects in Drive waits: %s", len(items), refused or "Google does not answer")
                for item in items:  # not asked about: no try of theirs, so they come first the next time
                    self._postpone(item, tried=refused is not None)
        return done

    def _one(self, drive: DriveStorage, item: Erasure) -> bool | None:
        """Whether it is done with; None when Google gave no answer about it."""
        if item.kind == "folder" and self._waits(item):
            self._postpone(item)
            return False
        looked, silent = 0, False
        try:
            finished = erase(drive, item)
            looked = int(item.object_id is None)
        except Exception as exc:  # one broken object must not keep the others
            level = logging.ERROR if item.tries >= _ALARM else logging.WARNING
            log.log(level, "erasing a %s in Drive failed, try %d: %s", item.kind, item.tries + 1, type(exc).__name__)
            finished, silent = False, isinstance(exc, (DriveCapacityError, DriveTransientError))
        if not finished:
            self._postpone(item, looked)
            return None if silent else False
        with self._store._conn(write=True) as db:
            db.execute("DELETE FROM drive_erasures WHERE sequence = ?", (item.sequence,))
        return True

    def _waits(self, folder: Erasure) -> bool:
        with self._store._conn() as db:
            return (
                db.execute(
                    "SELECT 1 FROM drive_erasures WHERE folder_id = ? AND kind <> 'folder' LIMIT 1",
                    (folder.object_id,),
                ).fetchone()
                is not None
            )

    def _postpone(self, item: Erasure, looked: int = 0, *, tried: bool = True) -> None:
        """Again in a minute, then ever more rarely, at least once a day; never given up."""
        pause = min(60 * 2 ** min(item.tries, 11), 86_400)
        with self._store._conn(write=True) as db:
            db.execute(
                "UPDATE drive_erasures SET tries = ?, lookups = lookups + ?, next_at = ? WHERE sequence = ?",
                (item.tries + tried, looked, self._store.clock() + pause, item.sequence),
            )
