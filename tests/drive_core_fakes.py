"""Google's token endpoint and Drive on httpx2.MockTransport, for the asynchronous Drive core."""

from collections import Counter
from urllib.parse import parse_qs

import anyio
import httpx2

import agent_artifacts.drive_core as drive_core
from agent_artifacts.config import WorkspaceConfig
from agent_artifacts.drive_core import AsyncDrive, google_client
from agent_artifacts.drive_storage import DriveRevision
from agent_artifacts.google_oidc import DRIVE_SCOPE

POLICY = WorkspaceConfig("workspace-client", "synthetic-client-secret", "company.example")
PEOPLE = ("author", "viewer")
ROOT, FOLDER, FILE, REVISION = "root-folder", "project-folder", "kept-file", "rev-1"
FOLDER_MIME = "application/vnd.google-apps.folder"
KEPT = DriveRevision(FILE, REVISION)


def refresh_of(who):
    return "synthetic-refresh-value-" + who


class Stream(httpx2.AsyncByteStream):
    """A body that may break or stop after its chunks, and may take a while to close."""

    def __init__(self, chunks, *, hang=False, broken=False, closing=0.0):
        self.chunks, self.hang, self.broken, self.closing, self.closed = chunks, hang, broken, closing, False

    async def __aiter__(self):
        for chunk in self.chunks:
            yield chunk
        if self.broken:
            raise httpx2.ReadError("reset mid-body")
        if self.hang:
            await anyio.sleep_forever()

    async def aclose(self):
        await anyio.sleep(self.closing)
        self.closed = True


class FakeGoogle:
    """Counts refreshes, operations and revision reads; a queued failure answers the next request of its kind."""

    def __init__(self):
        self.entries = {
            ROOT: {"id": ROOT, "mimeType": FOLDER_MIME, "trashed": False},
            FOLDER: {"id": FOLDER, "mimeType": FOLDER_MIME, "trashed": False, "parents": [ROOT]},
            FILE: {"id": FILE, "mimeType": "text/html", "trashed": False, "parents": [FOLDER]},
        }
        self.media = {(FILE, REVISION): [b"kept ", b"bytes"]}
        self.invalid = set()
        self.refused = set()
        self.failures = []
        self.delay = 0.0
        self.now = 0.0
        self.wait = 0.0
        self.hang = False
        self.set_cookie = None
        self.refreshes, self.operations, self.revision_reads = [], [], []
        self.requests, self.timeouts, self.streams = [], [], []
        self._issued = Counter()
        self.keys = {}
        self.transport = httpx2.MockTransport(self.handle)

    def fail(self, failure, kind=None):
        self.failures.append((kind, failure))

    def refuse(self, who):
        """Refuse the key last given to this person with 401."""
        self.refused.add(self.current(who))

    def current(self, who):
        return f"synthetic-access-value-{who}-{self._issued[who]}"

    def kind(self, request):
        if request.url.host == "oauth2.googleapis.com":
            return "token"
        parts = request.url.path.split("/")
        if "revisions" in parts:
            return "media" if request.url.params.get("alt") == "media" else "revision"
        if len(parts) == 5 and parts[:4] == ["", "drive", "v3", "files"]:
            if parts[4] == ROOT:
                return "root"
            return "folder" if self.entries.get(parts[4], {}).get("mimeType") == FOLDER_MIME else "file"
        return "other"

    async def handle(self, request):
        self.now += self.delay
        self.requests.append(request)
        await anyio.sleep(self.wait)
        kind = self.kind(request)
        self.timeouts.append((kind, request.extensions["timeout"]["read"]))
        response = self._failure(kind) or self._answer(kind, request)
        if self.set_cookie:
            response.headers["Set-Cookie"] = self.set_cookie
        return response

    def _failure(self, kind):
        for index, (only, failure) in enumerate(self.failures):
            if only in (None, kind):
                del self.failures[index]
                if isinstance(failure, Exception):
                    raise failure
                return failure if isinstance(failure, httpx2.Response) else httpx2.Response(failure)
        return None

    def _answer(self, kind, request):
        if kind == "token":
            return self._token(request)
        access = request.headers.get("Authorization", "").removeprefix("Bearer ")
        who = self.keys.get(access)
        self.operations.append((who, request.method, kind))
        if who is None or access in self.refused:
            return httpx2.Response(401)
        parts = request.url.path.split("/")
        if kind in ("revision", "media"):
            self.revision_reads.append(kind)
            content = self.media.get((parts[4], parts[6]))
            if content is None:
                return httpx2.Response(404)
            if kind == "revision":
                return httpx2.Response(200, json={"id": parts[6]})
            stream = Stream(content, hang=self.hang)
            self.streams.append(stream)
            return httpx2.Response(200, stream=stream)
        entry = self.entries.get(parts[-1])
        return httpx2.Response(404) if entry is None else httpx2.Response(200, json=entry)

    def _token(self, request):
        form = parse_qs(request.content.decode())
        assert form["grant_type"] == ["refresh_token"] and form["scope"] == [DRIVE_SCOPE]
        assert form["client_id"] == [POLICY.client_id] and form["client_secret"] == [POLICY.client_secret]
        who = next(who for who in PEOPLE if form["refresh_token"][0].startswith(refresh_of(who)))
        self.refreshes.append(who)
        if who in self.invalid:
            return httpx2.Response(400, json={"error": "invalid_grant", "error_description": "never display this"})
        self._issued[who] += 1
        self.keys[self.current(who)] = who
        body = {"access_token": self.current(who), "token_type": "Bearer", "scope": DRIVE_SCOPE, "expires_in": 3600}
        return httpx2.Response(200, json=body)


def with_drive(google, grants, scenario, *, max_bytes=1000):
    """Run ``scenario(drive)`` on a fresh event loop, over a client set up as in production."""

    async def main():
        async with google_client({}, transport=google.transport) as client:
            return await scenario(AsyncDrive(client, POLICY, grants, max_bytes=max_bytes))

    return anyio.run(main)


def deadline(seconds=10.0):
    return drive_core._now() + seconds


async def root_read(drive, who="author"):
    async with drive.open(who, deadline=deadline()) as calls:
        await calls.metadata(ROOT, kind="root")


async def frame_read(drive, who="author"):
    async with drive.open(who, deadline=deadline()) as calls, calls.media(KEPT) as chunks:
        return b"".join([chunk async for chunk in chunks])
