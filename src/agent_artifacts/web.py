"""HTTP routes: the agent API under /api/v1, the viewer under /a, project
pages under /p, invites under /join. The HTML itself is in pages.py, the
admin API in admin.py, comments in comments.py."""

from __future__ import annotations

import asyncio
import functools
import hashlib
import hmac
import html
import json
import logging
import math
import re
import tempfile
import time
import unicodedata
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractContextManager, asynccontextmanager, suppress
from pathlib import Path
from typing import BinaryIO
from urllib.parse import quote, urlsplit

from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.convertors import StringConvertor, register_url_convertor
from starlette.datastructures import MutableHeaders, UploadFile
from starlette.middleware import Middleware
from starlette.requests import Request
from starlette.responses import (
    FileResponse,
    HTMLResponse,
    JSONResponse,
    RedirectResponse,
    Response,
    StreamingResponse,
)
from starlette.routing import Mount, Route, request_response
from starlette.staticfiles import StaticFiles

from . import drive_calls, kinds, pages
from .account_pages import AccountPages
from .admin import admin_routes
from .agent_oauth import AgentOAuth
from .api import (
    ApiError,
    bearer,
    error,
    iso,
    item_owner,
    json_body,
    on_api_error,
    require_account,
    require_agent,
    user_json,
)
from .archive import READ_ONLY, ArchiveError
from .comments import _workspace_author, comment_routes, one_line
from .config import Config, normal_host
from .credentials import hash_key
from .drive_destination import DriveDestination, DriveDestinationError, DriveDestinationStore
from .drive_erase import DriveErasures
from .drive_grants import WorkspaceDriveGrants
from .drive_layout import project_scope
from .drive_moves import DriveMoves
from .drive_project_moves import DriveProjectMoves, Moved, ProjectNotMovable
from .drive_project_rename import DriveProjectRenames, ProjectRename
from .drive_rename import DriveRenames, Rename
from .drive_storage import (
    DriveAccessError,
    DriveCapacityError,
    DriveError,
    DriveReadControl,
    DriveRevision,
    DriveStorage,
    DriveUploadLimitError,
)
from .google_oidc import GoogleOIDC
from .own_folder import OWN, SHARED, OwnFolders, PlaceError, Places, drive_link
from .review_report_routes import report_routes
from .review_submissions import pending_closures, pending_notes
from .storage import DiskStorage
from .store import (
    ID_RE,
    TOKEN_RE,
    Artifact,
    DriveArtifactError,
    DriveConflict,
    DriveRetentionBlocked,
    NameTaken,
    NoSuchItem,
    NoSuchProject,
    Project,
    QuotaExceeded,
    RevisionConflict,
    SectionWithoutProject,
    StorageFull,
    Store,
    TooMany,
)
from .version_history import read_version_history, read_version_index, record_version_dates
from .workspace_auth import ACCOUNT_ENTRY_PATHS, WorkspaceAuth, WorkspaceAuthStore, same_origin
from .workspace_drive import DriveGrantRequired, WorkspaceDrive

PURGE_INTERVAL_SECONDS = 600
_DRIVE_READ_BUDGET_SECONDS = 30.0
_PROJECT_ACCESS_SECONDS = 60
_ARCHIVE_INTERVAL_SECONDS = 1  # Archive.EARLY_SECONDS has room for it
_ERASE_INTERVAL_SECONDS = 5
_SETTLE_INTERVAL_SECONDS = 60


class _ArtifactId(StringConvertor):
    regex = ID_RE


register_url_convertor("artifact_id", _ArtifactId())


class _InviteToken(StringConvertor):
    regex = TOKEN_RE


register_url_convertor("invite_token", _InviteToken())
# Multipart framing around the file; the file itself is checked exactly later.
FORM_OVERHEAD_BYTES = 64 * 1024
# Upload fields besides the file: name and title, then project, section and place.
MAX_FORM_FIELDS = 5
MAX_TITLE = 200  # a file's or a project's
MAX_SECTION = 64


def create_app(
    config: Config,
    store: Store | None = None,
    *,
    drive: DriveStorage | None = None,
) -> Starlette:
    if drive is not None and (config.workspace is None or config.drive is not None):
        raise ValueError("injected Drive is only for Workspace without configured Drive routing")
    store = store or Store(
        config.data_dir,
        max_total_bytes=config.max_total_bytes,
        user_quota_bytes=config.user_quota_bytes,
        ttl_seconds=config.ttl_seconds,
        storage=DiskStorage(config.data_dir),
    )
    if config.workspace is None and store.has_drive_artifacts():
        raise ValueError("Drive-backed artifacts require Workspace authentication")
    destination = (
        DriveDestination.from_config(config.drive, config.workspace, config.public_url)
        if config.drive is not None and config.workspace is not None
        else None
    )
    destination_store = DriveDestinationStore(store._conn)
    destination_store.check(destination)
    grants = None
    delegated = None
    if config.workspace is not None and destination is not None:
        grants = WorkspaceDriveGrants(config.data_dir, config.workspace)
        delegated = WorkspaceDrive(
            config.workspace,
            grants,
            folder_id=destination.folder_id,
            folder_kind=destination.folder_kind,
            max_bytes=config.max_file_bytes,
            check_destination=functools.partial(destination_store.check, destination),
        )

    def as_json(a: Artifact, agent: str) -> dict:
        body = {
            "id": a.id,
            "url": f"{config.public_url}/a/{a.id}",
            "name": a.name,
            "title": a.title,
            "project": a.project,
            "section": a.section,
            "order": a.order,
            "type": a.kind,
            "size": a.size,
            "created_at": iso(a.created_at),
            "updated_at": iso(a.updated_at),
            "revision": a.revision,
            "expires_at": iso(a.expires_at),
            "comments": a.comments,
            "open_comments": a.open_comments,
        }
        if a.version_id is not None:
            body["version_url"] = f"{config.public_url}/a/{a.id}/versions/{a.version_id}"
        if a.owner != agent:
            body["agent"] = a.owner  # a peer's file, listed because it is the same account's
        if a.archived_at is not None:
            body["archived_at"] = iso(a.archived_at)
        return body

    def project_json(p: Project, agent: str) -> dict:
        body = {
            "id": p.id,
            "url": f"{config.public_url}/p/{p.id}",
            "title": p.title,
            "created_at": iso(p.created_at),
            "files": p.files,
            "used_bytes": p.used_bytes,
        }
        if p.owner != agent:
            body["agent"] = p.owner
        if p.archived_files:
            body["archived_files"] = p.archived_files
        if p.archived_at is not None:
            body["archived_at"] = iso(p.archived_at)
        return body

    async def set_archived(kind: str, item_id: str, owner: str, data: dict) -> None:
        """Into the archive or out of it, as ``data`` says; a refusal as an API error."""
        if len(data) != 1 or type(data["archived"]) is not bool:
            raise ApiError(400, "bad_request", "Send archived on its own, true or false.")
        change = store.archive.put if data["archived"] else store.archive.restore
        try:
            found = await run_in_threadpool(change, kind, item_id, owner=owner)
        except ArchiveError as exc:
            raise ApiError(409, exc.code, exc.message) from None
        if not found:
            raise ApiError(404, "not_found", f"no such {kind}")

    async def require_active(kind: str, item_id: str) -> None:
        if await run_in_threadpool(store.archive.holds, kind, item_id):
            raise ApiError(409, "archived", READ_ONLY)

    def pin_shared(subject: str) -> None:
        assert delegated is not None and destination is not None
        if not destination_store.check(destination):
            with delegated.open(subject) as shared:
                shared.validate_folder()
            destination_store.pin(destination)

    own_folders = None
    if delegated is not None and destination is not None:
        own_folders = OwnFolders(store._conn, delegated.open, destination.folder_id, pin_shared, store.clock)

    def with_places(kind: str, bodies: list[dict]) -> list[dict]:
        """Say of each file or project which of the two folders in Google Drive it is in."""
        if destination is not None:
            roots = store.drive_layout.roots(kind, [body["id"] for body in bodies])
            for body in bodies:
                if body["id"] in roots:
                    body["place"] = SHARED if roots[body["id"]][0] in (None, destination.folder_id) else OWN
        return bodies

    async def placed(kind: str, body: dict) -> dict:
        return (await run_in_threadpool(with_places, kind, [body]))[0]

    def own_access(kind: str, item_id: str, subject: str) -> str | None:
        """Where this person sets who may open a file or project of their own folder, empty
        while nothing of it is in Drive; none for anything else."""
        root, object_id = store.drive_layout.roots(kind, [item_id]).get(item_id, (None, None))
        if own_folders is None or root is None or not own_folders.belongs(root, subject):
            return None
        return drive_link(kind, object_id)

    def root_for_new(agent: str, place: str | None) -> str | None:
        if own_folders is None:
            if place is not None:
                raise ApiError(400, "bad_request", "place is for files in Google Drive")
            return None
        try:
            return own_folders.root_for_new(agent, place)
        except PlaceError as exc:
            raise place_refused(exc) from None

    def place_refused(exc: PlaceError) -> ApiError:
        return ApiError(409, exc.code, str(exc), account_url=config.public_url + "/account")

    def linked_subject(agent: str, credential_hash: str) -> str:
        subject = store.accounts.google_subject_for_agent(agent, credential_hash)
        if subject is None:
            raise ApiError(
                403,
                "drive_account_required",
                "Link this agent to your Workspace account.",
                account_url=config.public_url + "/account",
            )
        return subject

    async def erasing_subject(request: Request, agent: str) -> str | None:
        """Whose Google account erases the caller's files in Drive, if it may now."""
        if delegated is None or config.drive_read_only:
            return None
        return await run_in_threadpool(store.accounts.google_subject_for_agent, agent, hash_key(bearer(request)))

    def cannot_erase() -> Response:
        if delegated is None:
            return error(409, "retention_unresolved", "Files in Google Drive cannot be deleted here.")
        if config.drive_read_only:
            return error(503, "drive_read_only", "Google Drive writes are paused.")
        return error(
            403,
            "drive_account_required",
            "Link this agent to your Workspace account.",
            account_url=config.public_url + "/account",
        )

    def file_root(artifact_id: str) -> str | None:
        return store.drive_layout.root_of_file(artifact_id)

    def put_delegated(source, *, owner: str, credential_hash: str, agent: str, place: str | None = None, **fields):
        assert delegated is not None and destination is not None
        subject = linked_subject(agent, credential_hash)
        if fields.get("artifact_id") is not None:
            root = file_root(fields["artifact_id"])
        elif fields.get("project") is None:
            root = root_for_new(agent, place)
        else:
            root = store.drive_layout.root_of_project(fields["project"])
            if place is not None and place != (OWN if root else SHARED):
                raise ApiError(409, "place_mismatch", "The project is in the other folder; its files are saved there.")
        if root is not None:
            pin_shared(subject)
        with delegated.open(subject, root=root) as storage:
            if not destination_store.check(destination):
                storage.validate_folder()
                destination_store.pin(destination)
            return store.put_drive(storage, source, owner=owner, **fields)

    erasures = DriveErasures(store, delegated.open) if delegated is not None else None
    renames = DriveRenames(store)
    project_renames = DriveProjectRenames(store)
    moves = DriveMoves(store)
    project_moves, settle_moves = None, ()
    if delegated is not None and destination is not None:
        project_moves = DriveProjectMoves(store, delegated.open, delegated.beside, destination.folder_id)
        settle_files = functools.partial(moves.settle_due, delegated.open, delegated.beside)
        settle_moves = (project_moves.settle_due, settle_files)

    def own_root(owner: str, place: str) -> str | None:
        """The folder of this agent's person for ``place``; none for the shared folder."""
        assert own_folders is not None
        if place == SHARED:
            return None
        account = own_folders.account_of(owner)
        root = own_folders.places(account).own if account else None
        if root is None:
            raise PlaceError("no_own_folder", own_folders.NO_FOLDER)
        return root

    def require_movable() -> None:
        if destination is None or destination.folder_kind != "my-drive":
            raise PlaceError(
                "move_unavailable", "With a Shared Drive nothing can be moved between the two folders yet."
            )

    def move_file(artifact_id: str, owner: str, subject: str, changes: dict) -> Moved | None:
        """Into another project, out of one, or with ``place`` into the other folder in Google Drive."""
        assert delegated is not None and destination is not None
        root = file_root(artifact_id) or destination.folder_id
        if changes["project"] is not None:
            target = store.drive_layout.root_of_project(changes["project"]) or destination.folder_id
        elif "place" in changes:
            target = own_root(owner, changes["place"]) or destination.folder_id
        else:
            target = root
        if target != root:
            require_movable()
        with delegated.open(subject, root=root) as storage:
            return moves.move(storage, artifact_id, owner, changes, delegated.beside(storage, target))

    def move_project(project_id: str, owner: str, subject: str, place: str) -> Moved | None:
        """With all its files, into the shared folder or the person's own one."""
        assert project_moves is not None
        require_movable()
        try:
            moved = project_moves.move(project_id, owner, subject, own_root(owner, place))
        except ProjectNotMovable:
            raise PlaceError(
                "project_not_movable", "Some files of this project are not in its Google Drive folder: they would stay."
            ) from None
        finally:
            allowed_projects.clear()  # other people can open its folder now
        return moved

    movable = destination is not None and destination.folder_kind == "my-drive" and not config.drive_read_only

    def move_in_account(kind: str, item: str, owner: str, subject: str, place: str) -> Moved | None:
        if kind == "project":
            return move_project(item, owner, subject, place)
        return move_file(item, owner, subject, {"project": None, "place": place})

    def move_delegated(artifact_id: str, owner: str, credential_hash: str, changes: dict, agent: str) -> Moved | None:
        return move_file(artifact_id, owner, linked_subject(agent, credential_hash), changes)

    def wanted_place(artifact: Artifact | None, owner: str, changes: dict) -> dict:
        """Of a file's ``place``, what is left to do: a file of a project is where the project is."""
        place = changes.pop("place")
        if artifact is None:
            raise ApiError(409, "not_in_drive", "This file is not in Google Drive.")
        target = changes.get("project", artifact.project)
        if target is not None:
            if place != (OWN if store.drive_layout.root_of_project(target) else SHARED):
                raise ApiError(
                    409,
                    "place_mismatch",
                    "A project is in one folder with all its files. Move the project, or take the file out of it.",
                )
            return changes
        here = file_root(artifact.id) or destination.folder_id
        if artifact.project is None and here == (own_root(owner, place) or destination.folder_id):
            return changes
        return changes | {"project": None, "place": place}

    async def moved_json(kind: str, body: dict, moved: Moved) -> dict:
        return await placed(kind, body) | ({"shared_directly": moved.shared_directly} if moved.into_own else {})

    def rename_delegated(artifact_id: str, owner: str, credential_hash: str, title: str, agent: str) -> Artifact | None:
        assert delegated is not None
        subject = linked_subject(agent, credential_hash)
        operation = renames.prepare(artifact_id, owner, title)
        if not isinstance(operation, Rename):
            return operation
        try:
            with delegated.open(subject, root=file_root(artifact_id)) as drive_storage:
                return renames.execute(drive_storage, operation, owner)
        except (DriveConflict, DriveError):
            renames.discard_unsent(operation)
            raise

    def rename_project_delegated(
        project_id: str, owner: str, credential_hash: str, title: str, agent: str
    ) -> Project | None:
        assert delegated is not None
        operation = project_renames.prepare(project_id, owner, title)
        if not isinstance(operation, ProjectRename):
            return operation
        try:
            if config.drive_read_only:
                raise ApiError(503, "drive_read_only", "Google Drive writes are paused.")
            with delegated.open(linked_subject(agent, credential_hash), root=operation.root_id) as storage:
                return project_renames.execute(storage, operation, owner)
        except (ApiError, DriveConflict, DriveError):
            project_renames.discard_unsent(operation)
            raise

    async def save(
        request: Request,
        agent: str,
        artifact_id: str | None,
        *,
        use_drive: bool,
        if_revision: str | None = None,
        idempotency_key: str | None = None,
        owner: str | None = None,
    ) -> Response:
        # ``agent`` is who calls; ``owner`` whose file it is (a peer's, when replacing).
        owner = owner or agent
        if use_drive and config.drive_read_only:
            return error(503, "drive_read_only", "Google Drive writes are paused.")
        if use_drive and drive is None and delegated is None:
            return error(503, "storage_unavailable", "storage is temporarily unavailable")
        length = request.headers.get("content-length")
        if length is None or not length.isdigit():
            return error(411, "bad_request", "Content-Length is required")
        if int(length) > config.max_file_bytes + FORM_OVERHEAD_BYTES:
            return error(413, "too_large", f"limit is {config.max_file_bytes} bytes")
        try:
            form = await request.form(max_files=1, max_fields=MAX_FORM_FIELDS, max_part_size=4096)
        except Exception:  # starlette raises several types for a malformed body
            return error(400, "bad_request", "expected multipart/form-data")
        claimed = None
        try:
            upload = form.get("file")
            if not isinstance(upload, UploadFile):
                return error(400, "bad_request", "multipart field 'file' is required")
            size = upload.size or 0
            if size > config.max_file_bytes:
                return error(413, "too_large", f"limit is {config.max_file_bytes} bytes")
            title_field = form.get("title")
            title = None if title_field is None else _title(title_field)
            project_field, section_field = form.get("project"), form.get("section")
            project = None if project_field is None else _project_id(project_field)
            if project is not None:
                # A file lives with its project's owner; across agents of one account that is the peer.
                project_owner = await item_owner(store, agent, "project", project)
                await require_active("project", project)
                if artifact_id is None:
                    owner = project_owner
                elif project_owner != owner:
                    return error(409, "project_owner_mismatch", "a file can only move into a project of its own owner")
            section = None if section_field is None else _title(section_field, "section")
            place = form.get("place")
            if place is not None and (artifact_id is not None or delegated is None or place not in (SHARED, OWN)):
                return error(400, "bad_request", "place is shared or own, for a new file in Google Drive")
            name_field = form.get("name")
            raw_name = name_field if isinstance(name_field, str) and name_field else upload.filename
            try:
                name = kinds.clean_name(raw_name or "")
                kind = kinds.detect(name, await upload.read(64 * 1024))
            except kinds.KindError as e:
                return error(415, e.code, str(e))
            if kind.name in ("md", "txt") and size > kinds.MAX_TEXT_BYTES:
                return error(413, "too_large", "Markdown and text are limited to 2 MB; use .zip")
            await upload.seek(0)
            if idempotency_key is not None:
                key_hash = hash_key(idempotency_key)
                fingerprint = await run_in_threadpool(
                    _fingerprint,
                    upload.file,
                    [upload.filename, name_field, title_field, project_field, section_field]
                    + ([place] if place else []),  # without one, the same request as before places
                )
                for _ in range(300):  # another request with this key may still be running
                    seen = await run_in_threadpool(store.claim_upload_key, agent, key_hash, fingerprint)
                    if seen is None:
                        claimed = key_hash
                        break
                    if seen[0] != fingerprint:
                        return error(409, "idempotency_key_reused", "this Idempotency-Key was used for another request")
                    if seen[1] is not None:  # the first request is done: answer as it did
                        first_owner = await item_owner(store, agent, "artifact", seen[1])
                        first = await run_in_threadpool(store.get, seen[1], owner=first_owner)
                        if first is None:
                            return error(404, "not_found", "no such artifact")
                        return JSONResponse(await placed("file", as_json(first, agent)), status_code=201)
                    await asyncio.sleep(0.1)
                else:
                    return error(409, "idempotency_in_progress", "the first request with this key is still running")
            try:
                put = store.put
                if use_drive:
                    if delegated is None:
                        put = functools.partial(store.put_drive, drive)
                    else:
                        put = functools.partial(
                            put_delegated, credential_hash=store.agent_key_hash(agent), agent=agent, place=place
                        )
                artifact = await _stored(
                    put,
                    upload.file,
                    owner=owner,
                    uploaded_by=agent,
                    name=name,
                    kind=kind.name,
                    size=size,
                    artifact_id=artifact_id,
                    if_revision=if_revision,
                    title=title,
                    project=project,
                    section=section,
                )
            except QuotaExceeded as e:
                full = f"take {pages.size(e.used)} of {pages.size(e.quota)} and this one needs {pages.size(size)}"
                extra = {"used_bytes": e.used, "quota_bytes": e.quota}
                if owner == agent:
                    text = (
                        f"your files {full}; delete files you no longer need (GET /api/v1/artifacts lists them, "
                        "with ?archived=true those in the archive, which take space too; "
                        "those with `agent` are another agent's and free nothing here)"
                    )
                else:
                    extra["agent"] = owner
                    text = (
                        f"this file counts against {owner}, whose files {full}; "
                        f"only deleting files of {owner} frees space here, ask the person first"
                    )
                return error(507, "quota_exceeded", text, **extra)
            except StorageFull:
                return error(507, "storage_full", "the service is out of space, try later")
            except DriveUploadLimitError:
                return error(413, "too_large", "file exceeds storage transfer limit")
            except DriveCapacityError:
                return error(507, "storage_unavailable", "storage capacity is unavailable")
            except DriveGrantRequired:
                return error(
                    403,
                    "drive_authorization_required",
                    "Authorize Google Drive for the linked account.",
                    authorization_url=config.public_url + "/auth/drive-access?return=/account",
                )
            except DriveAccessError:
                if delegated is not None:
                    return error(
                        403,
                        "drive_access_denied",
                        "Google Drive denied this operation. Ask your administrator to check folder access.",
                    )
                return error(503, "storage_unavailable", "storage is temporarily unavailable")
            except DriveError:
                return error(503, "storage_unavailable", "storage is temporarily unavailable")
            except RevisionConflict:
                return error(412, "revision_conflict", "The published revision changed. Download it before replacing.")
            except (DriveConflict, DriveArtifactError):
                return error(409, "storage_conflict", "storage write cannot be published")
            if claimed:
                await run_in_threadpool(store.finish_upload_key, agent, claimed, artifact and artifact.id)
                claimed = None
        finally:
            if claimed:  # refused or failed: the same key may try again
                await run_in_threadpool(store.finish_upload_key, agent, claimed, None)
            await form.close()
        if artifact is None:
            return error(404, "not_found", "no such artifact")
        body = await placed("file", as_json(artifact, agent))
        return JSONResponse(body, status_code=200 if artifact_id else 201)

    async def collection(request: Request) -> Response:
        agent = require_agent(store, request)
        if request.method == "POST":
            idempotency_key = request.headers.get("idempotency-key")
            if idempotency_key is not None and not re.fullmatch(r"[\x21-\x7e]{1,255}", idempotency_key):
                return error(400, "bad_request", "Idempotency-Key must be 1-255 visible ASCII characters")
            if config.workspace is not None and drive is None and delegated is None:
                try:
                    await run_in_threadpool(destination_store.check, None)
                except DriveDestinationError:
                    return error(503, "storage_unavailable", "storage configuration is out of date")
            return await save(
                request,
                agent,
                None,
                use_drive=drive is not None or delegated is not None,
                idempotency_key=idempotency_key,
            )
        # Counts comments too.
        found = await run_in_threadpool(store.list_for_account, agent, archived=_archived_only(request))
        return JSONResponse(await run_in_threadpool(with_places, "file", [as_json(a, agent) for a in found]))

    async def me(request: Request) -> Response:
        agent = require_agent(store, request)
        if request.method == "PATCH":
            data = await json_body(request, {"default_place"}, {"default_place"})
            if own_folders is None:
                raise ApiError(400, "bad_request", "This service keeps no files in Google Drive: there is one place.")
            account = await run_in_threadpool(own_folders.account_of, agent)
            if account is None:
                raise ApiError(
                    409,
                    "no_own_folder",
                    "Places are for an agent that is linked to an account.",
                    account_url=config.public_url + "/account",
                )
            try:
                await run_in_threadpool(own_folders.set_default, account, data["default_place"])
            except PlaceError as exc:
                status = 400 if exc.code == "bad_request" else 409
                raise ApiError(status, exc.code, str(exc), account_url=config.public_url + "/account") from None
        info = await run_in_threadpool(store.agent_info, agent)
        if info is None:  # removed since the key was checked
            raise ApiError(401, "unauthorized", "missing or unknown agent key")
        settings = store.settings()
        body = user_json(info, settings["user_quota_bytes"])
        to_drive = drive is not None or delegated is not None  # no quota and no lifetime there
        if to_drive:
            body["quota_bytes"] = None
        # What uploads are held to now, from the values the checks use.
        body["limits"] = {
            "ttl_seconds": None if to_drive else settings["ttl_seconds"],
            "max_file_bytes": config.max_file_bytes,
            "max_text_bytes": kinds.MAX_TEXT_BYTES,
            "types": kinds.extensions(),
        }
        if own_folders is not None:
            account = await run_in_threadpool(own_folders.account_of, agent)
            places = await run_in_threadpool(own_folders.places, account) if account else Places()
            body["places"] = {"default": places.default, "own_folder_url": places.own_url}
        return JSONResponse(body)

    async def account_agents(request: Request) -> Response:
        account = require_account(store, request)
        await run_in_threadpool(store.accounts.use_account_key, bearer(request))
        used = {i.name: i.last_upload_at or 0 for i in await run_in_threadpool(store.agent_infos)}
        agents = await run_in_threadpool(store.accounts.linked_agents, account)
        agents.sort(key=lambda a: (-used.get(a.name, 0), a.name))
        return JSONResponse([{"name": a.name, "active": a.active} for a in agents])

    async def new_key(request: Request) -> Response:
        agent = require_agent(store, request)
        key = await run_in_threadpool(store.new_key, agent)
        return JSONResponse({"name": agent, "key": key}, headers={"Cache-Control": "no-store"})

    async def item(request: Request) -> Response:
        agent = require_agent(store, request)
        artifact_id = request.path_params["id"]
        owner = await item_owner(store, agent, "artifact", artifact_id)
        if request.method == "DELETE":
            try:
                if await run_in_threadpool(
                    store.delete, artifact_id, owner=owner, erase_as=await erasing_subject(request, agent)
                ):
                    return Response(status_code=204)
            except DriveConflict:
                return error(409, "storage_conflict", "This file is being moved. Try again in a few minutes.")
            except DriveRetentionBlocked:
                return cannot_erase()
        elif request.method == "PATCH":
            data = await json_body(request, {"title", "project", "section", "order", "place", "archived"})
            if "archived" in data:
                await set_archived("artifact", artifact_id, owner, data)
                changed = await run_in_threadpool(store.get, artifact_id, owner=owner)
                if changed is None:
                    return error(404, "not_found", "no such artifact")
                return JSONResponse(await placed("file", as_json(changed, agent)))
            await require_active("artifact", artifact_id)
            changes = {}
            if "place" in data:
                changes["place"] = _place(data["place"])
                if own_folders is None:
                    raise ApiError(400, "bad_request", "place is for files in Google Drive")
            if "title" in data:
                changes["title"] = _title(data["title"])
            if "project" in data:
                v = data["project"]
                changes["project"] = None if v is None else _project_id(v)
            if "section" in data:
                v = data["section"]
                changes["section"] = None if v is None else _title(v, "section")
            if changes.get("project") is not None:
                target = await item_owner(store, agent, "project", changes["project"])
                if target != owner:
                    return error(409, "project_owner_mismatch", "a file can only move into a project of its own owner")
                await require_active("project", changes["project"])
            if "order" in data:
                changes["order"] = _sort_order(data["order"])
            try:
                snapshot = (
                    await run_in_threadpool(store.get_with_drive, artifact_id, owner=owner)
                    if delegated is not None and changes.keys() & {"title", "project", "place"}
                    else None
                )
                managed = snapshot[0] if snapshot is not None and snapshot[1] is not None else None
                if "place" in changes and snapshot is not None:
                    changes = await run_in_threadpool(wanted_place, managed, owner, changes)
                moving = managed is not None and (
                    "place" in changes or ("project" in changes and managed.project != changes["project"])
                )
                if delegated is not None and snapshot is None and "project" in changes:
                    moving = await run_in_threadpool(store.has_pending_drive_move, artifact_id, owner=owner)
                renaming = managed is not None and "title" in changes and managed.title != changes["title"]
                if moving or renaming:
                    if "order" in changes:
                        return error(
                            409, "storage_conflict", "Send order changes separately from Drive moves or renames."
                        )
                    if not moving and set(changes) != {"title"}:
                        return error(
                            409, "storage_conflict", "Send Drive title changes separately from section changes."
                        )
                    if config.drive_read_only:
                        return error(503, "drive_read_only", "Google Drive writes are paused.")
                    supplied = request.headers["authorization"].partition(" ")[2].strip()
                    if moving:
                        moved = await _stored(move_delegated, artifact_id, owner, hash_key(supplied), changes, agent)
                        if moved is not None:
                            return JSONResponse(await moved_json("file", as_json(moved.item, agent), moved))
                        edited = None
                    else:
                        edited = await run_in_threadpool(
                            rename_delegated, artifact_id, owner, hash_key(supplied), changes["title"], agent
                        )
                else:
                    edited = await _stored(store.edit, artifact_id, owner=owner, changes=changes)
            except PlaceError as exc:
                raise place_refused(exc) from None
            except DriveGrantRequired:
                return error(
                    403,
                    "drive_authorization_required",
                    "Authorize Google Drive for the linked account.",
                    authorization_url=config.public_url + "/auth/drive-access?return=/account",
                )
            except DriveAccessError:
                return error(403, "drive_access_denied", "Ask your administrator to check Google Drive access.")
            except DriveError:
                return error(
                    503, "storage_unavailable", "Drive metadata update unavailable. Retry only the same request."
                )
            except DriveConflict:
                return error(
                    409,
                    "storage_conflict",
                    "Drive rename or placement is unresolved. Do not repeat it with different input.",
                )
            if edited is not None:
                return JSONResponse(await placed("file", as_json(edited, agent)))
        else:
            # Replacing never moves an existing file to a different provider.
            snapshot = await run_in_threadpool(store.get_with_drive, artifact_id, owner=owner)
            if snapshot is not None:
                return await save(request, agent, artifact_id, use_drive=snapshot[1] is not None, owner=owner)
        return error(404, "not_found", "no such artifact")

    async def agent_content(request: Request) -> Response:
        agent = require_agent(store, request)
        artifact_id = request.path_params["id"]
        owner = await item_owner(store, agent, "artifact", artifact_id)
        if request.method == "PUT":
            headers = request.headers.getlist("if-match")
            if not headers:
                return error(428, "revision_required", "Send the downloaded revision in If-Match.")
            match = re.fullmatch(r'"([a-f0-9]{32})"', headers[0])
            if len(headers) != 1 or match is None:
                return error(400, "bad_request", "Expected one quoted artifact revision in If-Match.")
            snapshot = await run_in_threadpool(store.get_with_drive, artifact_id, owner=owner)
            if snapshot is None:
                return error(404, "not_found", "no such artifact")
            return await save(
                request, agent, artifact_id, use_drive=snapshot[1] is not None, if_revision=match[1], owner=owner
            )

        try:
            snapshot = await run_in_threadpool(store.open_owned_content, artifact_id, owner=owner)
        except OSError:
            return error(503, "storage_unavailable", "storage is temporarily unavailable")
        if snapshot is None:
            return error(404, "not_found", "no such artifact")
        artifact, content = snapshot
        headers = {"X-Artifact-Revision": artifact.revision}
        if not isinstance(content, DriveRevision):
            headers.update(_attachment_headers(artifact.name))
            headers["Content-Length"] = str(artifact.size)
            if request.method == "HEAD":
                content.close()
                return Response(headers=headers, media_type="application/octet-stream")
            return _OpenFileResponse(content, headers)
        try:
            if delegated is None:
                temp = await materialize(request, artifact, content)
            else:
                key = request.headers["authorization"].partition(" ")[2].strip()
                subject = await run_in_threadpool(linked_subject, agent, hash_key(key))
                root = await run_in_threadpool(file_root, artifact.id)
                temp = await _materialize_async(
                    request,
                    None,
                    content,
                    artifact.size,
                    config.max_file_bytes,
                    opener=lambda control: delegated.open(subject, root=root, control=control),
                )
        except _ClientDisconnected:
            return _DisconnectedResponse()
        except DriveGrantRequired:
            return error(
                403,
                "drive_authorization_required",
                "Authorize Google Drive for the linked account.",
                authorization_url=config.public_url + "/auth/drive-access?return=/account",
            )
        except DriveAccessError:
            if delegated is not None:
                return error(403, "drive_access_denied", "Ask your administrator to check Google Drive access.")
            return error(503, "storage_unavailable", "storage is temporarily unavailable")
        except (DriveError, OSError):
            return error(503, "storage_unavailable", "storage is temporarily unavailable")
        try:
            response = _download(temp, artifact.id, artifact.name, revision=content)
            response.headers.update(headers)
            return _TemporaryResponse(response, temp)
        except BaseException:
            temp.cleanup()
            raise

    async def projects(request: Request) -> Response:
        agent = require_agent(store, request)
        if request.method == "POST":
            data = await json_body(request, {"title", "place"}, {"title"})
            title = _title(data["title"])
            place = None if data.get("place") is None else _place(data["place"])
            root = await run_in_threadpool(root_for_new, agent, place)
            try:
                made = await _stored(store.add_project, agent, title, drive_root=root)
            except DriveConflict:
                return error(409, "storage_conflict", "Your own folder was changed at the same time. Try again.")
            return JSONResponse(await placed("project", project_json(made, agent)), status_code=201)
        found = await run_in_threadpool(store.projects_for_account, agent, archived=_archived_only(request))
        return JSONResponse(await run_in_threadpool(with_places, "project", [project_json(p, agent) for p in found]))

    def project_reviews(project_id: str, owner: str) -> dict[str, dict[str, str]]:
        if not config.review_docs or delegated is None:
            return {}
        with store._conn() as db:
            db.execute("BEGIN")
            closures = pending_closures(db, owner, project_id=project_id)
            notes = pending_notes(db, owner, project_id=project_id)
        return {
            key: ({"review_closure": closures[key]} if key in closures else {})
            | ({"review_notes": notes[key]} if key in notes else {})
            for key in closures.keys() | notes.keys()
        }

    async def change_place(request: Request, agent: str, project_id: str, owner: str, place: str) -> Response:
        if project_moves is None:
            raise ApiError(400, "bad_request", "place is for files in Google Drive")
        if config.drive_read_only:
            return error(503, "drive_read_only", "Google Drive writes are paused.")
        subject = await run_in_threadpool(linked_subject, agent, hash_key(bearer(request)))
        try:
            moved = await run_in_threadpool(move_project, project_id, owner, subject, place)
        except PlaceError as exc:
            raise place_refused(exc) from None
        except DriveGrantRequired:
            return error(
                403,
                "drive_authorization_required",
                "Authorize Google Drive for the linked account.",
                authorization_url=config.public_url + "/auth/drive-access?return=/account",
            )
        except DriveAccessError:
            return error(403, "drive_access_denied", "Google Drive refused to move the project with this account.")
        except DriveError:
            return error(
                503,
                "storage_unavailable",
                "Google Drive did not answer. Look at the place of the project in a few minutes.",
            )
        except DriveConflict:
            return error(
                409, "storage_conflict", "Something of the project is being saved. Try again in a few minutes."
            )
        if moved is None:
            return error(404, "not_found", "no such project")
        return JSONResponse(await moved_json("project", project_json(moved.item, agent), moved))

    async def project(request: Request) -> Response:
        agent = require_agent(store, request)
        project_id = request.path_params["id"]
        owner = await item_owner(store, agent, "project", project_id)
        if request.method == "DELETE":
            try:
                if await run_in_threadpool(
                    store.delete_project, project_id, owner=owner, erase_as=await erasing_subject(request, agent)
                ):
                    return Response(status_code=204)
            except DriveConflict:
                return error(409, "storage_conflict", "A file of this project is being saved. Try again later.")
            except DriveRetentionBlocked:
                return cannot_erase()
        elif request.method == "PATCH":
            data = await json_body(request, {"title", "place", "archived"})
            if "archived" in data:
                await set_archived("project", project_id, owner, data)
                changed = await run_in_threadpool(store.project, project_id, owner=owner)
                if changed is None:
                    return error(404, "not_found", "no such project")
                return JSONResponse(await placed("project", project_json(changed[0], agent)))
            await require_active("project", project_id)
            if len(data) != 1:
                raise ApiError(400, "bad_request", "Send a title or a place, one at a time.")
            if "place" in data:
                return await change_place(request, agent, project_id, owner, _place(data["place"]))
            title = _title(data["title"])
            try:
                if delegated is None:
                    renamed = await run_in_threadpool(store.rename_project, project_id, owner=owner, title=title)
                else:
                    supplied = request.headers["authorization"].partition(" ")[2].strip()
                    renamed = await run_in_threadpool(
                        rename_project_delegated, project_id, owner, hash_key(supplied), title, agent
                    )
            except DriveGrantRequired:
                return error(
                    403,
                    "drive_authorization_required",
                    "Authorize Google Drive for the linked account.",
                    authorization_url=config.public_url + "/auth/drive-access?return=/account",
                )
            except DriveAccessError:
                return error(403, "drive_access_denied", "Ask your administrator to check Google Drive access.")
            except DriveError:
                return error(503, "storage_unavailable", "Drive project rename unavailable. Retry only the same title.")
            except DriveConflict:
                return error(409, "storage_conflict", "Drive project rename is unavailable or unresolved.")
            if renamed is not None:
                return JSONResponse(await placed("project", project_json(renamed, agent)))
        else:
            found = await run_in_threadpool(store.project, project_id, owner=owner)
            if found is not None:
                p, files = found
                review = await run_in_threadpool(project_reviews, project_id, agent)
                artifacts = [as_json(a, agent) | review.get(a.id, {}) for a in files]
                artifacts = await run_in_threadpool(with_places, "file", artifacts)
                saved = await run_in_threadpool(store.project_section_orders, project_id)
                sections = list(dict.fromkeys(a.section for a in files if a.section is not None))
                return JSONResponse(
                    await placed("project", project_json(p, agent))
                    | {
                        "artifacts": artifacts,
                        "sections": [{"name": name, "order": saved.get(name)} for name in sections],
                    },
                    headers={"Cache-Control": "no-store"},
                )
        return error(404, "not_found", "no such project")

    async def project_section_order(request: Request) -> Response:
        agent = require_agent(store, request)
        data = await json_body(request, {"section", "order"}, {"section", "order"})
        section = _title(data["section"], "section")
        order = _sort_order(data["order"])
        owner = await item_owner(store, agent, "project", request.path_params["id"])
        result = await run_in_threadpool(
            store.order_project_section, request.path_params["id"], section, order, owner=owner
        )
        if result is None:
            return error(404, "not_found", "no such project")
        if not result:
            return error(404, "not_found", "no such section")
        return JSONResponse({"section": section, "order": order}, headers={"Cache-Control": "no-store"})

    async def project_news(request: Request) -> Response:
        # One request per poll of `wait` on a whole project.
        agent = require_agent(store, request)
        since = request.query_params.get("since")
        if since is not None:
            try:
                since = float(since)
            except ValueError:
                since = math.nan
            if not math.isfinite(since):
                raise ApiError(400, "bad_request", "since must be a number of seconds")
        owner = await item_owner(store, agent, "project", request.path_params["id"])
        found = await run_in_threadpool(
            functools.partial(store.agent_summary, request.path_params["id"], owner=owner, since=since)
        )
        if found is None:
            return error(404, "not_found", "no such project")
        now, files = found
        review = await run_in_threadpool(project_reviews, request.path_params["id"], agent)
        archived = await run_in_threadpool(store.archive.holds, "project", request.path_params["id"])
        return JSONResponse(
            {
                "now": now,
                # Nothing there can be taken or answered until it is back.
                "files": [
                    {"id": i, "title": t, "waiting": 0 if archived else w, "accepted": a} | review.get(i, {})
                    for i, t, w, a in files
                ],
            }
            | ({"archived": True} if archived else {}),
            headers={"Cache-Control": "no-store"},
        )

    def on_disk(a: Artifact) -> bool:
        if store.storage.available_for_serving(a.id):
            return True
        # Purged since the lookup, or lost (a database restored without its
        # files); the next purge removes the row. Not the id: that is the link.
        logging.getLogger(__name__).warning("file of %s's %r is missing", a.owner, a.name)
        return False

    def live(artifact_id: str) -> tuple[Artifact, DriveRevision | None] | None:
        snapshot = store.get_with_drive(artifact_id)
        if snapshot is None:
            return None
        artifact, revision = snapshot
        return snapshot if revision is not None or on_disk(artifact) else None

    async def view(request: Request) -> Response:
        snapshot = live(request.path_params["id"])
        if snapshot is None:
            return pages.not_found()
        a, revision = snapshot
        version_id = version_number = None
        versions, latest_version = (), None
        if revision is not None:
            if delegated is not None:
                position = await run_in_threadpool(store.drive_version_position, a, revision)
                if position is None:
                    return _storage_unavailable()
                version_id, version_number = position
            try:
                temp = await materialize(request, a, revision)
            except _ClientDisconnected:
                return _DisconnectedResponse()
            except DriveError as exc:
                return drive_failure(request, exc)
            temp.cleanup()
            if version_id is not None:
                versions, latest_version = await run_in_threadpool(
                    read_version_index,
                    store,
                    a.id,
                    authorized_file_id=revision.file_id,
                )
        kind = kinds.get(a.kind)
        separate = (
            f"{config.raw_url}/a/{a.id}/raw"
            if config.raw_url and kind.viewable and (revision is None or delegated is None)
            else None
        )
        project = None
        if a.project:
            project = await run_in_threadpool(store.public_project, a.project)
        goes_with_project = project is not None and project[0].archived_at is not None
        if project is not None and delegated is not None:
            # The header lists the project's files. Access to this one, or a
            # file from before Drive, is not access to their titles.
            try:
                await run_in_threadpool(authorize_drive_project, a.project, request.state.workspace_identity.subject)
            except DriveError:
                project = None
        review_state = None
        identity = getattr(request.state, "workspace_identity", None)
        access_url = None
        if revision is not None and identity is not None:
            access_url = await run_in_threadpool(own_access, "file", a.id, identity.subject)
        if version_id is not None and config.review_docs and identity is not None:
            review_state = await run_in_threadpool(
                store.browser_review_state, a.id, identity.subject, read_only=config.drive_read_only
            )
        return pages.viewer_page(
            a,
            f"{config.public_url}/a/{a.id}",
            separate,
            project,
            store.clock(),
            workspace_author=_workspace_author(request),
            workspace_marker=getattr(request.state, "workspace_marker", None),
            review_state=review_state,
            version_id=version_id,
            version_number=version_number,
            versions=versions,
            latest_version=latest_version,
            drive_url=(
                f"https://drive.google.com/file/d/{quote(revision.file_id, safe='')}/view"
                if revision is not None
                else None
            ),
            access_url=access_url,
            accounts=config.accounts,
            with_project=goes_with_project and project is not None,
            restore=a.archived_at is not None and not goes_with_project and await restores(request, "file", a.id),
        )

    async def restores(request: Request, kind: str, item: str) -> bool:
        return account is not None and await account.restores(request, kind, item)

    async def project_view(request: Request) -> Response:
        # Public by its link, like a file: no owner asked. With files in Drive
        # their titles are for people who can open the project's folder.
        found = await run_in_threadpool(store.public_project, request.path_params["id"])
        if found is None:
            return pages.not_found()
        p, files = found
        access_url = None
        if delegated is not None:
            subject = request.state.workspace_identity.subject
            try:
                await run_in_threadpool(authorize_drive_project, p.id, subject, fresh=True)
            except DriveError as exc:
                return drive_failure(request, exc)
            access_url = await run_in_threadpool(own_access, "project", p.id, subject)
        return pages.project_page(
            p,
            files,
            f"{config.public_url}/p/{p.id}",
            store.clock(),
            workspace_author=_workspace_author(request),
            access_url=access_url,
            accounts=config.accounts,
            restore=p.archived_at is not None and await restores(request, "project", p.id),
        )

    def drive_failure(request: Request, exc: DriveError) -> Response:
        if delegated is not None and isinstance(exc, DriveGrantRequired):
            return RedirectResponse(
                "/auth/drive-access?return=" + quote(request.url.path, safe="/"),
                status_code=303,
                headers={"Cache-Control": "no-store"},
            )
        if delegated is not None and isinstance(exc, DriveAccessError):
            return pages.drive_refused(request.url.path)
        return _storage_unavailable()

    async def materialize(request: Request, a: Artifact, revision: DriveRevision):
        try:
            if delegated is not None:
                identity = getattr(request.state, "workspace_identity", None)
                subject = identity.subject if identity is not None else None
                root = await run_in_threadpool(file_root, a.id)
                return await _materialize_async(
                    request,
                    None,
                    revision,
                    a.size,
                    config.max_file_bytes,
                    opener=lambda control: delegated.open(subject, root=root, control=control),
                )
            if drive is None:
                raise DriveError("Drive transport unavailable")
            return await _materialize_async(request, drive, revision, a.size, config.max_file_bytes)
        except OSError:
            raise DriveError("Drive materialization failed") from None

    async def raw(request: Request) -> Response:
        snapshot = live(request.path_params["id"])
        if snapshot is None:
            return pages.not_found()
        a, revision = snapshot
        kind = kinds.get(a.kind)
        if not kind.viewable:
            return await download_snapshot(request, a, revision)
        if kind.sandboxed and request.headers.get("sec-fetch-dest") == "document":
            return RedirectResponse(f"/a/{a.id}", status_code=303)
        return await content(request, a, revision, kind)

    async def raw_origin(request: Request) -> Response:
        match = _RAW_PATH.fullmatch(request.scope["path"])
        if request.method not in ("GET", "HEAD") or match is None:
            return _raw_origin_not_found()
        snapshot = live(match[1])
        if snapshot is None:
            return _raw_origin_not_found()
        a, revision = snapshot
        if revision is not None and delegated is not None:
            return _raw_origin_not_found()
        kind = kinds.get(a.kind)
        if not kind.viewable:
            return _raw_origin_not_found()
        response = await content(request, a, revision, kind)
        return _raw_origin_not_found() if response.status_code == 404 else response

    async def content(
        request: Request,
        a: Artifact,
        revision: DriveRevision | None,
        kind: kinds.Kind,
    ) -> Response:
        csp = pages.SANDBOX_CSP if kind.sandboxed else pages.RAW_CSP
        headers = {"Cache-Control": "no-store", "Content-Security-Policy": csp}
        temp = None
        storage = store.storage
        if revision is not None:
            try:
                temp = await materialize(request, a, revision)
            except _ClientDisconnected:
                return _DisconnectedResponse()
            except DriveError as exc:
                return drive_failure(request, exc)
            storage = temp
        try:
            if kind.name in ("html", "md", "txt"):
                body, length = await run_in_threadpool(_prepare_page, storage, a)
                if length is not None:
                    headers["Content-Length"] = str(length)
                response = StreamingResponse(body, headers=headers, media_type="text/html")
            else:
                response = _disk_response(storage, a.id, revision=revision, media_type=kind.mime, headers=headers)
            return _TemporaryResponse(response, temp) if temp is not None else response
        except FileNotFoundError:
            if temp is not None:
                temp.cleanup()
            return pages.not_found()
        except BaseException:
            if temp is not None:
                temp.cleanup()
            raise

    async def download_snapshot(
        request: Request,
        a: Artifact,
        revision: DriveRevision | None,
    ) -> Response:
        if revision is None:
            return _download(store.storage, a.id, a.name)
        try:
            temp = await materialize(request, a, revision)
        except _ClientDisconnected:
            return _DisconnectedResponse()
        except DriveError as exc:
            return drive_failure(request, exc)
        try:
            return _TemporaryResponse(_download(temp, a.id, a.name, revision=revision), temp)
        except BaseException:
            temp.cleanup()
            raise

    async def download(request: Request) -> Response:
        snapshot = live(request.path_params["id"])
        if snapshot is None:
            return pages.not_found()
        return await download_snapshot(request, *snapshot)

    def version_snapshot(request: Request) -> tuple[Artifact, DriveRevision] | None:
        if config.workspace is None:
            return None
        return store.get_drive_version(request.path_params["id"], request.path_params["version"])

    async def version_dates(request: Request) -> Response:
        snapshot = live(request.path_params["id"])
        if delegated is None or snapshot is None or snapshot[1] is None:
            return error(404, "not_found", "File not found.")
        a, revision = snapshot
        marker = request.headers.getlist("x-workspace-session")
        if len(marker) != 1 or not hmac.compare_digest(
            marker[0].encode("utf-8"),
            request.state.workspace_marker.encode("ascii"),
        ):
            return error(409, "workspace_session_changed", "Reload this page after signing in.")

        def dates() -> dict:
            file_id = revision.file_id
            control = DriveReadControl(time.monotonic() + _DRIVE_READ_BUDGET_SECONDS)
            subject = request.state.workspace_identity.subject
            with delegated.open(subject, root=file_root(a.id), control=control) as storage:
                storage.check_read_access(file_id, control=control)
                versions, _ = read_version_index(store, a.id, authorized_file_id=file_id)
                if any(version.saved_at is None for version in versions):
                    record_version_dates(store, a.id, file_id, storage.revision_dates(file_id, control=control))
                    versions, _ = read_version_index(store, a.id, authorized_file_id=file_id)
                return {
                    version.version_id: iso(version.saved_at) for version in versions if version.saved_at is not None
                }

        try:
            values = await run_in_threadpool(dates)
        except DriveError as exc:
            return drive_failure(request, exc)
        return JSONResponse(values)

    async def version_view(request: Request) -> Response:
        snapshot = version_snapshot(request)
        if snapshot is None:
            return pages.not_found()
        a, revision = snapshot
        pane = request.query_params.get("pane") == "1"
        if pane and delegated is None:
            return pages.not_found()

        def check_revision() -> None:
            subject = request.state.workspace_identity.subject
            control = DriveReadControl(time.monotonic() + _DRIVE_READ_BUDGET_SECONDS)
            with delegated.open(subject, root=file_root(a.id), control=control) as storage:
                storage.check_revision_access(revision, control=control)

        try:
            if pane:
                await run_in_threadpool(check_revision)
            else:
                temp = await materialize(request, a, revision)
                temp.cleanup()
        except _ClientDisconnected:
            return _DisconnectedResponse()
        except DriveError as exc:
            return drive_failure(request, exc)
        if delegated is not None:
            history = await run_in_threadpool(
                read_version_history,
                store,
                a.id,
                authorized_file_id=revision.file_id,
                selected_version_id=request.path_params["version"],
            )
            if history is not None:
                return pages.version_history_page(
                    a,
                    history,
                    getattr(request.state, "workspace_marker", None),
                    pane=pane,
                )
        if pane:
            return pages.not_found()
        path = f"/a/{a.id}/versions/{request.path_params['version']}"
        name = html.escape(a.name)
        kind = kinds.get(a.kind)
        sandbox = f' sandbox="{pages.SANDBOX}"' if kind.sandboxed else ""
        frame = f'<iframe title="{name}"{sandbox} src="{path}/raw"></iframe>' if kind.viewable else ""
        return HTMLResponse(
            f'<!doctype html><html lang="en"><head><meta charset="utf-8">'
            f'<meta name="viewport" content="width=device-width, initial-scale=1">'
            f'<link rel="stylesheet" href="/static/site.css"><title>{name}</title></head>'
            f'<body><header><div class="name"><h1>{name}</h1></div>'
            f'<div class="actions"><a href="{path}/download">Download</a></div></header>'
            f'<div class="stage"><main>{frame}</main></div></body></html>',
            headers={"Content-Security-Policy": pages.VIEWER_CSP, "Cache-Control": "no-store"},
        )

    async def version_raw(request: Request) -> Response:
        snapshot = version_snapshot(request)
        if snapshot is None:
            return pages.not_found()
        a, revision = snapshot
        kind = kinds.get(a.kind)
        if not kind.viewable:
            return await download_snapshot(request, a, revision)
        if kind.sandboxed and request.headers.get("sec-fetch-dest") == "document":
            return RedirectResponse(
                f"/a/{a.id}/versions/{request.path_params['version']}",
                status_code=303,
            )
        return await content(request, a, revision, kind)

    async def version_download(request: Request) -> Response:
        snapshot = version_snapshot(request)
        if snapshot is None:
            return pages.not_found()
        return await download_snapshot(request, *snapshot)

    async def join(request: Request) -> Response:
        token = request.path_params["token"]
        if request.method != "POST":
            # Only a press of the button uses the invite: chat apps and link
            # checkers open links themselves (GET or HEAD) to build a preview.
            invite = store.invite_for_token(token)
            if invite is None:
                return pages.message(404, pages.INVITE_GONE, csp=pages.JOIN_CSP)
            response = pages.invite_page(invite)
            if request.method == "GET" and getattr(request.state, "workspace_identity", None):
                response.headers["Referrer-Policy"] = "strict-origin"
            return response
        try:
            claimed = await run_in_threadpool(store.claim_invite, token)
        except NameTaken:
            text = "This name is already taken. Ask for a new invite."
            return pages.message(409, text, csp=pages.JOIN_CSP)
        if claimed is None:
            return pages.message(404, pages.INVITE_GONE, csp=pages.JOIN_CSP)
        name, key = claimed
        return pages.key_page(name, key, config.public_url)

    async def health(request: Request) -> Response:
        return Response("ok", media_type="text/plain")

    def authorize_drive_review(artifact_id: str, subject: str) -> None:
        assert delegated is not None
        snapshot = store.get_with_drive(artifact_id)
        if snapshot is None or snapshot[1] is None:
            return  # missing and disk-backed items retain the existing review rules
        control = DriveReadControl(time.monotonic() + _DRIVE_READ_BUDGET_SECONDS)
        with delegated.open(subject, root=file_root(artifact_id), control=control) as storage:
            storage.check_read_access(snapshot[1].file_id, control=control)

    allowed_projects: dict[tuple[str, str], float] = {}

    def authorize_drive_project(project_id: str, subject: str, *, fresh: bool = False) -> None:
        """Whether this person can open the project's folder. Google's yes holds for a minute, unless
        ``fresh``: the page's counters ask every eight seconds."""
        assert delegated is not None
        folder, root, owner = store.drive_layout.project_access(project_id)
        if folder is None:
            if owner is not None and owner != subject:
                raise DriveAccessError("a project of an own folder is its owner's until Google can be asked")
            return  # nothing of it is in Drive
        key, now = (subject, folder), time.monotonic()
        if not fresh and allowed_projects.get(key, 0) > now:
            return
        allowed_projects.pop(key, None)
        control = DriveReadControl(now + _DRIVE_READ_BUDGET_SECONDS)
        with delegated.open(subject, root=root, control=control) as storage:
            storage.check_folder_access(folder, project_scope(project_id), control=control)
        if len(allowed_projects) >= 10_000:
            allowed_projects.clear()
        allowed_projects[key] = now + _PROJECT_ACCESS_SECONDS

    @asynccontextmanager
    async def lifespan(app: Starlette) -> AsyncIterator[None]:
        await _archive_expired(store)  # before the first request: their lifetime may have ended while it was down
        tasks = [asyncio.create_task(_purge_forever(store)), asyncio.create_task(_archive_expired_forever(store))]
        if config.review_docs and delegated is not None and not config.drive_read_only:
            tasks.append(asyncio.create_task(_finish_reviews_forever(store)))
        if erasures is not None and not config.drive_read_only:
            tasks.append(asyncio.create_task(_erase_forever(erasures)))
        if settle_moves and not config.drive_read_only:
            tasks.append(asyncio.create_task(_settle_moves_forever(settle_moves)))
        try:
            yield
        finally:
            for task in tasks:
                task.cancel()
            for task in tasks:
                with suppress(asyncio.CancelledError):
                    await task

    middleware = [
        Middleware(_CommonHeaders),
        Middleware(_PlainPaths),
        Middleware(_DriveTiming, secret=store.accounts.log_secret()),
    ]
    main_auth = None
    if config.workspace is not None:
        auth_store = WorkspaceAuthStore(config.data_dir / "workspace-auth.sqlite", config.workspace)
        oidc = GoogleOIDC(config.workspace, config.public_url, config.raw_url)
        main_auth = WorkspaceAuth(
            auth_store,
            oidc,
            origin=config.public_url,
            accounts=config.accounts,
            drive_grants=grants,
            check_access=delegated.still_allowed if delegated is not None else None,
        )
        raw_auth = WorkspaceAuth(auth_store, oidc, origin=config.raw_url, raw=True) if config.raw_url else None
        middleware.append(
            Middleware(
                _WorkspaceAccess,
                main=main_auth,
                raw=raw_auth,
                review_permission=authorize_drive_review if delegated is not None else None,
                project_permission=authorize_drive_project if delegated is not None else None,
            )
        )
    account = None
    if config.accounts:
        account = AccountPages(store, config, main_auth, own_folders, move_in_account if movable else None)
    middleware.append(Middleware(_RawOrigin, host=urlsplit(config.raw_url).hostname, app_there=raw_origin))
    middleware.append(Middleware(_ArchiveReadOnly, store=store))  # last: who asks is checked before it

    app = Starlette(
        routes=[
            Route("/health", health),
            Route("/api/v1/me", me, methods=["GET", "PATCH"]),
            Route("/api/v1/me/key", new_key, methods=["POST"]),
            Route("/api/v1/account/agents", account_agents),
            Route("/api/v1/artifacts", collection, methods=["GET", "POST"]),
            Route("/api/v1/artifacts/{id:artifact_id}", item, methods=["PUT", "PATCH", "DELETE"]),
            Route("/api/v1/artifacts/{id:artifact_id}/content", agent_content, methods=["GET", "PUT"]),
            Route("/api/v1/projects", projects, methods=["GET", "POST"]),
            # A project id is made like an artifact id.
            Route("/api/v1/projects/{id:artifact_id}", project, methods=["GET", "PATCH", "DELETE"]),
            Route("/api/v1/projects/{id:artifact_id}/sections/order", project_section_order, methods=["PUT"]),
            Route("/api/v1/projects/{id:artifact_id}/summary", project_news),
            Route("/a/{id:artifact_id}", view),
            Route("/a/{id:artifact_id}/raw", raw),
            Route("/a/{id:artifact_id}/download", download),
            Route("/a/{id:artifact_id}/version-dates", version_dates),
            Route("/a/{id:artifact_id}/versions/{version:artifact_id}", version_view),
            Route("/a/{id:artifact_id}/versions/{version:artifact_id}/raw", version_raw),
            Route("/a/{id:artifact_id}/versions/{version:artifact_id}/download", version_download),
            Route("/p/{id:artifact_id}", project_view),
            Route("/join/{token:invite_token}", join, methods=["GET", "POST"]),
            Mount("/static", StaticFiles(directory=pages.STATIC_DIR), name="static"),
            *admin_routes(store, config.public_url),
            *comment_routes(
                store,
                drive_viewer=delegated is not None,
                versioned_reviews=config.review_docs and delegated is not None,
                read_only=config.drive_read_only,
            ),
            *(
                report_routes(store, config.public_url, delegated, read_only=config.drive_read_only)
                if config.review_docs and delegated is not None
                else []
            ),
            *(_account_routes(store, config, account) if account is not None else []),
        ],
        middleware=middleware,
        exception_handlers={ApiError: on_api_error},
        lifespan=lifespan,
    )

    app.state.erasures = erasures
    app.state.own_folders = own_folders
    app.state.settle_moves = settle_moves
    return app


# Marks that turn the direction of text, refused in a title on top of the
# controls one_line refuses; and characters that show nothing.
_TITLE_BIDI = re.compile("[\u200e\u200f\u061c]")
_INVISIBLE = re.compile("[\u200b-\u200d\u2060\ufeff]")


def _sort_order(value: object) -> int | None:
    if value is not None and (type(value) is not int or not -(2**31) <= value < 2**31):
        raise ApiError(400, "bad_request", "order must be a 32-bit integer or null")
    return value


def _place(v: object) -> str:
    if v not in (SHARED, OWN):
        raise ApiError(400, "bad_request", "place is shared or own")
    return v


def _archived_only(request: Request) -> bool:
    """Whether a list is asked for what is in the archive, instead of the rest."""
    value = request.query_params.get("archived", "false")
    if value not in ("true", "false"):
        raise ApiError(400, "bad_request", "archived is true or false")
    return value == "true"


def _title(v: object, field: str = "title") -> str:
    """What pages show for a file or a project, or a file's section: one
    line of 1 to MAX_TITLE (a section MAX_SECTION) characters, composed (NFC)
    like file names, so one title is stored one way."""
    if isinstance(v, str):
        v = unicodedata.normalize("NFC", v)
        if _TITLE_BIDI.search(v):
            raise ApiError(400, "bad_request", f"{field} must be text without control characters")
    title = one_line(v, field, MAX_SECTION if field == "section" else MAX_TITLE)
    if not _INVISIBLE.sub("", title).strip():
        raise ApiError(400, "bad_request", f"{field} is empty")
    return title


def _project_id(v: object) -> str:
    """A project field: an id, or 404 like a project of another account's."""
    if not isinstance(v, str):
        raise ApiError(400, "bad_request", "project must be a project id")
    if not re.fullmatch(ID_RE, v):
        raise ApiError(404, "not_found", "no such project")
    return v


def _fingerprint(file: BinaryIO, fields: list) -> str:
    """What makes two uploads the same request: the file bytes and the form fields."""
    digest = hashlib.sha256(json.dumps(fields).encode() + b"\0")
    while chunk := file.read(1 << 20):
        digest.update(chunk)
    file.seek(0)
    return digest.hexdigest()


async def _stored(func, *args, **kwargs):  # noqa: ANN001, ANN002, ANN003, ANN201
    """``func`` in the thread pool, its refusals about projects as API errors."""
    try:
        return await run_in_threadpool(func, *args, **kwargs)
    except NoSuchProject:
        raise ApiError(404, "not_found", "no such project") from None
    except SectionWithoutProject:
        raise ApiError(400, "bad_request", "a section needs a project") from None
    except TooMany as e:
        raise ApiError(409, "too_many", str(e)) from None


_RAW_PATH = re.compile(rf"/a/({ID_RE})/raw")


def _raw_origin_not_found() -> Response:
    return Response("Not found", status_code=404, media_type="text/plain", headers={"Cache-Control": "no-store"})


_BROWSER_NAV = re.compile(rf"(?:/a/{ID_RE}(?:/versions/{ID_RE})?|/p/{ID_RE}|/join/{TOKEN_RE})")
_REVIEW_PATH = re.compile(rf"/a/({ID_RE})/(?:comments|drafts|review)(?:/.*)?")
_COUNTERS_PATH = re.compile(rf"/p/({ID_RE})/summary")


def _authority(value: str) -> tuple[str, int] | None:
    """HTTPS authority, treating an omitted port as 443 and rejecting malformed hosts."""
    if not value or not value.isascii() or any(c in value for c in "\\/?#@ \t\r\n"):
        return None
    try:
        parts = urlsplit("//" + value)
        port = parts.port
    except ValueError:
        return None
    if not parts.hostname or parts.netloc.endswith(":") or (port is not None and port == 0):
        return None
    return normal_host(parts.hostname), port if port is not None else 443


def _with_cookie(send, cookie: str):  # noqa: ANN001, ANN202
    """Send every answer with this cookie first, so that a cookie the app sets itself wins."""

    async def sender(message) -> None:  # noqa: ANN001
        if message["type"] == "http.response.start":
            header = (b"set-cookie", cookie.encode("latin-1"))
            message = {**message, "headers": [header, *message.get("headers", ())]}
        await send(message)

    return sender


class _WorkspaceAccess:
    """Authenticate browser paths and isolate both configured authorities."""

    def __init__(
        self,
        app,
        main: WorkspaceAuth,
        raw: WorkspaceAuth | None,  # noqa: ANN001
        review_permission: Callable[[str, str], None] | None = None,
        project_permission: Callable[[str, str], None] | None = None,
    ) -> None:
        self.app = app
        self.main = main
        self.raw = raw
        self.review_permission = review_permission
        self.project_permission = project_permission
        self.main_authority = _authority(urlsplit(main.origin).netloc)
        self.raw_authority = _authority(urlsplit(raw.origin).netloc) if raw else None
        if (
            self.main_authority is None
            or (raw and self.raw_authority is None)
            or (raw and self.main_authority == self.raw_authority)
        ):
            raise ValueError("invalid Workspace authorities")

    async def __call__(self, scope, receive, send) -> None:  # noqa: ANN001
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        hosts = [v.decode("latin-1") for k, v in scope["headers"] if k == b"host"]
        host = _authority(hosts[0]) if len(hosts) == 1 else None
        if host == self.main_authority:
            auth = self.main
        elif self.raw and host == self.raw_authority:
            auth = self.raw
        else:
            await Response(status_code=400, headers={"Cache-Control": "no-store"})(scope, receive, send)
            return

        path, method = scope["path"], scope["method"]
        request = Request(scope, receive)
        auth_routes = {
            "/auth/login": ("GET", auth.login if auth.raw else auth.sign_in),
            "/auth/callback": ("GET", auth.callback),
            "/auth/logout": ("POST", auth.logout),
        }
        if not auth.raw:
            auth_routes.update(
                {
                    "/": ("GET", auth.sign_in),
                    "/auth/start": ("GET", auth.login),
                    "/auth/signed-out": ("GET", auth.sign_in),
                }
            )
            if auth.drive_grants is not None:
                auth_routes["/auth/drive-access"] = ("GET", auth.drive_access)
        if path in auth_routes:
            expected, handler = auth_routes[path]
            response = (
                await handler(request)
                if method == expected
                else Response(status_code=405, headers={"Allow": expected, "Cache-Control": "no-store"})
            )
            await response(scope, receive, send)
            return

        if auth.raw and (not _RAW_PATH.fullmatch(path) or method not in ("GET", "HEAD")):
            await _raw_origin_not_found()(scope, receive, send)
            return

        account_path = auth.accounts and (path == "/account" or path.startswith("/account/"))
        protected = (
            auth.raw
            or account_path
            or any(path == prefix or path.startswith(prefix + "/") for prefix in ("/a", "/p", "/join"))
        )
        if not protected:
            await self.app(scope, receive, send)
            return

        identity = await auth.identity(request)
        kept = await auth.keep_session(request, identity) if identity is not None else None
        if identity is None or kept is False:
            navigation = method == "GET" and (
                (not auth.raw and (_BROWSER_NAV.fullmatch(path) or (account_path and path in ACCOUNT_ENTRY_PATHS)))
                or (auth.raw and _RAW_PATH.fullmatch(path) and request.headers.get("sec-fetch-dest") == "document")
            )
            if navigation:
                response = RedirectResponse(
                    "/auth/login?return=" + quote(path, safe="/"),
                    status_code=303,
                    headers={"Cache-Control": "no-store"},
                )
            else:
                response = Response(status_code=401, headers={"Cache-Control": "no-store"})
            await response(scope, receive, send)
            return

        if kept:
            send = _with_cookie(send, auth.kept_cookie(request))
        if method not in ("GET", "HEAD", "OPTIONS"):
            origins = request.headers.getlist("origin")
            if len(origins) != 1 or not same_origin(origins[0], auth.origin):
                await Response(status_code=403, headers={"Cache-Control": "no-store"})(scope, receive, send)
                return
        marker = auth.page_marker(request)
        review = _REVIEW_PATH.fullmatch(path) if not auth.raw else None
        if review:
            markers = request.headers.getlist("x-workspace-session")
            if len(markers) != 1 or not hmac.compare_digest(markers[0].encode("utf-8"), marker.encode("ascii")):
                response = JSONResponse(
                    {
                        "error": "workspace_session_changed",
                        "message": "Sign-in changed. Copy unsent text and reload this page.",
                    },
                    status_code=409,
                    headers={"Cache-Control": "no-store"},
                )
                await response(scope, receive, send)
                return
        counters = _COUNTERS_PATH.fullmatch(path) if not auth.raw else None
        permission = self.review_permission if review else self.project_permission if counters else None
        if permission is not None:
            blocked = None
            try:
                await run_in_threadpool(permission, (review or counters)[1], identity.subject)
            except DriveGrantRequired:
                what = "review" if review else "project"
                blocked = error(403, "drive_authorization_required", f"Authorize Google Drive to open this {what}.")
            except DriveAccessError:
                what = "file" if review else "folder"
                blocked = error(
                    403, "drive_access_denied", f"Ask your administrator to check access to the Drive {what}."
                )
            except DriveError:
                blocked = error(503, "storage_unavailable", "Drive is temporarily unavailable.")
            if blocked is not None:
                blocked.headers["Cache-Control"] = "no-store"
                await blocked(scope, receive, send)
                return
        state = scope.setdefault("state", {})
        state["workspace_identity"] = identity
        state["workspace_marker"] = marker

        async def no_store(message) -> None:  # noqa: ANN001
            if message["type"] == "http.response.start":
                MutableHeaders(scope=message)["Cache-Control"] = "no-store"
            await send(message)

        await self.app(scope, receive, no_store)


class _RawOrigin:
    """Sends requests whose Host is the raw origin's to its own handler, so
    none of the service's other paths answer there."""

    def __init__(self, app, host: str | None, app_there) -> None:  # noqa: ANN001
        self.app = app
        self.host = normal_host(host) if host else None
        self.there = request_response(app_there)

    async def __call__(self, scope, receive, send) -> None:  # noqa: ANN001
        if self.host and scope["type"] == "http" and _host(scope) == self.host:
            await self.there(scope, receive, send)
        else:
            await self.app(scope, receive, send)


def _host(scope) -> str:  # noqa: ANN001
    """The Host header's name, without the port, as normal_host() puts it."""
    for name, value in scope["headers"]:
        if name == b"host":
            host = value.decode("latin-1")
            host = host[1:].split("]")[0] if host.startswith("[") else host.rsplit(":", 1)[0]
            return normal_host(host)
    return ""


def _account_routes(store: Store, config: Config, account: AccountPages) -> list:
    return [*account.routes(), *AgentOAuth(store, account, config.extension_ids).routes()]


class _PlainPaths:
    """No address of the service has a control character. A route would still take one with a line feed
    at its end (``$`` matches before it), past the checks that look at the path as a whole."""

    _CONTROL = re.compile(r"[\x00-\x1f\x7f]")

    def __init__(self, app) -> None:  # noqa: ANN001
        self.app = app

    async def __call__(self, scope, receive, send) -> None:  # noqa: ANN001
        if scope["type"] == "http" and self._CONTROL.search(scope["path"]):
            response = Response("Not found", status_code=404, headers={"Cache-Control": "no-store"})
            await response(scope, receive, send)
            return
        await self.app(scope, receive, send)


class _CommonHeaders:
    """Headers every response carries, set unless the route chose its own."""

    HEADERS = (
        ("X-Content-Type-Options", "nosniff"),
        ("Referrer-Policy", "no-referrer"),
        ("X-Robots-Tag", "noindex"),
    )

    def __init__(self, app) -> None:  # noqa: ANN001
        self.app = app

    async def __call__(self, scope, receive, send) -> None:  # noqa: ANN001
        async def send_with_headers(message) -> None:  # noqa: ANN001
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                for name, value in self.HEADERS:
                    headers.setdefault(name, value)
            await send(message)

        await self.app(scope, receive, send_with_headers if scope["type"] == "http" else send)


class _ArchiveReadOnly:
    """Refuse every write to a file or a project in the archive, a new route's too.

    Let through: deletion, PATCH of the item itself (its handler looks at what is asked), the record
    of a finished review, which is a document beside the file, and taking back a review not sent yet.
    """

    _ITEM = re.compile(rf"/(?P<api>api/v1/)?(?P<kind>artifacts|projects|a|p)/(?P<id>{ID_RE})(?P<rest>/.*)?")
    _LET_THROUGH = re.compile(r"/review-report/.*|/review/finish/.*")

    def __init__(self, app, store: Store) -> None:  # noqa: ANN001
        self.app, self.store = app, store

    async def __call__(self, scope, receive, send) -> None:  # noqa: ANN001
        if scope["type"] == "http" and scope["method"] not in ("GET", "HEAD", "OPTIONS"):
            item = self._ITEM.fullmatch(scope["path"])
            if item and not self._allowed(scope["method"], item["rest"] or ""):
                if await run_in_threadpool(self._refuses, Request(scope), item):
                    response = error(409, "archived", READ_ONLY)
                    response.headers["Cache-Control"] = "no-store"
                    return await response(scope, receive, send)
        await self.app(scope, receive, send)

    def _allowed(self, method: str, rest: str) -> bool:
        return method in ("DELETE", "PATCH") if not rest else self._LET_THROUGH.fullmatch(rest) is not None

    def _refuses(self, request: Request, item: re.Match[str]) -> bool:
        kind = "project" if item["kind"] in ("projects", "p") else "artifact"
        if item["api"]:
            # To anyone else the handler answers as if there were no such item.
            agent = self.store.agent_for_key(bearer(request))
            if agent is None:
                return False
            try:
                self.store.account_owner(agent, kind, item["id"])
            except NoSuchItem:
                return False
        return self.store.archive.holds(kind, item["id"])


class _DriveTiming:
    """Server-Timing and a summary log line for requests that called Google; polls log only problems."""

    def __init__(self, app, secret: bytes) -> None:  # noqa: ANN001
        self.app, self.secret = app, secret

    async def __call__(self, scope, receive, send) -> None:  # noqa: ANN001
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        calls = drive_calls.Calls(self.secret)
        status = None

        async def send_timed(message) -> None:  # noqa: ANN001
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                if calls.count:
                    MutableHeaders(scope=message).append("Server-Timing", calls.server_timing())
            await send(message)

        token = drive_calls.current.set(calls)
        try:
            await self.app(scope, receive, send_timed)
        finally:
            drive_calls.current.reset(token)
            if calls.count and (calls.problem or not _REVIEW_PATH.fullmatch(scope["path"])):
                route = scope.get("route")
                calls.summary(getattr(route, "path", "-"), status)


async def _finish_reviews_forever(store: Store) -> None:
    while True:
        try:
            await run_in_threadpool(store.publish_due_review_finishes)
        except Exception as exc:
            logging.getLogger(__name__).warning("review finish failed: %s", type(exc).__name__)
        await asyncio.sleep(1)


async def _erase_forever(erasures: DriveErasures) -> None:
    while True:
        await asyncio.sleep(_ERASE_INTERVAL_SECONDS)
        try:
            await run_in_threadpool(erasures.run_due)
        except Exception as exc:
            logging.getLogger(__name__).warning("erasing in Drive failed: %s", type(exc).__name__)


async def _settle_moves_forever(jobs: tuple[Callable[[], None], ...]) -> None:
    while True:
        await asyncio.sleep(_SETTLE_INTERVAL_SECONDS)
        for job in jobs:
            try:
                await run_in_threadpool(job)
            except Exception as exc:
                logging.getLogger(__name__).warning("settling moves in Drive failed: %s", type(exc).__name__)


async def _archive_expired(store: Store) -> None:
    try:
        await run_in_threadpool(store.archive.put_expired)
    except Exception as exc:
        logging.getLogger(__name__).warning("archiving expired files failed: %s", type(exc).__name__)


async def _archive_expired_forever(store: Store) -> None:
    while True:
        await asyncio.sleep(_ARCHIVE_INTERVAL_SECONDS)
        await _archive_expired(store)


async def _purge_forever(store: Store) -> None:
    while True:
        # One failed pass must not stop the cleanup for good.
        try:
            await run_in_threadpool(store.clean_up)
        except Exception as e:
            # Only the type: a path in the message would carry a link's id.
            logging.getLogger(__name__).warning("purge failed: %s", type(e).__name__)
        await asyncio.sleep(PURGE_INTERVAL_SECONDS)


class _ClientDisconnected(Exception):
    pass


class _DisconnectedResponse(Response):
    async def __call__(self, scope, receive, send) -> None:  # noqa: ANN001
        return


class _TemporaryStorage:
    """One private, bounded Drive download, owned by one response."""

    def __init__(self, directory: tempfile.TemporaryDirectory) -> None:
        self.directory = directory
        self.path = Path(directory.name) / "content"
        self.opened = []

    def open(self, artifact_id: str):
        f = self.path.open("rb")
        self.opened.append(f)
        return f

    def size(self, f):
        return self.path.stat().st_size

    def file_path(self, artifact_id: str) -> Path:
        return self.path

    def cleanup(self) -> None:
        for f in self.opened:
            f.close()
        self.directory.cleanup()


class _TemporaryResponse(Response):
    def __init__(self, response: Response, storage: _TemporaryStorage) -> None:
        super().__init__(status_code=response.status_code)
        self.response = response
        self.storage = storage

    async def __call__(self, scope, receive, send) -> None:  # noqa: ANN001
        try:
            await self.response(scope, receive, send)
        finally:
            self.storage.cleanup()


async def _materialize_async(
    request: Request,
    drive: DriveStorage | None,
    revision: DriveRevision,
    expected_size: int,
    max_bytes: int,
    *,
    opener: Callable[[DriveReadControl], AbstractContextManager[DriveStorage]] | None = None,
) -> _TemporaryStorage:
    control = DriveReadControl(time.monotonic() + _DRIVE_READ_BUDGET_SECONDS)

    def read() -> _TemporaryStorage:
        if opener is None:
            return _materialize_revision(drive, revision, expected_size, max_bytes, control)
        with opener(control) as authorized:
            return _materialize_revision(authorized, revision, expected_size, max_bytes, control)

    worker = asyncio.create_task(run_in_threadpool(read))

    async def watch_disconnect() -> None:
        while (await request.receive())["type"] != "http.disconnect":
            pass

    watcher = asyncio.create_task(watch_disconnect())

    def finish_detached(task: asyncio.Task) -> None:
        try:
            storage = task.result()
        except asyncio.CancelledError:
            logging.getLogger(__name__).warning("detached Drive worker cancelled")
        except Exception as exc:
            logging.getLogger(__name__).warning("detached Drive worker: %s", type(exc).__name__)
        else:
            storage.cleanup()

    detached = True
    try:
        done, _ = await asyncio.wait(
            (worker, watcher),
            timeout=_DRIVE_READ_BUDGET_SECONDS,
            return_when=asyncio.FIRST_COMPLETED,
        )
        if watcher in done:
            watcher.result()
            raise _ClientDisconnected
        if worker not in done:
            raise DriveError("Drive read deadline exceeded")
        result = worker.result()
        detached = False
        return result
    finally:
        watcher.cancel()
        if detached:
            control.stop()
            worker.add_done_callback(finish_detached)


def _materialize_revision(
    drive: DriveStorage,
    revision: DriveRevision,
    expected_size: int,
    max_bytes: int,
    control: DriveReadControl,
) -> _TemporaryStorage:
    control.check()
    storage = _TemporaryStorage(tempfile.TemporaryDirectory(prefix="aa-drive-"))
    try:
        size = 0
        with (
            storage.path.open("wb") as out,
            drive.open_revision(revision, control=control) as chunks,
        ):
            for chunk in chunks:
                control.check()
                size += len(chunk)
                if size > max_bytes or size > expected_size:
                    raise DriveError("Drive revision exceeds expected size")
                out.write(chunk)
        control.check()
        if size != expected_size:
            raise DriveError("Drive revision size mismatch")
        return storage
    except BaseException as exc:
        storage.cleanup()
        if isinstance(exc, OSError):
            raise DriveError("Drive materialization failed") from None
        raise


def _storage_unavailable() -> Response:
    return pages.message(503, "This file is temporarily unavailable.")


def _prepare_page(storage: DiskStorage, artifact: Artifact) -> pages.Page:
    f = storage.open(artifact.id)
    try:
        if artifact.kind == "html":
            return pages.html_page(f, artifact.name, storage.size(f))
        build = {"md": pages.markdown_page, "txt": pages.text_page}
        return build[artifact.kind](f, artifact.name)
    except BaseException:
        f.close()
        raise


class _DriveFileResponse(FileResponse):
    """A temporary copy uses the committed revision, never spool timestamps, as validator."""

    def set_stat_headers(self, stat_result) -> None:  # noqa: ANN001
        self.headers.setdefault("content-length", str(stat_result.st_size))

    def _should_use_range(self, http_if_range: str) -> bool:
        return http_if_range == self.headers["etag"]


def _disk_response(
    storage: DiskStorage,
    artifact_id: str,
    *,
    revision: DriveRevision | None = None,
    **kwargs,
) -> Response:  # noqa: ANN003
    if revision is None:
        return FileResponse(storage.file_path(artifact_id), **kwargs)
    value = json.dumps(["drive-blob-v1", revision.file_id, revision.revision_id], separators=(",", ":")).encode()
    etag = '"' + hashlib.sha256(value).hexdigest() + '"'
    kwargs["headers"] = {**kwargs.get("headers", {}), "ETag": etag}
    return _DriveFileResponse(storage.file_path(artifact_id), **kwargs)


class _OpenFileResponse(StreamingResponse):
    """Stream the inode already selected with the artifact's revision."""

    def __init__(self, source: BinaryIO, headers: dict[str, str]) -> None:
        super().__init__(
            iter(lambda: source.read(64 * 1024), b""), headers=headers, media_type="application/octet-stream"
        )
        self.source = source

    async def __call__(self, scope, receive, send) -> None:  # noqa: ANN001
        try:
            await super().__call__(scope, receive, send)
        finally:
            self.source.close()


def _attachment_headers(name: str) -> dict[str, str]:
    ascii_name = name.encode("ascii", "replace").decode().replace("?", "_")
    disposition = f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(name)}"
    return {"Content-Disposition": disposition, "Cache-Control": "no-store"}


def _download(
    storage: DiskStorage,
    artifact_id: str,
    name: str,
    *,
    revision: DriveRevision | None = None,
) -> Response:
    return _disk_response(
        storage,
        artifact_id,
        revision=revision,
        media_type="application/octet-stream",
        headers=_attachment_headers(name),
    )
