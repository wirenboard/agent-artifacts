"""A read Google fails once for a passing reason is repeated once; writes never are."""

import logging
import time

import anyio
import httpx2
import pytest
from drive_core_fakes import FILE, KEPT, ROOT, Stream

import agent_artifacts.drive_core as drive_core
from agent_artifacts.drive_core import DriveRequests, _Bearer, google_client
from agent_artifacts.drive_storage import (
    DriveAccessError,
    DriveCapacityError,
    DriveProtocolError,
    DriveTransientError,
)

KEY = "synthetic-access-value-fixed"


def run(async_google, scenario, seconds=10.0):
    """A read with ``seconds`` left, or a write's request when ``seconds`` is None."""
    async_google.keys[KEY] = "author"
    deadline = None if seconds is None else time.monotonic() + seconds

    async def main():
        async with google_client({}, transport=async_google.transport) as client:
            bearer = _Bearer(KEY)
            return await scenario(DriveRequests(client, bearer, account="author", max_bytes=1000, deadline=deadline))

    return anyio.run(main)


async def root_metadata(calls):
    return await calls.metadata(ROOT, kind="root")


def limited(reason, retry_after=None):
    return httpx2.Response(
        403,
        json={"error": {"errors": [{"reason": reason}]}},
        headers={"Retry-After": retry_after} if retry_after else {},
    )


def limited_among(*reasons):
    return httpx2.Response(403, json={"error": {"errors": [{"reason": reason} for reason in reasons]}})


def too_many(retry_after=None):
    return httpx2.Response(429, headers={"Retry-After": retry_after} if retry_after else {})


@pytest.mark.parametrize(
    "failure",
    [
        httpx2.ReadTimeout("slow"),
        httpx2.ReadError("reset"),
        httpx2.RemoteProtocolError("dropped"),
        503,
        500,
        too_many(),
        limited("rateLimitExceeded"),
        limited("userRateLimitExceeded"),
        limited_among("insufficientFilePermissions", "rateLimitExceeded"),
    ],
    ids=["timeout", "reset", "dropped", "503", "500", "429", "rateLimit", "userRateLimit", "rateLimitSecond"],
)
def test_a_read_failing_once_for_a_passing_reason_succeeds(async_google, failure, caplog):
    async_google.fail(failure)
    with caplog.at_level(logging.INFO, logger="agent_artifacts.drive_calls"):
        assert run(async_google, root_metadata)["id"] == ROOT
    assert len(async_google.requests) == 2
    reason = "timeout" if isinstance(failure, httpx2.TimeoutException) else "connection"
    if isinstance(failure, Exception):
        assert f" reason={reason} retry=no " in caplog.records[0].getMessage()
    assert caplog.records[-1].getMessage().startswith("drive call kind=root ms=")
    assert " status=200 reason=- retry=yes " in caplog.records[-1].getMessage()


@pytest.mark.parametrize(
    ("first", "second", "error"),
    [(503, 503, DriveTransientError), (too_many(), 503, DriveTransientError), (503, too_many(), DriveCapacityError)],
)
def test_two_failures_in_a_row_end_the_read_without_a_third_attempt(async_google, first, second, error):
    async_google.fail(first)
    async_google.fail(second)
    with pytest.raises(error):
        run(async_google, root_metadata)
    assert len(async_google.requests) == 2


@pytest.mark.parametrize(
    ("status", "error"),
    [(401, DriveAccessError), (403, DriveAccessError), (404, DriveAccessError), (400, DriveProtocolError)],
)
def test_a_refusal_is_not_repeated(async_google, status, error):
    async_google.fail(status)
    with pytest.raises(error) as raised:
        run(async_google, root_metadata)
    assert len(async_google.requests) == 1
    if error is DriveAccessError:
        assert raised.value.status == status


@pytest.mark.parametrize(
    ("reason", "error"),
    [("insufficientFilePermissions", DriveAccessError), ("dailyLimitExceeded", DriveCapacityError)],
)
def test_a_403_other_than_a_rate_limit_is_not_repeated(async_google, reason, error):
    async_google.fail(limited(reason))
    with pytest.raises(error):
        run(async_google, root_metadata)
    assert len(async_google.requests) == 1


def test_a_507_is_not_repeated(async_google):
    async_google.fail(507)
    with pytest.raises(DriveCapacityError):
        run(async_google, root_metadata)
    assert len(async_google.requests) == 1


@pytest.mark.parametrize(("retry_after", "budget", "attempts"), [("1", 3.0, 2), ("3", 3.0, 1), ("30", 3.0, 1)])
def test_a_limit_waits_for_retry_after_only_within_the_budget(async_google, retry_after, budget, attempts):
    async_google.fail(too_many(retry_after))
    started = time.monotonic()
    if attempts == 2:
        run(async_google, root_metadata, budget)
        assert time.monotonic() - started >= 1
    else:
        with pytest.raises(DriveCapacityError):
            run(async_google, root_metadata, budget)
        assert time.monotonic() - started < 0.5
    assert len(async_google.requests) == attempts


@pytest.mark.parametrize(("failure", "attempts"), [(too_many("2"), 2), (too_many("3"), 1), (503, 2)])
def test_a_read_without_a_deadline_waits_at_most_two_seconds_to_repeat(async_google, failure, attempts, monkeypatch):
    pauses = []

    async def pause(seconds):
        if seconds:  # zero is the event loop's own checkpoint
            pauses.append(seconds)

    monkeypatch.setattr(anyio, "sleep", pause)
    async_google.fail(failure)
    if attempts == 2:
        run(async_google, root_metadata, None)
    else:
        with pytest.raises(DriveCapacityError):
            run(async_google, root_metadata, None)
    assert len(async_google.requests) == attempts
    assert pauses == ([2.0] if failure != 503 and attempts == 2 else [])


@pytest.mark.parametrize("retry_after", ["Wed, 21 Oct 2026 07:28:00 GMT", "1.5"])
def test_a_retry_after_that_is_not_a_whole_number_waits_one_second(async_google, retry_after):
    async_google.fail(too_many(retry_after))
    started = time.monotonic()
    run(async_google, root_metadata)
    assert 1 <= time.monotonic() - started < 2
    assert len(async_google.requests) == 2


def test_a_timeout_that_uses_up_the_deadline_is_not_repeated(async_google):
    async_google.wait = 0.4
    async_google.fail(httpx2.ReadTimeout("slow"))
    with pytest.raises(DriveTransientError):
        run(async_google, root_metadata, 0.3)
    assert len(async_google.requests) == 1


def test_a_cancel_during_the_pause_ends_the_read(async_google):
    async_google.fail(too_many("2"))

    async def cancelled(calls):
        with anyio.move_on_after(0.1):
            await root_metadata(calls)
            pytest.fail("the read went on after its cancel")

    started = time.monotonic()
    run(async_google, cancelled)
    assert time.monotonic() - started < 1 and len(async_google.requests) == 1


@pytest.mark.parametrize("failure", [503, httpx2.ReadTimeout("slow"), too_many()])
def test_a_write_is_never_repeated(async_google, failure):
    async_google.fail(failure)

    async def write(calls):
        return await calls._request("PATCH", f"https://www.googleapis.com/upload/drive/v3/files/{FILE}", kind="upload")

    with pytest.raises((DriveTransientError, DriveCapacityError)):
        run(async_google, write, None)
    assert [request.method for request in async_google.requests] == ["PATCH"]


def test_a_download_may_take_longer_than_a_metadata_request(async_google):
    async def download(calls):
        await calls.metadata(FILE)
        async with calls.media(KEPT) as chunks:
            return b"".join([chunk async for chunk in chunks])

    assert run(async_google, download, 20) == b"kept bytes"
    timeouts = dict(async_google.timeouts)
    assert timeouts["file"] <= 2 and 9 < timeouts["media"] <= 10


@pytest.mark.parametrize(("status", "error"), [(429, DriveCapacityError), (503, DriveTransientError)])
def test_a_retry_after_with_a_digit_beyond_ascii_still_gives_a_drive_error_and_closes(async_google, status, error):
    bodies = [Stream([b""]) for _ in range(2)]
    for body in bodies:
        async_google.fail(httpx2.Response(status, headers=[(b"Retry-After", b"\xb2")], stream=body))
    with pytest.raises(error):
        run(async_google, root_metadata)
    assert all(body.closed for body in bodies)


def test_a_failed_read_does_not_speak_of_a_write(async_google):
    async_google.fail(httpx2.ReadError("reset"))
    async_google.fail(httpx2.ReadError("reset"))
    with pytest.raises(DriveTransientError) as raised:
        run(async_google, root_metadata)
    assert "write" not in str(raised.value)


def test_a_read_past_its_deadline_on_the_cores_clock_never_reaches_google(async_google, monkeypatch):
    monkeypatch.setattr(drive_core, "_now", lambda: time.monotonic() + 60)
    with pytest.raises(DriveTransientError):
        run(async_google, root_metadata)
    assert async_google.requests == []


def test_an_answer_that_arrives_after_the_deadline_is_closed_unread(async_google, caplog):
    body = Stream([b"{}"])
    async_google.wait = 0.4
    async_google.fail(httpx2.Response(200, stream=body))
    with caplog.at_level(logging.INFO, logger="agent_artifacts.drive_calls"), pytest.raises(DriveTransientError):
        run(async_google, root_metadata, 0.3)
    assert body.closed and len(async_google.requests) == 1
    assert " status=200 reason=stopped " in caplog.records[0].getMessage()


def test_a_transport_failure_of_another_kind_is_a_passing_error_not_repeated(async_google):
    async_google.fail(httpx2.UnsupportedProtocol("odd"))
    with pytest.raises(DriveTransientError):
        run(async_google, root_metadata)
    assert len(async_google.requests) == 1


@pytest.mark.parametrize(
    "body",
    [b'{"id": "' + b"x" * (64 * 1024) + b'"}', b"[]", b"not json", b"\xff\xfe"],
    ids=["over-the-limit", "not-an-object", "not-json", "not-utf8"],
)
def test_metadata_google_cannot_have_meant_is_a_protocol_error(async_google, body):
    async_google.fail(httpx2.Response(200, content=body))
    with pytest.raises(DriveProtocolError):
        run(async_google, root_metadata)


@pytest.mark.parametrize(
    "body",
    [
        b'{"error": "denied"}',
        b'{"error": {"errors": "denied"}}',
        b'{"error": {"errors": [7, {"reason": 7}]}}',
        b"<html>",
    ],
    ids=["error-text", "errors-text", "odd-entries", "not-json"],
)
def test_a_403_with_a_body_google_cannot_have_meant_is_access_denied(async_google, body):
    async_google.fail(httpx2.Response(403, content=body))
    with pytest.raises(DriveAccessError):
        run(async_google, root_metadata)
    assert len(async_google.requests) == 1
