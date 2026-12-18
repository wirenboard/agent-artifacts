"""The shared Google client and streaming downloads of the asynchronous Drive core."""

import gzip
import time

import anyio
import httpx2
import pytest
from drive_core_fakes import KEPT, deadline, frame_read, root_read, with_drive

from agent_artifacts.drive_core import google_client
from agent_artifacts.drive_storage import (
    DriveAccessError,
    DriveCapacityError,
    DriveProtocolError,
    DriveTransientError,
)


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
