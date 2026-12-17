"""Shared browser account routes. Only the entry and session provider differ."""

from __future__ import annotations

import ipaddress
import re
from collections import defaultdict
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from urllib.parse import parse_qsl, urlsplit

from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse, RedirectResponse, Response
from starlette.routing import Route

from . import pages
from .accounts import CLAIM_TTL, DEVICE_TTL, AccountFull, AgentNameUnavailable, ClaimPreview, ClaimUnavailable, Device
from .api import error, iso
from .archive import ArchiveError
from .config import Config
from .credentials import browser_agent_name
from .drive_project_moves import Moved
from .drive_storage import DriveAccessError, DriveError
from .google_oidc import GoogleIdentity
from .own_folder import OWN, SHARED, OwnFolders, PlaceError, drive_link
from .store import ID_RE, NAME_RE, DriveConflict, Store, hash_key
from .trash import delete_scope
from .workspace_auth import WorkspaceAuth, same_origin
from .workspace_drive import DriveGrantRequired

DEVICE_COOKIE = "__Host-aa-account-device"
_HEADERS = {"Cache-Control": "no-store", "Referrer-Policy": "same-origin"}
_FORM_LIMIT = 4096
_DELETED = {"file": "File deleted", "project": "Project deleted"}
_FOLDER_DONE = {
    "created": "Folder created. Choose where new files go.",
    "added": "Folder added. Choose where new files go.",
    "shared": "Folder added. People you share it with in Google Drive can open what is saved there.",
    "removed": "Your folder is no longer used here. It stays in Google Drive.",
}


@dataclass(frozen=True)
class Principal:
    account_id: str
    device: Device | None = None
    google: GoogleIdentity | None = None


def _redirect(path: str) -> RedirectResponse:
    return RedirectResponse(path, status_code=303, headers=_HEADERS)


def _remember(response: Response, token: str) -> None:
    response.set_cookie(DEVICE_COOKIE, token, max_age=DEVICE_TTL, path="/", secure=True, httponly=True, samesite="lax")


def _clear(response: Response) -> None:
    response.delete_cookie(DEVICE_COOKIE, path="/", secure=True, httponly=True, samesite="lax")


async def _form(request: Request, allowed: set[str]) -> dict[str, str] | None:
    if request.headers.get("content-type", "").split(";", 1)[0].strip().lower() != "application/x-www-form-urlencoded":
        return None
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > _FORM_LIMIT:
            return None
        body += chunk
    try:
        items = parse_qsl(
            body.decode("utf-8"),
            keep_blank_values=False,
            strict_parsing=True,
            max_num_fields=len(allowed),
            errors="strict",
        )
    except (ValueError, UnicodeError):
        return None
    values = dict(items)
    return values if len(values) == len(items) and values.keys() <= allowed else None


def _client_bucket(request: Request) -> str:
    if request.client:
        try:
            return str(ipaddress.ip_address(request.client.host))
        except ValueError:
            pass
    return "unknown"


class AccountPages:
    def __init__(
        self,
        store: Store,
        config: Config,
        workspace: WorkspaceAuth | None = None,
        own_folders: OwnFolders | None = None,
        move: Callable[[str, str, str, str, str], Moved | None] | None = None,
    ) -> None:
        """``move`` takes the kind, the project or file, its agent, the person's Google subject and the
        place to go to; none when nothing can be moved between the two folders."""
        self.store, self.accounts = store, store.accounts
        self.own_folders = own_folders if workspace is not None else None
        self.move_item = move if self.own_folders is not None else None
        self.origin = config.public_url.rstrip("/")
        self.workspace = workspace
        self.google_enabled = workspace is not None
        self.extension_url = config.extension_url
        self.erase_drive = config.drive is not None and not config.drive_read_only

    def routes(self) -> list[Route]:
        routes = [
            Route("/account", self.account),
            Route("/account/claim", self.claim, methods=["GET", "POST"]),
            Route("/account/devices/sign-out", self.sign_out, methods=["POST"]),
            Route("/account/agents/key", self.issue_key, methods=["POST"]),
            Route("/account/agents/revoke", self.revoke_key, methods=["POST"]),
            Route("/account/extensions/disconnect", self.disconnect_extension, methods=["POST"]),
            Route("/account/delete", self.delete, methods=["POST"]),
            Route("/account/archive", self.archive, methods=["POST"]),
            Route("/account/restore", self.restore, methods=["POST"]),
            Route("/api/v1/me/account-claim", self.issue_claim, methods=["POST"]),
        ]
        if self.own_folders is not None:
            routes.append(Route("/account/places", self.places, methods=["POST"]))
        if self.move_item is not None:
            routes.append(Route("/account/move", self.move, methods=["POST"]))
        if not self.google_enabled:
            routes.extend(
                [
                    Route("/", self.home),
                    Route("/account/connect", self.connect, methods=["POST"]),
                    Route("/account/devices/connect", self.offer_pairing, methods=["POST"]),
                    Route("/account/recovery/key", self.issue_recovery, methods=["POST"]),
                    Route("/account/recover", self.recover, methods=["GET", "POST"]),
                ]
            )
        return routes

    def _same_origin(self, request: Request) -> bool:
        origins = request.headers.getlist("origin")
        return len(origins) == 1 and same_origin(origins[0], self.origin)

    same_origin = _same_origin

    @staticmethod
    async def form(request: Request, allowed: set[str]) -> dict[str, str] | None:
        """A same-origin account form with only ``allowed`` fields, each once."""
        return await _form(request, allowed)

    def _forbidden(self) -> Response:
        return Response(status_code=403, headers=_HEADERS)

    async def principal(self, request: Request) -> Principal | None:
        if self.google_enabled:
            identity = getattr(request.state, "workspace_identity", None)
            if identity is None:
                return None
            return Principal(await run_in_threadpool(self.accounts.google_account, identity.subject), google=identity)
        device = await run_in_threadpool(self.accounts.device, request.cookies.get(DEVICE_COOKIE))
        return Principal(device.account_id, device=device) if device else None

    async def home(self, request: Request) -> Response:
        if await self.principal(request):
            return _redirect("/account")
        response = await self._connect_page()
        if DEVICE_COOKIE in request.cookies:
            _clear(response)
        return response

    async def _connect_page(self, *, notice: str | None = None, status: int = 200) -> Response:
        allow_code = await run_in_threadpool(self.accounts.has_pairing)
        return pages.account_page(
            "account-entry.html", status, title="Connect a device", view="connect", allow_code=allow_code, notice=notice
        )

    async def connect(self, request: Request) -> Response:
        if not self._same_origin(request):
            return self._forbidden()
        if await self.principal(request):
            return _redirect("/account")
        values = await _form(request, {"code"})
        if not values or "code" not in values:
            return await self._connect_page(notice="Enter the connection code.", status=400)
        result = await run_in_threadpool(self.accounts.redeem_pairing, values["code"], client=_client_bucket(request))
        if result.status == "limited":
            response = await self._connect_page(notice="Too many tries. Wait a minute and try again.", status=429)
            response.headers["Retry-After"] = "60"
            return response
        if result.status != "connected":
            notice = (
                "Sign out another device before connecting this one."
                if result.status == "full"
                else "The code did not work. Check it or ask your other device for a new one."
            )
            return await self._connect_page(notice=notice, status=400)
        assert result.device_token
        response = _redirect("/account")
        _remember(response, result.device_token)
        return response

    async def issue_claim(self, request: Request) -> Response:
        values = request.headers.getlist("authorization")
        scheme, _, key = values[0].partition(" ") if len(values) == 1 else ("", "", "")
        if scheme.lower() != "bearer" or not key.strip() or len(key) > 512:
            return error(401, "unauthorized", "missing or unknown agent key")
        try:
            token = await run_in_threadpool(self.accounts.issue_claim, hash_key(key.strip()))
        except ClaimUnavailable:
            return error(409, "agent_already_linked", "this agent already belongs to an account")
        if token is None:
            return error(401, "unauthorized", "missing or unknown agent key")
        return JSONResponse(
            {"code": token, "url": self.origin + "/account/claim", "expires_in": CLAIM_TTL},
            status_code=201,
            headers=_HEADERS,
        )

    async def claim(self, request: Request) -> Response:
        if request.method == "POST" and not self._same_origin(request):
            return self._forbidden()
        principal = await self.principal(request)
        if self.google_enabled and principal is None:
            return _redirect("/auth/login?return=/account/claim")
        if request.method in ("GET", "HEAD"):
            return await self._claim_page(request, principal)
        values = await _form(request, {"code", "confirm", "proof"}) or {}
        token = values.get("code", "").strip()
        if values.keys() == {"code"}:
            preview = await run_in_threadpool(
                self.accounts.claim_preview, token, principal.account_id if principal else None
            )
            if preview:
                if request.headers.get("accept") == "application/json":
                    return JSONResponse({"agent": preview.agent, "proof": preview.proof}, headers=_HEADERS)
                return await self._claim_page(request, principal, preview=preview, token=token)
            message = (
                "Use the setup code, not the agent's key."
                if re.fullmatch(r"aa_[A-Za-z0-9_-]{43}", token)
                else "The setup code did not work. Ask your agent for a new one."
            )
            if request.headers.get("accept") == "application/json":
                return JSONResponse({"message": message}, status_code=400, headers=_HEADERS)
            return await self._claim_page(request, principal, notice=message, status=400)
        if values.keys() != {"code", "confirm", "proof"} or values.get("confirm") != "1":
            return await self._claim_page(request, principal, notice="Check the setup code again.", status=400)
        try:
            result = await run_in_threadpool(
                self.accounts.claim_agent,
                token,
                device_token=request.cookies.get(DEVICE_COOKIE) if not self.google_enabled else None,
                google_subject=principal.google.subject if principal and principal.google else None,
                proof=values["proof"],
            )
        except ClaimUnavailable:
            return await self._claim_page(
                request, principal, notice="Could not link the agent. Check the code and account again.", status=409
            )
        except AccountFull:
            return await self._claim_page(
                request, principal, notice="This account already has the maximum number of agents.", status=409
            )
        response = _redirect("/account?linked=1#account-agents")
        if result.device_token:
            _remember(response, result.device_token)
        return response

    async def _claim_page(
        self,
        request: Request,
        principal: Principal | None,
        *,
        preview: ClaimPreview | None = None,
        token: str | None = None,
        notice: str | None = None,
        status: int = 200,
    ) -> Response:
        if principal:
            return await self._render_account(
                request,
                principal,
                notice=notice,
                status=status,
                setup_mode="claim",
                claim_preview=preview,
                claim_code=token,
            )
        return pages.account_page(
            "account-entry.html",
            status,
            title="Link an agent",
            view="claim",
            account_setup=True,
            signed_in=False,
            claim_preview=preview,
            claim_code=token,
            notice=notice,
        )

    async def account(self, request: Request) -> Response:
        principal = await self.principal(request)
        if not principal:
            return _redirect("/auth/login?return=/account" if self.google_enabled else "/")
        query = request.query_params
        notice = "Agent linked." if query.get("linked") == "1" else None
        toast = "Extension disconnected." if query.get("disconnected") == "1" else _DELETED.get(query.get("deleted"))
        moved = await run_in_threadpool(self._moved, principal, query)
        put_away = await run_in_threadpool(self._put_away_now, principal, query)
        return await self._render_account(
            request, principal, notice=notice, toast=toast, moved=moved, put_away=put_away
        )

    async def _render_account(
        self,
        request: Request,
        principal: Principal,
        *,
        code: str | None = None,
        notice: str | None = None,
        toast: str | None = None,
        status: int = 200,
        setup_mode: str | None = None,
        claim_preview: ClaimPreview | None = None,
        claim_code: str | None = None,
        issued_name: str | None = None,
        setup: str | None = None,
        name_value: str | None = None,
        name_note: str | None = None,
        folder_link: str | None = None,
        folder_note: str | None = None,
        moved: dict | None = None,
        put_away: dict | None = None,
    ) -> Response:
        def collect():
            now = self.store.clock()
            agents = self.accounts.linked_agents(principal.account_id)
            projects, standalone, grouped = [], [], defaultdict(list)
            archived, put_projects = [], []
            for agent in agents:
                for a in self.store.list(agent.name):
                    (grouped[a.project] if a.project else standalone).append(a)
                archived.extend(self.store.list(agent.name, archived=True))
                projects.extend(self.store.projects(agent.name))
                put_projects.extend(self.store.projects(agent.name, archived=True))
            # The newest first; a project's own files keep its order.
            archived.sort(key=lambda a: a.archived_at, reverse=True)
            put_projects.sort(key=lambda p: p.archived_at, reverse=True)
            every = [*projects, *put_projects]
            for project in every:
                found = self.store.project(project.id, owner=project.owner)
                if found is not None:
                    grouped[project.id] = found[1]
            has_recovery = False
            if principal.device:
                token = request.cookies[DEVICE_COOKIE]
                devices = [
                    {"id": d.id, "current": d.id == principal.device.id, "since": d.created_at}
                    for d in self.accounts.devices(token)
                ]
                has_recovery = self.accounts.has_recovery_code(token)
            else:
                assert self.workspace and principal.google
                devices = [
                    {"id": d.id, "current": d.current, "since": d.created_at}
                    for d in self.workspace.devices(request, principal.google.subject)
                ]
            inside = defaultdict(list)  # deleted with their project, those in the archive too
            for a in archived:
                inside[a.project].append(a.id)
            for p in every:
                inside[p.id].extend(a.id for a in grouped[p.id])
            lone = [*standalone, *archived]
            files = [*lone, *(a for p in every for a in grouped[p.id])]
            rows = {p.id: pages.file_rows(grouped[p.id], now) for p in every}
            return {
                "agents": agents,
                "extensions": self.accounts.account_keys(principal.account_id),
                "projects": [(p, rows[p.id]) for p in projects],
                "standalone": pages.file_rows(standalone, now),
                "archived_projects": [(p, rows[p.id]) for p in put_projects],
                "archived_files": pages.file_rows(archived, now),
                "since": {
                    i.id: {
                        "text": pages.ago(i.archived_at, now),
                        "iso": iso(i.archived_at) if now - i.archived_at >= 86400 else None,
                    }
                    for i in (*put_projects, *archived)
                },
                "project_titles": {p.id: p.title for p in every},
                "delete_scopes": {p.id: delete_scope(p.title, inside[p.id]) for p in every}
                | {a.id: delete_scope(a.title, [a.id]) for a in files},
                "in_drive": self.store.trash.kept_in_drive(principal.account_id),
                "devices": devices,
                "has_recovery": has_recovery,
                "suggested_name": self.accounts.suggested_agent_name(),
                **self._places(principal, every, files),
            }

        context = await run_in_threadpool(collect)
        return pages.account_page(
            "account.html",
            status,
            title="Your account",
            pairing=not self.google_enabled,
            code=code,
            notice=notice,
            toast=toast,
            extension_url=self.extension_url,
            # What the extension's Server field takes: the host (accounts need an https public URL).
            extension_server=urlsplit(self.origin).netloc,
            email=principal.google.email if principal.google else None,
            setup_mode=setup_mode,
            claim_preview=claim_preview,
            claim_code=claim_code,
            issued_name=issued_name,
            setup=setup,
            name_value=name_value,
            name_note=name_note,
            folder_link=folder_link,
            folder_note=folder_note,
            moved=moved,
            put_away=put_away,
            folder_done=_FOLDER_DONE.get(request.query_params.get("folder", "")) if request.method == "GET" else None,
            signed_in=True,
            copy=True,
            origin=self.origin,
            account_dashboard=True,
            account_setup=True,
            **context,
        )

    def _places(self, principal: Principal, projects: list, files: list) -> dict:
        """The two folders, and where the person sets access to each of these in their own one."""
        if self.own_folders is None:
            return {"places": None, "own_access": {}, "goes_to": {}}
        places, access, goes_to = self.own_folders.places(principal.account_id), {}, {}
        read_only = {i.id for i in (*projects, *files) if i.archived_at is not None}
        if places.own is not None:
            for kind, items in (("project", projects), ("file", files)):
                for item, (root, object_id) in self.store.drive_layout.roots(kind, [i.id for i in items]).items():
                    if root == places.own:
                        access[item] = drive_link(kind, object_id)
                    # The oldest files are right in the shared folder and stay there.
                    if self.move_item is not None and item not in read_only and (kind == "project" or root is not None):
                        goes_to[item] = SHARED if root == places.own else OWN
        return {
            "places": places,
            "own_access": access,
            "goes_to": goes_to,
            "shared_folder_url": self.own_folders.shared_url,
            "own_folder_in_use": self.own_folders.in_use(principal.account_id),
        }

    async def places(self, request: Request) -> Response:
        """Where new files go; add, change or stop using the person's own folder."""
        if not self._same_origin(request):
            return self._forbidden()
        principal = await self.principal(request)
        if not principal:
            return _redirect("/")
        assert self.own_folders is not None and principal.google is not None
        values = await _form(request, {"default", "action", "link"}) or {}
        account, subject = principal.account_id, principal.google.subject
        action, link = values.get("action"), values.get("link", "")
        as_json = request.headers.get("accept") == "application/json"
        done = "/account#account-places"
        try:
            if "default" in values:
                places = await run_in_threadpool(self.own_folders.set_default, account, values["default"])
                if as_json:
                    return JSONResponse({"default": places.default}, headers=_HEADERS)
            elif action == "create":
                await run_in_threadpool(self.own_folders.create, account, subject)
                done = "/account?folder=created#account-places"
            elif action == "use":
                shared = await run_in_threadpool(self.own_folders.use, account, subject, link)
                done = f"/account?folder={'shared' if shared else 'added'}#account-places"
            elif action == "forget":
                await run_in_threadpool(self.own_folders.forget, account)
                done = "/account?folder=removed#account-places"
            else:
                raise PlaceError("bad_request", "Choose what to do with the folder.")
        except PlaceError as exc:
            if action == "create" and exc.code == "own_folder_exists":
                return _redirect(done)  # the button was pressed twice, or on an old page
            status = 400 if exc.code == "bad_request" else 409
            if as_json:
                return error(status, exc.code, str(exc))
            return await self._render_account(request, principal, status=status, folder_link=link, folder_note=str(exc))
        except DriveGrantRequired:
            return _redirect("/auth/drive-access?return=/account")
        except DriveAccessError:
            note = "Google Drive refused this with your account."
            return await self._render_account(request, principal, status=403, folder_link=link, folder_note=note)
        except DriveError:
            note = "Google Drive did not answer. Try again."
            return await self._render_account(request, principal, status=503, folder_link=link, folder_note=note)
        return _redirect(done)

    async def move(self, request: Request) -> Response:
        """A project, or a file outside one, between the shared folder and the person's own."""
        if not self._same_origin(request):
            return self._forbidden()
        principal = await self.principal(request)
        if not principal:
            return _redirect("/")
        assert self.own_folders is not None and self.move_item is not None and principal.google is not None
        values = await _form(request, {"kind", "target", "place", "confirm"}) or {}
        kind, target, place = values.get("kind"), values.get("target", ""), values.get("place")
        if kind not in ("file", "project") or place not in (SHARED, OWN) or not re.fullmatch(ID_RE, target):
            return pages.message(404, "File or project not found.")
        found = await run_in_threadpool(self.own_folders.movable, principal.account_id, kind, target)
        if found is None:
            return pages.message(404, "File or project not found.")
        owner, title, files = found
        if place == SHARED and values.get("confirm") != "1":  # more people will open it
            return pages.account_page(
                "account-move.html", 200, title="Move to the shared folder?", item=title, kind=kind, target=target,
                files=files,
            )  # fmt: skip
        try:
            moved = await run_in_threadpool(self.move_item, kind, target, owner, principal.google.subject, place)
        except DriveGrantRequired:
            return _redirect("/auth/drive-access?return=/account")
        except PlaceError as exc:
            status, notice = 409, str(exc)
            if exc.code == "no_own_folder":  # its own text speaks to an agent
                notice = "You have no folder of your own here now. Add it under Where files are saved."
        except DriveConflict:
            status, notice = 409, "Something of it is being saved or moved. Try again in a few minutes."
        except DriveAccessError:
            status, notice = 403, "Google Drive refused to move it with your account."
        except DriveError:
            status, notice = 503, "Google Drive did not answer. Look again in a few minutes where it is."
        else:
            if moved is None:
                return pages.message(404, "File or project not found.")
            people = (
                {True: "&people=1", None: "&people=unknown"}.get(moved.shared_directly, "") if moved.into_own else ""
            )
            return _redirect(f"/account?moved={kind}&item={target}{people}#account-undo-move")
        return await self._render_account(request, principal, status=status, notice=f"{title}: {notice}")

    def _moved(self, principal: Principal, query: Mapping[str, str]) -> dict | None:
        """What the page says after a move: where the item is now, as the service has it."""
        kind, item = query.get("moved"), query.get("item", "")
        if self.move_item is None or kind not in ("file", "project") or not re.fullmatch(ID_RE, item):
            return None
        found = self.own_folders.movable(principal.account_id, kind, item)
        root, object_id = self.store.drive_layout.roots(kind, [item]).get(item, (None, None))
        if found is None:
            return None
        mine = root is not None and root == self.own_folders.places(principal.account_id).own
        people = query.get("people") if mine and query.get("people") in ("1", "unknown") else None
        return {
            "kind": kind,
            "item": item,
            "title": found[1],
            "mine": mine,
            "people": people,
            "access": drive_link(kind, object_id),
        }

    @staticmethod
    def _binding(request: Request, principal: Principal) -> dict[str, str | None]:
        return {
            "device_token": request.cookies.get(DEVICE_COOKIE) if principal.device else None,
            "google_subject": principal.google.subject if principal.google else None,
        }

    async def archive(self, request: Request) -> Response:
        return await self._put_away(request, True)

    async def restore(self, request: Request) -> Response:
        return await self._put_away(request, False)

    async def _put_away(self, request: Request, away: bool) -> Response:
        """A file or a project into the archive or out of it, at once."""
        if not self._same_origin(request):
            return self._forbidden()
        principal = await self.principal(request)
        if not principal:
            return _redirect("/")
        values = await _form(request, {"kind", "target", "back"}) or {}
        kind, target = values.get("kind"), values.get("target", "")
        if kind not in ("file", "project") or not re.fullmatch(ID_RE, target):
            return pages.message(404, "File or project not found.")
        archive = self.store.archive
        found = await run_in_threadpool(archive.found, principal.account_id, kind, target)
        if found is None:
            return pages.message(404, "File or project not found.")
        owner, title, _ = found
        try:
            done = await run_in_threadpool(archive.put if away else archive.restore, kind, target, owner=owner)
        except ArchiveError as exc:
            return await self._render_account(request, principal, status=409, notice=f"{title}: {exc.message}")
        if not done:
            return pages.message(404, "File or project not found.")
        if away:
            return _redirect(f"/account?archived={kind}&item={target}#account-undo-archive")
        if values.get("back") == "here":  # pressed on the item's own page
            return _redirect(f"/{'p' if kind == 'project' else 'a'}/{target}")
        return _redirect(f"/account?restored={kind}&item={target}")

    async def restores(self, request: Request, kind: str, item: str) -> bool:
        """Whether this person can bring the file or the project back by itself: it is theirs and has its own mark."""
        principal = await self.principal(request)
        if principal is None:
            return False
        found = await run_in_threadpool(self.store.archive.found, principal.account_id, kind, item)
        return found is not None and found[2] is not None

    def _put_away_now(self, principal: Principal, query: Mapping[str, str]) -> dict | None:
        """What the page says after that: the item as the service has it."""
        away = "archived" in query
        kind, item = query.get("archived" if away else "restored"), query.get("item", "")
        if kind not in ("file", "project") or not re.fullmatch(ID_RE, item):
            return None
        found = self.store.archive.found(principal.account_id, kind, item)
        if found is None or (found[2] is not None) != away:
            return None
        return {"kind": kind, "item": item, "title": found[1], "away": away}

    async def delete(self, request: Request) -> Response:
        """For good, after one question. With scripts the account asks it in a dialog, without them this page does."""
        if not self._same_origin(request):
            return self._forbidden()
        principal = await self.principal(request)
        if not principal:
            return _redirect("/")
        values = await _form(request, {"kind", "target", "confirm"}) or {}
        kind, target, confirm = values.get("kind"), values.get("target", ""), values.get("confirm")
        if (
            kind not in ("file", "project")
            or not re.fullmatch(ID_RE, target)
            or (confirm is not None and not re.fullmatch(r"[a-f0-9]{64}", confirm))
        ):
            return pages.message(404, "File or project not found.")
        result = await run_in_threadpool(
            self.store.trash.delete,
            kind,
            target,
            confirm=confirm,
            erase_drive=self.erase_drive,
            **self._binding(request, principal),
        )
        if result.status == "missing":
            return pages.message(404, "File or project not found.")
        if result.status == "retained":
            return await self._render_account(
                request, principal, status=409, notice="Files in Google Drive cannot be deleted now. Try again later."
            )
        if result.status == "busy":
            return await self._render_account(
                request, principal, status=409, notice="It is being saved or moved. Try again in a few minutes."
            )
        if result.status in ("confirm", "changed"):
            changed = result.status == "changed"
            return pages.account_page(
                "account-delete.html", 409 if changed else 200, title="Delete for good?", kind=kind, target=target,
                scope=result.scope, in_drive=result.in_drive, changed=changed,
            )  # fmt: skip
        return _redirect(f"/account?deleted={kind}")

    async def issue_key(self, request: Request) -> Response:
        if not self._same_origin(request):
            return self._forbidden()
        principal = await self.principal(request)
        if not principal:
            return _redirect("/")
        as_json = request.headers.get("accept") == "application/json"
        values = await _form(request, {"name", "purpose"}) or {}
        purpose = values.get("purpose", "new")
        # Create key's name is typed: spaces become hyphens. Issue new key
        # posts a listed agent's name, an identifier, taken exactly.
        typed = values.get("name", "")
        name = browser_agent_name(typed) if purpose == "new" else typed.strip()

        async def failed(message: str, status: int, *, about_name: bool = False) -> Response:
            # A refused name is the note under Create key's name field, which
            # then shows the name as checked; the rest goes to the panel's
            # status line, or above the page without the script.
            about_name = about_name and purpose == "new"
            if as_json:
                body = {"message": message, **({"field": "name", "name": name} if about_name else {})}
                return JSONResponse(body, status_code=status, headers=_HEADERS)
            if about_name:
                return await self._render_account(
                    request, principal, status=status, setup_mode="new", name_value=name, name_note=message
                )
            return await self._render_account(request, principal, status=status, notice=message, setup_mode="new")

        if purpose not in ("new", "reissue") or not re.fullmatch(NAME_RE, name):
            return await failed(pages.AGENT_NAME_REFUSED, 400, about_name=True)
        try:
            key = await run_in_threadpool(
                self.accounts.issue_agent_key, name, reissue=purpose == "reissue", **self._binding(request, principal)
            )
        except AgentNameUnavailable:
            return await failed(
                "This agent name is not available. Check Agent keys or choose another name.", 409, about_name=True
            )
        except AccountFull:
            return await failed("This account already has the maximum number of agents.", 409)
        if key is None:
            return _redirect("/")
        setup = pages.key_setup(key, self.origin)
        if as_json:
            return JSONResponse({"name": name, "setup": setup}, status_code=201, headers=_HEADERS)
        return await self._render_account(request, principal, setup_mode="new", issued_name=name, setup=setup)

    async def revoke_key(self, request: Request) -> Response:
        if not self._same_origin(request):
            return self._forbidden()
        principal = await self.principal(request)
        if not principal:
            return _redirect("/")
        values = await _form(request, {"name", "confirm"})
        agents = await run_in_threadpool(self.accounts.linked_agents, principal.account_id)
        if not values or not any(a.name == values.get("name") and a.active and not a.admin for a in agents):
            return pages.message(404, "Key not found.")
        name = values["name"]
        if values.get("confirm") != "1":
            return pages.account_page("account-revoke-key.html", 200, title="Revoke this key?", agent=name)
        if not await run_in_threadpool(self.accounts.revoke_agent_key, name, **self._binding(request, principal)):
            return pages.message(404, "Key not found.")
        return _redirect("/account")

    async def disconnect_extension(self, request: Request) -> Response:
        if not self._same_origin(request):
            return self._forbidden()
        principal = await self.principal(request)
        if not principal:
            return _redirect("/")
        values = await _form(request, {"id"}) or {}
        key_id = values.get("id", "")
        if not re.fullmatch(ID_RE, key_id) or not await run_in_threadpool(
            self.accounts.disconnect_extension, key_id, **self._binding(request, principal)
        ):
            return pages.message(404, "Extension not found.")
        return _redirect("/account?disconnected=1")

    async def issue_recovery(self, request: Request) -> Response:
        if not self._same_origin(request):
            return self._forbidden()
        principal = await self.principal(request)
        if not principal or not principal.device:
            return _redirect("/")
        code = await run_in_threadpool(self.accounts.issue_recovery_code, request.cookies[DEVICE_COOKIE])
        if not code:
            return _redirect("/")
        return pages.account_page(
            "account-recovery-code.html", 200, title="Save your recovery code", copy=True, code=code
        )

    async def recover(self, request: Request) -> Response:
        if request.method == "POST" and not self._same_origin(request):
            return self._forbidden()
        if await self.principal(request):
            return _redirect("/account")
        context = {"title": "Restore access to your account", "view": "recover"}
        if request.method in ("GET", "HEAD"):
            return pages.account_page("account-entry.html", 200, **context)
        values = await _form(request, {"code"})
        code = values.get("code", "").strip() if values else ""
        token = await run_in_threadpool(self.accounts.recover, code)
        if not token:
            return pages.account_page(
                "account-entry.html", 400, **context, notice="The recovery code did not work. Check your saved code."
            )
        response = _redirect("/account")
        _remember(response, token)
        return response

    async def offer_pairing(self, request: Request) -> Response:
        if not self._same_origin(request):
            return self._forbidden()
        principal = await self.principal(request)
        if not principal or not principal.device:
            return _redirect("/")
        code = await run_in_threadpool(self.accounts.offer_pairing, request.cookies[DEVICE_COOKIE])
        if not code:
            return _redirect("/")
        return await self._render_account(request, principal, code=code)

    async def sign_out(self, request: Request) -> Response:
        if not self._same_origin(request):
            return self._forbidden()
        principal = await self.principal(request)
        if not principal:
            return _redirect("/")
        values = await _form(request, {"device"})
        id_ = values.get("device", "") if values else ""
        if not re.fullmatch(ID_RE, id_):
            return pages.message(404, "Device not found.")
        if self.workspace and principal.google:
            current = await run_in_threadpool(self.workspace.revoke_device, request, principal.google.subject, id_)
            if current is None:
                return pages.message(404, "Device not found.")
            if current:
                response = _redirect("/auth/signed-out")
                self.workspace.clear_session(response)
                return response
            return _redirect("/account")
        assert principal.device
        if not await run_in_threadpool(
            self.accounts.revoke_device,
            request.cookies[DEVICE_COOKIE],
            id_,
        ):
            return pages.message(404, "Device not found.")
        if id_ == principal.device.id:
            response = _redirect("/")
            _clear(response)
            return response
        return _redirect("/account")
