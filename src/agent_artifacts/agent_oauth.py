"""Connect an agent from the browser: OAuth 2.0 authorization code with PKCE.

A credential helper on the person's computer (a native app, RFC 8252) listens
on a loopback port, opens /oauth/authorize and exchanges the code it gets back
for a new account agent key at /oauth/token. The person only signs in and
presses Connect agent (Cancel is a plain link back to the helper with
access_denied); the key never passes through a page, the clipboard or
the agent's chat.

Before consent nothing is stored on the server: the checked request travels
in a host-only cookie. A code exists only after an account owner approved a
name, lives in this process's memory for CODE_TTL and is used once. The key is
created at the exchange, so no key exists for an abandoned code. The service
runs as one process; a restart cancels pending codes and the helper retries.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import re
import secrets
import threading
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from urllib.parse import parse_qsl, urlencode, urlparse

from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse, RedirectResponse, Response
from starlette.routing import Route

from . import pages
from .account_pages import AccountPages, Principal
from .accounts import MAX_ACCOUNT_KEYS, AccountFull, AgentNameUnavailable
from .config import CHROME_ID
from .credentials import browser_agent_name
from .store import NAME_RE, Store

CONNECT_PATH = "/account/agents/connect"
REQUEST_COOKIE = "__Host-aa-agent-connect"
REQUEST_TTL = 10 * 60
CODE_TTL = 2 * 60
# The key does not expire; clients ask again this often, and a revoked key
# then answers invalid_grant.
TOKEN_EXPIRES_IN = 24 * 60 * 60
MAX_CODES = 1000
# One account cannot use up the shared limit.
MAX_CODES_PER_ACCOUNT = 5
_TOKEN_FORM_LIMIT = 4096

_CLIENT_ID = re.compile(r"[A-Za-z0-9._-]{1,64}")
_PATH = r"/[A-Za-z0-9._~/-]{0,200}"
_LOOPBACK = re.compile(rf"(http://127\.0\.0\.1:([0-9]{{4,5}}))({_PATH})")
_EXTENSION = re.compile(rf"(https://[a-z0-9.]{{1,80}})({_PATH})")


def extension_origins(ids: Iterable[str]) -> dict[str, str]:
    """The redirect origin of each extension ID with its browser label: a Chrome ID
    is the host itself, Firefox derives the host from the SHA-1 of the add-on ID."""
    origins = {}
    for extension_id in ids:
        if CHROME_ID.fullmatch(extension_id):
            origins[f"https://{extension_id}.chromiumapp.org"] = "Chrome"
        else:
            digest = hashlib.sha1(extension_id.encode(), usedforsecurity=False).hexdigest()
            origins[f"https://{digest}.extensions.allizom.org"] = "Firefox"
    return origins


# The extension's own redirect origins for its pinned IDs: Chrome's unpacked build and its Web Store item,
# and Firefox. AA_EXTENSION_IDS adds a build of your own.
EXTENSIONS = extension_origins(
    ("ndianfncllmhgafjpfoigihmghbjdoaj", "kbfakenndogbafdlckfleadnplfpmfpl", "screenshots@agent-artifacts")
)
_STATE = re.compile(r"[\x21-\x7e]{1,512}")
_CHALLENGE = re.compile(r"[A-Za-z0-9_-]{43}")  # base64url SHA-256, no padding
_VERIFIER = re.compile(r"[A-Za-z0-9._~-]{43,128}")  # RFC 7636 section 4.1
_HEADERS = {"Cache-Control": "no-store", "Pragma": "no-cache"}
_PAGE_HEADERS = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}

INVALID_LINK = "This sign-in link is not valid. Start again from your agent."
EXPIRED = "This connection request has expired. Start again from your agent."


def redirect_target(value: str | None, extensions: Mapping[str, str] = EXTENSIONS) -> tuple[str, str | None] | None:
    """(origin, browser) of an accepted redirect URI, else None. The browser is
    "Chrome" or "Firefox" for an extension in ``extensions`` and None for a loopback helper."""
    if not value:
        return None
    if match := _LOOPBACK.fullmatch(value):
        return (match[1], None) if 1024 <= int(match[2]) <= 65535 and not match[2].startswith("0") else None
    match = _EXTENSION.fullmatch(value)
    return (match[1], extensions[match[1]]) if match and match[1] in extensions else None


def _s256(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def _with_query(uri: str, **params: str) -> str:
    return f"{uri}?{urlencode(params)}"


@dataclass(frozen=True)
class AuthorizationRequest:
    client_id: str
    redirect_uri: str
    state: str
    challenge: str
    nonce: str
    expires_at: float
    # The extension origins this server accepts; never part of the cookie.
    extensions: Mapping[str, str] = field(default_factory=lambda: EXTENSIONS, kw_only=True, compare=False, repr=False)

    @property
    def target(self) -> tuple[str, str | None]:
        found = redirect_target(self.redirect_uri, self.extensions)
        assert found
        return found

    @property
    def browser(self) -> str | None:
        return self.target[1]

    def encode(self) -> str:
        raw = json.dumps(
            [
                self.client_id,
                self.redirect_uri,
                self.state,
                self.challenge,
                self.nonce,
                self.expires_at,
            ],
            separators=(",", ":"),
        ).encode()
        return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")

    @classmethod
    def decode(
        cls, value: str | None, now: float, extensions: Mapping[str, str] = EXTENSIONS
    ) -> AuthorizationRequest | None:
        """The request from the browser's cookie; None when missing, damaged or expired."""
        if not value or len(value) > 3000:
            return None
        try:
            fields = json.loads(base64.urlsafe_b64decode(value + "=" * (-len(value) % 4)))
            request = cls(*fields, extensions=extensions)
        except (ValueError, TypeError, binascii.Error):
            return None
        valid = (
            isinstance(request.expires_at, (int, float))
            and request.expires_at > now
            and all(
                isinstance(v, str)
                for v in (
                    request.client_id,
                    request.redirect_uri,
                    request.state,
                    request.challenge,
                    request.nonce,
                )
            )
            and _CLIENT_ID.fullmatch(request.client_id)
            and redirect_target(request.redirect_uri, extensions)
            and _STATE.fullmatch(request.state)
            and _CHALLENGE.fullmatch(request.challenge)
            and re.fullmatch(r"[A-Za-z0-9_-]{43}", request.nonce)
        )
        return request if valid else None

    def proof(self, account_id: str) -> str:
        """Binds a consent form to this request and the account that saw it."""
        message = f"{self.nonce}\0{account_id}".encode()
        return hmac.new(b"aa-agent-connect-v1", message, hashlib.sha256).hexdigest()


@dataclass(frozen=True)
class Grant:
    account_id: str
    name: str
    client_id: str
    redirect_uri: str
    challenge: str
    expires_at: float
    browser: str | None = None  # an account key for this browser's extension, not an agent


class Codes:
    """One-time authorization codes, kept only as hashes in this process."""

    def __init__(self, clock: Callable[[], float]) -> None:
        self._clock = clock
        self._grants: dict[str, Grant] = {}
        self._lock = threading.Lock()

    @staticmethod
    def _hash(code: str) -> str:
        return hashlib.sha256(code.encode()).hexdigest()

    def issue(self, grant: Grant) -> str | None:
        """A new code for the grant; None when too many are pending."""
        code = secrets.token_urlsafe(32)
        with self._lock:
            now = self._clock()
            for key in [k for k, g in self._grants.items() if g.expires_at <= now]:
                del self._grants[key]
            mine = sum(g.account_id == grant.account_id for g in self._grants.values())
            if len(self._grants) >= MAX_CODES or mine >= MAX_CODES_PER_ACCOUNT:
                return None
            self._grants[self._hash(code)] = grant
        return code

    def take(self, code: str) -> Grant | None:
        """Use the code up; its grant if it was current."""
        with self._lock:
            grant = self._grants.pop(self._hash(code), None)
        return grant if grant and grant.expires_at > self._clock() else None


def _oauth_error(code: str, description: str, status: int = 400) -> JSONResponse:
    return JSONResponse({"error": code, "error_description": description}, status_code=status, headers=_HEADERS)


async def _token_form(request: Request) -> dict[str, str] | None:
    """A URL-encoded form with each field at most once, or None."""
    if request.headers.get("content-type", "").split(";", 1)[0].strip().lower() != "application/x-www-form-urlencoded":
        return None
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > _TOKEN_FORM_LIMIT:
            return None
        body += chunk
    try:
        items = parse_qsl(
            body.decode("utf-8"),
            keep_blank_values=True,
            strict_parsing=bool(body),
            max_num_fields=16,
            errors="strict",
        )
    except (ValueError, UnicodeError):
        return None
    values = dict(items)
    return values if len(values) == len(items) else None


class AgentOAuth:
    def __init__(self, store: Store, accounts: AccountPages, extension_ids: Iterable[str] = ()) -> None:
        self.store, self.accounts = store, accounts
        self.extensions = {**EXTENSIONS, **extension_origins(extension_ids)}
        self.codes = Codes(store.clock)

    def routes(self) -> list[Route]:
        return [
            Route("/oauth/authorize", self.authorize, methods=["GET"]),
            Route("/oauth/token", self.token, methods=["POST"]),
            Route("/oauth/revoke", self.revoke, methods=["POST"]),
            Route(CONNECT_PATH, self.connect, methods=["GET", "POST"]),
        ]

    # Authorization

    async def authorize(self, request: Request) -> Response:
        params = request.query_params
        if any(len(params.getlist(name)) > 1 for name in params.keys()):
            return pages.message(400, INVALID_LINK)
        client_id, redirect, state = (
            params.get("client_id"),
            params.get("redirect_uri"),
            params.get("state"),
        )
        # Never redirect to an address or with a state that was not checked.
        if not (
            client_id
            and _CLIENT_ID.fullmatch(client_id)
            and redirect_target(redirect, self.extensions)
            and state
            and _STATE.fullmatch(state)
        ):
            return pages.message(400, INVALID_LINK)
        assert redirect

        def refuse(code: str) -> Response:
            return RedirectResponse(
                _with_query(redirect, error=code, state=state),
                status_code=303,
                headers=_PAGE_HEADERS,
            )

        if params.get("response_type") != "code":
            return refuse("unsupported_response_type")
        challenge = params.get("code_challenge", "")
        if params.get("code_challenge_method") != "S256" or not _CHALLENGE.fullmatch(challenge):
            return refuse("invalid_request")
        pending = AuthorizationRequest(
            client_id,
            redirect,
            state,
            challenge,
            secrets.token_urlsafe(32),
            self.store.clock() + REQUEST_TTL,
            extensions=self.extensions,
        )
        response = RedirectResponse(CONNECT_PATH, status_code=303, headers=_PAGE_HEADERS)
        response.set_cookie(
            REQUEST_COOKIE,
            pending.encode(),
            max_age=REQUEST_TTL,
            path="/",
            secure=True,
            httponly=True,
            samesite="lax",
        )
        return response

    def _pending(self, request: Request) -> AuthorizationRequest | None:
        return AuthorizationRequest.decode(request.cookies.get(REQUEST_COOKIE), self.store.clock(), self.extensions)

    async def _consent_page(
        self,
        principal: Principal,
        pending: AuthorizationRequest,
        *,
        name: str | None = None,
        notice: str | None = None,
        name_invalid: bool = False,
        status: int = 200,
    ) -> Response:
        """The consent page; a notice is the note under the name field, and
        name_invalid marks the name it shows as refused."""
        origin, browser = pending.target
        if name is None and not browser:
            name = await run_in_threadpool(self.store.accounts.suggested_agent_name)
        return pages.agent_connect_page(
            status,
            origin=origin,
            browser=browser,
            server=urlparse(self.accounts.origin).netloc,
            name=name,
            notice=notice,
            name_invalid=name_invalid,
            proof=pending.proof(principal.account_id),
            email=principal.google.email if principal.google else None,
            cancel=_with_query(pending.redirect_uri, error="access_denied", state=pending.state),
        )

    async def connect(self, request: Request) -> Response:
        if request.method == "POST" and not self.accounts.same_origin(request):
            return Response(status_code=403, headers=_PAGE_HEADERS)
        principal = await self.accounts.principal(request)
        if principal is None:
            # Workspace middleware has already sent a signed-out browser to sign in.
            return RedirectResponse("/", status_code=303, headers=_PAGE_HEADERS)
        pending = self._pending(request)
        if pending is None:
            return pages.message(410, EXPIRED)
        if request.method in ("GET", "HEAD"):
            return await self._consent_page(principal, pending)
        if pending.browser:
            return await self._approve_extension(request, principal, pending)
        values = await self.accounts.form(request, {"name", "proof"}) or {}
        name = browser_agent_name(values.get("name", ""))
        if not hmac.compare_digest(values.get("proof", ""), pending.proof(principal.account_id)):
            return await self._consent_page(
                principal, pending, name=name, status=409, notice="This request changed. Check it again."
            )
        if not re.fullmatch(NAME_RE, name):
            return await self._consent_page(
                principal,
                pending,
                name=name,
                status=400,
                notice=pages.AGENT_NAME_REFUSED,
                name_invalid=True,
            )
        try:
            await run_in_threadpool(self.store.accounts.check_new_agent, principal.account_id, name)
        except AgentNameUnavailable:
            return await self._consent_page(
                principal,
                pending,
                name=name,
                status=409,
                notice="This agent name is not available. Choose another name.",
                name_invalid=True,
            )
        except AccountFull:
            return await self._consent_page(
                principal,
                pending,
                name=name,
                status=409,
                notice="This account already has the maximum number of agents.",
            )
        return await self._issue_code(principal, pending, name)

    async def _approve_extension(
        self, request: Request, principal: Principal, pending: AuthorizationRequest
    ) -> Response:
        values = await self.accounts.form(request, {"proof"}) or {}
        notice = None
        if not hmac.compare_digest(values.get("proof", ""), pending.proof(principal.account_id)):
            notice = "This request changed. Check it again."
        elif len(await run_in_threadpool(self.store.accounts.account_keys, principal.account_id)) >= MAX_ACCOUNT_KEYS:
            notice = "This account already has the maximum number of extensions."
        if notice:
            return await self._consent_page(principal, pending, status=409, notice=notice)
        return await self._issue_code(principal, pending, "")

    async def _issue_code(self, principal: Principal, pending: AuthorizationRequest, name: str) -> Response:
        code = self.codes.issue(
            Grant(
                principal.account_id,
                name,
                pending.client_id,
                pending.redirect_uri,
                pending.challenge,
                self.store.clock() + CODE_TTL,
                pending.browser,
            )
        )
        if code is None:
            return await self._consent_page(
                principal,
                pending,
                name=name or None,
                status=503,
                notice="Too many connections are waiting. Try again in a minute.",
            )
        return self._finish(_with_query(pending.redirect_uri, code=code, state=pending.state))

    @staticmethod
    def _finish(location: str) -> Response:
        response = RedirectResponse(location, status_code=303, headers=_PAGE_HEADERS)
        response.delete_cookie(REQUEST_COOKIE, path="/", secure=True, httponly=True, samesite="lax")
        return response

    # Token and revocation (RFC 6749 section 4.1.3 and 6, RFC 7009)

    async def token(self, request: Request) -> Response:
        form = await _token_form(request)
        if form is None:
            return _oauth_error("invalid_request", "send one URL-encoded form of at most 4 KB")
        grant_type = form.get("grant_type")
        if grant_type == "authorization_code":
            return await self._exchange(form)
        if grant_type == "refresh_token":
            key = form.get("refresh_token", "")
            name = await run_in_threadpool(self.store.agent_for_key, key) if 0 < len(key) <= 512 else None
            who = {"agent": name} if name else {}
            if not who and 0 < len(key) <= 512 and await run_in_threadpool(self.store.accounts.use_account_key, key):
                who = {"account_key": True}
            if not who:
                return _oauth_error(
                    "invalid_grant",
                    "the key was revoked or does not exist; connect again",
                )
            return JSONResponse(
                {"access_token": key, "token_type": "Bearer", "expires_in": TOKEN_EXPIRES_IN, **who},
                headers=_HEADERS,
            )
        return _oauth_error("unsupported_grant_type", "use authorization_code or refresh_token")

    async def _exchange(self, form: dict[str, str]) -> Response:
        code, verifier = form.get("code", ""), form.get("code_verifier", "")
        if not code or len(code) > 512 or not _VERIFIER.fullmatch(verifier):
            return _oauth_error("invalid_request", "code and a PKCE code_verifier are required")
        grant = self.codes.take(code)
        if (
            grant is None
            or form.get("client_id") != grant.client_id
            or form.get("redirect_uri") != grant.redirect_uri
            or not hmac.compare_digest(_s256(verifier), grant.challenge)
        ):
            return _oauth_error("invalid_grant", "the code is invalid, expired or already used")
        accounts = self.store.accounts
        try:
            if grant.browser:
                key = await run_in_threadpool(accounts.create_account_key, grant.account_id, grant.browser)
                who = {"account_key": True}
            else:
                key = await run_in_threadpool(accounts.create_consented_agent, grant.account_id, grant.name)
                who = {"agent": grant.name}
        except AgentNameUnavailable:
            return _oauth_error("invalid_grant", "the agent name is no longer available; connect again")
        except AccountFull:
            return _oauth_error("invalid_grant", "the account already has the maximum number of keys")
        return JSONResponse(
            {"access_token": key, "token_type": "Bearer", "refresh_token": key, "expires_in": TOKEN_EXPIRES_IN, **who},
            headers=_HEADERS,
        )

    async def revoke(self, request: Request) -> Response:
        form = await _token_form(request)
        if form is None or not form.get("token"):
            return _oauth_error("invalid_request", "send the key as token in a URL-encoded form")
        await run_in_threadpool(self.store.accounts.revoke_key, form["token"])
        return Response(status_code=200, headers=_HEADERS)
