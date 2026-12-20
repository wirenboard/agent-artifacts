"""The shared Google client and streaming downloads of the asynchronous Drive core."""

import gzip
import time

import anyio
import httpx2
import pytest
from drive_core_fakes import KEPT, Stream, deadline, frame_read, root_read, with_drive

from agent_artifacts.drive_core import google_client
from agent_artifacts.drive_grants import DriveGrantStoreError
from agent_artifacts.drive_storage import (
    DriveAccessError,
    DriveCapacityError,
    DriveProtocolError,
    DriveTransientError,
)
from agent_artifacts.google_oidc import DRIVE_SCOPE
from agent_artifacts.workspace_drive import DriveGrantRequired


def test_a_cookie_google_sets_for_one_person_never_reaches_another(async_google, async_grants):
    async_google.set_cookie = "NID=person-a; Domain=.googleapis.com; Path=/; Secure"

    async def both(drive):
        await root_read(drive, "author")
        await root_read(drive, "viewer")

    with_drive(async_google, async_grants, both)
    assert len(async_google.requests) == 4
    assert [request.headers.get("cookie") for request in async_google.requests] == [None] * 4


def test_a_redirect_is_never_followed(async_google, async_grants):
    async_google.fail(httpx2.Response(302, headers={"Location": "https://elsewhere.example/"}), "root")
    with pytest.raises(DriveProtocolError):
        with_drive(async_google, async_grants, root_read)
    assert [request.url.host for request in async_google.requests] == ["oauth2.googleapis.com", "www.googleapis.com"]


@pytest.mark.parametrize(
    ("status", "error"),
    [(403, DriveAccessError), (404, DriveAccessError), (429, DriveCapacityError), (507, DriveCapacityError)],
)
def test_google_errors_keep_their_meaning(async_google, async_grants, status, error):
    async_google.fail(status, "root")
    async_google.fail(status, "root")
    with pytest.raises(error):
        with_drive(async_google, async_grants, root_read)


@pytest.mark.parametrize(("value", "http2"), [(None, True), ("1", True), ("0", False)])
def test_http2_is_on_unless_turned_off(value, http2):
    async def made():
        async with google_client({} if value is None else {"AA_GOOGLE_HTTP2": value}) as client:
            pool = client._transport._pool
            return pool._http2, pool._keepalive_expiry, client.trust_env, client.follow_redirects

    assert anyio.run(made) == (http2, 120, False, False)


def test_a_wrong_http2_setting_stops_the_start():
    with pytest.raises(ValueError, match="AA_GOOGLE_HTTP2"):
        google_client({"AA_GOOGLE_HTTP2": "yes"})


def test_a_download_streams_the_revision(async_google, async_grants):
    assert with_drive(async_google, async_grants, frame_read) == b"kept bytes"
    assert async_google.revision_reads == ["media"] and async_google.streams[0].closed
    assert async_google.requests[-1].headers["Accept-Encoding"] == "identity"


@pytest.mark.parametrize("busy", [False, True], ids=["waiting-for-google", "sending-a-chunk"])
def test_a_download_cancelled_midway_closes_the_response(async_google, async_grants, busy):
    async_google.hang = True
    received = []

    async def cancelled(drive):
        with anyio.move_on_after(0.2):
            async with drive.open("author", deadline=deadline()) as calls, calls.media(KEPT) as chunks:
                async for chunk in chunks:
                    received.append(chunk)
                    if busy:
                        await anyio.sleep_forever()
            pytest.fail("the download ended on its own")
        assert async_google.streams[0].closed

    with_drive(async_google, async_grants, cancelled)
    assert received == ([b"kept "] if busy else [b"kept ", b"bytes"])


def test_a_download_over_the_limit_stops_and_closes(async_google, async_grants):
    with pytest.raises(DriveCapacityError):
        with_drive(async_google, async_grants, frame_read, max_bytes=6)
    assert async_google.streams[0].closed


def test_a_compressed_download_is_refused(async_google, async_grants):
    packed = httpx2.Response(200, headers={"Content-Encoding": "gzip"}, content=gzip.compress(b"packed"))
    async_google.fail(packed, "media")
    with pytest.raises(DriveProtocolError):
        with_drive(async_google, async_grants, frame_read)


def test_a_download_past_its_deadline_stops(async_google, async_grants):
    async_google.hang = True

    async def late(drive):
        with anyio.fail_after(2):
            async with drive.open("author", deadline=time.monotonic() + 0.2) as calls, calls.media(KEPT) as chunks:
                async for _ in chunks:
                    await anyio.sleep(0.15)

    with pytest.raises(DriveTransientError):
        with_drive(async_google, async_grants, late)


def token_reply(**fields):
    body = {"access_token": "synthetic-access-value-x", "token_type": "Bearer", "scope": DRIVE_SCOPE}
    return httpx2.Response(200, json={**body, "expires_in": 3600, **fields})


@pytest.mark.parametrize(
    ("reply", "error"),
    [
        (httpx2.Response(400, json={"error": "invalid_grant"}), DriveGrantRequired),
        (token_reply(scope="openid email"), DriveGrantRequired),
        (token_reply(padding="x" * 16 * 1024), DriveTransientError),
        (httpx2.Response(200, content=b"not json"), DriveTransientError),
        (httpx2.Response(200, json=["synthetic-access-value-x"]), DriveTransientError),
        (token_reply(token_type="mac"), DriveTransientError),
        (token_reply(access_token="has space"), DriveTransientError),
        (httpx2.Response(400, json={"error": "invalid_client"}), DriveTransientError),
    ],
    ids=["revoked", "no-drive-scope", "too-long", "not-json", "not-an-object", "not-bearer", "bad-key", "other-400"],
)
def test_a_key_google_will_not_give_is_never_kept(async_google, async_grants, reply, error):
    async_google.fail(reply, "token")

    async def twice(drive):
        with pytest.raises(error):
            await root_read(drive)
        await root_read(drive)

    with_drive(async_google, async_grants, twice)
    assert async_google.refreshes == ["author"]


@pytest.mark.parametrize(
    ("subject", "error"),
    [(None, DriveGrantRequired), ("store-down", DriveTransientError), ("never-granted", DriveGrantRequired)],
)
def test_drive_without_a_usable_grant_asks_google_nothing(async_google, async_grants, monkeypatch, subject, error):
    kept = async_grants.get

    def get(who):
        if who == "store-down":
            raise DriveGrantStoreError("grant store unreadable")
        return kept(who)

    monkeypatch.setattr(async_grants, "get", get)
    with pytest.raises(error):
        with_drive(async_google, async_grants, lambda drive: root_read(drive, subject))
    assert async_google.requests == []


@pytest.mark.parametrize("how", ["broken", "silent"])
def test_a_download_failing_midway_gives_a_drive_error_and_closes(async_google, async_grants, how):
    body = Stream([b"kept ", b""], broken=how == "broken", hang=how == "silent")
    async_google.fail(httpx2.Response(200, stream=body), "media")
    received = []

    async def partial(drive):
        async with drive.open("author", deadline=deadline(0.3)) as calls, calls.media(KEPT) as chunks:
            async for chunk in chunks:
                received.append(chunk)

    with pytest.raises(DriveTransientError):
        with_drive(async_google, async_grants, partial)
    assert received == [b"kept "] and body.closed


def test_a_cancelled_download_still_finishes_closing_its_response(async_google, async_grants):
    body = Stream([b"kept "], hang=True, closing=0.1)
    async_google.fail(httpx2.Response(200, stream=body), "media")

    async def cancelled(drive):
        with anyio.move_on_after(0.2):
            await frame_read(drive)

    with_drive(async_google, async_grants, cancelled)
    assert body.closed
