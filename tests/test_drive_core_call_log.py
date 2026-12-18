"""Google call log and the time a request waited for Google, on the asynchronous Drive core."""

import logging
import time

import httpx2
import pytest
from conftest import FILE, FOLDER, REVISION, ROOT, with_drive

from agent_artifacts import drive_calls
from agent_artifacts.drive_storage import DriveCapacityError, DriveRevision, DriveTransientError

LOGGER = "agent_artifacts.drive_calls"
KEPT = DriveRevision(FILE, REVISION)


async def page_check(drive, who="author"):
    """What an artifact page asks Google: the key, then the root, the file, its folder and the revision."""
    async with drive.open(who, deadline=time.monotonic() + 10) as calls:
        await calls.metadata(ROOT, kind="root")
        await calls.metadata(FILE)
        await calls.metadata(FOLDER, kind="folder")
        await calls.revision(KEPT)


async def frame_read(drive, who="author"):
    async with drive.open(who, deadline=time.monotonic() + 10) as calls, calls.media(KEPT) as chunks:
        return b"".join([chunk async for chunk in chunks])


def counted(scenario):
    """Run a scenario with a call accumulator, as a request does; return the accumulator."""
    calls = drive_calls.Calls(b"secret")

    async def run(drive):
        token = drive_calls.current.set(calls)
        try:
            await scenario(drive)
        finally:
            drive_calls.current.reset(token)

    return calls, run


def drive_lines(caplog):
    return [record.getMessage() for record in caplog.records if record.name == LOGGER]


def call_lines(caplog):
    return [line for line in drive_lines(caplog) if line.startswith("drive call ")]


@pytest.mark.parametrize(("delay", "logged"), [(0.99, False), (1.0, False), (1.01, True)])
def test_a_call_longer_than_one_second_is_logged(google, grants, caplog, delay, logged):
    google.delay = delay
    with caplog.at_level(logging.INFO, logger=LOGGER):
        with_drive(google, grants, page_check)
    lines = call_lines(caplog)
    assert bool(lines) is logged
    if logged:
        kinds = {line.split("kind=")[1].split()[0] for line in lines}
        assert kinds == {"token", "root", "file", "folder", "revision"}
        assert all(f"ms={round(delay * 1000)} status=200 reason=- retry=no " in line for line in lines)


@pytest.mark.parametrize(
    ("kind", "status"),
    [("token", 503), ("root", 500), ("file", 500), ("folder", 500), ("revision", 500), ("media", 500)],
)
def test_a_failed_call_is_logged_with_its_kind_status_and_reason(google, grants, caplog, kind, status):
    for _ in range(2):
        google.fail(status, kind)
    with caplog.at_level(logging.INFO, logger=LOGGER), pytest.raises(DriveTransientError):
        with_drive(google, grants, frame_read if kind == "media" else page_check)
    lines = call_lines(caplog)
    retries = ["no"] if kind == "token" else ["no", "yes"]  # the token exchange is never repeated
    assert [line.split(" retry=")[1].split()[0] for line in lines] == retries
    assert all(line.startswith(f"drive call kind={kind} ms=0 status={status} reason=- ") for line in lines)


def test_a_refusal_is_logged_with_the_reason_google_gave(google, grants, caplog):
    limited = httpx2.Response(403, json={"error": {"errors": [{"reason": "rateLimitExceeded"}]}})
    google.fail(limited, "file")
    google.fail(limited, "file")
    with caplog.at_level(logging.INFO, logger=LOGGER), pytest.raises(DriveCapacityError):
        with_drive(google, grants, page_check)
    assert call_lines(caplog)[0].startswith("drive call kind=file ms=0 status=403 reason=rateLimitExceeded retry=no ")


def test_the_log_carries_no_identifiers_only_short_tags(google, grants, caplog):
    calls, run = counted(page_check)
    google.delay = 2.0
    with caplog.at_level(logging.INFO, logger=LOGGER):
        with_drive(google, grants, run)
        calls.summary("/a/{id:artifact_id}", 200)
    text = "\n".join(drive_lines(caplog))
    assert call_lines(caplog) and "drive request " in text
    for secret in (FILE, FOLDER, ROOT, REVISION, "author", "company.example", "synthetic-"):
        assert secret not in text
    files = {line.split(" file=")[1].split()[0] for line in call_lines(caplog) if "kind=file" in line}
    accounts = {line.split(" account=")[1] for line in call_lines(caplog)}
    assert len(files) == 1 and len(next(iter(files))) == 10
    assert len(accounts) == 1 and len(next(iter(accounts))) == 10


def test_a_page_check_ends_with_one_summary_line(google, grants, caplog):
    calls, run = counted(page_check)
    google.delay = 0.25
    with caplog.at_level(logging.INFO, logger=LOGGER):
        with_drive(google, grants, run)
        calls.summary("/a/{id:artifact_id}", 200)
    assert drive_lines(caplog) == ["drive request route=/a/{id:artifact_id} status=200 calls=5 ms=1250 sum_ms=1250"]
    assert calls.server_timing() == "drive;dur=1250"


def test_quick_successful_calls_write_nothing(google, grants, caplog):
    calls, run = counted(page_check)
    with caplog.at_level(logging.INFO, logger=LOGGER):
        with_drive(google, grants, run)
    assert drive_lines(caplog) == [] and calls.count == 5 and not calls.problem


def test_calls_at_the_same_time_count_once_in_the_time_waited(monkeypatch, caplog):
    now = [0.0]
    monkeypatch.setattr(drive_calls, "clock", lambda: now[0])
    calls = drive_calls.Calls(b"secret")
    token = drive_calls.current.set(calls)
    try:
        first, second, third = (drive_calls.Call("file") for _ in range(3))
        first.__enter__()
        now[0] = 0.5
        second.__enter__()
        for call, moment in ((second, 1.0), (first, 2.0)):
            now[0] = moment
            call.status = 200
            call.__exit__(None, None, None)
        now[0] = 5.0
        with third:
            third.status = 200
            now[0] = 6.0
    finally:
        drive_calls.current.reset(token)
    assert calls.server_timing() == "drive;dur=3000"
    caplog.clear()
    with caplog.at_level(logging.INFO, logger=LOGGER):
        calls.summary("/a/{id}", 200)
    assert drive_lines(caplog) == ["drive request route=/a/{id} status=200 calls=3 ms=3000 sum_ms=3500"]


@pytest.mark.parametrize(("status", "logged"), [(None, True), (199, True), (200, False), (299, False), (300, True)])
def test_a_call_ending_without_a_2xx_status_counts_as_failed(caplog, status, logged):
    calls = drive_calls.Calls(b"secret")
    token = drive_calls.current.set(calls)
    try:
        with caplog.at_level(logging.INFO, logger=LOGGER), drive_calls.Call("file") as call:
            call.status = status
    finally:
        drive_calls.current.reset(token)
    assert bool(call_lines(caplog)) is logged
    assert calls.problem is logged


@pytest.mark.parametrize(
    ("reason", "logged"),
    [
        ("rateLimitExceeded", "rateLimitExceeded"),
        ("two\nlines", "-"),
        ("with space", "-"),
        ("a@b.c", "-"),
        ("r" * 65, "-"),
    ],
)
def test_only_a_plain_reason_reaches_the_log(caplog, reason, logged):
    with caplog.at_level(logging.INFO, logger=LOGGER), drive_calls.Call("file") as call:
        call.status, call.reason = 403, reason
    assert f" status=403 reason={logged} " in call_lines(caplog)[0]


def test_a_call_ended_by_an_exception_names_it_as_the_reason(caplog):
    with caplog.at_level(logging.INFO, logger=LOGGER), pytest.raises(TimeoutError), drive_calls.Call("file"):
        raise TimeoutError
    assert " status=- reason=TimeoutError " in call_lines(caplog)[0]


def test_serve_writes_the_call_log_at_info_through_one_handler(tmp_path, monkeypatch):
    import tempfile

    import uvicorn

    from agent_artifacts import web
    from agent_artifacts.cli import main

    monkeypatch.setenv("AA_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(tempfile, "tempdir", tempfile.tempdir)
    monkeypatch.setattr(uvicorn, "run", lambda *args, **kwargs: None)
    monkeypatch.setattr(web, "create_app", lambda config: None)
    calls_log = logging.getLogger(LOGGER)
    monkeypatch.setattr(calls_log, "handlers", [])
    monkeypatch.setattr(calls_log, "level", logging.NOTSET)
    assert main(["serve"]) == 0 and main(["serve"]) == 0
    assert calls_log.level == logging.INFO and len(calls_log.handlers) == 1
