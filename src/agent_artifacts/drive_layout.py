"""An opt-in Drive tree: in each root, one managed child folder per project or unfiled scope.

A root is the shared folder of the configuration or a person's own folder. A
project is in one root with all its files; files without a project have a folder
in each.
"""

from __future__ import annotations

import json
import re
import sqlite3
import unicodedata
from collections.abc import Callable
from pathlib import PurePath

from .drive_storage import DriveAccessError, DriveStorage

UNFILED = "unfiled"
UNFILED_NAME = "Без проекта"

SCHEMA = (
    "CREATE TABLE drive_folders (scope TEXT PRIMARY KEY, root_id TEXT NOT NULL, "
    "folder_id TEXT NOT NULL UNIQUE, name TEXT NOT NULL, name_key TEXT NOT NULL UNIQUE, "
    "ready INTEGER NOT NULL CHECK(ready IN (0, 1)))",
    "CREATE TABLE drive_names (artifact_id TEXT PRIMARY KEY, "
    "folder_id TEXT NOT NULL REFERENCES drive_folders(folder_id), "
    "preferred TEXT NOT NULL, name TEXT NOT NULL, name_key TEXT NOT NULL, UNIQUE(folder_id, name_key))",
)


# Version 29: names and the folder for files without a project are per root.
ROOTS_SCHEMA = """
CREATE TABLE drive_folders_new (
    scope TEXT NOT NULL,
    root_id TEXT NOT NULL,
    folder_id TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    name_key TEXT NOT NULL,
    ready INTEGER NOT NULL CHECK(ready IN (0, 1)),
    PRIMARY KEY (root_id, scope),
    UNIQUE (root_id, name_key)
);
INSERT INTO drive_folders_new SELECT scope, root_id, folder_id, name, name_key, ready FROM drive_folders;
DROP TABLE drive_folders;
ALTER TABLE drive_folders_new RENAME TO drive_folders;
CREATE UNIQUE INDEX drive_folders_project ON drive_folders(scope) WHERE scope <> 'unfiled';
CREATE TABLE drive_project_renames_new (
    project_id TEXT PRIMARY KEY REFERENCES projects(id) ON DELETE RESTRICT,
    operation_id TEXT NOT NULL UNIQUE,
    root_id TEXT NOT NULL,
    folder_id TEXT NOT NULL UNIQUE,
    old_title TEXT NOT NULL,
    new_title TEXT NOT NULL,
    old_name TEXT NOT NULL,
    new_name TEXT NOT NULL,
    new_name_key TEXT NOT NULL,
    sent INTEGER NOT NULL DEFAULT 0 CHECK (sent IN (0, 1)),
    UNIQUE (root_id, new_name_key)
);
INSERT INTO drive_project_renames_new SELECT project_id, operation_id, root_id, folder_id, old_title, new_title,
    old_name, new_name, new_name_key, sent FROM drive_project_renames;
DROP TABLE drive_project_renames;
ALTER TABLE drive_project_renames_new RENAME TO drive_project_renames;
ALTER TABLE projects ADD COLUMN drive_root TEXT;
"""


def project_scope(project_id: str | None) -> str:
    return f"p-{project_id}" if project_id else UNFILED


def _key(name: str) -> str:
    return unicodedata.normalize("NFC", name.casefold())


def _label(name: str) -> str:
    text = " ".join(unicodedata.normalize("NFC", name).split())
    text = re.sub(r"[/\\]+", "–", text).strip(" .")
    return text[:160].rstrip() or "Untitled"


def display_name(title: str, filename: str) -> str:
    """Use the readable title and keep the source extension, once."""
    suffix = PurePath(filename).suffix
    stem = title[: -len(suffix)] if suffix and title.casefold().endswith(suffix.casefold()) else title
    return _label(stem) + suffix


def _available_name(preferred: str, stable: str, occupied: Callable[[str], bool], *, blob=False) -> str:
    if not occupied(_key(preferred)):
        return preferred
    extension = PurePath(preferred).suffix if blob else ""
    stem = preferred[: -len(extension)] if extension else preferred
    for length in (8, 12, 22):
        name = f"{stem} · {stable[:length]}{extension}"
        if not occupied(_key(name)):
            return name
    # The desired names are user text, including the suffix. Do not give up
    # uniqueness just because a person chose one of our suggested names.
    for number in range(2, 100):
        name = f"{stem} · {stable} ({number}){extension}"
        if not occupied(_key(name)):
            return name
    raise DriveAccessError("no available Drive display name")


def folder_name_taken(db: sqlite3.Connection, root_id: str, key: str, *, besides: str | None = None) -> bool:
    """Is this name of a folder under the root in use or kept for a rename or a move that is under way?"""
    return key == _key(UNFILED_NAME) or bool(
        db.execute(
            "SELECT 1 FROM drive_folders WHERE root_id = ?1 AND name_key = ?2 AND folder_id IS NOT ?3 "
            "UNION ALL SELECT 1 FROM drive_project_renames WHERE root_id = ?1 AND new_name_key = ?2 "
            "UNION ALL SELECT 1 FROM drive_project_moves WHERE new_root = ?1 AND name_key = ?2 LIMIT 1",
            (root_id, key, besides),
        ).fetchone()
    )


def require_settled(db: sqlite3.Connection, *projects: str | None) -> None:
    """Nothing is written into a project while its folder is on the way to another root."""
    from .store import DriveConflict

    for project in projects:
        if db.execute("SELECT 1 FROM drive_project_moves WHERE project_id = ?", (project,)).fetchone():
            raise DriveConflict("the project is being moved to another folder")


def require_own_root(db: sqlite3.Connection, root_id: str) -> None:
    """In the transaction that records something under a person's own folder: is it still one? The
    person may have changed it since the root was read."""
    from .store import DriveConflict

    if not db.execute("SELECT 1 FROM account_places WHERE root_id = ? AND ready = 1", (root_id,)).fetchone():
        raise DriveConflict("the person's own folder has changed")


class DriveLayout:
    def __init__(self, connect) -> None:
        self._conn = connect

    def folder(self, drive: DriveStorage, scope: str, preflight) -> str:
        root_id = drive.folder_id

        def find(db):
            return db.execute(
                "SELECT root_id, folder_id, ready FROM drive_folders WHERE scope = ? AND (root_id = ? OR scope <> ?)",
                (scope, root_id, UNFILED),
            ).fetchone()

        with self._conn() as db:
            row = find(db)
        created = False
        if row is None:
            # Reserve an ID remotely, but do not hold the database write lock.
            folder_id = drive.generate_file_id()
            with self._conn(write=True) as db:
                preflight(db)
                if drive.personal:
                    require_own_root(db, root_id)
                row = find(db)
                if row is None:
                    title = (
                        UNFILED_NAME
                        if scope == UNFILED
                        else db.execute(
                            "SELECT title FROM visible_projects WHERE id = ?",
                            (scope[2:],),
                        ).fetchone()[0]
                    )  # preflight checked the live, owned project

                    label = (
                        title
                        if scope == UNFILED
                        else _available_name(_label(title), scope[2:], lambda key: folder_name_taken(db, root_id, key))
                    )
                    db.execute(
                        "INSERT INTO drive_folders (scope, root_id, folder_id, name, name_key, ready) "
                        "VALUES (?, ?, ?, ?, ?, 0)",
                        (scope, root_id, folder_id, label, _key(label)),
                    )
                    row = (root_id, folder_id, 0)
                    created = True
        root, folder_id, ready = row
        if root != root_id:
            raise DriveAccessError("configured Drive root does not match existing project folders")
        if created:
            drive.create_managed_folder(folder_id, label, scope)
        elif not ready:
            # A lost response is resolved only by a verified read. Never
            # repeat CREATE or allocate another folder on a missing response.
            drive.check_managed_folder(folder_id, scope)
        if not ready:
            with self._conn(write=True) as db:
                db.execute("UPDATE drive_folders SET ready = 1 WHERE folder_id = ?", (folder_id,))
        return folder_id

    def project_access(self, project_id: str) -> tuple[str | None, str | None, str | None]:
        """For a check of who may see the project's titles: its folder, none until Drive confirmed it, for
        no file is there before that; the root that folder is under; and for a project of an own folder
        without one yet, its owner's subject."""
        with self._conn() as db:
            row = db.execute(
                "SELECT f.folder_id, f.root_id, CASE WHEN p.drive_root IS NOT NULL THEN COALESCE(h.google_subject, '') "
                "END FROM projects p LEFT JOIN drive_folders f ON f.scope = 'p-' || p.id AND f.ready = 1 "
                "LEFT JOIN account_agents g ON g.agent = p.owner LEFT JOIN human_accounts h ON h.id = g.account_id "
                "WHERE p.id = ?",
                (project_id,),
            ).fetchone()
        return row or (None, None, None)

    def roots(self, kind: str, ids: list[str]) -> dict[str, tuple[str | None, str | None]]:
        """Of each of these files or projects that is in Drive or will be: its root, none for the shared folder's
        projects and its oldest files; and its own ID in Drive, none for a project without a folder yet."""
        sql = (
            "SELECT p.id, p.drive_root, f.folder_id FROM projects p LEFT JOIN drive_folders f "
            "ON f.scope = 'p-' || p.id AND f.ready = 1 WHERE p.id IN (SELECT value FROM json_each(?))"
            if kind == "project"
            else "SELECT r.artifact_id, f.root_id, r.file_id FROM drive_refs r "
            "LEFT JOIN drive_names n USING (artifact_id) LEFT JOIN drive_folders f USING (folder_id) "
            "WHERE r.artifact_id IN (SELECT value FROM json_each(?))"
        )
        with self._conn() as db:
            return {row[0]: (row[1], row[2]) for row in db.execute(sql, (json.dumps(ids),))}

    def root_of_file(self, artifact_id: str) -> str | None:
        """The root a file in Drive is under; none for the shared folder's oldest files, kept right in it."""
        with self._conn() as db:
            row = db.execute(
                "SELECT f.root_id FROM drive_names n JOIN drive_folders f ON f.folder_id = n.folder_id "
                "WHERE n.artifact_id = ?",
                (artifact_id,),
            ).fetchone()
        return row[0] if row else None

    def root_of_project(self, project_id: str) -> str | None:
        """The person's own folder the project is in; none for the shared folder."""
        with self._conn() as db:
            row = db.execute("SELECT drive_root FROM projects WHERE id = ?", (project_id,)).fetchone()
        return row[0] if row else None

    def reserve_name(self, artifact_id: str, folder_id: str, preferred: str) -> str:
        from .store import DriveConflict

        with self._conn(write=True) as db:
            if not db.execute("SELECT 1 FROM drive_folders WHERE folder_id = ?", (folder_id,)).fetchone():
                raise DriveConflict("the folder was given up while the file was on its way")

            def occupied(key: str) -> bool:
                return bool(
                    db.execute(
                        "SELECT 1 FROM drive_names WHERE folder_id=? AND name_key=?", (folder_id, key)
                    ).fetchone()
                    or db.execute(
                        "SELECT 1 FROM drive_renames WHERE folder_id=? AND new_name_key=?", (folder_id, key)
                    ).fetchone()
                    or db.execute(
                        "SELECT 1 FROM drive_moves WHERE new_folder=? AND new_name_key=?", (folder_id, key)
                    ).fetchone()
                )

            name = _available_name(preferred, artifact_id, occupied, blob=True)
            db.execute(
                "INSERT INTO drive_names VALUES (?, ?, ?, ?, ?)", (artifact_id, folder_id, preferred, name, _key(name))
            )
            return name

    def release_unused_name(self, artifact_id: str) -> None:
        with self._conn(write=True) as db:
            db.execute(
                "DELETE FROM drive_names WHERE artifact_id = ? AND NOT EXISTS "
                "(SELECT 1 FROM drive_attempts WHERE artifact_id = ?) AND NOT EXISTS "
                "(SELECT 1 FROM drive_refs WHERE artifact_id = ?)",
                (artifact_id,) * 3,
            )
