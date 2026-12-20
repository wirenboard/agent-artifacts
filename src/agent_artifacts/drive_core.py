"""Asynchronous Google Drive over one shared HTTP client: access keys, metadata and streamed revisions."""

from __future__ import annotations

import asyncio
import hashlib
import http.cookiejar
import json
import os
import time
from collections import Counter
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from contextlib import asynccontextmanager

import anyio
import anyio.to_thread
import httpx2

from . import drive_calls
from .config import WorkspaceConfig
from .drive_grants import DriveGrantStoreError, WorkspaceDriveGrants
from .drive_storage import (
    _API,
    _CAPACITY_REASONS,
    _FIELDS,
    _JSON_LIMIT,
    DriveAccessError,
    DriveCapacityError,
    DriveProtocolError,
    DriveRevision,
    DriveTransientError,
    _revision_url,
    _segment,
)
from .google_oidc import DRIVE_SCOPE, TOKEN_ENDPOINT, drive_scope_granted, valid_oauth_token
from .workspace_drive import DriveGrantRequired

_MAX_TOKEN_RESPONSE = 16 * 1024
_REFRESH_TIMEOUT = 8.0
_EARLY_RENEWAL = 60.0
_METADATA_TIMEOUT = 2.0
_MEDIA_TIMEOUT = 10.0
_WRITE_TIMEOUT = 30.0
_RETRY_BUDGET_SECONDS = 30.0
_UNBOUNDED_PAUSE_SECONDS = 2.0
_LIMIT_PAUSE_SECONDS = 1.0
_RATE_REASONS = frozenset({"rateLimitExceeded", "userRateLimitExceeded"})
_UNAVAILABLE = "Google authorization is temporarily unavailable"
_now = time.monotonic

Fetch = Callable[[float], Awaitable[tuple[str, float]]]


def google_client(
    environ: Mapping[str, str] = os.environ, *, transport: httpx2.AsyncBaseTransport | None = None
) -> httpx2.AsyncClient:
    """The process's one client to Google; ``AA_GOOGLE_HTTP2=0`` keeps it on HTTP/1.1."""
    http2 = environ.get("AA_GOOGLE_HTTP2", "1")
    if http2 not in ("0", "1"):
        raise ValueError("AA_GOOGLE_HTTP2 must be 0 or 1")
    return httpx2.AsyncClient(
        # Google sets cookies; with one client for everybody, a kept cookie would follow the next person.
        cookies=http.cookiejar.CookieJar(http.cookiejar.DefaultCookiePolicy(allowed_domains=[])),
        trust_env=False,
        follow_redirects=False,
        http2=http2 == "1",
        limits=httpx2.Limits(max_connections=64, max_keepalive_connections=32, keepalive_expiry=120),
        timeout=httpx2.Timeout(connect=5.0, read=_MEDIA_TIMEOUT, write=_WRITE_TIMEOUT, pool=5.0),
        transport=transport,
    )


def _remaining(deadline: float) -> float:
    remaining = deadline - _now()
    if remaining <= 0:
        raise DriveTransientError("Drive read stopped or timed out")
    return remaining


async def _close(response: httpx2.Response) -> None:
    with anyio.CancelScope(shield=True):
        await response.aclose()


async def exchange(
    client: httpx2.AsyncClient,
    workspace: WorkspaceConfig,
    refresh_token: str,
    *,
    timeout: float,
    account: str | None = None,
) -> tuple[str, float]:
    """A new access key for a refresh grant, and seconds it lasts (0 when Google does not say)."""
    with drive_calls.Call("token", account=account) as call:
        try:
            request = client.build_request(
                "POST",
                TOKEN_ENDPOINT,
                data={
                    "grant_type": "refresh_token",
                    "refresh_token": refresh_token,
                    "client_id": workspace.client_id,
                    "client_secret": workspace.client_secret,
                    "scope": DRIVE_SCOPE,
                },
                timeout=timeout,
            )
            response = await client.send(request, stream=True, follow_redirects=False)
            try:
                status = call.status = response.status_code
                if status not in (200, 400):
                    raise DriveTransientError(_UNAVAILABLE)
                body = bytearray()
                async for part in response.aiter_bytes():
                    body.extend(part)
                    if len(body) > _MAX_TOKEN_RESPONSE:
                        raise DriveTransientError("Google authorization returned an invalid response")
            finally:
                await _close(response)
            result = json.loads(body)
        except (httpx2.HTTPError, ValueError, RecursionError):
            raise DriveTransientError(_UNAVAILABLE) from None
        if not isinstance(result, dict):
            raise DriveTransientError("Google authorization returned an invalid response")
        if isinstance(result.get("error"), str):
            call.reason = result["error"]
        if status == 400 and result.get("error") == "invalid_grant":
            raise DriveGrantRequired("Google Drive authorization has expired or been revoked")
        if status != 200:
            raise DriveTransientError(_UNAVAILABLE)
        if "scope" in result and not drive_scope_granted(result["scope"]):
            raise DriveGrantRequired("Google did not grant Drive access")
        access, token_type = result.get("access_token"), result.get("token_type")
        if not valid_oauth_token(access) or not isinstance(token_type, str) or token_type.casefold() != "bearer":
            raise DriveTransientError("Google authorization returned an invalid response")
        lifetime = result.get("expires_in")
        return access, float(lifetime) if isinstance(lifetime, int) and not isinstance(lifetime, bool) else 0.0


class AccessKeys:
    """Read keys per subject and grant until a minute before expiry; one refresh per grant, shared by its waiters."""

    def __init__(self) -> None:
        self._keys: dict[tuple[str, str], tuple[str, float]] = {}
        self._refreshing: dict[tuple[str, str], asyncio.Task[str]] = {}
        self._sign_outs: Counter[str] = Counter()

    async def get(self, subject: str, grant: str, deadline: float, fetch: Fetch, *, refused: str | None = None) -> str:
        key = (subject, hashlib.sha256(grant.encode()).hexdigest())
        kept = self._keys.get(key)
        if kept is not None and (kept[0] == refused or _now() >= kept[1]):
            del self._keys[key]
        elif kept is not None:
            return kept[0]
        refresh = self._refreshing.get(key)
        if refresh is None:
            refresh = self._refreshing[key] = asyncio.ensure_future(self._refresh(key, subject, fetch))
            # read here, so a refresh every reader left is not reported as lost
            refresh.add_done_callback(lambda done: done.cancelled() or done.exception())
        try:
            return await asyncio.wait_for(asyncio.shield(refresh), _remaining(deadline))
        except TimeoutError:
            raise DriveTransientError(_UNAVAILABLE) from None

    async def _refresh(self, key: tuple[str, str], subject: str, fetch: Fetch) -> str:
        sign_outs = self._sign_outs[subject]
        try:
            with anyio.fail_after(_REFRESH_TIMEOUT):
                access, lifetime = await fetch(_REFRESH_TIMEOUT)
        except TimeoutError:
            raise DriveTransientError(_UNAVAILABLE) from None
        finally:
            if self._refreshing.get(key) is asyncio.current_task():
                del self._refreshing[key]
        if lifetime > _EARLY_RENEWAL and self._sign_outs[subject] == sign_outs:
            self._keys[key] = (access, _now() + lifetime - _EARLY_RENEWAL)
        return access

    def forget(self, subject: str) -> None:
        self._sign_outs[subject] += 1
        for kept in [self._keys, self._refreshing]:
            for key in [key for key in kept if key[0] == subject]:
                del kept[key]


class _Bearer:
    """One access key for every request; a write's key, never replaced."""

    def __init__(self, access: str) -> None:
        self.access = access

    async def send(self, client: httpx2.AsyncClient, method: str, url: str, **kwargs) -> httpx2.Response:
        return await self._send(client, self.access, method, url, **kwargs)

    @staticmethod
    async def _send(
        client: httpx2.AsyncClient, access: str, method: str, url: str, *, headers: dict | None = None, **kwargs
    ) -> httpx2.Response:
        request = client.build_request(
            method, url, headers={**(headers or {}), "Authorization": f"Bearer {access}"}, **kwargs
        )
        return await client.send(request, stream=True, follow_redirects=False)


class _RenewingBearer(_Bearer):
    """A read's kept key, shared by parallel requests: on 401, one new key and each refused GET repeated once."""

    def __init__(self, access: str, renew: Callable[[str], Awaitable[str]]) -> None:
        super().__init__(access)
        self._renew, self._renewed = renew, False
        self._failure: Exception | None = None
        self._lock = asyncio.Lock()

    async def send(self, client: httpx2.AsyncClient, method: str, url: str, **kwargs) -> httpx2.Response:
        access = self.access
        response = await self._send(client, access, method, url, **kwargs)
        if response.status_code != 401 or method != "GET":
            return response
        try:
            async with self._lock:
                if self.access == access:
                    if self._failure is not None:
                        raise self._failure
                    if self._renewed:
                        return response
                    self._renewed = True
                    try:
                        self.access = await self._renew(access)
                    except Exception as exc:
                        self._failure = exc
                        raise
                    except BaseException:
                        self._renewed = False
                        raise
                access = self.access
        except BaseException:
            await _close(response)
            raise
        await _close(response)
        return await self._send(client, access, method, url, **kwargs)


class DriveRequests:
    """Logged Drive requests; a ``deadline`` marks a read; GETs are repeated once on a passing failure."""

    def __init__(
        self,
        client: httpx2.AsyncClient,
        bearer: _Bearer,
        *,
        account: str | None,
        max_bytes: int,
        deadline: float | None = None,
    ) -> None:
        self._client, self._bearer, self._account, self._max_bytes = client, bearer, account, max_bytes
        self._deadline = deadline

    async def _request(self, method: str, url: str, *, kind: str, **kwargs) -> httpx2.Response:
        deadline = self._deadline
        ref = url.removeprefix(_API + "/").split("/", 1)[0] if url.startswith(_API + "/") else None
        started = _now()
        for retried in (False, True):
            try:
                with drive_calls.Call(kind, ref, self._account) as call:
                    call.retried = retried
                    return await self._send(call, method, url, **kwargs)
            except (DriveTransientError, DriveCapacityError):
                pause = None if retried or method != "GET" else _retry_pause(call)
                if deadline is None:
                    budget = _RETRY_BUDGET_SECONDS - (_now() - started)
                    if pause is None or pause > _UNBOUNDED_PAUSE_SECONDS or pause >= budget:
                        raise
                elif pause is None or pause >= deadline - _now():
                    raise
            await anyio.sleep(pause)

    async def _send(self, call: drive_calls.Call, method: str, url: str, **kwargs) -> httpx2.Response:
        deadline = self._deadline
        if deadline is None:
            timeout = _WRITE_TIMEOUT
        else:
            limit = _MEDIA_TIMEOUT if call.kind == "media" else _METADATA_TIMEOUT
            timeout = min(limit, _still_reading(call, deadline))
        failed = "Drive transport failed" + ("" if deadline is not None else "; write outcome may be unknown")
        try:
            response = await self._bearer.send(self._client, method, url, timeout=timeout, **kwargs)
        except httpx2.TimeoutException:
            call.reason = "timeout"
            raise DriveTransientError(failed) from None
        except (httpx2.NetworkError, httpx2.RemoteProtocolError):
            call.reason = "connection"
            raise DriveTransientError(failed) from None
        except httpx2.HTTPError:
            raise DriveTransientError(failed) from None
        call.status = response.status_code
        if deadline is not None:
            try:
                _still_reading(call, deadline)
            except DriveTransientError:
                await _close(response)
                raise
        if 200 <= response.status_code < 300:
            return response
        status = response.status_code
        reasons: list[str] = []
        try:
            call.retry_after = _retry_after(response)
            if status == 403:
                try:
                    errors = (await _json(response)).get("error", {}).get("errors", [])
                    if isinstance(errors, list):
                        reasons = [
                            e["reason"] for e in errors if isinstance(e, dict) and isinstance(e.get("reason"), str)
                        ]
                except (DriveProtocolError, DriveTransientError, AttributeError, TypeError):
                    pass
        finally:
            await _close(response)
        call.reason = next((r for r in reasons if r in _RATE_REASONS), reasons[0] if reasons else None)
        if status == 403 and any(reason in _CAPACITY_REASONS for reason in reasons):
            raise DriveCapacityError("Drive capacity or rate limit (HTTP 403)")
        if status in (401, 403, 404):
            denied = DriveAccessError(f"Drive access unavailable (HTTP {status})")
            denied.status = status
            raise denied
        if status in (429, 507):
            raise DriveCapacityError(f"Drive capacity or rate limit (HTTP {status})")
        if status >= 500 or status == 408:
            raise DriveTransientError(f"Drive temporarily unavailable (HTTP {status})")
        raise DriveProtocolError(f"Drive request rejected (HTTP {status})")

    async def metadata(self, file_id: str, *, kind: str = "file") -> dict:
        return await self._get_json(
            f"{_API}/{_segment(file_id)}", kind, {"supportsAllDrives": "true", "fields": _FIELDS}
        )

    async def revision(self, revision: DriveRevision) -> dict:
        return await self._get_json(_revision_url(revision), "revision", {"fields": "id"})

    async def _get_json(self, url: str, kind: str, params: dict[str, str]) -> dict:
        response = await self._request("GET", url, kind=kind, params=params, headers={"Accept-Encoding": "identity"})
        try:
            return await _json(response)
        finally:
            await _close(response)

    @asynccontextmanager
    async def media(self, revision: DriveRevision) -> AsyncIterator[AsyncIterator[bytes]]:
        """The revision's bytes as they arrive; leaving the block, cancelled or not, closes the response."""
        response = await self._request(
            "GET",
            _revision_url(revision),
            kind="media",
            params={"alt": "media"},
            headers={"Accept-Encoding": "identity"},
        )
        chunks = self._chunks(response)
        try:
            if response.headers.get("Content-Encoding", "identity").lower() not in ("", "identity"):
                raise DriveProtocolError("unexpected compressed Drive response")
            yield chunks
        finally:
            with anyio.CancelScope(shield=True):
                await chunks.aclose()
            await _close(response)

    async def _chunks(self, response: httpx2.Response) -> AsyncIterator[bytes]:
        deadline = self._deadline
        raw = response.aiter_raw()
        total = 0
        while True:
            try:
                with anyio.fail_after(_remaining(deadline) if deadline is not None else None):
                    chunk = await anext(raw)
            except StopAsyncIteration:
                return
            except TimeoutError:
                raise DriveTransientError("Drive read stopped or timed out") from None
            except httpx2.HTTPError:
                raise DriveTransientError("Drive revision stream failed") from None
            total += len(chunk)
            if total > self._max_bytes:
                raise DriveCapacityError("revision exceeds Drive transfer limit")
            yield chunk


class AsyncDrive:
    """Drive with each person's own grant, over the process's shared client; reads keep their key."""

    def __init__(
        self,
        client: httpx2.AsyncClient,
        workspace: WorkspaceConfig,
        grants: WorkspaceDriveGrants,
        *,
        max_bytes: int,
    ) -> None:
        self._client, self._workspace, self._grants, self._max_bytes = client, workspace, grants, max_bytes
        self._keys = AccessKeys()

    def forget(self, subject: str) -> None:
        self._keys.forget(subject)

    async def still_allowed(self, subject: str) -> bool | None:
        """Ask Google, past the kept keys, whether this person's grant still works; None without an answer or grant."""
        try:
            refresh = await anyio.to_thread.run_sync(self._grants.get, subject)
            if refresh is None:
                return None
            await exchange(self._client, self._workspace, refresh, timeout=_REFRESH_TIMEOUT, account=subject)
        except DriveGrantRequired:
            try:  # left here, it would end the next session too, also one that was signed in without Drive
                await anyio.to_thread.run_sync(self._grants.forget, subject, refresh)
            except DriveGrantStoreError:
                pass
            return False
        except (DriveGrantStoreError, DriveTransientError):
            return None
        return True

    @asynccontextmanager
    async def open(self, subject: str | None, *, deadline: float | None = None) -> AsyncIterator[DriveRequests]:
        """A read passes its ``deadline`` and reuses a kept key; a write gets a new key for this operation only."""
        if subject is None:
            raise DriveGrantRequired("No linked Workspace account has authorized Drive")
        try:
            refresh = await anyio.to_thread.run_sync(self._grants.get, subject)
        except DriveGrantStoreError:
            raise DriveTransientError(_UNAVAILABLE) from None
        if refresh is None:
            raise DriveGrantRequired("Google Drive is not authorized for this account")

        async def fetch(timeout: float) -> tuple[str, float]:
            return await exchange(self._client, self._workspace, refresh, timeout=timeout, account=subject)

        if deadline is None:
            bearer = _Bearer((await fetch(_REFRESH_TIMEOUT))[0])
        else:

            async def renew(refused: str) -> str:
                return await self._keys.get(subject, refresh, deadline, fetch, refused=refused)

            bearer = _RenewingBearer(await self._keys.get(subject, refresh, deadline, fetch), renew)
        yield DriveRequests(self._client, bearer, account=subject, max_bytes=self._max_bytes, deadline=deadline)


def _still_reading(call: drive_calls.Call, deadline: float) -> float:
    try:
        return _remaining(deadline)
    except DriveTransientError:
        call.reason = "stopped"
        raise


async def _json(response: httpx2.Response) -> dict:
    body = bytearray()
    try:
        async for chunk in response.aiter_bytes():
            body.extend(chunk)
            if len(body) > _JSON_LIMIT:
                raise DriveProtocolError("Drive JSON response exceeds limit")
    except httpx2.HTTPError:
        raise DriveTransientError("Drive response stream failed") from None
    try:
        data = json.loads(body)
        if not isinstance(data, dict):
            raise ValueError
        return data
    except (ValueError, UnicodeDecodeError, RecursionError):
        raise DriveProtocolError("invalid Drive JSON response") from None


def _retry_after(response: httpx2.Response) -> float | None:
    value = response.headers.get("Retry-After")
    return float(value) if value is not None and value.isascii() and value.isdigit() else None


def _retry_pause(call: drive_calls.Call) -> float | None:
    """Seconds to wait before repeating a read that failed for a passing reason; None when it must not be repeated."""
    if call.status is None:
        return 0.0 if call.reason in ("timeout", "connection") else None
    if call.status == 429 or (call.status == 403 and call.reason in _RATE_REASONS):
        return call.retry_after if call.retry_after is not None else _LIMIT_PAUSE_SECONDS
    return 0.0 if call.status >= 500 and call.status != 507 else None
