"""A person's own folder in Google Drive, and where their new files go.

The service records which folder it is and puts files there with that person's
grant. Who may open it is set in Google Drive only.
"""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager
from dataclasses import dataclass

from .drive_erase import EraseBlocked, give_up_folders
from .drive_storage import (
    _API,
    _FIELDS,
    _FOLDER,
    _FOLDER_MARKER,
    DriveAccessError,
    DriveError,
    DriveStorage,
    _segment,
)

SCHEMA = """
CREATE TABLE account_places (
    account_id TEXT PRIMARY KEY NOT NULL REFERENCES human_accounts(id) ON DELETE CASCADE,
    root_id TEXT NOT NULL UNIQUE,
    ready INTEGER NOT NULL CHECK (ready IN (0, 1)),
    default_place TEXT NOT NULL DEFAULT 'shared' CHECK (default_place IN ('shared', 'own', 'ask')),
    CHECK (ready = 1 OR default_place = 'shared')
);
"""

SHARED, OWN, ASK = "shared", "own", "ask"
NAME = "Agent Artifacts"
_LINK = re.compile(
    r"(?:https://drive\.google\.com/(?:drive/(?:u/\d+/)?(?:mobile/)?folders/|open\?id=))?"
    r"([A-Za-z0-9_-]{10,256})(?:[/?#&].*)?"
)
_OWNER_FIELDS = _FIELDS + ",ownedByMe,shared"
_MAX_DEPTH = 100  # Google allows as many folders inside one another


class PlaceError(Exception):
    """A request the person can correct; ``code`` is for agents, the text for people."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def drive_link(kind: str, object_id: str | None) -> str:
    """The page in Google Drive where a person sets who may open a file or a folder; empty without one."""
    if object_id is None:
        return ""
    if kind == "file":
        return f"https://drive.google.com/file/d/{_segment(object_id)}/view"
    return f"https://drive.google.com/drive/folders/{_segment(object_id)}"


@dataclass(frozen=True)
class Places:
    default: str = SHARED
    own: str | None = None  # the folder's ID

    @property
    def own_url(self) -> str | None:
        return drive_link("folder", self.own) or None


class OwnFolders:
    NO_FOLDER = "This account has no folder of its own. The person adds it in the account."

    def __init__(
        self,
        connect: Callable[..., AbstractContextManager[sqlite3.Connection]],
        open_drive: Callable[..., AbstractContextManager[DriveStorage]],
        shared_root: str,
        pin_shared: Callable[[str], None],
        clock: Callable[[], float],
    ) -> None:
        """``pin_shared`` records the shared folder of the configuration, if that has not happened
        yet, before the first folder the service makes or takes."""
        self._conn, self._open, self._shared = connect, open_drive, shared_root
        self._pin_shared, self._clock = pin_shared, clock

    @property
    def shared_url(self) -> str:
        return drive_link("folder", self._shared)

    # Reading

    @staticmethod
    def _row(db: sqlite3.Connection, account_id: str) -> tuple[str, int, str] | None:
        return db.execute(
            "SELECT root_id, ready, default_place FROM account_places WHERE account_id = ?", (account_id,)
        ).fetchone()

    def places(self, account_id: str) -> Places:
        with self._conn() as db:
            row = self._row(db, account_id)
        return Places(row[2], row[0]) if row and row[1] else Places()

    def account_of(self, agent: str) -> str | None:
        with self._conn() as db:
            row = db.execute("SELECT account_id FROM account_agents WHERE agent = ?", (agent,)).fetchone()
        return row[0] if row else None

    def belongs(self, root: str, subject: str) -> bool:
        """Is this the own folder of the person with this Google account?"""
        with self._conn() as db:
            return bool(
                db.execute(
                    "SELECT 1 FROM account_places p JOIN human_accounts h ON h.id = p.account_id "
                    "WHERE p.root_id = ? AND h.google_subject = ?",
                    (root, subject),
                ).fetchone()
            )

    def movable(self, account_id: str, kind: str, item: str) -> tuple[str, str, int] | None:
        """The agent, title and number of files of this account's project, or its file outside a project."""
        sql = (
            "SELECT p.owner, p.title, (SELECT count(*) FROM visible_artifacts WHERE project = p.id) "
            "FROM active_projects p JOIN account_agents g ON g.agent = p.owner WHERE p.id = ? AND g.account_id = ?"
            if kind == "project"
            else "SELECT a.owner, COALESCE(a.title, a.name), 1 FROM active_artifacts a "
            "JOIN account_agents g ON g.agent = a.owner WHERE a.id = ? AND g.account_id = ? AND a.project IS NULL"
        )
        with self._conn() as db:
            return db.execute(sql, (item, account_id)).fetchone()

    def in_use(self, account_id: str) -> bool:
        with self._conn() as db:
            row = self._row(db, account_id)
            return row is not None and self._holds(db, row[0])

    def root_for_new(self, agent: str, place: str | None) -> str | None:
        """Where a new project, or a new file without one, goes; none for the shared folder."""
        account = self.account_of(agent)
        places = self.places(account) if account else Places()
        place = place or places.default
        if place == ASK:
            raise PlaceError(
                "place_required",
                "Ask the person where to save it: in the shared folder or in their own. "
                "Then repeat with place=shared or place=own.",
            )
        if place == OWN and places.own is None:
            raise PlaceError("no_own_folder", self.NO_FOLDER)
        return places.own if place == OWN else None

    # Choosing

    def set_default(self, account_id: str, place: str) -> Places:
        if place not in (SHARED, OWN, ASK):
            raise PlaceError("bad_request", "default_place is shared, own or ask")
        with self._conn(write=True) as db:
            row = self._row(db, account_id)
            if row and row[1]:
                db.execute("UPDATE account_places SET default_place = ? WHERE account_id = ?", (place, account_id))
            elif place != SHARED:
                raise PlaceError("no_own_folder", "Add your own folder first.")
        return self.places(account_id)

    def create(self, account_id: str, subject: str) -> Places:
        """A new folder in the person's My Drive. Its ID is recorded before Google is asked to make
        it, so a lost answer leads to the same folder, not to another."""
        self._pin_shared(subject)
        with self._open(subject) as drive:
            with self._conn() as db:
                row = self._row(db, account_id)
            if row is None:
                folder = drive.generate_file_id()
                with self._conn(write=True) as db:
                    db.execute(
                        "INSERT INTO account_places (account_id, root_id, ready) VALUES (?, ?, 0) "
                        "ON CONFLICT(account_id) DO NOTHING",
                        (account_id, folder),
                    )
                    row = self._row(db, account_id)
            folder, ready, _ = row
            if ready:
                raise PlaceError("own_folder_exists", "You already have a folder here.")
            data = self._look(drive, folder)
            if data is None:
                try:
                    data = self._make(drive, folder)
                except DriveError:
                    # A lost answer, or the same request made twice at once.
                    data = self._look(drive, folder)
                    if data is None:
                        raise
            self._check(drive, data, folder)
            with self._conn(write=True) as db:
                kept = db.execute(
                    "UPDATE account_places SET ready = 1 WHERE account_id = ? AND root_id = ?", (account_id, folder)
                ).rowcount
            if not kept:
                raise PlaceError("own_folder_exists", "Your folder was changed at the same time.")
        return self.places(account_id)

    @staticmethod
    def _make(drive: DriveStorage, folder: str) -> dict:
        response = drive._request(
            "POST",
            _API,
            params={"supportsAllDrives": "true", "fields": _OWNER_FIELDS},
            json={"id": folder, "name": NAME, "mimeType": _FOLDER},
        )
        try:
            return drive._json(response)
        finally:
            response.close()

    def use(self, account_id: str, subject: str, link: str) -> bool:
        """A folder the person has. Returns whether other people can open it already."""
        match = _LINK.fullmatch(link.strip())
        if match is None:
            raise PlaceError("bad_link", "This is not a link to a Google Drive folder.")
        folder = match[1]
        self._pin_shared(subject)
        with self._open(subject) as drive:
            data = self._look(drive, folder)
            if data is None:
                raise PlaceError("folder_refused", "Google Drive could not open this folder with your account.")
            self._check(drive, data, folder)
            with self._conn(write=True) as db:
                row = self._row(db, account_id)
                if row and row[0] == folder:
                    db.execute("UPDATE account_places SET ready = 1 WHERE account_id = ?", (account_id,))
                    return data.get("shared") is True
                default = row[2] if row else SHARED
                self._release(db, account_id)
                try:
                    db.execute("INSERT INTO account_places VALUES (?, ?, 1, ?)", (account_id, folder, default))
                except sqlite3.IntegrityError:
                    raise PlaceError("folder_refused", "This folder is already somebody's own folder here.") from None
        return data.get("shared") is True

    def forget(self, account_id: str) -> None:
        """Stop using the own folder; it stays in Google Drive."""
        with self._conn(write=True) as db:
            self._release(db, account_id)

    @staticmethod
    def _holds(db: sqlite3.Connection, root: str) -> bool:
        return bool(
            db.execute(
                "SELECT 1 FROM projects WHERE drive_root = ?1 UNION ALL SELECT 1 FROM drive_names n "
                "JOIN drive_refs r ON r.artifact_id = n.artifact_id "
                "JOIN drive_folders f ON f.folder_id = n.folder_id WHERE f.root_id = ?1 "
                "UNION ALL SELECT 1 FROM drive_moves WHERE new_root_id = ?1 "
                "UNION ALL SELECT 1 FROM drive_project_moves WHERE new_root = ?1 LIMIT 1",
                (root,),
            ).fetchone()
        )

    def _release(self, db: sqlite3.Connection, account_id: str) -> None:
        row = self._row(db, account_id)
        if row is None:
            return
        root = row[0]
        if self._holds(db, root):
            raise PlaceError("own_folder_in_use", "Move or delete what is in your folder first.")
        (subject,) = db.execute("SELECT google_subject FROM human_accounts WHERE id = ?", (account_id,)).fetchone()
        try:
            give_up_folders(db, root, subject, self._clock())
        except EraseBlocked:
            raise PlaceError(
                "own_folder_in_use", "A file is being saved in your folder, or was not long ago. Try again in an hour."
            ) from None
        db.execute("DELETE FROM account_places WHERE account_id = ?", (account_id,))

    # Checking

    def _look(self, drive: DriveStorage, folder: str, fields: str = _OWNER_FIELDS) -> dict | None:
        try:
            response = drive._request(
                "GET", f"{_API}/{_segment(folder)}", params={"supportsAllDrives": "true", "fields": fields}
            )
        except DriveAccessError as exc:
            if exc.status in (403, 404):
                return None
            raise
        try:
            return drive._json(response)
        finally:
            response.close()

    def _above(self, drive: DriveStorage, data: dict | None) -> Iterator[str]:
        """The folders around one, from the nearest, as far as this person can see."""
        for _ in range(_MAX_DEPTH):
            parents = data.get("parents") if data else None
            if not isinstance(parents, list) or not parents:
                return
            yield parents[0]
            data = self._look(drive, parents[0], "id,parents")
        raise PlaceError("folder_refused", "This folder is too deep in Google Drive.")

    def _check(self, drive: DriveStorage, data: dict, folder: str) -> None:
        caps, props = data.get("capabilities"), data.get("appProperties")
        if data.get("id") != folder or data.get("mimeType") != _FOLDER or data.get("trashed") is not False:
            raise PlaceError("folder_refused", "This link does not lead to a folder.")
        if (
            data.get("driveId") is not None
            or data.get("ownedByMe") is not True
            or not data.get("parents")  # My Drive itself
            or not isinstance(caps, dict)
            or caps.get("canAddChildren") is not True
            or caps.get("canListChildren") is not True
        ):
            raise PlaceError("folder_refused", "Choose a folder in My Drive that belongs to you.")
        with self._conn() as db:
            roots = {row[0] for row in db.execute("SELECT root_id FROM account_places WHERE root_id <> ?", (folder,))}
        roots.add(self._shared)
        if (
            folder in roots
            or (isinstance(props, dict) and _FOLDER_MARKER in props)
            or any(parent in roots for parent in self._above(drive, data))
            or any(parent == folder for parent in self._above(drive, self._look(drive, self._shared, "id,parents")))
        ):
            raise PlaceError("folder_refused", "This folder is used here already, or is inside or around one that is.")
